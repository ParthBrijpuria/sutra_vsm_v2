"""No algedonic signal that repeats what the human just decided (`sutra.vsm.signals.redundant_signal`)."""

from datetime import timedelta

from sutra.core import events as ev
from sutra.core.documents import AuditResult, CriterionResult
from sutra.core.domain import UnitKind
from sutra.core.events import AlgedonicTrigger, ApprovalKind
from sutra.vsm.signals import DECIDED_WINDOW, redundant_signal

from vsm_helpers import FIXED_TS, History, budget, unit

RAF = AlgedonicTrigger.REPEATED_AUDIT_FAILURE
ROOT = unit("u-root", title="Root", kind=UnitKind.VIABLE)
FE = unit("u-fe", parent="u-root", depth=1, title="Frontend")


def org(reviews_done: int = 2) -> History:
    h = History()
    h.unit(ROOT, kind=UnitKind.VIABLE)
    h.unit(FE)
    h.add(ev.BudgetAllocated, "u-fe", amount=budget(2, 100, 1000), reserve=budget(0.3, 15, 150), from_unit_id="u-root")
    for i in range(reviews_done):  # the parent's reviews are used up unless a test says otherwise
        h.add(ev.ContractReviewed, "u-fe", parent_unit_id="u-root", request_seq=1, decision="guide")
    return h


def failed(*ids):
    return AuditResult(unit_id="u-fe", level="unit", passed=False, summary="failed",
                       results=[CriterionResult(criterion_id=i, passed=False, evidence="no") for i in ids])


def signal(h: History, sid="sig-1", trigger=RAF, decided_at=None, approved=True):
    h.add(ev.AlgedonicSignalRaised, "u-fe", signal_id=sid, trigger=trigger, detail="keeps failing")
    h.add(ev.ApprovalRequested, "u-fe", approval_id=f"ap-{sid}", kind=ApprovalKind.SIGNAL, title="t", detail="d",
          signal_id=sid)
    if decided_at is not None:
        e = h.add(ev.ApprovalResolved, None, approval_id=f"ap-{sid}", approved=approved, choice="continue")
        h.events[-1] = e.model_copy(update={"ts": decided_at})


def test_a_pending_signal_is_not_raised_again():
    h = org()
    signal(h)
    assert "already waiting" in redundant_signal(h.events, "u-fe", RAF, FIXED_TS)
    # another trigger or unit is unaffected
    assert redundant_signal(h.events, "u-fe", AlgedonicTrigger.POLICY_VIOLATION, FIXED_TS) is None


def test_a_recent_decision_holds_unless_a_new_criterion_fails():
    h = org()
    h.add(ev.AuditCompleted, "u-fe", result=failed("fe-a3"))
    signal(h, decided_at=FIXED_TS)
    h.add(ev.AuditCompleted, "u-fe", result=failed("fe-a3"))  # the same failure again
    why = redundant_signal(h.events, "u-fe", RAF, FIXED_TS + timedelta(minutes=4))
    assert "decided a repeated_audit_failure signal for this unit 4 min ago" in why
    # after the window it may go to the human again
    assert redundant_signal(h.events, "u-fe", RAF, FIXED_TS + DECIDED_WINDOW + timedelta(seconds=1)) is None
    # a criterion that wasn't failing before the decision is a material change
    h.add(ev.AuditCompleted, "u-fe", result=failed("fe-a3", "fe-a1"))
    assert redundant_signal(h.events, "u-fe", RAF, FIXED_TS + timedelta(minutes=4)) is None


def test_under_five_percent_of_the_budget_left_always_goes_through():
    h = org()
    signal(h, decided_at=FIXED_TS)
    assert redundant_signal(h.events, "u-fe", RAF, FIXED_TS + timedelta(minutes=1)) is not None
    h.add(ev.BudgetConsumed, "u-fe", role="leaf", amount=budget(1.95, 1, 1))
    assert redundant_signal(h.events, "u-fe", RAF, FIXED_TS + timedelta(minutes=1)) is None


def test_repeated_audit_failures_go_to_the_parent_while_its_reviews_last():
    h = org(reviews_done=0)
    h.add(ev.AuditCompleted, "u-fe", result=failed("fe-a3"))
    why = redundant_signal(h.events, "u-fe", RAF, FIXED_TS)
    assert "parent first" in why and "blocked" in why
    h.add(ev.ContractReviewed, "u-fe", parent_unit_id="u-root", request_seq=1, decision="guide")
    assert redundant_signal(h.events, "u-fe", RAF, FIXED_TS) is not None  # one review left
    h.add(ev.ContractReviewed, "u-fe", parent_unit_id="u-root", request_seq=1, decision="guide")
    assert redundant_signal(h.events, "u-fe", RAF, FIXED_TS) is None  # reviews used up: the human
    # the root has no parent to go to
    hr = History()
    hr.unit(unit("u-root", title="Root"))
    assert redundant_signal(hr.events, "u-root", RAF, FIXED_TS) is None


def test_low_budget_is_sutras_own_business():
    assert "moves budget to you" in redundant_signal(org().events, "u-fe", AlgedonicTrigger.LOW_BUDGET, FIXED_TS)
