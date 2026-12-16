"""The live harness itself (fake mode only): the cost cap aborts the project and fails the scenario."""

from __future__ import annotations

import pytest

from sutra.core.domain import ProjectStatus

from .live import Approver, CostCapExceeded, Scenario, step


def test_cost_cap_cancels_the_project(tmp_path, monkeypatch):
    monkeypatch.setenv("SUTRA_E2E_COST_CAP", "0.50")
    live = Scenario("harness-cap", "fake", tmp_path)
    try:
        srv = live.server(fake_script=[
            step("s5", "u-root", "intake questions", structured={"questions": []}, cost=0.75),
            step("s5", "u-root", "identity", structured={"tascoi": {"transformation": "x"}, "statement": "x"},
                 repeat=True),
        ])
        srv.start()
        p = live.create_project(srv, goal="Anything", budget={"cost_usd": 5, "turns": 50, "seconds": 600},
                                approver=Approver())
        assert p.cap == 0.50
        with pytest.raises(CostCapExceeded):
            p.wait_status(ProjectStatus.READY, timeout=30)
        p.wait_status(ProjectStatus.FAILED, timeout=10)  # the harness cancelled it
        assert p.state.is_cancelled()
    finally:
        live.close()


class LoopingApi:
    """A stub server whose escalation comes back after every answer, like VSM's stuck loop in s3 run 1."""

    def __init__(self, title: str = "Stuck: Frontend") -> None:
        from datetime import datetime, timezone

        from sutra.core import events as e
        from sutra.core.documents import Policy, PolicyLayerKind
        from sutra.core.domain import BudgetBundle

        self.e, self.title, self.n = e, title, 0
        self.ts = datetime(2026, 12, 16, tzinfo=timezone.utc)
        self.events = [e.ProjectCreated(
            ts=self.ts, project_id="p-loop", name="loop", goal="g", workspace="ws",
            budget=BudgetBundle(cost_usd=1, turns=10, seconds=60),
            goal_brief=Policy(kind=PolicyLayerKind.GOAL_BRIEF),
            organisation_policy=Policy(kind=PolicyLayerKind.ORGANISATION))]
        self.posts: list[tuple[str, object]] = []
        self.ask()

    def ask(self) -> None:
        self.n += 1
        self.events.append(self.e.ApprovalRequested(
            ts=self.ts, project_id="p-loop", unit_id="u-frontend", approval_id=f"ap-{self.n}",
            kind=self.e.ApprovalKind.ESCALATION, title=self.title, detail=f"ask {self.n}"))

    def get(self, path: str):
        after = int(path.rsplit("after=", 1)[1])
        out = []
        for i, ev in enumerate(self.events, start=1):
            if i > after:
                out.append(ev.model_copy(update={"seq": i}).model_dump(mode="json"))
        return out

    def post(self, path: str, body=None):
        self.posts.append((path, body))
        if path.startswith("/api/approvals/"):
            self.events.append(self.e.ApprovalResolved(ts=self.ts, project_id="p-loop", unit_id="u-frontend",
                                                       approval_id=path.rsplit("/", 1)[1], approved=True))
            self.ask()


def looping_project(approver: Approver, api: LoopingApi):
    from types import SimpleNamespace

    from .live import Project

    return Project(SimpleNamespace(api=api), "p-loop", approver, cap=1.0)


def test_the_same_approval_over_and_over_fails_fast():
    from .live import ApprovalLoop

    api = LoopingApi()
    p = looping_project(Approver(), api)
    with pytest.raises(ApprovalLoop, match=r"6 escalation approvals 'Stuck: Frontend' for u-frontend"):
        for _ in range(100):
            p.tick()
    answered = [x for x, _ in api.posts if x.startswith("/api/approvals/")]
    assert len(answered) == 5  # the sixth identical ask is not answered ...
    assert api.posts[-1] == ("/api/projects/p-loop/control", {"action": "cancel"})  # ... the project is cancelled


def test_too_many_approvals_in_one_run_fail_fast():
    from .live import ApprovalLoop

    class Varied(LoopingApi):
        def ask(self) -> None:
            self.title = f"Question {self.n}"  # a different title each time: only the total cap applies
            super().ask()

    api = Varied()
    p = looping_project(Approver(max_total=12), api)
    with pytest.raises(ApprovalLoop, match="13 approvals in this run"):
        for _ in range(100):
            p.tick()
    assert len([x for x, _ in api.posts if x.startswith("/api/approvals/")]) == 12


class HoldingApi(LoopingApi):
    """A stub server whose unit is held; a note releases it, and (optionally) it is held again."""

    def __init__(self, again: bool = False) -> None:
        self.again = again
        super().__init__()

    def ask(self) -> None:
        self.n += 1
        self.events.append(self.e.UnitHeld(ts=self.ts, project_id="p-loop", unit_id="u-frontend",
                                           reason="I need the API key for the payment sandbox"))

    def post(self, path: str, body=None):
        self.posts.append((path, body))
        if path.endswith("/note"):
            self.events.append(self.e.UnitReleased(ts=self.ts, project_id="p-loop", unit_id="u-frontend",
                                                   by="note", note=body["note"]))
            if self.again:
                self.ask()


def test_a_held_unit_fails_the_run_unless_the_scenario_has_a_note():
    from .live import UnitHeldFailure

    api = HoldingApi()
    p = looping_project(Approver(), api)
    with pytest.raises(UnitHeldFailure, match="u-frontend is held .*'I need the API key for the payment sandbox'"):
        p.tick()
    assert api.posts == [("/api/projects/p-loop/control", {"action": "cancel"})]

    api = HoldingApi()
    p = looping_project(Approver(held_notes={"u-frontend": "use the test key in .env"}), api)
    for _ in range(3):
        p.tick()
    assert api.posts == [("/api/projects/p-loop/units/u-frontend/note", {"note": "use the test key in .env"})]
    assert not p.state.held


def test_a_unit_held_again_and_again_is_a_loop():
    from .live import ApprovalLoop

    api = HoldingApi(again=True)
    p = looping_project(Approver(held_note="go on"), api)
    with pytest.raises(ApprovalLoop, match="u-frontend held 6 times"):
        for _ in range(20):
            p.tick()
    assert len([x for x, _ in api.posts if x.endswith("/note")]) == 5


class FailingApi(LoopingApi):
    """A stub server whose S3 driver fails; a retry runs it again, which fails `fails` more times in all."""

    def __init__(self, fails: int = 1, retryable: bool = True) -> None:
        self.fails, self.retryable = fails, retryable
        super().__init__()

    def ask(self) -> None:
        self.n += 1
        if self.n <= self.fails:
            self.events.append(self.e.DriverFailed(
                ts=self.ts, project_id="p-loop", unit_id="u-root", role="s3", trigger_seq=1,
                error=f"S3 first structure invalid after its repair ({self.n})", retryable=self.retryable))

    def post(self, path: str, body=None):
        self.posts.append((path, body))
        if path.endswith("/retry"):
            self.events.append(self.e.DriverRetried(ts=self.ts, project_id="p-loop", unit_id="u-root",
                                                    role="s3", failure_seq=body["failure_seq"]))
            self.ask()


def test_a_failed_driver_is_retried_once_like_the_ui_would():
    api = FailingApi(fails=1)
    p = looping_project(Approver(), api)
    for _ in range(3):
        p.tick()
    assert api.posts == [("/api/projects/p-loop/units/u-root/retry", {"failure_seq": 2})]
    assert not p.state.driver_failures


def test_a_driver_that_fails_again_after_its_retry_fails_the_run_with_its_error():
    from .live import DriverFailure

    api = FailingApi(fails=2)
    p = looping_project(Approver(), api)
    with pytest.raises(DriverFailure, match=r"driver s3@u-root failed again after 1 retry\(s\): "
                                            r"S3 first structure invalid after its repair \(2\); last events: .*"
                                            r"driver_retried"):
        for _ in range(5):
            p.tick()
    retries = [x for x, _ in api.posts if x.endswith("/retry")]
    assert len(retries) == 1 and api.posts[-1] == ("/api/projects/p-loop/control", {"action": "cancel"})


def test_a_driver_failure_that_cannot_be_retried_fails_at_once():
    from .live import DriverFailure

    api = FailingApi(fails=1, retryable=False)
    p = looping_project(Approver(), api)
    with pytest.raises(DriverFailure, match="not retryable"):
        p.tick()
    assert api.posts == [("/api/projects/p-loop/control", {"action": "cancel"})]


def test_waiting_for_ready_also_waits_for_the_report_written_after_it():
    """The race behind the flaky s4 [fake]: the run report is rewritten after Ready; a check that reads it
    between the Ready event and that rewrite can see a half-written file."""
    api = LoopingApi()
    e, ts = api.e, api.ts
    from sutra.core.domain import ProjectStatus as PS

    api.events = api.events[:1] + [e.RunReportWritten(ts=ts, project_id="p-loop", path="output/run-report.md"),
                                   e.ProjectStatusChanged(ts=ts, project_id="p-loop", status=PS.READY)]
    p = looping_project(Approver(), api)
    polls = []

    def ready(proj) -> bool:
        polls.append(len(proj.events))
        if len(polls) == 3:  # the rewrite lands two polls after Ready
            api.events.append(e.RunReportWritten(ts=ts, project_id="p-loop", path="output/run-report.md"))
        return proj.status == PS.READY

    import tests.e2e.live as live_mod

    old, live_mod.POLL_SECONDS = live_mod.POLL_SECONDS, 0
    try:
        p.wait_for(ready, "ready", timeout=10)
    finally:
        live_mod.POLL_SECONDS = old
    assert not p.report_pending() and p.events[-1].type == "run_report_written"
    assert len(polls) >= 4  # it kept polling past Ready until the report event arrived


def test_waiting_for_failed_stops_at_once_when_the_project_reaches_ready():
    """Real s6a: the goal fitted the budget and the project reached Ready; the wait for Failed sat out 1200 s."""
    import time

    api = LoopingApi()
    e, ts = api.e, api.ts
    from sutra.core.domain import ProjectStatus as PS

    api.events = api.events[:1] + [e.ProjectStatusChanged(ts=ts, project_id="p-loop", status=PS.READY)]
    p = looping_project(Approver(), api)
    start = time.monotonic()
    with pytest.raises(AssertionError, match="waiting for status failed, but the project reached ready"):
        p.wait_status(PS.FAILED, timeout=60)
    assert time.monotonic() - start < 10
