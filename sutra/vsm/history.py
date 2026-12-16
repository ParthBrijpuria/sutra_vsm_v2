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


# ---------------------------------------------------------------- the organisation tree, folded from events
from dataclasses import dataclass, field  # noqa: E402

from sutra.core.domain import CheckLevel, UnitKind, UnitState  # noqa: E402


@dataclass
class UnitRecord:
    id: str
    parent_id: str | None
    title: str
    depth: int
    path: str
    kind: UnitKind = UnitKind.LEAF
    state: UnitState = UnitState.WORKING
    checks: dict[CheckLevel, bool] = field(default_factory=dict)
    goal: str = ""
    last_delivered_seq: int = 0
    last_submitted_seq: int = 0
    last_working_seq: int = 0


@dataclass
class Tree:
    units: dict[str, UnitRecord] = field(default_factory=dict)
    root_id: str | None = None

    @classmethod
    def from_history(cls, history: Iterable[ev.EventBase]) -> Tree:
        t = cls()
        for e in history:
            t.apply(e)
        return t

    def apply(self, e: ev.EventBase) -> None:
        u = self.units.get(e.unit_id) if e.unit_id else None
        match e:
            case ev.UnitCreated():
                self.units[e.unit_id] = UnitRecord(e.unit_id, e.parent_id, e.title, e.depth, e.path)
                if e.parent_id is None:
                    self.root_id = e.unit_id
            case ev.UnitKindChanged() if u:
                u.kind = e.kind
            case ev.ContractSigned() if u:
                u.goal = e.contract.goal
            case ev.UnitStateChanged() if u:
                u.state = e.state
                if e.state == UnitState.WORKING:
                    u.checks = {}
                    u.last_working_seq = e.seq
                elif e.state == UnitState.DELIVERED:
                    u.last_delivered_seq = e.seq
            case ev.CheckRecorded() if u:
                u.checks[e.level] = e.passed
            case ev.DeliverableSubmitted() if u:
                u.last_submitted_seq = e.seq
            case _:
                pass

    def children(self, unit_id: str) -> list[UnitRecord]:
        return [u for u in self.units.values() if u.parent_id == unit_id]

    def descendants(self, unit_id: str) -> list[UnitRecord]:
        out: list[UnitRecord] = []
        stack = [unit_id]
        while stack:
            for c in self.children(stack.pop()):
                out.append(c)
                stack.append(c.id)
        return out

    def ancestry(self, unit_id: str) -> list[str]:
        """unit_id first, root last."""
        out = []
        cur: str | None = unit_id
        while cur is not None and cur in self.units:
            out.append(cur)
            cur = self.units[cur].parent_id
        return out
