"""Small read helpers over the event history in a `UnitView`.

The view carries the whole project history; these helpers answer questions the view's
own fields don't (about a child, or about earlier steps of intake).
"""

from __future__ import annotations

from collections.abc import Iterable

from sutra.core import events as ev
from sutra.core.documents import IntakeQuestions
from sutra.core.domain import BudgetBundle, UnitBudget


def latest(history: Iterable[ev.EventBase], cls: type, unit_id: str | None = None, before_seq: int | None = None):
    found = None
    for e in history:
        if before_seq is not None and e.seq >= before_seq:
            break
        if isinstance(e, cls) and (unit_id is None or e.unit_id == unit_id):
            found = e
    return found


def intake_questions(history: Iterable[ev.EventBase]) -> IntakeQuestions | None:
    e = latest(history, ev.IntakeQuestionsAsked)
    return e.questions if e else None


def unit_budget(history: Iterable[ev.EventBase], unit_id: str) -> UnitBudget:
    """A unit's budget accounting, folded the same way as the engine's projection."""
    z = BudgetBundle.zero()
    allocated, reserve, delegated, spent = z, z, z, z
    for e in history:
        match e:
            case ev.BudgetAllocated() if e.unit_id == unit_id:
                allocated, reserve = allocated + e.amount, e.reserve
            case ev.BudgetAllocated() if e.from_unit_id == unit_id:
                delegated = delegated + e.amount
            case ev.BudgetConsumed() if e.unit_id == unit_id:
                spent = spent + e.amount
            case ev.BudgetReturned() if e.unit_id == unit_id:
                allocated = allocated - e.amount
            case ev.BudgetReturned() if e.to_unit_id == unit_id:
                delegated = delegated - e.amount
            case ev.ReserveDrawn() if e.unit_id == unit_id:
                allocated = allocated + e.amount
            case ev.ReserveDrawn() if e.from_unit_id == unit_id:
                reserve, delegated = reserve - e.amount, delegated + e.amount
            case ev.BudgetToppedUp() if e.unit_id == unit_id:
                allocated = allocated + e.amount
            case _:
                pass
    return UnitBudget(allocated=allocated, reserve=reserve, delegated=delegated, spent=spent)


def has_child_identity(history: Iterable[ev.EventBase], unit_id: str) -> bool:
    return any(isinstance(e, ev.ChildIdentityWritten) and e.unit_id == unit_id for e in history)
