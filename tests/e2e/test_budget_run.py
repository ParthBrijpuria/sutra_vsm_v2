"""One whole run on a tight budget, scripted from start to end: nothing is paid.

The budget is between what the plan needs at least and what it is expected to take. The job splits in three; Data splits
again; Guide needs less than it got and App more, so money moves; App estimates again and asks, and its parent's S3
gives part; both levels are joined; the final check fails once, is repaired, and passes.
`pytest -s tests/e2e/test_budget_run.py` prints what each unit got and used."""

from __future__ import annotations

import asyncio

import pytest

from sutra.core import events as e
from sutra.core.documents import Policy, PolicyLayerKind
from sutra.core.domain import BudgetBundle, ProjectStatus, UnitState
from sutra.core.settings import Settings
from sutra.mcp.handlers import SutraToolHandlers
from sutra.orchestrator import funding, ledger
from sutra.runner.fake import FakeRunner
from sutra.store.projection import ProjectState
from sutra.vsm.drivers import default_drivers

from .harness import LIMIT, ROOT_CRITERIA, audit, bundle, calls, child_policy, criterion, identity, step, weighed

ROOT, GUIDE, DATA, APP, COLLECT, CLEAN = "u-root", "u-guide", "u-data", "u-app", "u-collect", "u-clean"
AC = [criterion("a1", "It is complete", "open it")]


def paid(cost: float, *args, **kw) -> dict:
    """A step with a price. Turns follow the money everywhere here, 50 for a dollar."""
    s = step(*args, **kw)
    s["result"] |= {"cost_usd": cost, "turns": round(cost * 50)}
    return s


def est(*amounts: float) -> dict:
    """Least, expected, high."""
    return {**{k: bundle(x, round(x * 50), round(x * 250)) for k, x in zip(("minimum", "expected", "high"), amounts, strict=True)},
            "activities": [{"driver": "volume", "work": "do it"}], "basis": "breakdown"}


def unit(uid: str, *estimate: float) -> dict:
    key = uid.removeprefix("u-")
    return {"key": key, "title": key.title(), "goal": f"Make the {key}", "acceptance": AC, "estimate": est(*estimate)}


def submit(uid: str) -> dict:
    name = f"output/{uid.removeprefix('u-')}.md"
    return {"tools": [("submit_deliverable", {"summary": "done", "paths": [name]})], "files": {name: "text\n"},
            "structured": {"status": "submitted"}}


def checked(uid: str) -> dict:
    return paid(0.04, "s3*", uid, "audit", structured=audit(uid, True, ["a1"]))


SCRIPT = [
    paid(0.02, "s5", ROOT, "intake questions", structured={"questions": [], "identity": identity("notes", "A guide")}),
    paid(0.04, "s4", ROOT, "activities", structured={
        "activities": [{"name": "All", "description": "Three skills"}], "axes": [{"name": "skill", "evidence": "they differ"}],
        "fit": {"chance": 40, "reason": "Three skills"}, "limits": [LIMIT], "remedy": "split", "alone": est(4, 6, 8)}),
    paid(0.04, "s3", ROOT, "first structure", structured={
        "root_goal": "A guide with its data and an app", "root_acceptance": AC, "split": True, "structure": {
            "unit_id": "?", "reason": "Three skills", "driver": "skill", "own_work": est(0.5, 1, 1.2), "kept": ["a1"], "interfaces": [],
            "children": [unit(GUIDE, 0.6, 1.2, 1.6), unit(DATA, 2, 3, 4), unit(APP, 1, 2, 3)]}}),
    weighed(),
    paid(0.02, "s5", ROOT, "child identity", structured=child_policy(), repeat=True),
    paid(0.3, "leaf", GUIDE, "start work", **submit(GUIDE)), checked(GUIDE),
    # Data finds two jobs in its own
    paid(0.3, "leaf", DATA, "start work", structured={"status": "split_proposed"}, tools=[("propose_split", {
        "reason": "Two jobs", "driver": "skill", "order": "both at once", "own_work": est(0.1, 0.3, 0.3),
        "limit": {"kind": "too_much_work", "evidence": "two whole jobs"},
        "children": [unit(COLLECT, 0.5, 1, 1.3), unit(CLEAN, 0.4, 0.8, 1)]})]),
    paid(0.04, "s4", ROOT, "split analysis", structured={
        "activities": [{"name": "Data", "description": "Two jobs"}], "axes": [{"name": "skill", "evidence": "they differ"}],
        "fit": {"chance": 50, "reason": "Two jobs"}, "limits": [LIMIT], "remedy": "split"}),
    paid(0.04, "s3", ROOT, "judge split", structured={"verdict": "approve", "reason": "Two jobs"}), weighed(),
    paid(0.02, "s5", DATA, "child identity", structured=child_policy(), repeat=True),
    paid(0.8, "leaf", COLLECT, "start work", **submit(COLLECT)), checked(COLLECT),
    paid(0.7, "leaf", CLEAN, "start work", **submit(CLEAN)), checked(CLEAN),
    checked(DATA),  # Sutra joins its two files itself, and the three at the top: no call
    # App runs low, goes on with what Guide left, sees that the whole job takes more, and asks
    paid(1.3, "leaf", APP, "start work", structured={"status": "needs_more_turns", "note": "half is done"}),
    paid(0.3, "leaf", APP, "continue work", structured={"status": "needs_more_turns", "note": "asked"}, tools=[("request_budget", {
        "done": "half", "left": "the other half", "reason": "more screens than planned", "if_refused": "half is missing",
        "estimate": est(2.5, 3, 3.3)})]),
    paid(0.04, "s3", ROOT, "judge budget request", structured={
        "decision": "grant_part", "amount": bundle(0.5, 25, 0), "reason": "The least that gets it to the end"}),
    paid(0.8, "leaf", APP, "budget decided", **submit(APP)), checked(APP),
    paid(0.08, "s3*", ROOT, "audit", structured=audit(ROOT, False, ["a1", *ROOT_CRITERIA])),
    paid(0.04, "s3", ROOT, "route rework", structured={"fix_here": True, "fix_here_reason": "a page is missing"}),
    paid(0.15, "s3", ROOT, "integrate", structured={"summary": "the page is in", "paths": []}, files={"output/page.md": "text\n"}),
    paid(0.08, "s3*", ROOT, "audit", structured=audit(ROOT, True, ["a1", *ROOT_CRITERIA])),
]


class InOrder(FakeRunner):
    """App's first call ends only after Guide has delivered, so what Guide left is there when App runs low."""

    async def run_turn(self, spec, turn, *, resume):
        while spec.unit_id == APP and turn.purpose == "start work" and self.orch.state.units[GUIDE].state != UnitState.DELIVERED:
            await asyncio.sleep(0.01)
        return await super().run_turn(spec, turn, resume=resume)


def adds_up_after_every_event(history) -> None:
    s = ProjectState()
    for x in history:
        before = {uid: b.remaining for uid, b in s.budgets.items()}
        if isinstance(x, e.AgentCallStarted):
            assert ledger.exhausted(s, x.unit_id, x.ts) is None, (x.seq, x.purpose)
        s.apply(x)
        for dim in funding.DIMS if s.budgets else ():
            left = {uid: getattr(b.remaining, dim) for uid, b in s.budgets.items()}
            assert sum(left.values()) == pytest.approx(funding.total(s, dim) - funding.spent(s, dim)), (x.seq, x.type)
            for uid in before:
                if s.units[uid].state in funding.DONE or (isinstance(x, e.BudgetConsumed) and x.unit_id == uid):
                    continue
                need = (getattr(s.budgets[uid].own, dim) if s.children.get(uid)
                        else getattr(estimates(s, uid)[-1].estimate.high, dim) - getattr(s.budgets[uid].spent, dim)
                        if estimates(s, uid) else 0)
                assert left[uid] >= min(getattr(before[uid], dim), need) - 1e-9, (x.seq, x.type, uid, dim)


def estimates(s, uid: str) -> list[e.EstimateRecorded]:
    return [x for x in s.history if isinstance(x, e.EstimateRecorded) and x.unit_id == uid]


def table(s) -> None:
    """Dollars (turns). Moved: after the first grant, what only passes through a unit included."""
    zero = BudgetBundle.zero()
    moves = [x for x in s.history if isinstance(x, (e.BudgetAllocated, e.ReserveDrawn, e.BudgetReturned))]
    grant = {uid: next(x for x in moves if x.unit_id == uid) for uid in s.units}

    def planned(uid: str, which: str) -> BudgetBundle:
        first = estimates(s, uid)[0]  # of its own work only, when it was split from the start
        return sum((planned(k, which) for k in s.children[uid]) if first.own_work else (), getattr(first.estimate, which).money())

    rows = [("unit", "least", "expected", "granted at first", "to its units", "moved in", "moved out", "used", "left", "outcome")]
    for uid, u in s.units.items():
        got, later = grant[uid].amount.money(), [x for x in moves if x not in grant.values()]
        given = sum((g.amount.money() for g in grant.values() if g.from_unit_id == uid), zero)
        came = sum((x.amount.money() for x in later if (x.to_unit_id if isinstance(x, e.BudgetReturned) else x.unit_id) == uid), zero)
        went = sum((x.amount.money() for x in later if (x.unit_id if isinstance(x, e.BudgetReturned) else x.from_unit_id) == uid), zero)
        used, left = s.budgets[uid].spent.money(), s.budgets[uid].remaining.money()
        sums = got + came - given - went - used
        assert (sums.cost_usd, sums.turns) == (pytest.approx(left.cost_usd), left.turns), uid
        rows.append((u.title, *(f"{b.cost_usd:.2f} ({b.turns})" for b in (planned(uid, "minimum"), planned(uid, "expected"),
                     got, given, came, went, used, left)), u.state.value))
    print("\nSimulated run, no real agents. Dollars (turns)")
    for row in rows:
        print("  ".join(x.ljust(16) for x in row).rstrip())


async def test_a_whole_run_on_a_tight_budget(make_engine, tmp_path):
    fake = InOrder(SCRIPT)
    engine = make_engine(drivers=default_drivers(), settings=Settings(), runner=fake)
    fake.tool_handlers = SutraToolHandlers(engine.hub)
    fake.orch = orch = await engine.create_project(
        name="Guide", goal="A guide with its data and an app", workspace=str(tmp_path / "run"), project_id="p-run",
        budget=BudgetBundle(cost_usd=7, turns=350, seconds=7200), goal_brief=Policy(kind=PolicyLayerKind.GOAL_BRIEF))
    await orch.idle()
    [design] = orch.state.pending_approvals()
    await orch.resolve_approval(design.id, approved=True)
    for _ in range(400):
        await asyncio.sleep(0.025)
        if orch.state.project.status == ProjectStatus.READY or orch.errors or orch.state.pending_approvals():
            break
    await orch.idle()
    s = orch.state
    assert orch.errors == [] and not s.pending_approvals(), [a.request.title for a in s.pending_approvals()]
    fake.assert_exhausted()
    adds_up_after_every_event(s.history)
    table(s)

    assert s.project.status == ProjectStatus.READY and {u.state for u in s.units.values()} == {UnitState.FINAL}
    top, below = calls(s, "budget_planned")
    assert (top.unit_id, below.unit_id) == (ROOT, DATA) and set(top.cases.values()) == {e.Case.MINIMUM}
    for u in top.units:
        assert u.estimate.minimum.cost_usd < u.grant.cost_usd < u.estimate.expected.cost_usd
    grant = {u.unit_id: u.grant.cost_usd for u in (*top.units, *below.units)}
    assert s.budgets[GUIDE].spent.cost_usd < grant[GUIDE] and s.budgets[APP].spent.cost_usd > grant[APP]
    to_app = [x for x in s.history if isinstance(x, e.BudgetAllocated) and x.unit_id == APP]
    left_by_guide = next(x for x in s.history if isinstance(x, e.BudgetReturned) and x.unit_id == GUIDE)
    assert to_app[1].amount.cost_usd == pytest.approx(left_by_guide.amount.cost_usd) and to_app[1].seq == left_by_guide.seq + 1
    first, revised = [x for x in calls(s, "estimate_recorded") if x.unit_id == APP]
    assert revised.revises == first.seq and revised.by_unit_id == APP
    [answer] = calls(s, "budget_request_decided")
    assert answer.decided_by == ROOT and answer.granted == to_app[2].amount.model_copy(update={"seconds": answer.granted.seconds})
    assert [x.unit_id for x in calls(s, "integration_completed")] == [DATA, ROOT, ROOT]
    assert [x.result.passed for x in calls(s, "audit_completed") if x.result.unit_id == ROOT] == [False, True]
