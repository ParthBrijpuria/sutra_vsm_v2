"""What the log says about a worker that reports a limit, and what it still waits for.

One place for the tool that writes the report (`mcp/handlers.py`), the driver that decides it (`vsm/drivers/limits.py`)
and the worker's own driver.
"""

from __future__ import annotations

from collections.abc import Sequence

from sutra.core import events as ev
from sutra.core.accounts import Accounts
from sutra.core.documents import LimitKind, Remedy
from sutra.core.domain import BudgetBundle, Role

REPORT = "your reported limit"
STOPPED = "The work was stopped"  # the reason of a report closed because its unit was stopped
ELSEWHERE = (Remedy.ASK_USER, Remedy.REVIEW_CONTRACT)  # the worker hears the user's answer, or what the review decides
_WAITS = ((ev.LimitReported, ev.LimitDecided, REPORT), (ev.BudgetRequested, ev.BudgetRequestDecided, "your budget request"),
          (ev.SplitProposed, ev.SplitDecided, "your split proposal"))


def waits_for(history: Sequence[ev.EventBase], uid: str) -> str:
    """What this worker asked and nobody has decided yet; "" when nothing."""
    for asked, decided, what in _WAITS:
        last = next((e for e in reversed(history) if e.unit_id == uid and isinstance(e, (asked, decided))), None)
        if isinstance(last, asked):
            return what
    return ""


def untold(history: Sequence[ev.EventBase], uid: str) -> ev.LimitDecided | None:
    """The last decision about this worker's limit, while no turn that ended well has told it (`AgentCallStarted.handles`)."""
    last = next((e for e in reversed(history) if isinstance(e, ev.LimitDecided) and e.unit_id == uid), None)
    if last is None or last.remedy in ELSEWHERE or last.reason == STOPPED:
        return None
    calls = {e.call_id for e in history if isinstance(e, ev.AgentCallStarted) and last.seq in e.handles}
    return None if any(isinstance(e, ev.AgentCallFinished) and e.ok and e.call_id in calls for e in history) else last


def report_of(history: Sequence[ev.EventBase], decided: ev.LimitDecided) -> ev.LimitReported:
    return next(e for e in history if isinstance(e, ev.LimitReported) and e.report_id == decided.report_id)


def refusals(history: Sequence[ev.EventBase], uid: str, kind: LimitKind) -> list[ev.LimitDecided]:
    """A function's "go on" to earlier reports of this kind (not the ones code gave: a repeat, or a stopped unit)."""
    kinds = {e.report_id: e.limit.kind for e in history if isinstance(e, ev.LimitReported) and e.unit_id == uid}
    return [e for e in history if isinstance(e, ev.LimitDecided) and e.remedy == Remedy.GO_ON and e.decided_by != "sutra"
            and kinds.get(e.report_id) == kind]


def is_new(e: ev.EventBase, uid: str) -> bool:
    """Whether this gives a worker's refused question a new ground: a check, a submission, a contract, more budget, or
    the user's own words."""
    match e:
        case ev.AuditCompleted(repeated=False, result=r):
            return r.unit_id == uid
        case ev.ContractSigned(contract=c):
            return c.unit_id == uid
        case ev.DeliverableSubmitted() | ev.BudgetAllocated() | ev.UnitReleased(by="note"):
            return e.unit_id == uid
        case ev.BudgetToppedUp():
            return e.unit_id in (uid, None)
        case ev.ApprovalResolved(note=note) if note.strip() and e.choice != ev.CLOSED:
            return e.unit_id == uid
    return False


def repeats(history: Sequence[ev.EventBase], report: ev.LimitReported) -> bool:
    """The same kind was last answered "go on", and nothing the log can show `is_new` since."""
    uid = report.unit_id
    kinds = {e.report_id: e.limit.kind for e in history if isinstance(e, ev.LimitReported) and e.unit_id == uid}
    last = next((e for e in reversed(history) if isinstance(e, ev.LimitDecided) and e.decided_by != "sutra"
                 and kinds.get(e.report_id) == report.limit.kind), None)
    return last is not None and last.remedy == Remedy.GO_ON and not any(is_new(e, uid) for e in history if e.seq > last.seq)


def facts(history: Sequence[ev.EventBase], uid: str, kind: LimitKind, files: int) -> ev.LimitFacts:
    """What the log shows of the worker so far. The turn it reports from isn't in it yet, except its tool calls."""
    context = window = turns = failed = 0
    fresh = {e.seq for e in history if isinstance(e, ev.LimitDecided) and e.unit_id == uid and e.remedy == Remedy.FRESH_WORKER}
    last_two: list[set[str]] = []  # what failed in each check
    expected = None
    for e in history:
        match e:
            case ev.LimitDecided() if e.seq in fresh:
                context = 0  # another session: it starts empty
            case ev.AgentCallFinished(role=Role.LEAF) if e.unit_id == uid:
                context, window = max(context, e.context_tokens or 0), e.context_window or window
                turns += e.turns
            case ev.EstimateRecorded() if e.unit_id == uid:
                expected = e.estimate.expected
            case ev.AuditCompleted(repeated=False, result=r) if r.unit_id == uid:
                failed = 0 if r.passed else failed + 1
                last_two = [*last_two[-1:], {x.criterion_id for x in r.results if not x.passed}]
    budget = Accounts.of(history).budgets.get(uid)
    return ev.LimitFacts(
        context_used=context, context_window=window, turns=turns, spent=budget.spent if budget else BudgetBundle.zero(),
        expected=expected, failed_checks=failed, files=files, refused_before=len(refusals(history, uid, kind)),
        same_failure=sorted(set.intersection(*last_two)) if len(last_two) == 2 else [])


__all__ = ["ELSEWHERE", "REPORT", "STOPPED", "facts", "is_new", "refusals", "repeats", "report_of", "untold", "waits_for"]
