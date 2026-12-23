"""A role splitting its own decision (sutra/vsm/recursion.py), and the improve turn before the audit, through the
real engine with a runner that answers by function. No Claude calls."""

from __future__ import annotations

import asyncio
import re
from pathlib import Path

import pytest

from sutra.core import documents as d
from sutra.core import events as e
from sutra.core.domain import BudgetBundle, ProjectStatus, Role, UnitState
from sutra.core.protocols import AgentResult, RunErrorKind
from sutra.core.settings import Settings
from sutra.orchestrator import ledger
from sutra.orchestrator.context import unit_view
from sutra.store.projection import ProjectState
from sutra.vsm.drivers import AuditDriver
from sutra.vsm.drivers.base import BaseDriver

from .fakes import FnDriver, ScriptedRunner, create_children, ev, proposed
from .test_mechanics import until

IDS = [f"c{i}" for i in range(1, 7)]


class Roles(ScriptedRunner):
    """Answers with `reply(turn)`: a dict (the structured answer), or an AgentResult."""

    def __init__(self, reply) -> None:
        super().__init__(cost=0.01)
        self.reply = reply

    async def run_turn(self, spec, turn, *, resume):
        result = await super().run_turn(spec, turn, resume=resume)
        self.running += 1
        self.peak = max(self.peak, self.running)
        try:
            await asyncio.sleep(0.1)  # long enough that parts overlap on a busy computer too
            answer = self.reply(turn)
            if asyncio.iscoroutine(answer):
                answer = await answer
        finally:
            self.running -= 1
        if isinstance(answer, AgentResult):
            return answer.model_copy(update={"session_id": spec.session_id})
        return result.model_copy(update={"structured": answer})

    def purposes(self) -> list[str]:
        return [t.purpose for _, t, _ in self.calls]

    def turn(self, purpose: str):
        return next(t for _, t, _ in self.calls if t.purpose == purpose)


def asked(turn) -> list[str]:
    """The criteria an audit turn was given."""
    return re.findall(r"^- \[(c\d)\]", turn.prompt, re.M)


def audit(turn, failed=(), **kw) -> dict:
    ids = asked(turn)
    return {"unit_id": "x", "level": "unit", "passed": not set(ids) & set(failed), "summary": f"looked at {', '.join(ids)}",
            "results": [{"criterion_id": i, "passed": i not in failed, "evidence": f"ran {i}"} for i in ids],
            "rework_for": [], **kw}


def split(*parts: tuple[str, list[str]], axis: str = "area") -> dict:
    return {"split_job": {"axis": axis, "reason": "Too many checks for one go", "parts": [
        {"title": t, "brief": f"Check the {t}", "covers": c} for t, c in parts]},
        "unit_id": "", "level": "", "passed": False, "summary": "", "results": []}


BACK_FRONT = split(("back end", IDS[:3]), ("front end", IDS[3:]))


@pytest.fixture
async def unit(make_engine, new_project, tmp_path):
    """A running project with one leaf unit under a six-criterion contract; `submit()` starts its audit."""

    async def make(reply, *, settings=None, big=True, budget=None):
        runner = Roles(reply)
        engine = make_engine([AuditDriver()], settings=settings or Settings(improve_rounds=0), runner_=runner)
        orch = await new_project(engine)
        await orch.append(e.ProjectStatusChanged(ts=orch.now(), project_id=orch.project_id, status=ProjectStatus.RUNNING))
        child = proposed("App").model_copy(update={"acceptance": [
            d.AcceptanceCriterion(id=i, title=f"Title {i}", description=f"the {i} works") for i in IDS]})
        if budget is not None:
            child = child.model_copy(update={"budget": budget})
        await orch.idle()
        await orch.submit(create_children(unit_view(orch.state, "u-root", orch.settings), [("u-app", child)]))
        await orch.idle()
        out = Path(orch.state.project.workspace) / "units/root/u-app/output"
        out.mkdir(parents=True)
        (out / "app.html").write_text("x" * (20_000 if big else 10))

        async def submit():
            await orch.append(e.DeliverableSubmitted(ts=orch.now(), project_id=orch.project_id, unit_id="u-app",
                                                     summary="app", paths=["output/app.html"]))
        orch.submit_app = submit
        return orch, runner

    return make


def of(orch, cls) -> list:
    return [x for x in orch.state.history if isinstance(x, cls)]


# ------------------------------------------------------------------ a split audit
async def test_a_big_audit_is_split_by_its_role_and_joined_into_one_result(unit):
    def reply(turn):
        if turn.purpose == "audit":
            return BACK_FRONT
        return audit(turn, failed=["c5"], could_be_better=[f"idea from {turn.part}", "x"])

    orch, runner = await unit(reply)
    await orch.submit_app()
    await orch.idle()
    assert orch.errors == []
    assert runner.purposes() == ["audit", "audit: back end", "audit: front end"] and runner.peak == 2  # side by side
    first = runner.turn("audit")
    assert "split_job" in first.json_schema["properties"] and "6 criteria; 1 files submitted, 20 KB" in first.prompt

    [done] = of(orch, e.AuditCompleted)
    r = done.result
    assert [x.criterion_id for x in r.results] == IDS and not r.passed
    assert r.headline == "✗ failed: Title c5"
    assert r.summary.startswith("Fails 1 of 6 criteria (checked in 2 parts, by area)\n- front end: looked at c4")
    assert r.could_be_better == ["idea from back end", "idea from front end", "x"]

    # each part saw only its criteria, in a session, folder and ports of its own
    back, front = runner.turn("audit: back end"), runner.turn("audit: front end")
    assert asked(back) == IDS[:3] and asked(front) == IDS[3:] and "Check the front end" in front.prompt
    assert len({s.session_id for s, _, _ in runner.calls}) == 3
    places = [re.search(r"Write only in (\S+);.*ports (\d+)", t.prompt).groups() for t in (back, front)]
    assert len({p for p, _ in places}) == len({p for _, p in places}) == 2 and all(Path(p).is_dir() for p, _ in places)

    # the log links them, and every call is charged once
    [s] = of(orch, e.RoleSplit)
    started = of(orch, e.AgentCallStarted)
    assert s.call_id == started[0].call_id and s.split.axis == "area" and s.role == Role.S3_STAR
    assert [(c.parent_call_id, c.part) for c in started] == [("", ""), (s.call_id, "back end"), (s.call_id, "front end")]
    assert orch.state.budgets["u-app"].spent.cost_usd == pytest.approx(0.03)
    assert ("u-app", "s3*") in orch.state.sessions and not orch.purses["u-app"].held

    # replay gives the same state, and a log without the new fields still loads
    again = ProjectState.from_events(orch.state.history)
    assert again.budgets == orch.state.budgets and again.sessions == orch.state.sessions
    old = started[0].model_dump(mode="json", exclude={"parent_call_id", "part"})
    assert e.parse_event(old).parent_call_id == ""


async def test_a_small_audit_is_one_call_and_is_not_offered_a_split(unit):
    orch, runner = await unit(audit, big=False)
    await orch.submit_app()
    await orch.idle()
    assert runner.purposes() == ["audit"]
    assert "split_job" not in runner.calls[0][1].json_schema["properties"] and "split_job" not in runner.calls[0][1].prompt
    assert of(orch, e.AuditCompleted)[0].result.passed


async def test_parts_split_again_down_to_the_depth_cap(unit):
    def reply(turn):
        ids = asked(turn)
        if "split_job" in turn.json_schema["properties"] and len(ids) > 1:
            half = len(ids) // 2
            return split((f"{ids[0]} on", ids[:half]), (f"{ids[half]} on", ids[half:]))
        return audit(turn)

    orch, runner = await unit(reply)
    await orch.submit_app()
    await orch.idle()
    [done] = of(orch, e.AuditCompleted)
    assert done.result.passed and [x.criterion_id for x in done.result.results] == IDS
    splits = of(orch, e.RoleSplit)
    started = {c.call_id: c for c in of(orch, e.AgentCallStarted)}
    assert len(splits) == 3 and sum(started[s.call_id].part != "" for s in splits) == 2
    assert len(runner.calls) == 1 + 2 + 4
    assert 'Inside the part "c1 on"' in runner.turn("audit: c1 on: c2 on").prompt  # a part of a part knows both briefs
    assert orch.state.budgets["u-app"].spent.cost_usd == pytest.approx(0.07)


async def test_two_parts_may_look_at_one_criterion_and_it_passes_only_if_both_pass(unit):
    def reply(turn):
        if turn.purpose == "audit":
            return split(("pages", IDS), ("forms", ["c2"]))
        return audit(turn, failed=["c2"] if turn.part == "forms" else [])

    orch, _ = await unit(reply)
    await orch.submit_app()
    await orch.idle()
    r = of(orch, e.AuditCompleted)[0].result
    assert [x.criterion_id for x in r.results if not x.passed] == ["c2"] and len(r.results) == 6


async def test_an_unusable_split_is_sent_back_for_the_whole_answer(unit):
    def reply(turn):  # the repair turn doesn't repeat the criteria: the session knows them
        return audit(runner.calls[0][1]) if "repair" in turn.purpose else split(("back end", ["c1"]), ("front end", ["c9"]))

    orch, runner = await unit(reply)
    await orch.submit_app()
    await orch.idle()
    assert runner.purposes() == ["audit", "audit (repair)"] and not of(orch, e.RoleSplit)
    fix = runner.calls[1][1]
    assert "no part covers c2, c3, c4, c5, c6" in fix.prompt and "split_job" not in fix.json_schema["properties"]
    assert of(orch, e.AuditCompleted)[0].result.passed


# ------------------------------------------------------------------ trouble
async def test_only_the_part_that_failed_runs_again(unit):
    failures = iter([True])

    def reply(turn):
        if turn.purpose == "audit":
            return BACK_FRONT
        if turn.part == "front end" and next(failures, False):
            return AgentResult(ok=False, session_id="", error_kind=RunErrorKind.BUDGET, error="over its ceiling", turns=3)
        return audit(turn)

    orch, runner = await unit(reply)
    await orch.submit_app()
    await orch.idle()
    assert runner.purposes() == ["audit", "audit: back end", "audit: front end", "audit: front end"]
    assert of(orch, e.AuditCompleted)[0].result.passed and orch.errors == []


async def test_parts_share_what_is_left_and_stop_when_the_money_is_gone(unit):
    """The parts' cost ceilings together never pass what the unit has left. Spare project budget moves to the unit; when
    that is spent too, nothing more runs."""

    def reply(turn):
        if turn.purpose == "audit":
            return BACK_FRONT
        return AgentResult(ok=False, session_id="", error_kind=RunErrorKind.BUDGET, error="ceiling", turns=1,
                           cost_usd=turn.max_cost_usd)

    orch, runner = await unit(reply, budget=BudgetBundle(cost_usd=1.0, turns=100, seconds=1200))
    await orch.submit_app()
    await until(lambda: orch.state.budget_requests)  # it spent its top-up without getting anywhere: its parent's S3 looks at it
    await asyncio.sleep(0.05)
    caps = [t.max_cost_usd for _, t, _ in runner.calls]
    assert caps[0] == pytest.approx(1.0) and sum(caps[1:3]) <= 0.99 + 1e-9
    b = orch.state.budgets["u-app"]
    assert b.spent.cost_usd <= b.allocated.cost_usd + 1e-9 and ledger.project_left(orch.state, "cost_usd") >= -1e-9
    assert not of(orch, e.AuditCompleted)
    assert runner.running == 0


async def test_a_unit_low_on_budget_is_not_offered_a_split(unit):
    orch, runner = await unit(audit, budget=BudgetBundle(cost_usd=1.0, turns=15, seconds=1200))
    await orch.submit_app()
    await orch.idle()
    assert runner.purposes() == ["audit"] and "split_job" not in runner.calls[0][1].json_schema["properties"]


@pytest.mark.parametrize("budget, again", [(3.0, 3), (1.3, 1)])
async def test_a_check_is_divided_again_only_while_each_part_can_be_paid(unit, budget, again):
    def reply(turn):
        if turn.purpose == "audit":
            return BACK_FRONT if "split_job" in turn.json_schema["properties"] else audit(turn)
        return AgentResult(ok=True, session_id="", structured=audit(turn, failed=asked(turn)), turns=1, cost_usd=0.35)

    orch, runner = await unit(reply, budget=BudgetBundle(cost_usd=budget, turns=100, seconds=1200))
    await orch.submit_app()
    await orch.idle()
    assert len(runner.calls) == 3
    (Path(orch.state.project.workspace) / "units/root/u-app/output/app.html").write_text("y" * 20_000)
    await orch.submit_app()  # with $1.30 there is $0.59 left: enough for one part, not for two
    await orch.idle()
    assert orch.errors == [] and len(runner.calls) == 3 + again and len(of(orch, e.AuditCompleted)) == 2


async def test_cancel_and_pause_during_parts(unit):
    hold = asyncio.Event()

    async def reply(turn):
        if turn.purpose == "audit":
            return BACK_FRONT
        if turn.part == "front end" and runner.purposes().count("audit: front end") == 1:
            await hold.wait()
            return AgentResult(ok=False, session_id="", error_kind=RunErrorKind.CRASH, error="killed")
        return audit(turn)

    orch, runner = await unit(reply)
    await orch.submit_app()
    await until(lambda: "audit: front end" in runner.purposes())
    await orch.control("pause")
    hold.set()
    await asyncio.sleep(0.05)
    assert len(runner.calls) == 3  # the failed part waits at the gate
    await orch.control("resume")
    await orch.idle()
    assert len(runner.calls) == 4 and of(orch, e.AuditCompleted)[0].result.passed

    hold.clear()
    runner.calls.clear()
    (Path(orch.state.project.workspace) / "units/root/u-app/output/app.html").write_text("y" * 20_000)  # new work
    await orch.submit_app()
    await until(lambda: "audit: front end" in runner.purposes())
    await orch.control("cancel", "u-app")
    hold.set()
    await orch.idle()
    assert len(runner.calls) == 3 and len(of(orch, e.AuditCompleted)) == 1 and not orch.state.calls_in_flight
    assert runner.cancelled == [(orch.project_id, "u-app")] and orch.errors == []


async def test_nothing_else_of_the_unit_runs_between_its_parts(unit):
    """The parts share the unit's one call slot, so a worker can't change the files under them."""
    gate = asyncio.Event()

    async def reply(turn):
        if turn.purpose == "audit":
            return BACK_FRONT
        if turn.part:
            await gate.wait()
            return audit(turn)
        return {}

    orch, runner = await unit(reply)

    async def work(event, view, r):
        from .fakes import call
        await call(view, r, Role.LEAF, "work")

    orch.engine.drivers.append(FnDriver(Role.LEAF, ["progress_reported"], work))
    await orch.submit_app()
    await until(lambda: "audit: front end" in runner.purposes())
    await orch.append(e.ProgressReported(ts=orch.now(), project_id=orch.project_id, unit_id="u-app", text="go"))
    await asyncio.sleep(0.05)
    assert "work" not in runner.purposes()
    gate.set()
    await orch.idle()
    assert runner.purposes()[-1] == "work"


async def test_a_restart_during_parts_runs_the_audit_again(unit, make_engine):
    hang = asyncio.Event()

    async def reply(turn):
        if turn.purpose == "audit":
            return BACK_FRONT
        await hang.wait()

    orch, _ = await unit(reply)
    await orch.submit_app()
    await until(lambda: len(orch.state.calls_in_flight) == 2)
    folder = orch.state.project.workspace
    await orch.close()
    engine = make_engine([AuditDriver()], settings=Settings(improve_rounds=0), runner_=Roles(audit))
    orch = await engine.open_project(folder, "p-test")
    await orch.idle()
    assert of(orch, e.AuditCompleted)[0].result.passed and not orch.state.calls_in_flight


# ------------------------------------------------------------------ a decision the role itself joins
class Analyst(BaseDriver):
    role = Role.S4
    trigger_types = ("progress_reported",)

    async def handle(self, event, view, runner):
        found = await self.decide(runner, view, "split_analysis", d.S4Analysis, purpose="split analysis",
                                  proposal="P" * 6000, contract="C" * 6000, shortfall="none", estimating="")
        return [ev(e.AnalysisRecorded, view, analysis=found)]


async def test_an_analysis_is_joined_by_one_short_turn_of_the_role_that_split(make_engine, new_project):
    def reply(turn):
        if turn.purpose == "split analysis":
            return {"activities": [], **split(("the proposal", ["proposal"]), ("the contract", ["contract"]), axis="source")}
        return {"answer": f"seen {turn.part}"} if turn.part else {"activities": [], "notes": "joined"}

    runner = Roles(reply)
    orch = await new_project(make_engine([Analyst()], runner_=runner))
    await orch.append(e.ProgressReported(ts=orch.now(), project_id=orch.project_id, unit_id="u-root", text="go"))
    await orch.idle()
    assert orch.errors == [] and of(orch, e.AnalysisRecorded)[0].analysis.notes == "joined"
    assert runner.purposes() == ["split analysis", "split analysis: the proposal", "split analysis: the contract",
                                 "split analysis (join)"]
    part, join = runner.turn("split analysis: the proposal").prompt, runner.calls[-1]
    assert "PPPP" in part and "CCCC" not in part and "Use only ports" not in part  # S4 runs nothing
    assert join[2] and "PPPP" not in join[1].prompt and "### the contract\nseen the contract" in join[1].prompt
    assert of(orch, e.AgentCallStarted)[-1].parent_call_id == of(orch, e.RoleSplit)[0].call_id


# ------------------------------------------------------------------ improve before the audit
async def test_a_first_version_is_improved_until_nothing_is_left_and_then_audited(unit):
    async def reply(turn):
        if turn.purpose == "improve":
            if runner.purposes().count("improve") == 2:
                return {"changed": False, "note": "Nothing left"}
            await orch.submit_app()  # it changed something and submits again
            return {"changed": True, "note": "Fixed the totals"}
        return audit(turn, failed=["c1"]) if runner.purposes().count("audit") == 1 else audit(turn)

    orch, runner = await unit(reply, settings=Settings())
    await orch.submit_app()
    await orch.idle()
    assert runner.purposes() == ["improve", "improve", "audit"]  # one audit, of the newer submission
    spec, turn, _ = runner.calls[0]
    assert spec.role == Role.LEAF and "Build a demo" in turn.prompt  # the user's own words
    assert "Checked its own work before the audit: Fixed the totals" in [x.text for x in of(orch, e.ProgressReported)]
    await orch.append(e.ReworkRouted(ts=orch.now(), project_id=orch.project_id, unit_id="u-app", from_unit_id="u-app",
                                     to_unit_id="u-app", reason="c1"))
    await orch.submit_app()
    await orch.idle()
    assert runner.purposes().count("improve") == 2  # rework gets none


@pytest.mark.parametrize("settings, budget, calls", [
    (Settings(improve_rounds=0), None, ["audit"]),
    (Settings(improve_rounds=2), None, ["improve", "improve", "audit"]),
    (Settings(), BudgetBundle(cost_usd=0.02, turns=100, seconds=1200), ["work", "audit"]),
], ids=["off", "two rounds", "little budget left"])
async def test_how_often_a_worker_improves(unit, settings, budget, calls):
    orch, runner = await unit(lambda t: {"changed": True, "note": "x"} if t.purpose == "improve" else audit(t)
                              if t.purpose == "audit" else {}, settings=settings, budget=budget, big=False)
    if budget is not None:  # most of it is spent on the work itself
        await orch.append(e.BudgetConsumed(ts=orch.now(), project_id=orch.project_id, unit_id="u-app", role=Role.LEAF,
                                           amount=BudgetBundle(cost_usd=0.015, turns=1, seconds=1)))
        calls = calls[1:]
    await orch.submit_app()
    await orch.idle()
    assert runner.purposes() == calls and orch.state.units["u-app"].state == UnitState.DELIVERED


async def test_a_failing_improve_turn_never_holds_back_the_audit(unit):
    orch, runner = await unit(lambda t: AgentResult(ok=False, session_id="", error_kind=RunErrorKind.AUTH, error="no")
                              if t.purpose == "improve" else audit(t), settings=Settings())
    await orch.submit_app()
    await orch.idle()
    assert runner.purposes() == ["improve", "audit"] and of(orch, e.AuditCompleted)[0].result.passed
