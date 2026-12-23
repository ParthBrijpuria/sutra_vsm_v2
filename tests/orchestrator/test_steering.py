"""Package 6: a change sent while the project runs reorganises the run. Real drivers, scripted models (the demo runner
with holds), so the mechanics are the ones a real run uses."""

from __future__ import annotations

import asyncio

import pytest

from sutra.core import events as e
from sutra.core.documents import Conflict, Policy, PolicyLayerKind
from sutra.core.domain import BudgetBundle, ProjectStatus, UnitState
from sutra.core.protocols import AgentResult
from sutra.orchestrator import Engine
from sutra.orchestrator.demo import DemoRunner
from sutra.store.sqlite import SqliteEventStore, StoreHub
from sutra.vsm.drivers import default_drivers
from sutra.vsm.drivers.escalation import OPTIONS
from sutra.vsm.drivers.hold import DELIVER

ONE, TWO = "u-groundwork", "u-deliverable"  # two gets its input from one
NEW = "u-index"


class Steered(DemoRunner):
    """`hold(unit, purpose)` stops those turns; `to[text]` says which unit the change with that text belongs to."""

    def __init__(self, store) -> None:
        super().__init__(store, delay_s=0)
        self.holds: dict[tuple[str, str], asyncio.Event] = {}
        self.to: dict[str, str] = {}
        self.calls: list[tuple[str, str, str]] = []
        self.quiet: set[str] = set()  # units that change nothing in a notice turn
        self.blames = ""  # the root's audit fails because of this unit

    def hold(self, unit: str, purpose: str) -> asyncio.Event:
        self.holds[(unit, purpose)] = asyncio.Event()
        return self.holds[(unit, purpose)]

    async def run_turn(self, spec, turn, *, resume):
        purpose = turn.purpose.removesuffix(" (repair)")
        self.calls.append((spec.unit_id, purpose, turn.prompt))
        if (gate := self.holds.get((spec.unit_id, purpose))) is not None:
            await gate.wait()
        if purpose == "coordination notice" and spec.unit_id in self.quiet:
            return AgentResult(ok=True, session_id=spec.session_id, structured={"status": "submitted", "note": "it fits"})
        result = await super().run_turn(spec, turn, resume=resume)
        if purpose == "audit" and spec.unit_id == "u-root" and self.blames:
            result.structured.update(passed=False, rework_for=[self.blames])
            result.structured["results"][0].update(passed=False, evidence="that part is missing")
        if purpose == "route change":
            change = turn.prompt.split("Change request:\n", 1)[1].split("\n\nS4's", 1)[0]
            step = result.structured["routes"][0]
            step.update(to_existing_child=self.to[change], reason=change, estimate=None)
            if self.to[change] == NEW:
                step.update(to_existing_child=None, new_child={
                    "title": "Index", "goal": change, "acceptance": [{"id": "a1", "description": "An index exists"}],
                    "budget": {"cost_usd": 0.2, "turns": 20, "seconds": 300}})
        return result

    def turns(self, unit: str, *purposes: str) -> list[str]:
        return [p for u, p, _ in self.calls if u == unit and (not purposes or p in purposes)]

    def prompts(self, unit: str, purpose: str) -> list[str]:
        return [text for u, p, text in self.calls if u == unit and p == purpose]


async def until(pred, timeout: float = 10.0) -> None:
    loop = asyncio.get_running_loop()
    end = loop.time() + timeout
    while not pred():
        assert loop.time() < end, "timed out"
        await asyncio.sleep(0.005)


class Run:
    def __init__(self, tmp_path) -> None:
        self.path = tmp_path / "p"
        self.engine: Engine | None = None

    async def open(self) -> None:
        hub = StoreHub()
        self.runner = Steered(hub)
        self.engine = Engine(runner=self.runner, drivers=default_drivers(), hub=hub)

    async def start(self, approve: bool = True):
        await self.open()
        self.orch = await self.engine.create_project(
            name="p", goal="A guide", workspace=str(self.path), budget=BudgetBundle(cost_usd=5, turns=400, seconds=7200),
            goal_brief=Policy(kind=PolicyLayerKind.GOAL_BRIEF, scope="x"), project_id="p")
        await until(lambda: self.s.intake_questions is not None)
        await self.orch.answer_intake(["me"])
        await until(lambda: self.s.design is not None and self.s.pending_approvals())
        if approve:
            await self.orch.decide_design(True)

    async def restart(self) -> None:
        old, to = self.engine, self.runner.to
        await old.close()
        await self.open()
        self.runner.to = to
        self.orch = await self.engine.open_project(str(self.path), "p")

    @property
    def s(self):
        return self.orch.state

    async def send(self, text: str, unit: str) -> str:
        self.runner.to[text] = unit
        return f"cr-{await self.orch.follow_up(text)}"

    def of(self, cls):
        return [x for x in self.s.history if isinstance(x, cls)]

    def routed(self, n: int) -> bool:
        return len(self.of(e.ChangeRouted)) >= n

    async def ready(self) -> None:
        await until(lambda: self.s.project.status == ProjectStatus.READY)
        await self.orch.idle()
        assert self.orch.errors == []
        assert len([x for x in self.of(e.ProjectStatusChanged) if x.status == ProjectStatus.READY]) == 1
        assert all(c.status.value == "completed" for c in self.s.change_requests.values())
        assert all(u.state == UnitState.FINAL for u in self.s.units.values())

    def passed(self, unit: str) -> list[set[str]]:
        """The criteria of each passed audit of the unit."""
        return [{r.criterion_id for r in x.result.results} for x in self.of(e.AuditCompleted)
                if x.result.unit_id == unit and x.result.passed]


@pytest.fixture
async def run(tmp_path):
    r = Run(tmp_path)
    yield r
    if r.engine:
        await r.engine.close()


async def test_a_unit_in_the_middle_of_a_turn_gets_the_change_next(run):
    await run.start(approve=False)
    gate = run.runner.hold(ONE, "start work")
    await run.orch.decide_design(True)
    await until(lambda: run.runner.turns(ONE, "start work"))
    await run.send("Make it blue", ONE)
    await until(lambda: run.routed(1))
    await run.orch.settled()
    assert "Make it blue" in run.s.contracts[ONE].acceptance[-1].description
    gate.set()
    await run.ready()
    # the turn it was in was not thrown away, and what it submitted was never audited without the change
    assert run.runner.turns(ONE) == ["start work", "change request", "audit"]
    assert run.passed(ONE) == [{"a1", "change-1"}]
    assert "Make it blue" in run.runner.prompts(ONE, "change request")[0]
    assert "Make it blue" in run.runner.prompts(ONE, "audit")[0]
    assert not run.runner.turns(TWO, "change request")  # the other unit was left alone
    assert "change-1" in run.passed("u-root")[0]
    assert [a for a in run.s.approvals.values() if a.request.kind == e.ApprovalKind.CHANGE_REQUEST] == []


async def test_a_change_to_finished_work_while_another_unit_runs(run):
    await run.start(approve=False)
    gate = run.runner.hold(TWO, "inputs available")
    await run.orch.decide_design(True)
    await until(lambda: run.s.units.get(ONE) and run.s.units[ONE].state == UnitState.DELIVERED
                and run.runner.turns(TWO, "inputs available"))
    await run.send("Make it blue", ONE)
    await until(lambda: len(run.passed(ONE)) == 2)  # reworked and audited again while the other unit works on
    assert run.runner.turns(ONE)[-2:] == ["change request", "audit"]
    assert run.s.project.status == ProjectStatus.RUNNING and run.runner.turns(TWO, "inputs available") == ["inputs available"]
    gate.set()
    await run.ready()
    assert not run.runner.turns(TWO, "change request")


async def test_a_change_that_needs_a_new_unit(run):
    await run.start(approve=False)
    gate = run.runner.hold(ONE, "start work")
    await run.orch.decide_design(True)
    await until(lambda: run.runner.turns(ONE, "start work"))
    await run.send("Add an index", NEW)
    await until(lambda: run.passed(NEW))  # born and done while the first unit still works
    gate.set()
    await run.ready()
    assert not run.runner.turns(ONE, "change request") and not run.runner.turns(TWO, "change request")


async def test_two_changes_in_a_row_start_in_order(run):
    await run.start(approve=False)
    route = run.runner.hold("u-root", "route change")
    work = run.runner.hold(ONE, "start work")
    await run.orch.decide_design(True)
    await until(lambda: run.runner.turns(ONE, "start work"))
    first = await run.send("Make it blue", ONE)
    await until(lambda: run.runner.turns("u-root", "route change"))
    second = await run.send("Make it round", TWO)
    await until(lambda: second in run.s.change_requests)
    await run.orch.settled()
    assert run.s.change_requests[second].status.value == "queued"  # the first one is still being routed
    route.set()
    await until(lambda: run.s.change_requests[second].status.value == "running")
    assert run.s.change_requests[first].status.value == "running"
    work.set()
    await run.ready()
    assert [x.change_request_id for x in run.of(e.ChangeRequestStarted)] == [first, second]
    assert "change-1" in run.passed(ONE)[-1] and "change-1" in run.passed(TWO)[-1]
    assert {"change-1", "change-2"} <= run.passed("u-root")[-1]


@pytest.mark.parametrize("where", ["routing", "working"])
async def test_a_restart_while_a_change_is_applied(run, where):
    await run.start(approve=False)
    run.runner.hold(ONE, "start work")
    stop = ("u-root", "route change") if where == "routing" else (ONE, "change request")
    await run.orch.decide_design(True)
    await until(lambda: run.runner.turns(ONE, "start work"))
    run.runner.hold(*stop)
    await run.send("Make it blue", ONE)
    if where == "working":
        await until(lambda: run.routed(1))
        run.runner.holds[(ONE, "start work")].set()
    await until(lambda: run.runner.turns(*stop))
    await run.restart()
    await run.ready()
    assert len(run.of(e.ChangeRequestStarted)) == 1 and len(run.of(e.ChangeRouted)) == 1
    assert all("change-1" in p for p in run.passed(ONE))


async def test_ready_waits_for_a_change_that_comes_during_the_last_audit(run):
    await run.start(approve=False)
    gate = run.runner.hold("u-root", "audit")
    await run.orch.decide_design(True)
    await until(lambda: run.runner.turns("u-root", "audit"))
    await run.send("Make it blue", TWO)
    await until(lambda: run.s.running_change_requests())
    gate.set()
    await run.ready()
    assert len(run.passed("u-root")) == 1 and "change-1" in run.passed("u-root")[0]  # the old wording never passed
    assert any("passed check doesn't count" in x.text for x in run.of(e.ProgressReported))
    assert run.runner.turns(ONE, "change request") == [] and run.runner.turns(TWO, "change request")


async def test_a_paused_project_applies_the_change_on_resume(run):
    await run.start(approve=False)
    gate = run.runner.hold("u-root", "audit")
    await run.orch.decide_design(True)
    await until(lambda: run.runner.turns("u-root", "audit"))
    await run.orch.control("pause")
    cid = await run.send("Make it blue", TWO)
    await until(lambda: cid in run.s.change_requests)
    gate.set()  # the last audit passes while the project is paused: still not Ready
    await until(lambda: run.s.root.state == UnitState.FINAL)
    await run.orch.settled()
    assert run.s.project.status == ProjectStatus.RUNNING and run.s.change_requests[cid].status.value == "queued"
    await run.orch.control("resume")
    await run.ready()
    assert "change-1" in run.passed("u-root")[-1]


async def test_a_change_sent_during_intake_starts_with_the_work(run):
    await run.start(approve=False)
    cid = await run.send("Make it blue", TWO)
    await until(lambda: cid in run.s.change_requests)
    await run.orch.settled()
    assert run.s.change_requests[cid].status.value == "queued"
    await run.orch.decide_design(True)
    await run.ready()
    assert all("change-1" in p for p in run.passed(TWO))


async def test_a_unit_stopped_by_the_user_stays_stopped_unless_the_change_is_for_it(run):
    await run.start(approve=False)
    run.runner.hold(ONE, "start work")
    await run.orch.decide_design(True)
    await until(lambda: run.runner.turns(ONE, "start work"))
    await run.orch.control("cancel", TWO)
    await run.send("Make it blue", ONE)
    await until(lambda: run.routed(1))
    await run.orch.settled()
    assert run.s.is_cancelled(TWO)
    await run.send("Make it round", TWO)
    await until(lambda: run.routed(2))
    await run.orch.settled()
    assert not run.s.is_cancelled(TWO)


@pytest.mark.parametrize("how", ["cancel", "escalation", "held"])
async def test_the_unit_above_goes_on_without_a_unit_the_user_stopped(run, how):
    await run.start(approve=False)
    run.runner.hold(TWO, "start work")
    run.runner.blames = TWO
    await run.orch.decide_design(True)
    await until(lambda: run.s.units.get(ONE) and run.s.units[ONE].state == UnitState.DELIVERED
                and run.runner.turns(TWO, "start work"))
    at = {"ts": run.orch.now(), "project_id": "p", "unit_id": TWO}
    if how == "cancel":
        await run.orch.control("cancel", TWO)
    elif how == "escalation":
        [ask] = await run.orch.append(e.ApprovalRequested(
            **at, approval_id=f"ap-stuck-{TWO}-1", kind=e.ApprovalKind.ESCALATION, title="stuck", detail="d", options=OPTIONS))
        await until(lambda: ask.approval_id in run.s.approvals)
        await run.orch.resolve_approval(ask.approval_id, approved=False, choice=OPTIONS[1])
    else:
        await run.orch.append(e.UnitHeld(**at, reason="r"))
        await until(lambda: TWO in run.s.held)
        await run.orch.release_unit(TWO, "stop")
    await until(lambda: run.s.pending_approvals())
    await run.orch.settled()
    assert run.runner.turns("u-root")[-2:] == ["integrate", "audit"]
    assert "The user stopped" in run.runner.prompts("u-root", "integrate")[0]
    assert "the user stopped it" in run.runner.prompts("u-root", "audit")[0]
    assert run.of(e.ReworkRouted) == [] and run.s.project.status == ProjectStatus.RUNNING  # it waits for the user
    [ask] = run.s.pending_approvals()
    assert "that part is missing" in ask.request.detail and DELIVER in ask.request.options
    await run.orch.resolve_approval(ask.id, approved=True, choice=DELIVER)
    await until(lambda: run.s.project.status == ProjectStatus.FAILED)
    assert run.of(e.ProjectStatusChanged)[-1].reason == e.DELIVERED_UNFINISHED and run.orch.errors == []


async def test_stopping_a_unit_also_stops_the_one_that_waits_for_it_and_its_open_change(run):
    await run.start(approve=False)
    run.runner.hold(ONE, "start work")
    run.runner.blames = ONE
    await run.orch.decide_design(True)
    await until(lambda: run.runner.turns(ONE, "start work"))
    await run.send("Make it blue", ONE)
    await until(lambda: run.routed(1))
    await run.orch.control("cancel", ONE)
    await until(lambda: run.s.pending_approvals())  # the root joined, was audited and asks: nothing hangs
    assert run.s.cancelled_units == {ONE, TWO} and not run.runner.turns(TWO, "inputs available")
    [ask] = run.s.pending_approvals()
    await run.orch.resolve_approval(ask.id, approved=True, choice=OPTIONS[0], note="Do without it")
    await until(lambda: len(run.runner.turns("u-root", "integrate")) == 2)
    assert "Do without it" in run.runner.prompts("u-root", "integrate")[1]


async def test_units_that_all_pass_never_make_the_unit_above_them_pass(run):
    await run.start(approve=False)
    gate = run.runner.hold("u-root", "audit")
    await run.orch.decide_design(True)
    await until(lambda: run.runner.turns("u-root", "audit"))
    assert run.passed(ONE) and run.passed(TWO)
    assert run.s.units["u-root"].state == UnitState.WORKING and run.s.project.status == ProjectStatus.RUNNING
    run.runner.blames = ONE  # its own check fails, although every unit below it passed
    gate.set()
    await until(lambda: [x for x in run.of(e.AuditCompleted) if x.result.unit_id == "u-root"])
    assert run.passed("u-root") == [] and run.s.project.status == ProjectStatus.RUNNING


@pytest.mark.parametrize("fits, audits", [(True, 1), (False, 2)])
async def test_after_a_ruling_nothing_is_joined_before_the_told_unit_has_looked(run, fits, audits):
    await run.start(approve=False)
    run.runner.quiet = {ONE} if fits else set()
    work, look = run.runner.hold(TWO, "start work"), run.runner.hold(ONE, "coordination notice")
    await run.orch.decide_design(True)
    await until(lambda: run.s.units.get(ONE) and run.s.units[ONE].state == UnitState.DELIVERED
                and run.runner.turns(TWO, "start work"))
    await run.orch.append(e.ConflictRaised(ts=run.orch.now(), project_id="p", unit_id="u-root", detected_by="agent",
                                           conflict=Conflict(id="x", description="two names", unit_ids=[TWO])))
    await until(lambda: run.runner.turns(ONE, "coordination notice"))
    work.set()
    await until(lambda: run.s.units[TWO].state == UnitState.DELIVERED)
    await run.orch.settled()
    assert run.s.units[ONE].state == UnitState.WORKING and not run.runner.turns("u-root", "integrate")
    look.set()
    await run.ready()
    assert len(run.runner.turns(ONE, "audit")) == audits  # the check it had stands for the same files


async def test_a_unit_is_stopped_once_and_its_questions_close(run):
    await run.start(approve=False)
    run.runner.hold(TWO, "start work")
    run.runner.blames = TWO
    await run.orch.decide_design(True)
    await until(lambda: run.s.units.get(ONE) and run.s.units[ONE].state == UnitState.DELIVERED
                and run.runner.turns(TWO, "start work"))
    await run.orch.append(e.ApprovalRequested(
        ts=run.orch.now(), project_id="p", unit_id=TWO, approval_id=f"ap-stuck-{TWO}-1", kind=e.ApprovalKind.ESCALATION,
        title="stuck", detail="d", options=OPTIONS))
    await until(lambda: run.s.pending_approvals())
    await asyncio.gather(run.orch.control("cancel", TWO), run.orch.control("cancel", TWO))  # a double click
    await until(lambda: [a for a in run.s.pending_approvals() if a.request.unit_id == "u-root"])
    assert len(run.of(e.ProjectCancelled)) == 1
    assert len(run.s.pending_approvals()) == 1 and run.s.approvals[f"ap-stuck-{TWO}-1"].resolution.choice == e.CLOSED
    await run.orch.control("cancel", TWO)  # from another place
    await run.orch.settled()
    assert run.runner.turns("u-root", "integrate") == ["integrate"] and len(run.s.pending_approvals()) == 1


async def test_a_stop_that_older_code_handled_is_heard_by_the_unit_above_once(run):
    await run.start(approve=False)
    run.runner.hold(TWO, "start work")
    await run.orch.decide_design(True)
    await until(lambda: run.s.units.get(ONE) and run.s.units[ONE].state == UnitState.DELIVERED
                and run.runner.turns(TWO, "start work"))
    await run.orch.settled()
    now = run.orch.now()
    await run.engine.close()
    store = await SqliteEventStore.open(run.path / ".sutra" / "sutra.db")
    [stop] = await store.append_many([e.ProjectCancelled(ts=now, project_id="p", unit_id=TWO)])
    await store.record_dispatch("p", stop.seq, [])  # what the old code did about it: nothing
    await store.close()
    for last in (False, False, True):  # joining is held, so each start finds the unit above still without a submission
        await run.open()
        joining = run.runner.hold("u-root", "integrate")
        run.orch = await run.engine.open_project(str(run.path), "p")
        await until(lambda: run.runner.turns("u-root", "integrate"))
        assert len(run.of(e.ProjectCancelled)) == 2
        if not last:
            await run.engine.close()
    joining.set()
    await until(lambda: run.passed("u-root"))


async def test_a_change_whose_turn_a_restart_cut_off_is_told_again(run):
    """The unit was stopped and the change starts it again, so nothing else would wake it."""
    await run.start(approve=False)
    work = run.runner.hold(ONE, "start work")
    await run.orch.decide_design(True)
    await until(lambda: run.runner.turns(ONE, "start work"))
    join = run.runner.hold("u-root", "integrate")  # else the project can be Ready first, and the change waits for approval
    await run.orch.control("cancel", ONE)
    await until(lambda: run.s.is_cancelled(ONE))
    work.set()  # the scripted turn doesn't end by itself
    run.runner.hold(ONE, "change request")
    await run.send("Make it blue", ONE)
    await until(lambda: run.s.change_requests)
    join.set()
    await until(lambda: run.runner.turns(ONE, "change request"))
    await run.restart()
    await until(lambda: run.passed(ONE))
    assert "Make it blue" in run.runner.prompts(ONE, "change request")[0]


async def test_a_stop_just_before_a_route_is_written_makes_s3_decide_again(run):
    await run.start(approve=False)
    run.runner.hold(ONE, "start work")
    await run.orch.decide_design(True)
    await until(lambda: run.runner.turns(ONE, "start work"))
    await run.orch.control("cancel", TWO)  # it was waiting for what ONE makes
    submit, stops = run.orch.submit, [ONE]

    async def late_stop(events, **kw):
        if stops and any(isinstance(x, e.ChangeRouted) for x in events):
            run.runner.to["Make it blue"] = ONE  # what S3 answers the second time
            await run.orch.append(e.ProjectCancelled(ts=run.orch.now(), project_id="p", unit_id=stops.pop()))
        return await submit(events, **kw)
    run.orch.submit = late_stop
    await run.send("Make it blue", TWO)
    await until(lambda: run.routed(1))
    assert [x.route.to_existing_child for x in run.of(e.ChangeRouted)] == [ONE]


async def test_a_finished_unit_that_starts_another_turn_is_not_finished(run):
    await run.start(approve=False)
    work, look = run.runner.hold(TWO, "start work"), run.runner.hold(ONE, "coordination notice")
    await run.orch.decide_design(True)
    await until(lambda: run.s.units.get(ONE) and run.s.units[ONE].state == UnitState.DELIVERED
                and run.runner.turns(TWO, "start work"))
    await run.orch.append(e.S2MessagePosted(ts=run.orch.now(), project_id="p", unit_id="u-root", topic="t", text="x",
                                            delivered_to=[ONE]))
    await until(lambda: run.runner.turns(ONE, "coordination notice"))
    await run.orch.settled()
    assert run.s.units[ONE].state == UnitState.WORKING
    work.set()
    look.set()
    await run.ready()
    assert len(run.passed(ONE)) == 2  # it wrote its file again, so it was checked again


async def test_a_check_that_passes_while_the_unit_is_in_another_turn_does_not_finish_it(run):
    await run.start(approve=False)
    run.runner.hold(TWO, "start work")
    check, look = run.runner.hold(ONE, "audit"), run.runner.hold(ONE, "coordination notice")
    await run.orch.decide_design(True)
    await until(lambda: run.runner.turns(ONE, "audit"))
    await run.orch.append(e.S2MessagePosted(ts=run.orch.now(), project_id="p", unit_id="u-root", topic="t", text="x",
                                            delivered_to=[ONE]))
    # a unit makes one call at a time, so the turn begins between the end of the check's call and its result
    submit = run.orch.submit

    async def slow(events, **kw):
        if any(isinstance(x, e.AuditCompleted) for x in events):
            await until(lambda: run.runner.turns(ONE, "coordination notice"))
        return await submit(events, **kw)
    run.orch.submit = slow
    check.set()
    await until(lambda: run.passed(ONE))
    await run.orch.settled()
    await run.orch.settled()
    assert run.s.units[ONE].state == UnitState.WORKING
    look.set()
    await until(lambda: len(run.passed(ONE)) == 2 and run.s.units[ONE].state == UnitState.DELIVERED)
