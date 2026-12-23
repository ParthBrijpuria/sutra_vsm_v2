"""Budgets after Sutra starts again: a question that was waiting is still there once, and a project from before
estimates (a 15% reserve per unit, no plan) goes on under today's rules."""

from __future__ import annotations

import asyncio

import pytest

from sutra.core import documents as d
from sutra.core import events as e
from sutra.core.domain import BudgetBundle, Role, UnitKind
from sutra.orchestrator import funding, signals
from sutra.store import SqliteEventStore

from .fakes import child_policy, crit
from .test_budget_depth import approved, split
from .test_budget_requests import ask, decide, two_levels
from .test_split_budget import make, planned, propose_and_approve, too_big


def b(cost: float, turns: int, seconds: int = 0) -> BudgetBundle:
    return BudgetBundle(cost_usd=cost, turns=turns, seconds=seconds)


@pytest.fixture
def restart(make_engine, tmp_path):
    async def again(orch):
        await orch.engine.close()
        new = await make_engine().open_project(str(tmp_path / "p-test"), "p-test")
        await new.idle()
        return new
    return again


def balanced(orch) -> None:
    s = orch.state
    for dim in funding.DIMS:
        assert sum(getattr(x.remaining, dim) for x in s.budgets.values()) == pytest.approx(
            funding.total(s, dim) - funding.spent(s, dim))


@pytest.mark.parametrize("choice", [funding.ADD, signals.GO_ON])
async def test_a_shortage_question_survives_a_restart_and_is_applied_once(make_engine, new_project, restart, choice):
    orch = await new_project(make_engine())
    await make(orch, "u-root", "u-k", b(1.0, 50, 600))
    await propose_and_approve(orch, "u-k", too_big())
    [before] = orch.state.pending_approvals()
    orch = await restart(orch)
    [ap] = orch.state.pending_approvals()
    assert ap.id == before.id and not orch.state.children.get("u-k")
    await orch.resolve_approval(ap.id, approved=True, choice=choice)
    await orch.idle()
    orch = await restart(orch)  # and what the answer started isn't started again
    assert len(orch.state.children["u-k"]) == 2 and planned(orch, "u-k")
    assert orch.errors == [] and not orch.state.pending_approvals()
    balanced(orch)


async def test_a_budget_request_survives_a_restart_and_is_paid_once(make_engine, new_project, restart):
    orch = await new_project(make_engine())
    await two_levels(orch)
    had, want = orch.state.budgets["u-w"].allocated, b(1.0, 60)
    await ask(orch, want)
    orch = await restart(orch)
    assert orch.blocked_reason("u-w") == "waiting for a budget decision"
    await decide(orch, want)
    orch = await restart(orch)
    assert orch.state.budgets["u-w"].allocated == had + want and orch.blocked_reason("u-w") is None
    balanced(orch)


@pytest.mark.parametrize("uid", ["u-old", "u-deep"])  # inside the top unit, and one level further down
async def test_an_old_project_splits_and_moves_money_under_the_new_rules(make_engine, new_project, restart, tmp_path, uid):
    orch = await new_project(make_engine())
    await orch.engine.close()
    at = {"ts": orch.now(), "project_id": "p-test"}
    old = []
    for unit, parent, depth, amount in (("u-old", "u-root", 1, b(5, 250, 900)), ("u-busy", "u-root", 1, b(2, 100, 900)),
                                        ("u-deep", "u-old", 2, b(2, 100, 900))):
        old += [e.UnitKindChanged(**at, unit_id=parent, kind=UnitKind.VIABLE),
                e.UnitCreated(**at, unit_id=unit, parent_id=parent, depth=depth, title=unit, path=unit, policy=child_policy()),
                e.BudgetAllocated(**at, unit_id=unit, from_unit_id=parent, amount=amount, reserve=amount.scaled(0.15)),
                e.ContractSigned(**at, unit_id=unit, contract=d.Contract(id=f"k-{unit}", unit_id=unit, goal="g",
                                                                         acceptance=crit(), budget=amount))]
    if uid == "u-old":  # still a worker
        old = [x for x in old if x.unit_id != "u-deep" and not (isinstance(x, e.UnitKindChanged) and x.unit_id == "u-old")]
    store = await SqliteEventStore.open(tmp_path / "p-test" / ".sutra" / "sutra.db")
    stored = await store.append_many(old)
    await store.record_dispatch("p-test", stored[-1].seq, [])
    await store.close()

    orch = await restart(orch)
    s, reserve = orch.state, orch.state.budgets[uid].reserve
    assert reserve.cost_usd > 0
    await approved(orch, split(uid, {"a": (0.5, 0.7), "b": (0.6, 0.9)}))
    plan = planned(orch, uid)
    assert [u.grant.cost_usd for u in plan.units] == [0.5, 0.6] and set(plan.cases.values()) == {e.Case.EXPECTED}
    assert s.budgets[uid].reserve == plan.pot != reserve  # the contingency replaces the old reserve, it isn't added
    balanced(orch)
    await orch.append(e.BudgetConsumed(**at, unit_id="u-busy", role=Role.LEAF, amount=b(1.95, 95, 60)))
    await orch.idle()
    assert await orch.ensure_budget("u-busy") is None and s.budgets["u-busy"].remaining.cost_usd > 0.4
    assert orch.errors == [] and not s.pending_approvals()
    balanced(orch)


@pytest.mark.parametrize("open_call", [False, True])  # closing it at the restart must not hide the answer
async def test_a_crash_while_an_answer_is_handled_adds_the_budget_once(make_engine, new_project, restart, open_call):
    orch = await new_project(make_engine())
    await make(orch, "u-root", "u-k", b(1.0, 50, 600))
    await propose_and_approve(orch, "u-k", too_big())
    if open_call:
        await orch.append(e.AgentCallStarted(ts=orch.now(), project_id="p-test", unit_id="u-root", role=Role.S3, call_id="c",
                                             session_id="s", model="m", purpose="p"))
        await orch.idle()
    [ap] = orch.state.pending_approvals()

    async def crash(*_):
        raise asyncio.CancelledError
    orch.store._mark = crash  # after its reactions are written, before it counts as handled
    await orch.resolve_approval(ap.id, approved=True, choice=funding.ADD)
    for _ in range(50):
        await asyncio.sleep(0.001)
    orch = await restart(orch)
    assert len([x for x in orch.state.history if isinstance(x, e.BudgetToppedUp)]) == 1
    assert len(orch.state.children["u-k"]) == 2 and orch.errors == []
    balanced(orch)
