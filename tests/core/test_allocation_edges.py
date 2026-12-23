"""The edges of who gets what that `test_allocation.py` leaves out."""

from __future__ import annotations

import pytest

from sutra.core.allocation import allocate
from sutra.core.domain import BudgetBundle

from test_allocation import KIDS, OWN, b, need, run


@pytest.mark.parametrize("have, case", [(b(4, 40), "minimum"), (b(3.99, 39), "not_feasible")])
def test_exactly_the_minimums_is_still_feasible(have, case):
    out = run(have)
    assert set(out.cases.values()) == {case}
    if case == "minimum":
        assert out.grants == {"a": b(1, 10), "b": b(2, 20)} and (out.own, out.pot) == (b(1, 10), b(0, 0))


def test_minimums_that_only_add_up_in_decimals_fit():
    third = need((0.1, 1), (0.2, 2), (0.3, 3))  # 0.1 + 0.1 + 0.1 is more than 0.3 to a computer
    assert set(run(b(0.3, 3), own=third, kids={"a": third, "b": third}).cases.values()) == {"minimum"}


def test_a_shortage_of_turns_leaves_money_alone():
    out = run(b(20, 20))
    assert out.cases == {"cost_usd": "expected", "turns": "not_feasible"}
    assert [g.cost_usd for g in out.grants.values()] == [2, 3] and (out.own.cost_usd, out.pot.cost_usd) == (2, 2)


@pytest.mark.parametrize("turns", range(130, 260, 13))
def test_many_units_get_whole_turns_and_the_same_for_the_same_need(turns):
    kids = {f"k{i}": need((1, 10), (2, 23), (3, 37)) for i in range(12)}
    out = run(b(100, turns), kids=kids)  # minimums 130, everything expected 310: always in between
    got = {g.turns for g in out.grants.values()}
    assert out.cases["turns"] == "minimum" and len(got) == 1 and 10 <= got.pop() < 23
    assert 0 <= out.unallocated.turns < len(kids) + 2  # less than one turn lost to rounding for each


@pytest.mark.parametrize("own, money", [
    (o, m) for o in (OWN, None) for m in (100, 20, 6, 3)])
def test_a_unit_without_an_estimate_never_costs_another_its_minimum(own, money):
    out = run(b(money, money * 10), own=own, kids={"a": KIDS["a"], "unknown": None})
    assert 1 - 1e-9 <= out.grants["a"].cost_usd <= 2  # its minimum, and never more than is expected
    assert out.grants["unknown"].cost_usd > 0 and out.grants["unknown"].turns > 0
    assert out.own.cost_usd + out.pot.cost_usd >= 0.15 * money - 1e-9  # kept at least, as long as one estimate is missing


def test_units_without_any_estimate_share_evenly_what_is_not_kept():
    out = allocate(b(10, 100), None, dict.fromkeys("abc"), fallback=0.1)
    assert [g.cost_usd for g in out.grants.values()] == pytest.approx([3, 3, 3]) and out.own + out.pot == b(1, 10)
    assert out.unallocated == BudgetBundle.zero()


def test_a_plan_with_a_missing_estimate_says_what_is_short():
    kid = need((0.2, 4), (0.4, 8), (0.6, 12))
    kept = run(b(0.22, 4), own=None, kids={"a": kid})  # the least fits, but not beside the 15% that is kept
    assert kept.cases["cost_usd"] == "not_feasible" and kept.short_minimum.cost_usd == pytest.approx(0.2 - 0.22 * 0.85)
    some = run(b(4, 60), kids={"a": KIDS["a"], "unknown": None})
    assert some.cases["cost_usd"] == "minimum" and some.short.cost_usd > 0
    nothing = run(b(2.05, 25), kids={"a": KIDS["a"], "unknown": None})  # the known minimums leave no call for the other
    assert set(nothing.cases.values()) == {"not_feasible"}
