"""Money that moves between levels, through the engine: what comes back, who may give, and a unit added late."""

from __future__ import annotations

import pytest

from sutra.core import documents as d
from sutra.core import events as e
from sutra.core.domain import BudgetBundle, ProjectStatus, Role, UnitState
from sutra.orchestrator import funding, signals

from .fakes import crit
from .test_budget_depth import approved, est, split
from .test_budget_reopen import b, balanced
from .test_budget_requests import ask, decide
from .test_split_budget import make

ZERO = BudgetBundle.zero()


@pytest.mark.parametrize("uid", ["u-k", "u-w"])
async def test_an_accepted_units_leftover_goes_back_to_its_parent(make_engine, new_project, uid):
    orch = await new_project(make_engine())
    await make(orch, "u-root", "u-k", b(4, 200))
    if uid == "u-w":
        await make(orch, "u-k", "u-w", b(2, 100))
    s, parent = orch.state, orch.state.units[uid].parent_id
    await orch.append(e.BudgetConsumed(ts=orch.now(), project_id="p-test", unit_id=uid, role=Role.LEAF, amount=b(0.5, 30)))
    before, leftover = s.budgets[parent].available.money(), s.budgets[uid].remaining.money()
    await orch.append(e.UnitStateChanged(ts=orch.now(), project_id="p-test", unit_id=uid, state=UnitState.ACCEPTED))
    await orch.idle()
    assert s.budgets[parent].available.money() == before + leftover and s.budgets[uid].remaining.money() == ZERO
    balanced(orch)


async def nested(orch) -> None:
    """A worker that holds everything its parent has: only the top unit can give."""
    await make(orch, "u-root", "u-k", b(2, 200))
    await make(orch, "u-k", "u-w", b(2, 200))
    assert orch.state.budgets["u-k"].available.money() == ZERO


async def test_a_request_is_paid_from_higher_up_when_the_parent_has_nothing(make_engine, new_project):
    orch = await new_project(make_engine())
    await nested(orch)
    await ask(orch, b(1, 60))
    assert "u-w" in orch.state.budget_requests and not orch.state.signals  # its parent's S3 judges it all the same
    await decide(orch, b(1, 60))
    assert [(x.from_unit_id, x.unit_id, x.amount) for x in orch.state.history if isinstance(x, e.BudgetAllocated)][-2:] == [
        ("u-root", "u-k", b(1, 60)), ("u-k", "u-w", b(1, 60))]
    balanced(orch)


@pytest.mark.parametrize("amount, paid", [(2, True), (4, False)])
async def test_a_request_never_takes_what_a_unit_two_levels_up_keeps(make_engine, new_project, amount, paid):
    orch = await new_project(make_engine())
    await nested(orch)
    await orch.append(e.BudgetPlanned(ts=orch.now(), project_id="p-test", unit_id="u-root", own=b(5, 100), pot=b(1, 0), cases={},
                                      unallocated=ZERO, short=ZERO, short_minimum=ZERO, units=[]))
    await orch.idle()
    await ask(orch, b(amount, 10))  # the top unit has $8 and keeps $6 of it
    await decide(orch, b(amount, 10)) if paid else None
    top = orch.state.budgets["u-root"]
    assert (top.own.cost_usd, top.reserve.cost_usd) == (5, 1) and bool(orch.state.signals) != paid
    assert orch.state.budgets["u-w"].allocated.cost_usd == (2 + amount if paid else 2)


@pytest.mark.parametrize("least, judged", [(b(5, 10), True), (b(9, 10), False)])
async def test_a_request_is_judged_when_the_least_that_helps_can_be_paid(make_engine, new_project, least, judged):
    orch = await new_project(make_engine())
    await nested(orch)  # the top unit has $8
    await orch.append(e.BudgetRequested(ts=orch.now(), project_id="p-test", unit_id="u-w", request_id="br-1", reason="r",
                                        amount=b(12, 10), least=least))
    await orch.idle()
    assert "u-w" in orch.state.budget_requests and bool(orch.state.signals) != judged  # by its parent's S3, or the user


@pytest.mark.parametrize("uid", ["u-k", "u-w"])
async def test_a_revised_estimate_changes_what_a_unit_can_give(make_engine, new_project, uid):
    orch = await new_project(make_engine())
    await make(orch, "u-root", "u-k", b(4, 200))
    if uid == "u-w":
        await make(orch, "u-k", "u-w", b(4, 200))
    at = {"ts": orch.now(), "project_id": "p-test", "unit_id": uid}
    await orch.append(e.BudgetConsumed(**at, role=Role.LEAF, amount=b(1, 50)))
    for high, spare in ((3, 1), (2, 2), (6, 0)):  # it has $3 left, and used $1 of what the estimate covers
        await orch.append(e.EstimateRecorded(**at, estimate=est(1.5, high), by_unit_id=uid, by_role=Role.LEAF, reason="r"))
        await orch.idle()
        assert funding.surplus(orch.state, uid, "cost_usd") == pytest.approx(spare)
        assert funding.surplus(orch.state, uid, "turns") == 50 * spare


@pytest.mark.parametrize("at", ["u-root", "u-k"])
async def test_a_unit_added_after_others_are_accepted_shares_the_margin_with_those_at_work(make_engine, new_project, at):
    orch = await new_project(make_engine())
    s = orch.state
    await orch.append(e.ProjectStatusChanged(ts=orch.now(), project_id="p-test", status=ProjectStatus.RUNNING))
    if at == "u-k":
        await make(orch, "u-root", "u-k", b(6, 300, 600))
    await approved(orch, split(at, {"done": (1, 1.2), "busy": (1, 2.5)}))
    await orch.append(e.UnitStateChanged(ts=orch.now(), project_id="p-test", unit_id="u-done", state=UnitState.ACCEPTED))
    await orch.idle()
    busy = s.budgets["u-busy"]
    late = d.ProposedChild(key="late", title="Late", goal="g", acceptance=crit(), estimate=est(1, 1.6))
    await orch.append(e.ChangeRequestQueued(ts=orch.now(), project_id="p-test", change_request_id="cr", follow_up_id="f",
                                            text="t", position=1),
                      e.ChangeRouted(ts=orch.now(), project_id="p-test", change_request_id="cr",
                                     route=d.ChangeRoute(at_unit_id=at, new_child=late, reason="r")))
    await orch.idle()
    plan = [x for x in s.history if isinstance(x, e.BudgetPlanned)][-1]
    assert plan.unit_id == at and plan.units[0].grant == b(1, 50)
    assert plan.pot == b(1.5, 75) == s.budgets[at].reserve  # the gap of the unit at work, bigger than the new one's
    assert s.budgets["u-busy"] == busy and orch.errors == []
    balanced(orch)


@pytest.mark.parametrize("go_on", [True, False])
async def test_one_unit_with_less_than_its_minimum_starts_only_when_the_user_says_so(make_engine, new_project, go_on):
    orch = await new_project(make_engine())
    at = {"ts": orch.now(), "project_id": "p-test", "unit_id": "u-root"}
    contract = d.Contract(id="k-root", unit_id="u-root", goal="g", acceptance=crit(), budget=b(10, 600))
    await orch.append(e.IdentityProposed(**at, identity=d.IdentityStatement(statement="s", summary="s", tascoi=d.Tascoi(
                          transformation="t", actors=["a"], suppliers=["s"], customers=["c"], owners=["o"], interveners=["i"]))),
                      e.EstimateRecorded(**at, estimate=est(30, 40), by_unit_id="u-root", by_role=Role.S3, reason="r"),
                      e.DesignProposed(**at, analysis=d.S4Analysis(activities=[], drivers=[]), contract=contract))
    await orch.idle()
    await orch.decide_design(True, go_on=go_on)
    await orch.idle()
    s = orch.state
    if not go_on:
        assert "u-root" not in s.contracts
        [ap] = s.pending_approvals("u-root")
        assert signals.ONE_UNIT not in ap.request.options  # it is one unit already
        await orch.resolve_approval(ap.id, approved=True, choice=signals.GO_ON)
        await orch.idle()
    assert "u-root" in s.contracts and len([x for x in s.history if isinstance(x, e.ShortageAccepted)]) == 1
    assert s.budgets["u-root"].allocated.cost_usd == 10 and orch.errors == []


async def new_units(orch, at: str, **kids: tuple[float, float]) -> None:
    """One change that asks for new units at `at`: each with its expected and high estimate."""
    base = {"ts": orch.now(), "project_id": "p-test"}
    await orch.append(e.ProjectStatusChanged(**base, status=ProjectStatus.RUNNING),
                      e.ChangeRequestQueued(**base, change_request_id="cr", follow_up_id="f", text="t", position=1))
    await orch.idle()
    await orch.append(*[e.ChangeRouted(**base, change_request_id="cr", route=d.ChangeRoute(
        at_unit_id=at, reason=k, new_child=d.ProposedChild(key=k, title=k, goal="g", acceptance=crit(), estimate=est(*x))))
        for k, x in kids.items()])
    await orch.idle()


async def add_budget(orch) -> int:
    asked = orch.state.pending_approvals()
    for ap in asked:
        await orch.resolve_approval(ap.id, approved=True, choice=funding.ADD)
        await orch.idle()
    return len(asked)


@pytest.mark.parametrize("at", ["u-root", "u-k"])
async def test_new_units_of_one_change_are_planned_together(make_engine, new_project, at):
    orch = await new_project(make_engine(), budget=b(3, 3000, 7200))
    if at == "u-k":
        await make(orch, "u-root", "u-k", b(3, 3000))
    await new_units(orch, at, a=(2.5, 2.5), b=(2.5, 2.5))  # at least $1.25 each; 15% stays for its own work
    [plan] = [x for x in orch.state.history if isinstance(x, e.BudgetPlanned)]
    assert [u.grant.cost_usd for u in plan.units] == [1.275, 1.275] and not orch.state.pending_approvals()
    balanced(orch)


async def test_the_pot_counts_every_new_unit_of_a_change(make_engine, new_project):
    orch = await new_project(make_engine(), budget=b(20, 3000, 7200))
    await new_units(orch, "u-root", a=(1, 4), b=(1, 1.5))
    assert orch.state.budgets["u-root"].reserve.cost_usd == pytest.approx(3)  # the bigger gap, not the last one's


async def test_every_waiting_plan_and_request_of_a_unit_gets_its_own_question(make_engine, new_project):
    orch = await new_project(make_engine())
    await make(orch, "u-root", "u-k", b(1, 50))
    await ask(orch, b(50, 10), "u-k")  # the user is asked: nobody above has it
    await approved(orch, split("u-k", {"x": (30, 30), "y": (30, 30)}))
    await new_units(orch, "u-k", late=(60, 60))
    assert await add_budget(orch) == 3
    assert await add_budget(orch) == 1  # the answers before it used what the last one counted on
    assert set(orch.state.children["u-k"]) == {"u-x", "u-y", "u-late"} and not orch.state.budget_requests
    assert orch.errors == [] and not orch.state.pending_approvals()
    balanced(orch)


async def test_a_grant_for_a_plan_moves_only_what_is_short(make_engine, new_project):
    orch = await new_project(make_engine(), budget=b(40, 3000))
    await make(orch, "u-root", "u-k", b(1, 1000))
    await orch.append(e.BudgetPlanned(ts=orch.now(), project_id="p-test", unit_id="u-root", own=b(20, 100), pot=ZERO, cases={},
                                      unallocated=ZERO, short=ZERO, short_minimum=ZERO, units=[]))
    await approved(orch, split("u-k", {"x": (24, 24), "y": (24, 24)}))
    [asked] = [x for x in orch.state.history if isinstance(x, e.BudgetRequested)]
    await orch.append(e.BudgetRequestDecided(ts=orch.now(), project_id="p-test", unit_id="u-k", request_id=asked.request_id,
                                             granted=asked.amount, reason="r", decided_by="u-root"))
    await orch.idle()
    assert set(orch.state.children["u-k"]) == {"u-x", "u-y"}
    assert orch.state.budgets["u-k"].allocated.turns == 2 * 1200 + 10  # what the plan expects, not all 2,900 there were
    balanced(orch)


@pytest.mark.parametrize("granted", [True, False])
async def test_a_units_own_estimate_lifts_its_limit_only_when_granted(make_engine, new_project, granted):
    orch = await new_project(make_engine(), budget=b(100, 5000))
    await make(orch, "u-root", "u-k", b(2, 100))
    at = {"ts": orch.now(), "project_id": "p-test", "unit_id": "u-k"}
    await orch.append(e.EstimateRecorded(**at, estimate=est(1, 2), by_unit_id="u-root", by_role=Role.S3, reason="r"),
                      e.BudgetConsumed(**at, role=Role.LEAF, amount=b(4.5, 10)),
                      e.EstimateRecorded(**at, estimate=est(5, 50), by_unit_id="u-k", by_role=Role.LEAF, reason="mine"),
                      e.BudgetRequested(**at, request_id="br-1", reason="r", amount=b(3, 10), estimate=est(5, 50)))
    await orch.idle()
    assert funding.over(orch.state, "u-k")
    await decide(orch, b(3, 10) if granted else None, "u-k")
    assert funding.over(orch.state, "u-k") != granted


@pytest.mark.parametrize("stopped", ["u-k", "u-w"])
async def test_what_a_stopped_unit_has_left_is_free_and_counted_once(make_engine, new_project, stopped):
    orch = await new_project(make_engine())  # $10
    await make(orch, "u-root", "u-k", b(7, 450))
    await make(orch, "u-k", "u-w", b(6.8, 430))
    await make(orch, "u-root", "u-o", b(2.9, 140))
    at = {"ts": orch.now(), "project_id": "p-test"}
    for uid, high in (("u-w", 6.8), ("u-k", 7)):
        await orch.append(e.EstimateRecorded(**at, unit_id=uid, estimate=est(1.5, high), by_unit_id=uid, by_role=Role.LEAF, reason="r"))
    await orch.idle()
    s = orch.state
    s.apply(e.BudgetConsumed(**at, seq=s.last_seq + 1, unit_id="u-o", role=Role.LEAF, amount=b(2.8, 140)))
    assert funding.fund(s, "u-o", orch.now()) is None  # the others still need what they have
    s.apply(e.ProjectCancelled(**at, seq=s.last_seq + 1, unit_id=stopped))
    assert funding.surplus(s, "u-w", "cost_usd") == 6.8
    assert funding.surplus(s, "u-k", "cost_usd") == pytest.approx(0.2 if stopped == "u-k" else 0.1)  # not its unit's again
    assert funding.fund(s, "u-o", orch.now()) is not None
    assert funding.fund(s, "u-o", orch.now(), calling=["u-w", "u-k"]) is None  # a call still being cancelled spends it


async def test_a_split_of_a_unit_stopped_meanwhile_creates_nothing(make_engine, new_project):
    orch = await new_project(make_engine())
    await make(orch, "u-root", "u-k", b(4, 200))
    at = {"ts": orch.now(), "project_id": "p-test", "unit_id": "u-k"}
    await orch.append(e.SplitProposed(**at, proposal=split("u-k", {"a": (1, 1.2), "b": (1, 1.2)})))
    await orch.append(e.ProjectCancelled(**at))
    await orch.append(e.SplitDecided(**at, decided_by="u-root", verdict=d.RubricVerdict(verdict=d.Verdict.APPROVE, reason="ok")))
    await orch.idle()
    assert not orch.state.children.get("u-k") and orch.errors == []


async def test_a_stop_ends_what_the_unit_waits_for_and_the_wait_of_others_for_it(make_engine, new_project):
    orch = await new_project(make_engine())
    await make(orch, "u-root", "u-k", b(2, 100))
    await make(orch, "u-root", "u-o", b(2, 100))
    at = {"ts": orch.now(), "project_id": "p-test"}
    await orch.append(e.InterfaceRegistered(**at, unit_id="u-root", interface=d.InterfaceSpec(
        id="i-x", name="x", description="d", path="x.json", provider="u-k", consumers=["u-o"])))
    await ask(orch, b(1, 10), "u-k")
    assert "u-k" in orch.state.budget_requests
    await orch.append(e.ProjectCancelled(**at, unit_id="u-k"))
    await orch.append(e.UnitBlocked(**at, unit_id="u-o", waiting_for=["i-x"]))  # it was about to wait: just too late
    await orch.idle()
    assert "u-k" not in orch.state.budget_requests and orch.state.cancelled_units == {"u-k", "u-o"} and orch.errors == []


async def test_a_new_check_closes_the_question_about_the_one_before_it(make_engine, new_project):
    orch = await new_project(make_engine())
    at = {"ts": orch.now(), "project_id": "p-test", "unit_id": "u-root"}
    for aid, about in (("ap-unchecked", {"criteria": ["a1"]}), ("ap-other", None)):
        await orch.append(e.ApprovalRequested(**at, approval_id=aid, kind=e.ApprovalKind.ESCALATION, title="t", detail="d",
                                              options=["x"], tool_input=about))
    await orch.append(e.AuditCompleted(**at, result=d.AuditResult(unit_id="u-root", level="root", passed=False, summary="s", results=[])))
    await orch.idle()
    assert [a.id for a in orch.state.pending_approvals()] == ["ap-other"] and orch.errors == []
