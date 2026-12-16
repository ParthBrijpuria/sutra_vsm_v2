"""The parent renegotiates a criterion its operational unit can't meet (orchestrator, after the real s2 run).

In the s2 run a frontend leaf had a criterion that needed a live browser run against the backend: no
frontend can check that alone. Its audit failed nine times on unchanged files, each time a human was
asked, answered "continue" with no note, and the same thing ran again. The fix is the 3-4 homeostat one
level up: the unit's parent S3, which signed the contract, reviews it before any human is asked.

A review is requested (`ProgressReported` "Contract review requested: [criterion] why" on the unit) when:
- the unit's audit failed the same criterion twice in a row (ReworkDriver), including a resubmission of
  byte-identical files, which Sutra fails again without another audit (AuditDriver's waste guard);
- the leaf reports it is blocked, or ended LEAF_CONTINUES turns without submitting (stall.py);
- a human answered the unit's escalation "continue" with an empty note: "parent, decide".

`ContractReviewDriver` runs on the parent's S3 with one turn, `review_criterion`, and one of:
- revise: the unit's criterion is rewritten (or waived) and its contract re-signed (ContractSigned); the
  joint check moves into the parent's own criteria (the parent's ContractSigned). The unit's last
  submission goes back to its S3* under the new contract (or, if it never submitted, it gets a rework);
- guide: concrete guidance reaches the unit as a rework (ReworkRouted from the parent);
- escalate: a human is asked (the stuck escalation, so their note comes back as a guidance turn).
Each decision is recorded as `ProgressReported` "Contract reviewed by the parent: [decision] reason".
After MAX_REVIEWS reviews of one unit, or at the root (no parent), the human is asked directly.
"""

from __future__ import annotations

import re

from sutra.core import events as ev
from sutra.core.documents import AcceptanceCriterion
from sutra.core.domain import ProjectStatus, Role, UnitState
from sutra.core.views import UnitRunner, UnitView
from sutra.vsm import render
from sutra.vsm.decisions import CriterionReview, ReviewDecision
from sutra.vsm.drivers.base import BaseDriver
from sutra.vsm.drivers.escalation import escalate, is_marker
from sutra.vsm.history import Tree

REQUEST_PREFIX = "Contract review requested: "
DONE_PREFIX = "Contract reviewed by the parent: "
MAX_REVIEWS = 2
_REQUEST = re.compile(re.escape(REQUEST_PREFIX) + r"\[([^\]]*)\] (.*)", re.S)


def is_request(event) -> bool:
    return isinstance(event, ev.ProgressReported) and event.text.startswith(REQUEST_PREFIX)


def _done(e, unit_id: str) -> bool:
    return isinstance(e, ev.ProgressReported) and e.unit_id == unit_id and e.text.startswith(DONE_PREFIX)


def reviews_of(history, unit_id: str) -> int:
    return sum(1 for e in history if _done(e, unit_id))


def review_pending(history, unit_id: str) -> bool:
    asked = max((e.seq for e in history if is_request(e) and e.unit_id == unit_id), default=0)
    answered = max((e.seq for e in history if _done(e, unit_id)), default=0)
    return asked > answered


def repeated_criterion(history, unit_id: str) -> str | None:
    """The criterion the unit's last two audits both failed, counted since its contract was last signed or
    reviewed; None otherwise."""
    since = max((e.seq for e in history if (isinstance(e, ev.ContractSigned) and e.contract.unit_id == unit_id)
                 or _done(e, unit_id)), default=0)
    audits = [e.result for e in history if isinstance(e, ev.AuditCompleted) and e.result.unit_id == unit_id
              and e.seq > since]
    if len(audits) < 2 or audits[-1].passed or audits[-2].passed:
        return None
    before = {r.criterion_id for r in audits[-2].results if not r.passed}
    return next((r.criterion_id for r in audits[-1].results if not r.passed and r.criterion_id in before), None)


def request_review(driver: BaseDriver, view: UnitView, why: str, criterion_id: str = "") -> list:
    """Ask the unit's parent S3 to review its contract (`view` is the unit's). At the root, or after
    MAX_REVIEWS reviews, a human is asked instead."""
    me = view.unit.id
    if view.parent_id is None:
        return escalate(driver, view, why)
    n = reviews_of(view.history, me)
    if n >= MAX_REVIEWS:
        return escalate(driver, view, f"{why}\n\nIts parent has already reviewed its contract {n} times. Say in "
                                      "the note exactly what it should do (or change), or stop this unit.")
    if review_pending(view.history, me):
        return []
    return [ev.ProgressReported(**driver.base(view, me), text=f"{REQUEST_PREFIX}[{criterion_id}] {why}")]


def _unique(cid: str, taken: set[str]) -> str:
    out, n = cid or "criterion", 1
    while out in taken:
        n += 1
        out = f"{cid}-{n}"
    return out


class ContractReviewDriver(BaseDriver):
    role = Role.S3
    trigger_types = ("progress_reported",)

    def target_unit(self, event, state) -> str | None:
        if not is_request(event):
            return None
        unit = state.units.get(event.unit_id)
        return unit.parent_id if unit else None

    async def handle(self, event, view: UnitView, runner: UnitRunner) -> list:
        if view.project.status != ProjectStatus.RUNNING or not is_request(event):
            return []
        child = event.unit_id
        kids = {c.id: c for c in view.children}
        contract = view.child_contracts.get(child)
        if child not in kids or contract is None or not review_pending(view.history, child):
            return []
        m = _REQUEST.match(event.text)
        criterion_id, problem = (m.group(1), m.group(2)) if m else ("", event.text)
        ids = [c.id for c in contract.acceptance]
        last_audit = next((e.result for e in reversed(view.history) if isinstance(e, ev.AuditCompleted)
                           and e.result.unit_id == child and not e.result.passed), None)
        audit_text = "(none)" if last_audit is None else last_audit.summary + "".join(
            f"\n- [{r.criterion_id}] {r.evidence}" for r in last_audit.results if not r.passed)
        words = next((e.text for e in reversed(view.history) if is_marker(e) and e.unit_id == child), "(none)")
        n = reviews_of(view.history, child)

        def check(r: CriterionReview) -> list[str]:
            problems = []
            if r.decision == ReviewDecision.REVISE:
                if r.criterion_id not in ids:
                    problems.append(f"criterion_id must be one of the unit's criteria: {ids}")
                elif r.revised_criterion is None and len(ids) == 1:
                    problems.append("the unit's only criterion can't be waived; rewrite it instead")
            elif r.decision == ReviewDecision.GUIDE and not r.guidance.strip():
                problems.append("guide needs concrete guidance for the unit")
            if not r.reason.strip():
                problems.append("give a reason")
            return problems

        review = await self.decide(
            runner, view, "review_criterion", CriterionReview, purpose="contract review", check=check,
            child=f"{kids[child].title} [{child}]", child_contract=render.contract(contract),
            criterion=criterion_id or "(not named: decide from the problem)", problem=problem, audit=audit_text,
            words=words, contract=render.contract(view.contract), reviews_left=MAX_REVIEWS - n - 1)
        return self.apply(view, child, kids[child].title, contract, review)

    def apply(self, view: UnitView, child: str, title: str, contract, review: CriterionReview) -> list:
        me = view.unit.id
        base = self.base
        out: list = [ev.ProgressReported(**base(view, child),
                                         text=f"{DONE_PREFIX}[{review.decision.value}] {review.reason}")]
        if review.decision == ReviewDecision.ESCALATE:
            return out + escalate(self, view, "Its parent's S3 reviewed its contract and asks you to decide: "
                                              f"{review.guidance or review.reason}", unit_id=child, title=title)
        if review.decision == ReviewDecision.GUIDE:
            return out + self._rework(view, child, f"Your parent's S3 reviewed your contract; the criteria stand. "
                                                   f"Guidance: {review.guidance}")
        # revise: rewrite or waive the unit's criterion; the joint check moves up to this unit's criteria
        cid = review.criterion_id
        acceptance: list[AcceptanceCriterion] = []
        for c in contract.acceptance:
            if c.id != cid:
                acceptance.append(c)
            elif review.revised_criterion is not None:
                acceptance.append(review.revised_criterion.model_copy(
                    update={"id": review.revised_criterion.id or cid}))
        rev = sum(1 for e in view.history if isinstance(e, ev.ContractSigned) and e.contract.unit_id == child)
        what = "rewritten" if review.revised_criterion is not None else "waived"
        note = f"Criterion {cid} {what} by the parent's S3: {review.reason}"
        out.append(ev.ContractSigned(**base(view, child), contract=contract.model_copy(update={
            "id": f"{contract.id.split('~')[0]}~r{rev}", "acceptance": acceptance,
            "notes": (contract.notes + "\n" + note).strip()})))
        if review.parent_criterion is not None and view.contract is not None:
            taken = {c.id for c in view.contract.acceptance}
            pc = review.parent_criterion.model_copy(update={"id": _unique(review.parent_criterion.id, taken)})
            out.append(ev.ContractSigned(**base(view, me), contract=view.contract.model_copy(update={
                "acceptance": [*view.contract.acceptance, pc],
                "notes": (view.contract.notes + f"\nAdded {pc.id} for {child}'s {cid}: {review.reason}").strip()})))
        last = next((e for e in reversed(view.history) if isinstance(e, ev.DeliverableSubmitted)
                     and e.unit_id == child), None)
        if last is not None:  # audit what it already submitted under the new contract
            out.append(ev.DeliverableSubmitted(**base(view, child), summary=last.summary, paths=list(last.paths)))
        else:
            out += self._rework(view, child, f"Your contract changed: {note}. Finish the work and submit it.")
        return out

    def _rework(self, view: UnitView, child: str, reason: str) -> list:
        out: list = [ev.ReworkRouted(**self.base(view, view.unit.id), from_unit_id=view.unit.id, to_unit_id=child,
                                     reason=reason)]
        u = Tree.from_history(view.history).units.get(child)
        if u is not None and u.state != UnitState.WORKING:
            out.append(ev.UnitStateChanged(**self.base(view, child), state=UnitState.WORKING,
                                           reason=f"Contract review: {reason[:120]}"))
        return out


__all__ = ["ContractReviewDriver", "MAX_REVIEWS", "REQUEST_PREFIX", "DONE_PREFIX", "is_request", "repeated_criterion",
           "request_review", "review_pending", "reviews_of"]
