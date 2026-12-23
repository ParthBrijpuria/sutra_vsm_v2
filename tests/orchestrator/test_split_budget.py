"""Budget for splits: children side by side share the clock, and a split that needs
more than the unit has goes to its judge, whose approval tops it up from the units above (parent first, then on up
the parent links). Two depths: a worker inside a viable unit inside the viable top unit."""

from __future__ import annotations

import pytest

from sutra.core import documents as d
from sutra.core import events as e
from sutra.core.domain import BudgetBundle, Role, UnitKind
from sutra.orchestrator import funding, signals
from sutra.orchestrator.context import unit_view

from .fakes import create_children, crit, proposed


def b(cost: float, turns: int, seconds: int) -> BudgetBundle:
    return BudgetBundle(cost_usd=cost, turns=turns, seconds=seconds)


def iface(provider: str, *consumers: str) -> d.InterfaceSpec:
    return d.InterfaceSpec(id=f"i-{provider}", name=provider, description="d", path="x.json", provider=provider,
                           consumers=list(consumers))


def test_need_sums_money_and_takes_the_longest_chain_of_time():
    kids = [proposed("A", 1.0, 10, 600), proposed("B", 1.0, 10, 300), proposed("C", 1.0, 10, 400)]
    side_by_side = d.SplitProposal(unit_id="u", reason="r", driver="skill", children=kids)
    assert side_by_side.need() == b(3.0, 30, 600)
    chained = side_by_side.model_copy(update={"interfaces": [iface("b", "c")]})  # C waits for B: 300 + 400
    assert chained.need() == b(3.0, 30, 700)
    looped = side_by_side.model_copy(update={"interfaces": [iface("a", "b"), iface("b", "a")]})  # a cycle ends
    assert looped.need().seconds == 900


async def make(orch, parent: str, uid: str, budget: BudgetBundle) -> None:
    view = unit_view(orch.state, parent, orch.settings)
    await orch.submit(create_children(view, [(uid, d.ProposedChild(key=uid, title=uid, goal="g", acceptance=crit(),
                                                                     budget=budget))]))
    await orch.idle()


def split(uid: str, *kids: d.ProposedChild, own: float = 0.2, interfaces=()) -> d.SplitProposal:
    """Its own work takes `own` dollars and 5 turns."""
    mid = b(own, 5, 60)
    return d.SplitProposal(unit_id=uid, reason="big", driver="skill", children=list(kids), interfaces=list(interfaces),
                           own_work=d.ResourceEstimate(minimum=mid, expected=mid, high=mid, activities=[],
                                                       basis=d.EstimateBasis.BREAKDOWN))


async def propose_and_approve(orch, uid: str, proposal: d.SplitProposal):
    await orch.append(e.SplitProposed(ts=orch.now(), project_id="p-test", unit_id=uid, proposal=proposal))
    await orch.idle()
    assert not orch.state.signals, "a shortfall goes to the judge, not to the human"
    await orch.append(e.SplitDecided(ts=orch.now(), project_id="p-test", unit_id=uid, decided_by=orch.state.units[uid].parent_id,
                                     verdict=d.RubricVerdict(verdict=d.Verdict.APPROVE, reason="ok")))
    await orch.idle()


def top_ups(orch) -> list[tuple[str, str, BudgetBundle]]:
    return [(x.from_unit_id, x.unit_id, BudgetBundle(cost_usd=round(x.amount.cost_usd, 6), turns=x.amount.turns, seconds=0))
            for x in orch.state.history if isinstance(x, e.BudgetAllocated) and x.from_unit_id is not None
            and not x.unit_id.startswith("u-c")]


def planned(orch, uid: str) -> e.BudgetPlanned:
    [plan] = [x for x in orch.state.history if isinstance(x, e.BudgetPlanned) and x.unit_id == uid]
    return plan


async def test_the_parent_tops_up_an_approved_split(make_engine, new_project):
    orch = await new_project(make_engine())
    await make(orch, "u-root", "u-k", b(1.0, 50, 600))
    await propose_and_approve(orch, "u-k", split("u-k", proposed("c1", 0.6, 30, 500), proposed("c2", 0.6, 30, 500)))
    s, plan = orch.state, planned(orch, "u-k")
    assert top_ups(orch)[-1] == ("u-root", "u-k", b(0.4, 15, 0))  # what is missing for everyone's expected amount
    assert s.units["u-k"].kind == UnitKind.VIABLE and set(s.children["u-k"]) == {"u-c1", "u-c2"}
    assert set(plan.cases.values()) == {e.Case.EXPECTED} and [u.reason for u in plan.units] == ["", ""]
    assert s.contracts["u-c1"].budget == s.budgets["u-c1"].allocated == b(0.6, 30, 500)
    assert s.budgets["u-k"].own == b(0.2, 5, 0) and s.budgets["u-k"].available.cost_usd == pytest.approx(0, abs=1e-9)
    assert orch.errors == []
    # its own work uses up what is kept for it, not what it may hand on
    await orch.append(e.BudgetConsumed(ts=orch.now(), project_id="p-test", unit_id="u-k", role=Role.S3, amount=b(0.15, 2, 9)))
    await orch.idle()
    assert s.budgets["u-k"].own.cost_usd == pytest.approx(0.05) and s.budgets["u-k"].remaining.cost_usd == pytest.approx(0.05)


async def test_two_levels_the_top_up_climbs_the_parent_links(make_engine, new_project):
    orch = await new_project(make_engine())
    await make(orch, "u-root", "u-k", b(2.0, 200, 1200))  # viable once it has a unit of its own
    await make(orch, "u-k", "u-w", b(1.5, 150, 900))  # a worker inside it
    s = orch.state
    assert s.units["u-k"].kind == UnitKind.VIABLE and s.units["u-w"].kind == UnitKind.LEAF
    await propose_and_approve(orch, "u-w", split("u-w", proposed("c1", 1.0, 100, 600), proposed("c2", 1.0, 100, 600),
                                                 interfaces=[iface("c1", "c2")]))  # c2 waits for c1: no shortfall
    assert top_ups(orch)[-2:] == [("u-root", "u-k", b(0.2, 5, 0)), ("u-k", "u-w", b(0.7, 55, 0))]  # its parent had 0.5, 50
    assert set(s.children["u-w"]) == {"u-c1", "u-c2"} and s.units["u-w"].kind == UnitKind.VIABLE and orch.errors == []


def too_big() -> d.SplitProposal:
    return split("u-k", proposed("c1", 12.0, 30, 500), proposed("c2", 12.0, 30, 500))  # $12.20 at least, of $10


@pytest.mark.parametrize("choice", [funding.ADD, signals.GO_ON, signals.ONE_UNIT])
async def test_when_nobody_above_can_help_the_user_decides(make_engine, new_project, choice):
    orch = await new_project(make_engine())
    await make(orch, "u-root", "u-k", b(1.0, 50, 600))
    await propose_and_approve(orch, "u-k", too_big())
    s = orch.state
    [ap] = s.pending_approvals("u-k")
    assert ap.request.options == [funding.ADD, signals.GO_ON, signals.ONE_UNIT, signals.STOP]
    assert "$2.20" in ap.request.detail and "$14.20" in ap.request.detail  # short of the least, and of what is expected
    assert not s.children.get("u-k") and top_ups(orch) == [("u-root", "u-k", b(1.0, 50, 0))]  # nothing has moved yet
    await orch.resolve_approval(ap.id, approved=True, choice=choice)
    await orch.idle()
    accepted = [x for x in s.history if isinstance(x, e.ShortageAccepted)]
    grants = [s.budgets[u].allocated.cost_usd for u in s.children.get("u-k", [])]
    if choice == funding.ADD:
        assert s.budgets["u-root"].allocated.cost_usd == pytest.approx(24.2) and grants == [12, 12] and not accepted
    elif choice == signals.GO_ON:
        assert len(accepted) == 1 and sum(grants) + s.budgets["u-k"].own.cost_usd == pytest.approx(10)
        assert "under its minimum" in planned(orch, "u-k").units[0].reason
    else:
        assert not grants and s.units["u-k"].kind == UnitKind.LEAF and s.split_verdicts["u-k"].verdict == d.Verdict.REJECT
    assert orch.errors == [] and not s.pending_approvals("u-k")


async def keeps_six(orch) -> None:
    """The top unit keeps $6 of its $10 for its own work."""
    zero = BudgetBundle.zero()
    await make(orch, "u-root", "u-k", b(1.0, 50, 600))
    await orch.append(e.BudgetPlanned(ts=orch.now(), project_id="p-test", unit_id="u-root", own=b(6, 100, 0), pot=zero, cases={},
                                      unallocated=zero, short=zero, short_minimum=zero, units=[]))
    await orch.idle()


@pytest.mark.parametrize("granted", [b(3, 0, 0), None])
async def test_what_a_unit_above_keeps_moves_only_when_its_own_s3_agrees(make_engine, new_project, granted):
    orch = await new_project(make_engine())
    await keeps_six(orch)
    await propose_and_approve(orch, "u-k", split("u-k", proposed("c1", 6.0, 30, 500), proposed("c2", 6.0, 30, 500)))
    s = orch.state
    asked = s.budget_requests["u-k"]  # $6.20 at least; it has $1 and $3 is free above
    assert asked.amount.cost_usd == 6 and not s.pending_approvals() and s.budgets["u-root"].remaining.cost_usd == 9
    await orch.append(e.BudgetRequestDecided(ts=orch.now(), project_id="p-test", unit_id="u-k", request_id=asked.request_id,
                                             granted=granted, reason="r", decided_by="u-root"))
    await orch.idle()
    if granted is not None:
        assert len(s.children["u-k"]) == 2 and s.budgets["u-root"].remaining.cost_usd == 3 and not s.pending_approvals()
    else:  # asked once, then it is the user's
        assert not s.children.get("u-k") and len(s.pending_approvals("u-k")) == 1 and not s.budget_requests
    assert orch.errors == []


async def test_replanning_that_has_cost_its_share_goes_to_the_user(make_engine, new_project):
    orch = await new_project(make_engine())
    await keeps_six(orch)
    at = {"ts": orch.now(), "project_id": "p-test", "unit_id": "u-root", "call_id": "c", "role": Role.S3}
    await orch.append(e.AgentCallStarted(**at, session_id="s", model="m", purpose="judge split (replan)"),
                      e.AgentCallFinished(**at, ok=True, cost_usd=0.5, turns=1, duration_ms=1))  # 5% of $10
    await propose_and_approve(orch, "u-k", split("u-k", proposed("c1", 6.0, 30, 500), proposed("c2", 6.0, 30, 500)))
    assert not orch.state.budget_requests and len(orch.state.pending_approvals("u-k")) == 1
