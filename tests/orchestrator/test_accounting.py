"""Budgets while the engine runs: time never refuses a unit, decisions
taken at the same moment can't hand out the same money, calls side by side can't jointly pass the limit, and a small
amount inside the budget is kept for the final words."""

from __future__ import annotations

import asyncio

import pytest

from sutra.core import documents as d
from sutra.core import events as e
from sutra.core.domain import BudgetBundle, ProjectStatus, Role
from sutra.core.protocols import RunErrorKind
from sutra.orchestrator import engine as engine_module
from sutra.orchestrator import funding, ledger
from sutra.orchestrator.context import unit_view

from .fakes import FnDriver, call, create_children, crit, ev, fail, ok, proposed


def b(cost: float, turns: int, seconds: int = 600) -> BudgetBundle:
    return BudgetBundle(cost_usd=cost, turns=turns, seconds=seconds)


async def make(orch, parent: str, uid: str, budget: BudgetBundle) -> None:
    await orch.submit(create_children(unit_view(orch.state, parent, orch.settings), [(uid, d.ProposedChild(
        key=uid, title=uid, goal="g", acceptance=crit(), budget=budget))]))
    await orch.idle()


def consumed(orch, uid: str, cost: float, turns: int) -> e.BudgetConsumed:
    return e.BudgetConsumed(ts=orch.now(), project_id="p-test", unit_id=uid, role=Role.LEAF, amount=b(cost, turns, 0))


def balanced(s) -> None:
    for dim in funding.DIMS:
        assert sum(getattr(x.remaining, dim) for x in s.budgets.values()) == pytest.approx(
            max(0, ledger.project_left(s, dim)), abs=1e-6)
        for uid, x in s.budgets.items():  # nobody was given what isn't there
            assert funding.left(s, uid, dim) >= -1e-6, uid


# ---------------------------------------------------------------- time
async def test_time_never_refuses_units_side_by_side(make_engine, new_project):
    orch = await new_project(make_engine(), budget=b(10, 600, 600))
    await make(orch, "u-root", "u-k", b(5, 300, 450))
    await make(orch, "u-root", "u-k2", b(1, 50, 450))
    await make(orch, "u-k", "u-w", b(1, 50, 450))
    kids = [proposed("c1", 0.9, 60, 900), proposed("c2", 0.9, 60, 900)]  # longer than the worker's own estimate
    await orch.append(e.SplitProposed(ts=orch.now(), project_id="p-test", unit_id="u-w", proposal=d.SplitProposal(
        unit_id="u-w", reason="r", driver="skill", children=kids)))
    await orch.append(e.SplitDecided(ts=orch.now(), project_id="p-test", unit_id="u-w", decided_by="u-k",
                                     verdict=d.RubricVerdict(verdict=d.Verdict.APPROVE, reason="ok")))
    await orch.idle()
    assert not orch.state.signals and orch.errors == []
    assert set(orch.state.children["u-w"]) == {"u-c1", "u-c2"}
    balanced(orch.state)


async def test_a_new_unit_for_a_change_keeps_its_time(make_engine, new_project):
    orch = await new_project(make_engine(), budget=b(10, 600, 600))
    await orch.append(e.ProjectStatusChanged(ts=orch.now(), project_id="p-test", status=ProjectStatus.RUNNING),
                      consumed(orch, "u-root", 0, 0).model_copy(update={"amount": b(0, 0, 580)}))
    await orch.append(e.ChangeRequestQueued(ts=orch.now(), project_id="p-test", change_request_id="cr", follow_up_id="f",
                                            text="t", position=1),
                      e.ChangeRouted(ts=orch.now(), project_id="p-test", change_request_id="cr", route=d.ChangeRoute(
                          at_unit_id="u-root", new_child=proposed("New", 1, 50, 300), reason="r")))
    await orch.idle()
    assert orch.state.budgets["u-new"].allocated == b(1, 50, 300)


# ---------------------------------------------------------------- decisions at the same moment
async def test_decisions_at_the_same_moment_do_not_hand_out_the_same_money(make_engine, new_project):
    orch = await new_project(make_engine(), budget=b(10, 600, 7200))
    for uid in ("u-k1", "u-k2", "u-k3"):
        await make(orch, "u-root", uid, b(1, 60))
    at = {"ts": orch.now(), "project_id": "p-test"}
    for uid in ("u-k1", "u-k2"):  # each needs $4 to $8 more; the top unit has $7 to give
        await orch.append(e.SplitProposed(**at, unit_id=uid, proposal=d.SplitProposal(
            unit_id=uid, reason="r", driver="skill", children=[proposed("c1", 4, 60), proposed("c2", 4, 60)])))
    await orch.append(e.BudgetRequested(**at, unit_id="u-k3", request_id="r", amount=b(4, 60, 0), reason="r"))
    await orch.idle()
    yes = d.RubricVerdict(verdict=d.Verdict.APPROVE, reason="ok")
    await orch.append(  # one after the other in the log before any of them has moved anything
        e.SplitDecided(**at, unit_id="u-k1", verdict=yes, decided_by="u-root"),
        e.SplitDecided(**at, unit_id="u-k2", verdict=yes, decided_by="u-root"),
        e.BudgetRequestDecided(**at, unit_id="u-k3", request_id="r", granted=b(4, 60, 0), reason="r", decided_by="u-root"))
    await orch.idle()
    s = orch.state
    balanced(s)
    assert len(s.children["u-k1"]) == 2 and not s.children["u-k2"]  # the first got it; the others are told
    assert {x.unit_id for x in s.signals.values()} == {"u-k2", "u-k3"}


async def test_two_splits_at_the_same_moment_may_name_their_units_alike(make_engine, new_project):
    orch = await new_project(make_engine())
    for uid in ("u-k1", "u-k2"):
        await make(orch, "u-root", uid, b(3, 100))
    at = {"ts": orch.now(), "project_id": "p-test"}
    for uid in ("u-k1", "u-k2"):
        await orch.append(e.SplitProposed(**at, unit_id=uid, proposal=d.SplitProposal(
            unit_id=uid, reason="r", driver="skill", children=[proposed("c1", 1, 40), proposed("c2", 1, 40)])))
    await orch.append(*[e.SplitDecided(**at, unit_id=uid, decided_by="u-root", verdict=d.RubricVerdict(
        verdict=d.Verdict.APPROVE, reason="ok")) for uid in ("u-k1", "u-k2")])
    await orch.idle()
    assert orch.errors == [] and len(orch.state.children["u-k1"]) == len(orch.state.children["u-k2"]) == 2


async def test_a_funding_move_sees_a_grant_that_is_not_applied_yet(make_engine, new_project):
    orch = await new_project(make_engine(), budget=b(10, 600, 7200))
    await make(orch, "u-root", "u-k1", b(4, 200))
    await make(orch, "u-root", "u-k2", b(4, 200))
    await orch.append(consumed(orch, "u-k1", 3.9, 190))
    await orch.idle()
    at = {"ts": orch.now(), "project_id": "p-test"}
    await asyncio.gather(
        orch.append(e.BudgetRequestDecided(**at, unit_id="u-k2", request_id="r", granted=b(0.5, 100, 0), reason="r",
                                           decided_by="u-root")),
        orch.ensure_budget("u-k1"))
    await orch.idle()
    balanced(orch.state)


# ---------------------------------------------------------------- the hard limit
def worker():
    """Every unit works when its contract is signed."""
    async def work(event, view, runner):
        await call(view, runner, Role.LEAF)
    return FnDriver(Role.LEAF, ["contract_signed"], work, target=lambda ev, s: ev.contract.unit_id)


async def test_calls_side_by_side_cannot_jointly_pass_the_limit(make_engine, new_project, runner):
    """The top unit's call may use all it has left; money it hands on meanwhile isn't there twice."""
    orch = await new_project(make_engine([worker()]), budget=b(10, 600, 7200))
    runner.hold(("u-root", Role.LEAF))
    contract = d.Contract(id="k", unit_id="u-root", goal="g", acceptance=crit(), budget=b(10, 600))
    await orch.append(e.ContractSigned(ts=orch.now(), project_id="p-test", unit_id="u-root", contract=contract))
    await runner.started.wait()
    await orch.submit(create_children(unit_view(orch.state, "u-root", orch.settings), [
        ("u-k", d.ProposedChild(key="k", title="k", goal="g", acceptance=crit(), budget=b(6, 300)))]))
    for _ in range(50):
        await asyncio.sleep(0.001)
    ceilings = [t.max_cost_usd for _, t, _ in runner.calls]
    assert sum(ceilings) <= 10 + 1e-9
    runner.release(("u-root", Role.LEAF))
    await orch.idle()
    assert [s.unit_id for s, *_ in runner.calls] == ["u-root", "u-k"]  # it waited, then ran
    assert orch.held == {}


async def test_work_stops_before_the_amount_kept_for_the_final_words(make_engine, new_project, runner):
    orch = await new_project(make_engine(), budget=b(10, 600, 7200))
    words = ledger.last_words(orch.state)
    assert 0 < words.cost_usd <= 0.25 and 0 < words.turns <= 10
    await orch.append(consumed(orch, "u-root", 10 - words.cost_usd, 100))
    await orch.idle()
    assert ledger.exhausted(orch.state, "u-root", orch.now()) == "no cost budget left"


async def test_the_final_words_stay_inside_the_budget_and_are_fixed_text_when_it_is_gone(make_engine, new_project, runner):
    async def answer(event, view, r):
        for turn in ("classify", "answer"):
            if not (await call(view, r, Role.S5, turn)).ok:
                raise RuntimeError(f"{turn} failed")  # as the real drivers do
        return [ev(e.FollowUpClassified, view, None, follow_up_id=event.follow_up_id,
                   classification=d.FollowUpClassification(kind=d.FollowUpKind.QUESTION, reason="r")),
                ev(e.QuestionAnswered, view, None, follow_up_id=event.follow_up_id, answer="Because.")]
    orch = await new_project(make_engine([FnDriver(Role.S5, ["follow_up_received"], answer)]), budget=b(10, 600, 7200))
    await orch.idle()
    s = orch.state
    await orch.append(consumed(orch, "u-root", ledger.project_left(s, "cost_usd") - 0.2, 0))
    await orch.idle()
    runner.calls.clear()
    runner.cost = 0.1
    await orch.follow_up("why?")  # two calls of $0.10 use up what is left
    await orch.idle()
    assert [round(t.max_cost_usd, 2) for _, t, _ in runner.calls] == [0.2, 0.1]
    first, second = list(s.follow_ups)[0], await orch.follow_up("and now?")
    await orch.idle()
    assert len(runner.calls) == 2 and ledger.project_left(s, "cost_usd") == pytest.approx(0, abs=1e-9)
    assert s.follow_ups[first].answer == "Because."
    assert s.follow_ups[second].answer == engine_module.NO_BUDGET_ANSWER
    assert not s.driver_failures and orch.errors == []
    third = await orch.follow_up("make it blue", budget=b(2, 100))  # it brings its own budget: no call is needed
    await orch.idle()
    assert s.follow_ups[third].kind == d.FollowUpKind.CHANGE_REQUEST and len(runner.calls) == 2


async def test_a_failure_without_budget_is_explained_in_fixed_text(make_engine, new_project, runner):
    async def explain(event, view, r):
        if event.status == ProjectStatus.FAILED and not (await call(view, r, Role.S4)).ok:
            raise RuntimeError("no analysis")
    orch = await new_project(make_engine([FnDriver(Role.S4, ["project_status_changed"], explain)]))
    await orch.append(consumed(orch, "u-root", 10, 0))
    await orch.append(e.ProjectStatusChanged(ts=orch.now(), project_id="p-test", status=ProjectStatus.FAILED,
                                             reason="Out of budget: stopped by the user"))
    await orch.idle()
    assert runner.calls == [] and not orch.state.driver_failures
    assert "budget" in orch.state.failure.cause and "stopped by the user" in orch.state.failure.details


async def test_a_call_cut_short_by_another_units_hold_goes_on(make_engine, new_project, runner):
    """Its ceiling was lower than its own budget, so running out of it isn't the unit's failure."""
    orch = await new_project(make_engine([worker()]), budget=b(10, 600, 7200))
    orch.held["u-elsewhere", "c"] = 8.0
    runner.script("u-k", Role.LEAF, fail(RunErrorKind.BUDGET, turns=3).model_copy(update={"cost_usd": 1.7}), ok(0.1))
    await orch.submit(create_children(unit_view(orch.state, "u-root", orch.settings), [
        ("u-k", d.ProposedChild(key="k", title="k", goal="g", acceptance=crit(), budget=b(6, 300)))]))
    for _ in range(50):
        await asyncio.sleep(0.001)
    assert [t.max_cost_usd for _, t, _ in runner.calls] == [pytest.approx(1.75)]  # 10 - 8 - what is kept
    orch.held.clear()
    await orch.notify()
    await orch.idle()
    assert len(runner.calls) == 2 and runner.calls[1][2] is True


async def test_an_answer_does_not_wait_for_a_long_call(make_engine, new_project, runner):
    async def answer(event, view, r):
        await call(view, r, Role.S5, "answer")
    orch = await new_project(make_engine([worker(), FnDriver(Role.S5, ["follow_up_received"], answer)]),
                             budget=b(40, 600, 7200))
    runner.hold(("u-root", Role.LEAF))
    await orch.append(e.ContractSigned(ts=orch.now(), project_id="p-test", unit_id="u-root", contract=d.Contract(
        id="k", unit_id="u-root", goal="g", acceptance=crit(), budget=b(40, 600))))
    await runner.started.wait()
    await orch.follow_up("how is it going?")
    for _ in range(50):
        await asyncio.sleep(0.001)
    assert [t.max_cost_usd for _, t, _ in runner.calls] == pytest.approx([39.75, 0.25])
    runner.release(("u-root", Role.LEAF))
    await orch.idle()


async def start(orch, **costs: float) -> None:
    await orch.submit(create_children(unit_view(orch.state, "u-root", orch.settings), [
        (f"u-{k}", d.ProposedChild(key=k, title=k, goal="g", acceptance=crit(), budget=b(cost, 200)))
        for k, cost in costs.items()]))


async def ticks() -> None:
    for _ in range(200):
        await asyncio.sleep(0.001)


async def small_estimate(orch, uid: str) -> None:
    """It needs less than it has, so it can give."""
    mid = b(1, 60)
    await orch.append(e.EstimateRecorded(ts=orch.now(), project_id="p-test", unit_id=uid, by_unit_id="u-root", by_role=Role.S3,
                                         reason="r", estimate=d.ResourceEstimate(minimum=mid, expected=mid, high=b(2, 100),
                                                                                 activities=[], basis=d.EstimateBasis.BREAKDOWN)))
    await ticks()


@pytest.mark.parametrize("costs, calls", [(1, 3), (5.9, 2)])  # enough is left for the other unit, or not: the human is asked
async def test_a_running_calls_money_is_not_given_away(make_engine, new_project, runner, costs, calls):
    """A call may spend all its unit had when it began. A unit that needs some of that waits for the call to end."""
    orch = await new_project(make_engine([worker()]), budget=b(8, 600, 7200))
    runner.script("u-busy", Role.LEAF, ok(costs))
    runner.script("u-k", Role.LEAF, fail(RunErrorKind.BUDGET, turns=3).model_copy(update={"cost_usd": 2}), ok(0.1))
    runner.hold(("u-busy", Role.LEAF))
    await start(orch, busy=6, k=2)
    await small_estimate(orch, "u-busy")
    assert len(runner.calls) == 2 and orch.state.budgets["u-busy"].allocated.cost_usd == 6 and not orch.state.approvals
    runner.release(("u-busy", Role.LEAF))
    await orch.idle()
    balanced(orch.state)
    assert len(runner.calls) == calls and len(orch.state.pending_approvals()) == 3 - calls


async def test_no_time_left_is_asked_at_once_while_another_call_runs(make_engine, new_project, runner, clock):
    orch = await new_project(make_engine([worker()]), budget=b(20, 2000, 7200))
    await orch.append(e.ProjectStatusChanged(ts=orch.now(), project_id="p-test", status=ProjectStatus.RUNNING))
    await orch.idle()
    runner.hold(("u-busy", Role.LEAF))
    await start(orch, busy=6)
    await ticks()
    clock.advance(8000)
    await start(orch, k=2)
    await ticks()
    assert len(orch.state.pending_approvals()) == 1 and [s.unit_id for s, *_ in runner.calls] == ["u-busy"]
    runner.release(("u-busy", Role.LEAF))
    await orch.idle()


async def test_a_waiting_unit_looks_for_money_before_the_givers_next_call(make_engine, new_project, runner):
    async def work(event, view, r):
        for i in range(4 if view.unit.id == "u-busy" else 1):
            await call(view, r, Role.LEAF, f"w{i}")
    orch = await new_project(make_engine([FnDriver(Role.LEAF, ["contract_signed"], work)]), budget=b(8, 600, 7200))
    runner.script("u-busy", Role.LEAF, *[ok(0.1)] * 4)
    runner.script("u-k", Role.LEAF, fail(RunErrorKind.BUDGET, turns=3).model_copy(update={"cost_usd": 2}), ok(0.1))
    runner.hold(("u-busy", Role.LEAF))
    await start(orch, busy=6, k=2)
    await small_estimate(orch, "u-busy")
    runner.release(("u-busy", Role.LEAF))
    await orch.idle()
    ran = [s.unit_id for s, *_ in runner.calls]
    assert ran.count("u-busy") == 4 and ran.index("u-k", 2) < 4 and not orch.state.approvals and orch.held == {}


# ---------------------------------------------------------------- spending without progress
async def test_a_unit_that_spends_without_progress_is_looked_at_before_it_gets_more(make_engine, new_project, runner):
    orch = await new_project(make_engine([worker()]), budget=b(20, 2000, 7200))
    runner.script("u-k", Role.LEAF, *[fail(RunErrorKind.BUDGET, turns=3).model_copy(update={"cost_usd": x})
                                      for x in (2, 1)])  # its whole budget, then all of its first top-up
    await make(orch, "u-root", "u-k", b(2, 100))
    s = orch.state
    [asked] = [x for x in s.history if isinstance(x, e.BudgetRequested)]
    assert asked.unit_id == "u-k" and "nothing new was delivered" in asked.reason and len(runner.calls) == 2
    assert funding.fund(s, "u-k", orch.now()) is None and not s.approvals  # the parent's S3 first, not the human
    decided = e.BudgetRequestDecided(ts=orch.now(), project_id="p-test", unit_id="u-k", request_id=asked.request_id,
                                     reason="r", decided_by="u-root")
    await orch.append(decided)  # refused: now it is the human's
    await orch.idle()
    assert len(runner.calls) == 2 and len(s.pending_approvals("u-root")) == 1
    assert len([x for x in s.history if isinstance(x, e.BudgetRequested)]) == 1


@pytest.mark.parametrize("role", [Role.LEAF, Role.S3_STAR])
async def test_a_check_after_a_top_up_is_not_spending_without_progress(make_engine, new_project, role):
    orch = await new_project(make_engine(), budget=b(20, 2000, 7200))
    await make(orch, "u-root", "u-k", b(2, 100))
    await orch.append(e.BudgetAllocated(ts=orch.now(), project_id="p-test", unit_id="u-k", from_unit_id="u-root",
                                        amount=b(0.1, 1), reserve=b(0, 0, 0)))
    await orch.append(consumed(orch, "u-k", 0.3, 9).model_copy(update={"role": role}))
    assert funding.stuck(orch.state, "u-k") == (role == Role.LEAF)


async def test_progress_keeps_the_money_coming(make_engine, new_project, runner):
    orch = await new_project(make_engine(), budget=b(20, 2000, 7200))
    await make(orch, "u-root", "u-k", b(2, 100))
    for _ in range(3):
        await orch.append(consumed(orch, "u-k", funding.left(orch.state, "u-k", "cost_usd"), 1),
                          e.ProgressReported(ts=orch.now(), project_id="p-test", unit_id="u-k", text="half done"))
        await orch.idle()
        assert await orch.ensure_budget("u-k") is None
