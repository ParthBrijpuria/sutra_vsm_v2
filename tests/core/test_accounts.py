"""One fold for budgets: the reserve, time, overruns, and the invariant that
what all units have left is the project's budget minus all spending."""

from __future__ import annotations

import random
from datetime import UTC, datetime, timedelta

import pytest

from sutra.core import events as e
from sutra.core.documents import Contract, EstimateBasis, Policy, PolicyLayerKind, ResourceEstimate
from sutra.core.domain import BudgetBundle, Role, UnitState
from sutra.orchestrator import funding, ledger
from sutra.store.projection import ProjectState
from sutra.vsm.history import unit_budget

T0 = datetime(2026, 12, 23, 9, 0, tzinfo=UTC)
POLICY = Policy(kind=PolicyLayerKind.GOAL_BRIEF, scope="x")
ZERO = BudgetBundle.zero()


def b(cost: float, turns: int = 0, seconds: int = 0) -> BudgetBundle:
    return BudgetBundle(cost_usd=cost, turns=turns, seconds=seconds)


class Log:
    def __init__(self, total: BudgetBundle, reserve: BudgetBundle = ZERO) -> None:
        self.state = ProjectState()
        self.add(e.ProjectCreated, None, name="n", goal="g", workspace="ws", budget=total, goal_brief=POLICY,
                 organisation_policy=POLICY)
        self.unit("top", None, total, reserve)

    def put(self, *events: e.EventBase) -> None:
        for ev in events:
            self.state.apply(ev.model_copy(update={"seq": self.state.last_seq + 1}))

    def add(self, cls, unit_id, **kw) -> None:
        self.put(cls(ts=T0, project_id="p", unit_id=unit_id, **kw))

    def unit(self, uid: str, parent: str | None, amount: BudgetBundle, reserve: BudgetBundle = ZERO) -> None:
        depth = 0 if parent is None else self.state.units[parent].depth + 1
        self.add(e.UnitCreated, uid, parent_id=parent, depth=depth, title=uid, path=uid, policy=POLICY)
        self.give(uid, parent, amount, reserve)

    def give(self, uid: str, parent: str | None, amount: BudgetBundle, reserve: BudgetBundle = ZERO) -> None:
        self.add(e.BudgetAllocated, uid, from_unit_id=parent, amount=amount, reserve=reserve)

    def spend(self, uid: str, cost: float, turns: int = 0, seconds: int = 0) -> None:
        self.add(e.BudgetConsumed, uid, role=Role.LEAF, amount=b(cost, turns, seconds))

    def __getitem__(self, uid: str):
        return self.state.budgets[uid]


@pytest.mark.parametrize("repeated", [0, 1.5])  # a later allocation without a reserve, or repeating it (old logs)
def test_only_the_first_allocation_sets_the_reserve(repeated):
    log = Log(b(20))
    log.unit("k", "top", b(10), b(1.5))
    log.give("k", "top", b(2), b(repeated))
    for budget in (log["k"], unit_budget(log.state.history, "k")):
        assert budget.reserve.cost_usd == 1.5 and budget.available.cost_usd == pytest.approx(10.5)


def test_handing_time_on_leaves_the_givers():
    log = Log(b(10, 100, 600))
    for uid in ("k1", "k2"):
        log.unit(uid, "top", b(1, 10, 450))
    assert log["top"].available.seconds == log["top"].remaining.seconds == 600
    assert log["top"].available.turns == 80
    log.unit("g", "k1", b(0.5, 5, 450))
    assert log["k1"].available.seconds == 450
    log.add(e.BudgetReturned, "g", to_unit_id="k1", amount=b(0.5, 5, 450))  # handed back, as old logs have it
    assert log["g"].remaining == b(0, 0, 450) and log["k1"].available.seconds == 450
    assert ledger.return_leftover(log.state, "k1", T0).amount.seconds == 0


def test_an_overrun_is_shown_and_taken_from_the_units_above_until_covered():
    log = Log(b(10))
    log.unit("k", "top", b(4))
    log.unit("w", "k", b(3.5))
    log.spend("w", 4.5)  # $1 over; k has only $0.50, so $0.50 comes from the top
    assert log["w"].overrun.cost_usd == pytest.approx(1) and log["w"].remaining.cost_usd == 0
    assert log["k"].absorbed.cost_usd == pytest.approx(1) and log["k"].remaining.cost_usd == 0
    assert log["k"].overrun.cost_usd == pytest.approx(0.5)
    assert log["top"].available.cost_usd == log["top"].remaining.cost_usd == pytest.approx(5.5)
    log.give("k", "top", b(0.5))
    log.give("w", "k", b(1))  # covered now: the units above aren't charged a second time
    assert log["top"].remaining.cost_usd == pytest.approx(5.5)
    assert all(log[u].overrun.cost_usd == log[u].absorbed.cost_usd == 0 for u in ("top", "k", "w"))


def test_an_overrun_nobody_above_can_cover_is_taken_from_the_others():
    log = Log(b(10, 100))
    log.unit("k1", "top", b(5, 50))
    log.unit("k2", "top", b(3, 30))
    log.unit("k3", "top", b(2, 20))
    log.spend("k1", 6, 53)  # the project has $4 and 47 turns, not the $5 and 50 k2 and k3 were given
    assert log["top"].overrun == b(1, 3)
    assert [log[u].remaining.cost_usd for u in ("k2", "k3")] == pytest.approx([2.4, 1.6])
    assert log["k2"].remaining.turns + log["k3"].remaining.turns == 47
    log.spend("k2", 5)
    assert log["k3"].remaining.cost_usd == 0  # the project is $1 over; each unit still shows its own overrun
    assert [log[u].overrun.cost_usd for u in ("k1", "k2")] == pytest.approx([1, 2])


def check(log: Log) -> None:
    s = log.state
    for dim in funding.DIMS:
        left = funding.total(s, dim) - funding.spent(s, dim)
        each = [getattr(x.remaining, dim) for x in s.budgets.values()]
        assert sum(each) == pytest.approx(max(0, left), abs=1e-6)
        assert getattr(s.budgets["top"].overrun, dim) >= -left - 1e-6
        for x in s.budgets.values():
            assert getattr(x.available, dim) <= getattr(x.remaining, dim)
    assert ProjectState.from_events(s.history).budgets == s.budgets
    assert all(unit_budget(s.history, u) == x for u, x in s.budgets.items())


@pytest.mark.parametrize("seed", range(60))
def test_nothing_is_created_or_lost_whatever_happens(seed):
    """Random allocations, spending, returns, draws, top-ups and moves over units at three depths."""
    r = random.Random(seed)
    log = Log(b(10, 300, 3600), b(1.5, 45, 540))
    parents = {"k1": "top", "k2": "top", "w1": "k1", "w2": "k1", "w3": "k2"}
    for uid, parent in parents.items():
        amount = log[parent].available.scaled(r.uniform(0.2, 0.6))
        log.unit(uid, parent, amount, amount.scaled(0.15))
        check(log)
    reserves = {u: x.reserve for u, x in log.state.budgets.items()}
    for _ in range(25):
        uid, s = r.choice(list(parents)), log.state
        before = sum(x.remaining.cost_usd for x in s.budgets.values())
        op = r.choice(["spend", "spend", "return", "draw", "top_up", "fund", "add"])
        if op == "spend":  # now and then past what the unit has
            u = r.choice(["top", *parents])
            log.spend(u, s.budgets[u].remaining.cost_usd * r.uniform(0, 1.3) + r.choice([0, 0, 0.3]), r.randint(0, 25))
        elif op == "add" and r.random() < 0.3:
            log.add(e.BudgetToppedUp, "top", amount=b(2, 40, 600))
        else:
            moves = {"return": lambda: ledger.return_leftover(s, uid, T0),
                     "draw": lambda: ledger.rework_draw(s, uid, r.uniform(0.1, 0.9), T0, "rework"),
                     "top_up": lambda: ledger.split_top_up(s, uid, b(r.uniform(0, 2), r.randint(0, 40), 60), T0),
                     "fund": lambda: funding.fund(s, uid, T0)}.get(op, lambda: None)()
            log.put(*(moves if isinstance(moves, list) else [moves] if moves else []))
            assert sum(x.remaining.cost_usd for x in log.state.budgets.values()) == pytest.approx(before)
        check(log)
        for u, x in log.state.budgets.items():
            assert x.reserve.cost_usd <= reserves[u].cost_usd
            reserves[u] = x.reserve


def test_a_top_up_covers_the_overrun_and_gives_what_was_asked():
    log = Log(b(10, 100))
    log.unit("k", "top", b(4, 40))
    log.unit("w", "k", b(1, 10))
    log.spend("w", 1.5, 12)
    log.put(*ledger.split_top_up(log.state, "w", b(3, 5, 60), T0))
    assert log["w"].remaining.cost_usd == pytest.approx(3) and log["w"].remaining.turns == 5
    assert log["k"].remaining.cost_usd == 0 and log["top"].remaining.cost_usd == pytest.approx(5.5)


def test_a_reserve_already_spent_is_not_given_away():
    log = Log(b(10, 100), b(1.5, 15))
    log.unit("k", "top", b(8, 80))
    log.spend("top", 1.6, 16)  # the top unit used most of its own reserve
    log.spend("k", 8, 80)
    draw = ledger.rework_draw(log.state, "k", 0.15, T0 + timedelta(seconds=1), "rework")
    assert draw.amount.cost_usd == pytest.approx(0.4) and draw.amount.turns == 4


@pytest.mark.parametrize("want, top, done, busy", [
    (2, 2, 0, 0),  # what nobody was given comes first ($3 of it),
    (4, 3, 1, 0),  # then what a finished unit has left,
    (5.5, 4.5, 1, 0),  # then the contingency of the unit above,
    (8, 5, 1, 1),  # then what a working unit holds above its high estimate. The unit above keeps $1, the other $4
])
def test_who_gives_in_which_order_and_nobody_below_its_own_need(want, top, done, busy):
    log = Log(b(2 * want + 12, 400))
    for uid, cost in (("k", 2 * want), ("done", 1), ("busy", 5)):
        log.unit(uid, "top", b(cost, 20))
    for uid, expected, high in (("top", 1, 2), ("busy", 2, 4)):
        log.add(e.EstimateRecorded, uid, own_work=uid == "top", by_unit_id="top", by_role=Role.S3, reason="r",
                estimate=ResourceEstimate(minimum=b(1), expected=b(expected), high=b(high), activities=[],
                                          basis=EstimateBasis.BREAKDOWN))
    log.add(e.BudgetPlanned, "top", own=b(1), pot=b(3), unallocated=ZERO, cases={}, short=ZERO, short_minimum=ZERO, units=[])
    log.add(e.UnitStateChanged, "done", state=UnitState.DELIVERED)
    log.spend("k", 2 * want, 20)  # one big call: it wants half its budget to go on
    before = {u: x.remaining.cost_usd for u, x in log.state.budgets.items()}
    log.put(*funding.fund(log.state, "k", T0))
    assert [before[u] - log[u].remaining.cost_usd for u in ("top", "done", "busy")] == pytest.approx([top, done, busy])
    check(log)


@pytest.mark.parametrize("estimated, limit", [(True, 8), (False, 6)])  # twice its high estimate of $4, or 3 contracts of $2
def test_only_the_human_gives_more_to_a_unit_far_past_its_plan(estimated, limit):
    log = Log(b(30, 400))
    log.unit("k", "top", b(2, 100))
    log.add(e.ContractSigned, "k", contract=Contract(id="c", unit_id="k", goal="g", acceptance=[], budget=b(2, 100)))
    if estimated:
        log.add(e.EstimateRecorded, "k", by_unit_id="top", by_role=Role.S3, reason="r", estimate=ResourceEstimate(
            minimum=b(1, 50), expected=b(2, 100), high=b(4, 200), activities=[], basis=EstimateBasis.BREAKDOWN))
    log.spend("k", limit - 0.1, 1)
    assert not funding.over(log.state, "k")
    log.spend("k", 0.1, 1)
    assert funding.over(log.state, "k")
