"""Who gets what when a unit splits, per dimension."""

from __future__ import annotations

import pytest

from sutra.core import events as e
from sutra.core.allocation import Case, Need, allocate, plan, request_terms
from sutra.core.documents import ProposedChild, ResourceEstimate
from sutra.core.domain import BudgetBundle, Role, UnitBudget


def b(cost: float, turns: int) -> BudgetBundle:
    return BudgetBundle(cost_usd=cost, turns=turns, seconds=0)


def need(low, expected, high, *shares: str) -> Need:
    """(money, turns) at each level."""
    return Need(b(*low), b(*expected), b(*high), frozenset(shares))


OWN = need((1, 10), (2, 20), (3, 30))
KIDS = {"a": need((1, 10), (2, 20), (3, 30)), "b": need((2, 20), (3, 30), (5, 50))}


def run(have: BudgetBundle, own=OWN, kids=KIDS, **kw):
    out = allocate(have, own, kids, fallback=0.15, **kw)
    for dim in ("cost_usd", "turns"):  # nothing created, nothing lost
        parts = [out.own, out.pot, out.unallocated, *out.grants.values()]
        assert sum(getattr(x, dim) for x in parts) == pytest.approx(getattr(have, dim))
    return out


def test_a_everyone_gets_expected_and_plenty_raises_nothing():
    out = run(b(20, 200))
    assert out.grants == {"a": b(2, 20), "b": b(3, 30)} and out.own == b(2, 20)
    assert out.pot == b(2, 20) and out.unallocated == b(11, 110)  # the pot: the largest gap, b's
    assert set(out.cases.values()) == {Case.EXPECTED} and out.short == b(0, 0)


def test_b_minimums_first_then_the_same_share_of_each_gap():
    out = run(b(6.5, 65))  # minimums 4, gaps 1 + 1 + 1 and the pot 2: half of each
    assert out.grants == {"a": b(1.5, 15), "b": b(2.5, 25)} and (out.own, out.pot) == (b(1.5, 15), b(1, 10))
    assert set(out.cases.values()) == {Case.MINIMUM} and (out.short, out.short_minimum) == (b(2.5, 25), b(0, 0))
    odd = run(b(6.5, 63))
    assert (odd.grants["a"].turns, odd.grants["b"].turns, odd.unallocated.turns) == (14, 24, 2)  # whole turns


def test_c_says_what_is_short_and_what_each_would_get():
    out = run(b(2, 20))
    assert set(out.cases.values()) == {Case.NOT_FEASIBLE} and (out.short, out.short_minimum) == (b(7, 70), b(2, 20))
    assert out.grants == {"a": b(0.5, 5), "b": b(1, 10)} and (out.own, out.pot) == (b(0.5, 5), b(0, 0))


def test_a_shortage_of_money_leaves_turns_alone():
    out = run(b(2, 200))
    assert out.cases == {"cost_usd": Case.NOT_FEASIBLE, "turns": Case.EXPECTED}
    assert [g.turns for g in out.grants.values()] == [20, 30] and out.pot.turns == 20 and out.short.turns == 0


def test_a_common_risk_makes_the_pot_bigger_than_the_largest_gap():
    kids = {"a": need((1, 10), (2, 20), (4, 40), "api changes"), "b": need((1, 10), (2, 20), (4, 40), "api changes"),
            "c": need((1, 10), (2, 20), (5, 50))}
    assert run(b(20, 200), kids=kids).pot == b(4, 40)  # a and b together, not c's 3 nor all 7


def test_a_child_that_splits_does_not_hold_the_same_margin_again():
    above = run(b(20, 200))
    b_gap = KIDS["b"].high - KIDS["b"].expected
    inside = {"x": need((0.5, 5), (1, 10), (3.5, 35)), "y": need((0.5, 5), (1, 10), (2, 20))}
    out = run(above.grants["b"], own=need((0.2, 2), (0.5, 5), (0.5, 5)), kids=inside, counted=b_gap)
    assert out.pot == b(0.5, 5)  # its largest gap is 2.5; its parent's pot already holds 2 of it


def test_own_work_counts_from_when_it_was_estimated():
    """What the unit spent before its split isn't taken off; what it spends afterwards is, once."""
    from datetime import UTC, datetime

    at = {"ts": datetime(2026, 1, 1, tzinfo=UTC), "project_id": "p", "unit_id": "u"}

    def spent(cost, turns):
        return e.BudgetConsumed(**at, role=Role.LEAF, amount=b(cost, turns))

    def estimated(n: Need) -> ResourceEstimate:
        return ResourceEstimate(minimum=n.minimum, expected=n.expected, high=n.high, activities=[], basis="breakdown")

    own, kid = estimated(OWN), ProposedChild(title="A", goal="g", acceptance=[], estimate=estimated(KIDS["a"]))
    log = [spent(0.5, 5), e.EstimateRecorded(**at, estimate=own, own_work=True, by_unit_id="u", by_role=Role.LEAF, reason="r")]
    assert plan(log[:1], "u", b(20, 200), {"a": kid}, own, fallback=0.15).own == b(2, 20)  # the split itself
    assert plan([*log, spent(0.5, 5)], "u", b(20, 200), {"a": kid}, fallback=0.15).own == b(1.5, 15)  # one more unit later


def test_a_request_asks_for_what_is_missing_and_never_for_what_it_has():
    zero = BudgetBundle.zero()
    whole = ResourceEstimate(minimum=b(3, 10), expected=b(5, 20), high=b(9, 90), activities=[], basis="breakdown")
    # $1.50 and 15 turns used of $2 and 30: it has money for a third of what is left, and turns enough
    terms = request_terms(UnitBudget(allocated=b(2, 30), reserve=zero, delegated=zero, spent=b(1.5, 15)), whole)
    assert (terms.has, terms.to_finish) == (b(0.5, 15), b(3.5, 5))
    assert (terms.amount, terms.least) == (b(3, 0), b(1, 0))
