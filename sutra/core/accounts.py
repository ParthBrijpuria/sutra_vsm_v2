"""The one fold of budget events into what each unit has.

The projection and `vsm.history.unit_budget` both use it, so a live state, a replay and a driver's view agree.
Money and turns move; time doesn't (see `UnitBudget`). What a unit overspent is `absorbed` by its parent, and by the
parent's own parent when that one has too little. What the unit at the top can't cover either is taken from the units
that still have something, in proportion: they were given money that is gone. So while the project isn't overspent,
what all units have left adds up to its budget minus all spending.
"""

from __future__ import annotations

from collections.abc import Iterable

from sutra.core import events as e
from sutra.core.domain import BudgetBundle, UnitBudget

EPS = 1e-9
MOVES = (e.BudgetPlanned, e.BudgetAllocated, e.BudgetConsumed, e.BudgetReturned, e.ReserveDrawn, e.BudgetToppedUp)


class Accounts:
    def __init__(self) -> None:
        self.budgets: dict[str, UnitBudget] = {}  # parents before their children
        self.parents: dict[str, str] = {}

    @classmethod
    def of(cls, history: Iterable[e.EventBase]) -> Accounts:
        out = cls()
        for ev in history:
            out._move(ev)
        out._settle()
        return out

    def apply(self, ev: e.EventBase) -> None:
        self._move(ev)
        self._settle()

    def _move(self, ev: e.EventBase) -> None:
        if not isinstance(ev, MOVES):
            return
        if isinstance(ev, e.BudgetToppedUp) and ev.unit_id is None:  # the project's: the unit without a parent
            b = next(x for u, x in self.budgets.items() if u not in self.parents)
        else:
            if ev.unit_id is None:
                raise ValueError(f"{ev.type} needs a unit_id")
            first = ev.unit_id not in self.budgets
            giver = self._of(ev.from_unit_id) if getattr(ev, "from_unit_id", None) else None
            b = self._of(ev.unit_id)
        match ev:
            case e.BudgetAllocated():
                b.allocated += ev.amount
                if first:  # later allocations never change it; old logs repeat it there
                    b.reserve = ev.reserve
                if giver is not None:
                    self.parents[ev.unit_id] = ev.from_unit_id
                    giver.delegated += ev.amount
            case e.BudgetPlanned():
                b.own, b.reserve = ev.own, ev.pot
            case e.BudgetConsumed():
                b.spent += ev.amount
                b.own -= ev.amount
            case e.BudgetReturned():
                b.allocated -= ev.amount.money()
                self._of(ev.to_unit_id).delegated -= ev.amount.money()
            case e.ReserveDrawn():
                b.allocated += ev.amount
                giver.delegated += ev.amount
                giver.reserve -= ev.amount
            case e.BudgetToppedUp():
                b.allocated += ev.amount

    def _of(self, uid: str) -> UnitBudget:
        if uid not in self.budgets:
            z = BudgetBundle.zero()
            self.budgets[uid] = UnitBudget(allocated=z, reserve=z, delegated=z, spent=z)
        return self.budgets[uid]

    def _settle(self) -> None:
        taken = {uid: {"cost_usd": 0.0, "turns": 0} for uid in self.budgets}
        for dim in ("cost_usd", "turns"):
            left, over = {}, 0
            for uid in reversed(self.budgets):  # children first
                b = self.budgets[uid]
                left[uid] = (getattr(b.allocated, dim) - getattr(b.delegated, dim) - getattr(b.spent, dim)
                             - taken[uid][dim])
                if left[uid] < -EPS:
                    if uid in self.parents:
                        taken[self.parents[uid]][dim] -= left[uid]
                    elif getattr(b.allocated, dim) > 0:  # else the history starts after its allocation
                        over -= left[uid]
            have = sum(x for x in left.values() if x > 0)
            over, run, given = min(over, have), 0, 0
            if over > 0:
                for uid, x in left.items():
                    if x > 0:  # running totals, so whole turns add up exactly
                        run += x
                        upto = over * run // have if dim == "turns" else over * run / have
                        taken[uid][dim] += upto - given
                        given = upto
        for uid, t in taken.items():
            self.budgets[uid].absorbed = BudgetBundle(cost_usd=max(0.0, t["cost_usd"]), turns=t["turns"], seconds=0)
