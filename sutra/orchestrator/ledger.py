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
from dataclasses import dataclass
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


@dataclass
class Low:
    """Why a unit is low on budget: the dimension ("cost" or "turns"), what is left of its own pool."""

    dimension: str
    left: float
    pool: float
    peak: float  # its biggest single call in this dimension so far

    @property
    def fraction(self) -> float:
        return self.left / self.pool if self.pool > 0 else 0.0


def low_budget(state: ProjectState, unit_id: str, threshold: float) -> Low | None:
    """The unit's first dimension (cost, then turns) that is low, or None. Turns behave like cost:

    - shares are of the unit's own pool (what it has spent, what is left, and what of its reserve it
      granted to children), so a parent isn't measured against the budget it carved out for its children;
    - low when under `threshold` of that pool, or when what is left is less than its biggest single call
      so far (the next call could use it all up), or (turns) under TURNS_FLOOR, before it reaches zero.
    """
    b = state.budgets[unit_id]
    r = remaining(b)
    peaks = [ev.amount for ev in state.history if isinstance(ev, e.BudgetConsumed) and ev.unit_id == unit_id]
    drawn = sum((ev.amount for ev in state.history if isinstance(ev, e.ReserveDrawn) and ev.from_unit_id == unit_id),
                BudgetBundle.zero())  # its reserve, given to children, was budget for its own work
    own = b.allocated - b.delegated  # its own share: allocated, less what its children hold
    for dim in ("cost_usd", "turns"):
        left = float(getattr(r, dim))
        # not left + spent: a unit that overspent (one call can run past what was left) would show a pool
        # bigger than it was ever given (real s6b: "0 of its 21 turns" for a 15-turn allocation)
        pool = float(getattr(own, dim)) + float(getattr(drawn, dim))
        if pool <= 0:
            continue
        peak = max((float(getattr(p, dim)) for p in peaks), default=0.0)
        floor = TURNS_FLOOR if dim == "turns" else 0
        if left / pool < threshold or (peak > 0 and left < peak) or left < min(floor, pool / 4):
            return Low("cost" if dim == "cost_usd" else "turns", left, pool, peak)
    return None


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


GRANT_RESERVE_SHARE = 0.5  # a grant takes at most this share of what is left of the parent's reserve
TURNS_FLOOR = 8  # fewer turns left than this is low, whatever the share (one integrate turn can take 13)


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
    # at most half of what the parent's reserve still holds: the reserve also pays for the parent's own
    # integration, audits and rework (real s3 run 2: a 35-turn grant left the root 5 turns, and it failed)
    amount = _min(base.scaled(share), state.budgets[unit.parent_id].reserve.scaled(GRANT_RESERVE_SHARE))
    if is_zero(amount):
        return None
    return e.ReserveDrawn(ts=ts, project_id=state.project.id, unit_id=unit_id, from_unit_id=unit.parent_id,
                          amount=amount, reason=reason)


def split_fits(state: ProjectState, unit_id: str, children_total: BudgetBundle) -> bool:
    """Whether a split's budget requests fit inside the unit's budget outside its reserve (Q21 trigger 5)."""
    return children_total.fits_within(state.budgets[unit_id].available)
