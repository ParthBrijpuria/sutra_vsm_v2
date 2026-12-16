"""The budget ledger (Q9, Q24, Q31): pure functions from the projection to budget events.

- A child's budget is carved from its parent's `available` (allocated - reserve - delegated - spent),
  and the child keeps `reserve_fraction` of it as its own reserve.
- Each call's reported cost, turns and duration are charged to the unit whose role ran.
- A unit's own calls may use `remaining` (allocated - delegated - spent), its reserve included.
- When a child is Accepted, its leftover returns to the parent.
- Rework is paid from the child's leftover first, then from the parent's reserve.
"""

from __future__ import annotations

import math
from datetime import datetime, timedelta

from sutra.core import events as e
from sutra.core.domain import BudgetBundle, Role
from sutra.store.projection import ProjectState, remaining


class BudgetError(ValueError):
    pass


def _min(a: BudgetBundle, b: BudgetBundle) -> BudgetBundle:
    return BudgetBundle(cost_usd=min(a.cost_usd, b.cost_usd), turns=min(a.turns, b.turns),
                        seconds=min(a.seconds, b.seconds))


def is_zero(b: BudgetBundle) -> bool:
    return b.cost_usd <= 1e-9 and b.turns <= 0 and b.seconds <= 0


def own_remaining(state: ProjectState, unit_id: str) -> BudgetBundle:
    return remaining(state.budgets[unit_id])


def deadline(state: ProjectState, unit_id: str) -> datetime | None:
    started = state.allocated_at.get(unit_id)
    if started is None:
        return None
    return started + timedelta(seconds=state.budgets[unit_id].allocated.seconds)


def exhausted(state: ProjectState, unit_id: str, now: datetime) -> str | None:
    """Why the unit can't start another call, or None. Wall-clock deadline included."""
    if unit_id not in state.budgets:
        return "the unit has no budget"
    r = own_remaining(state, unit_id)
    if r.cost_usd <= 1e-9:
        return "no cost budget left"
    if r.turns <= 0:
        return "no turns left"
    d = deadline(state, unit_id)
    if d is not None and now >= d:
        return "the deadline has passed"
    return None


def remaining_fraction(state: ProjectState, unit_id: str) -> float:
    b = state.budgets[unit_id]
    return remaining(b).lowest_fraction_of(b.allocated)


def carve(state: ProjectState, *, parent_id: str, child_id: str, amount: BudgetBundle, reserve_fraction: float,
          ts: datetime) -> e.BudgetAllocated:
    parent = state.budgets.get(parent_id)
    if parent is None:
        raise BudgetError(f"{parent_id} has no budget")
    if not amount.fits_within(parent.available):
        raise BudgetError(f"{child_id} asks for more than {parent_id} has available outside its reserve")
    return e.BudgetAllocated(ts=ts, project_id=state.project.id, unit_id=child_id, from_unit_id=parent_id,
                             amount=amount, reserve=amount.scaled(reserve_fraction))


def root_allocation(project_id: str, root_id: str, amount: BudgetBundle, reserve_fraction: float,
                    ts: datetime) -> e.BudgetAllocated:
    return e.BudgetAllocated(ts=ts, project_id=project_id, unit_id=root_id, from_unit_id=None, amount=amount,
                             reserve=amount.scaled(reserve_fraction))


def charge(project_id: str, unit_id: str, role: Role, *, cost_usd: float, turns: int, duration_ms: int,
           ts: datetime) -> e.BudgetConsumed:
    seconds = math.ceil(max(0, duration_ms) / 1000)
    return e.BudgetConsumed(ts=ts, project_id=project_id, unit_id=unit_id, role=role,
                            amount=BudgetBundle(cost_usd=max(0.0, cost_usd), turns=max(0, turns), seconds=seconds))


def return_leftover(state: ProjectState, unit_id: str, ts: datetime) -> e.BudgetReturned | None:
    parent_id = state.units[unit_id].parent_id
    if parent_id is None:
        return None
    left = own_remaining(state, unit_id)
    if is_zero(left):
        return None
    return e.BudgetReturned(ts=ts, project_id=state.project.id, unit_id=unit_id, to_unit_id=parent_id, amount=left)


def rework_draw(state: ProjectState, unit_id: str, reserve_fraction: float, ts: datetime,
                reason: str) -> e.ReserveDrawn | None:
    """Top up a reworking unit from its parent's reserve, if its own leftover is short.

    Rework needs `reserve_fraction` of the unit's contract budget (its fair rework share). Whatever
    the unit's leftover lacks is drawn from the parent's reserve, as far as the reserve goes.
    """
    unit = state.units[unit_id]
    if unit.parent_id is None or unit_id not in state.budgets:
        return None
    contract = state.contracts.get(unit_id)
    base = contract.budget if contract else state.budgets[unit_id].allocated
    need = base.scaled(reserve_fraction)
    shortfall = need - own_remaining(state, unit_id)
    amount = _min(shortfall, state.budgets[unit.parent_id].reserve)
    if is_zero(amount):
        return None
    return e.ReserveDrawn(ts=ts, project_id=state.project.id, unit_id=unit_id, from_unit_id=unit.parent_id,
                          amount=amount, reason=reason)


def grant_from_reserve(state: ProjectState, unit_id: str, ts: datetime, reason: str,
                       share: float = 0.25) -> e.ReserveDrawn | None:
    """After the human grants a low-budget signal: up to `share` of the unit's contract budget (its
    allocation if it has no contract), from the parent's reserve. Not of its current allocation: a
    unit that returned its leftover when accepted and is reopened later (rework, a change request)
    has an allocation shrunk to what it spent, and a share of that may round down to nothing."""
    unit = state.units[unit_id]
    if unit.parent_id is None:
        return None
    contract = state.contracts.get(unit_id)
    base = contract.budget if contract else state.budgets[unit_id].allocated
    amount = _min(base.scaled(share), state.budgets[unit.parent_id].reserve)
    if is_zero(amount):
        return None
    return e.ReserveDrawn(ts=ts, project_id=state.project.id, unit_id=unit_id, from_unit_id=unit.parent_id,
                          amount=amount, reason=reason)


def split_fits(state: ProjectState, unit_id: str, children_total: BudgetBundle) -> bool:
    """Whether a split's budget requests fit inside the unit's budget outside its reserve (Q21 trigger 5)."""
    return children_total.fits_within(state.budgets[unit_id].available)
