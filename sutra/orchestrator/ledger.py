"""The budget ledger (Q9, Q24, Q31): pure functions from the projection to budget events.

- A child's budget is carved from its parent's `available`. How much is `core/allocation.py`'s; what each unit has is
  folded in `core/accounts.py`.
- Money and turns are moved and checked; time never is (a plan's time is judged against the project's deadline).
- Each call's reported cost, turns and duration are charged to the unit whose role ran.
- A unit's own calls may use `remaining`, all it keeps included.
- When a child is Accepted, its leftover returns to the parent.
- Rework is paid from the child's leftover first, then from the parent's reserve.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime

from sutra.core import events as e
from sutra.core.allocation import TURNS_FLOOR
from sutra.core.domain import BudgetBundle, Role
from sutra.store.projection import ProjectState


def smaller(a: BudgetBundle, b: BudgetBundle) -> BudgetBundle:
    return BudgetBundle(cost_usd=min(a.cost_usd, b.cost_usd), turns=min(a.turns, b.turns),
                        seconds=min(a.seconds, b.seconds))


def more_than(a: BudgetBundle, b: BudgetBundle) -> BudgetBundle:
    """What `a` has on top of `b`, never below zero."""
    return BudgetBundle(cost_usd=max(0, a.cost_usd - b.cost_usd), turns=max(0, a.turns - b.turns),
                        seconds=max(0, a.seconds - b.seconds))


def is_zero(b: BudgetBundle) -> bool:
    return b.cost_usd <= 1e-9 and b.turns <= 0 and b.seconds <= 0


def own_remaining(state: ProjectState, unit_id: str) -> BudgetBundle:
    return state.budgets[unit_id].remaining


def project_left(state: ProjectState, dim: str) -> float:
    """What the whole project has left; a unit's own budget can promise more when another unit overspent."""
    root = state.budgets[state.project.root_unit_id]
    return getattr(root.allocated, dim) - sum(getattr(b.spent, dim) for b in state.budgets.values())


def last_words(state: ProjectState) -> BudgetBundle:
    """Kept inside the project's budget for what is said at the end: why it failed, answers to the user."""
    total = state.budgets[state.project.root_unit_id].allocated
    return smaller(total.money().scaled(0.05), BudgetBundle(cost_usd=0.25, turns=10, seconds=0))


def for_work(state: ProjectState, dim: str) -> float:
    """What the whole project has left for work: all but the last words."""
    return project_left(state, dim) - getattr(last_words(state), dim)


def gone(state: ProjectState) -> bool:
    """No paid call of the run starts any more, not even for the last words."""
    return project_left(state, "cost_usd") <= 1e-9 or project_left(state, "turns") <= 0


def deadline(state: ProjectState, unit_id: str) -> datetime | None:
    """The unit's wall-clock deadline, on the clock that only runs while the project is Running."""
    return state.deadline_at.get(unit_id)


def exhausted(state: ProjectState, unit_id: str, now: datetime) -> str | None:
    """Why the unit can't start another call, or None. Time is the project's: a unit's own share of it is only a plan."""
    if unit_id not in state.budgets:
        return "the unit has no budget"
    r = own_remaining(state, unit_id)
    if min(r.cost_usd, for_work(state, "cost_usd")) <= 1e-9:
        return "no cost budget left"
    if min(r.turns, for_work(state, "turns")) <= 0:
        return "no turns left"
    d = deadline(state, state.project.root_unit_id)
    if d is not None and state.clock_now(now) >= d:
        return "the deadline has passed"
    return None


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
    r = b.remaining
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


def root_allocation(project_id: str, root_id: str, amount: BudgetBundle, ts: datetime) -> e.BudgetAllocated:
    return e.BudgetAllocated(ts=ts, project_id=project_id, unit_id=root_id, from_unit_id=None, amount=amount,
                             reserve=BudgetBundle.zero())


def charge(project_id: str, unit_id: str, role: Role, *, cost_usd: float, turns: int, duration_ms: int,
           ts: datetime) -> e.BudgetConsumed:
    seconds = math.ceil(max(0, duration_ms) / 1000)
    return e.BudgetConsumed(ts=ts, project_id=project_id, unit_id=unit_id, role=role,
                            amount=BudgetBundle(cost_usd=max(0.0, cost_usd), turns=max(0, turns), seconds=seconds))


def return_leftover(state: ProjectState, unit_id: str, ts: datetime) -> e.BudgetReturned | None:
    parent_id = state.units[unit_id].parent_id
    if parent_id is None:
        return None
    left = own_remaining(state, unit_id).money()
    if is_zero(left):
        return None
    return e.BudgetReturned(ts=ts, project_id=state.project.id, unit_id=unit_id, to_unit_id=parent_id, amount=left)


def rework_draw(state: ProjectState, unit_id: str, reserve_fraction: float, ts: datetime,
                reason: str) -> e.ReserveDrawn | None:
    """Top up a reworking unit from its parent's reserve, if its own leftover is short.

    Rework needs `reserve_fraction` of the unit's contract budget (its fair rework share). Whatever
    the unit's leftover lacks is drawn from the parent's reserve, as far as the reserve goes and isn't spent.
    """
    unit = state.units[unit_id]
    if unit.parent_id is None or unit_id not in state.budgets:
        return None
    contract = state.contracts.get(unit_id)
    base = contract.budget if contract else state.budgets[unit_id].allocated
    need = base.scaled(reserve_fraction)
    short, parent = need - own_remaining(state, unit_id), state.budgets[unit.parent_id]
    amount = smaller(short.money(), smaller(parent.reserve, parent.remaining - parent.own))
    if is_zero(amount):
        return None
    amount += state.budgets[unit_id].overrun.model_copy(update={"seconds": short.seconds})  # the parent paid that already
    return e.ReserveDrawn(ts=ts, project_id=state.project.id, unit_id=unit_id, from_unit_id=unit.parent_id,
                          amount=amount, reason=reason)




def can_give(state: ProjectState, unit_id: str) -> BudgetBundle:
    """The money and turns the units above it don't need, together."""
    return sum((state.budgets[u].available.money() for u in state.ancestors(unit_id)), BudgetBundle.zero())


def lacking(state: ProjectState, unit_id: str, amount: BudgetBundle) -> BudgetBundle:
    """What the project must get so that `amount` reaches the unit and nobody gives what it keeps. The unit at the top
    takes the money in, so what that one is behind with comes on top."""
    short, top = amount.money() - can_give(state, unit_id), [unit_id, *state.ancestors(unit_id)][-1]
    b = state.budgets[top]
    keeps = BudgetBundle.zero() if top == unit_id else b.reserve + b.own
    behind = {d: max(0, getattr(keeps, d) - b.left(d)) for d in ("cost_usd", "turns")}
    return BudgetBundle(seconds=0, **{d: x + behind[d] if (x := getattr(short, d)) > 0 else 0 for d in behind})


def split_top_up(state: ProjectState, unit_id: str, amount: BudgetBundle, ts: datetime, *,
                 agreed: bool = False) -> list[e.BudgetAllocated] | None:
    """`amount` moved to the unit from what its parent doesn't need; what the parent lacks comes from its own parent,
    and so on up the parent links. `agreed`: the parent's S3 said yes, so the rest may come from what the parent keeps.
    None when they can't cover it together."""
    chain = [unit_id, *state.ancestors(unit_id)]
    gives: list[BudgetBundle] = []
    need = amount.money()
    for giver in chain[1:]:
        gives.append(smaller(need, state.budgets[giver].available.money()))
        need = need - gives[-1]
        if is_zero(need):
            break
    if agreed and gives and not is_zero(need):
        kept = smaller(need, state.budgets[chain[1]].remaining.money() - state.budgets[chain[1]].available)
        gives[0] += kept
        need -= kept
    if not is_zero(need):
        return None
    out, passing = [], BudgetBundle.zero()
    for k in range(len(gives), 0, -1):  # the highest giver first, so each unit has what it passes on
        passing = passing + gives[k - 1]
        if k == 1:  # and what the unit overspent, which its parent has already paid
            passing += state.budgets[unit_id].overrun.model_copy(update={"seconds": amount.seconds})
        out.append(e.BudgetAllocated(ts=ts, project_id=state.project.id, unit_id=chain[k - 1],
                                     from_unit_id=chain[k], amount=passing, reserve=BudgetBundle.zero()))
    return out
