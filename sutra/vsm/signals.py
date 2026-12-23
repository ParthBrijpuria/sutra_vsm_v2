"""When an algedonic signal would only repeat what the human already decided (orchestrator, after the real
s2 run: repeated_audit_failure fired three times for the frontend, twice through raise_signal and once from
the engine's detector, each answered "continue").

`redundant_signal(events, unit_id, trigger, now)` says why a new signal for (unit, trigger) should not go to
the human, or None when it should. Runtime's raise_signal handler calls it before it appends anything (as
check_manifest calls `read_manifest`); the engine's own detector may use it too. A signal is redundant when:

- it is low_budget: Sutra handles budget itself (`orchestrator/funding.py`);
- one for the same (unit, trigger) is still waiting for the human;
- the human decided one in the last DECIDED_WINDOW, and nothing changed materially since: no new failing
  criterion (for repeated_audit_failure) and the unit's budget is not below LOW_BUDGET;
- it is repeated_audit_failure from a unit with a parent whose contract reviews aren't used up: the parent's
  S3 renegotiates first (`drivers/review.py`), and the leaf should report status "blocked" instead.
A unit below LOW_BUDGET of its budget is never held back.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime, timedelta

from sutra.core import events as ev
from sutra.core.events import AlgedonicTrigger, ApprovalKind
from sutra.vsm.drivers.review import MAX_REVIEWS, review_pending, reviews_of
from sutra.vsm.history import unit_budget

DECIDED_WINDOW = timedelta(minutes=10)
LOW_BUDGET = 0.05  # below this share of its budget left, a unit's signal always goes through


def budget_left(events: list, unit_id: str) -> float | None:
    """The unit's share of its allocated cost budget not yet spent or carved out (None without a budget)."""
    b = unit_budget(events, unit_id)
    if b.allocated.cost_usd <= 0:
        return None
    return max(0.0, b.allocated.cost_usd - b.spent.cost_usd - b.delegated.cost_usd) / b.allocated.cost_usd


def _failed(result) -> set[str]:
    return {r.criterion_id for r in result.results if not r.passed}


def redundant_signal(events: Iterable, unit_id: str | None, trigger: AlgedonicTrigger | str,
                     now: datetime) -> str | None:
    events = list(events)
    trigger = AlgedonicTrigger(trigger)
    if trigger == AlgedonicTrigger.LOW_BUDGET:
        return ("Sutra moves budget to you when you run low, and asks the human itself when the whole project runs out; "
                "go on with your work")
    left = budget_left(events, unit_id) if unit_id else None
    if left is not None and left < LOW_BUDGET:
        return None  # nearly out of money: always worth the human's attention

    signal_ids = {e.signal_id for e in events if isinstance(e, ev.AlgedonicSignalRaised)
                  and e.unit_id == unit_id and e.trigger == trigger}
    approvals = {e.approval_id for e in events if isinstance(e, ev.ApprovalRequested)
                 and e.kind == ApprovalKind.SIGNAL and e.signal_id in signal_ids}
    resolved = {e.approval_id: e for e in events if isinstance(e, ev.ApprovalResolved) and e.approval_id in approvals}
    if approvals - resolved.keys():
        return (f"a {trigger.value} signal for this unit is already waiting for the human's decision; don't raise "
                "it again")

    audit_failure = trigger == AlgedonicTrigger.REPEATED_AUDIT_FAILURE
    decided = max(resolved.values(), key=lambda e: e.seq, default=None)
    if decided is not None and now - decided.ts < DECIDED_WINDOW:
        new = set()
        if audit_failure:
            audits = [e for e in events if isinstance(e, ev.AuditCompleted) and e.result.unit_id == unit_id]
            before = next((_failed(e.result) for e in reversed(audits) if e.seq < decided.seq), set())
            after = set().union(*(_failed(e.result) for e in audits if e.seq > decided.seq))
            new = after - before
        if not new:
            minutes = max(1, int((now - decided.ts).total_seconds() // 60))
            return (f"the human decided a {trigger.value} signal for this unit {minutes} min ago and nothing changed "
                    "materially since (no new failing criterion, budget not below 5%); continue as they decided")

    if audit_failure and unit_id is not None:
        parent = next((e.parent_id for e in events if isinstance(e, ev.UnitCreated) and e.unit_id == unit_id), None)
        if parent is not None and (review_pending(events, unit_id) or reviews_of(events, unit_id) < MAX_REVIEWS):
            return ("repeated audit failures go to the unit's parent first, which reviews its contract (it can "
                    "revise a criterion the unit can't check, or guide it); report status \"blocked\" with what "
                    "stops you instead of raising a signal")
    return None


__all__ = ["DECIDED_WINDOW", "LOW_BUDGET", "budget_left", "redundant_signal"]
