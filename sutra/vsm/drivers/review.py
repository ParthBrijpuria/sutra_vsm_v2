"""The parent renegotiates a criterion its operational unit can't meet (orchestrator, after the real s2 run).

In the s2 run a frontend leaf had a criterion that needed a live browser run against the backend: no
frontend can check that alone. Its audit failed nine times on unchanged files, each time a human was
asked, answered "continue" with no note, and the same thing ran again. The fix is the 3-4 homeostat one
level up: the unit's parent S3, which signed the contract, reviews it before any human is asked.

A review is requested (`ContractReviewRequested` on the unit, with its trigger) when:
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
Each decision is recorded as `ContractReviewed` (a revise is followed by the ContractSigned events).
After MAX_REVIEWS reviews of one unit, or at the root (no parent), the human is asked directly.
"""

from __future__ import annotations

import re
from typing import Literal

from sutra.core import events as ev
from sutra.core.documents import AcceptanceCriterion
from sutra.core.domain import ProjectStatus, Role, UnitState
from sutra.core.views import UnitRunner, UnitView
from sutra.vsm import render
from sutra.vsm.decisions import CriterionReview, ReviewDecision
from sutra.vsm.drivers.base import BaseDriver
from sutra.vsm.drivers.escalation import escalate, is_marker
from sutra.vsm.facts import sutra_facts
from sutra.vsm.history import Tree
from sutra.vsm.rubric import process_criteria, titled

MAX_REVIEWS = 2
# An auditor that "could not verify" a criterion because it can't see the evidence (real s3 run 2: a criterion about
# a propose_split call; the guidance "make the files match" looped twice). Guidance can't fix that, a revision can.
_UNVERIFIABLE = re.compile(
    r"\b(?:could ?n[o']t|can ?n[o']t|cannot|unable to|no way to|not able to)\s+(?:be\s+)?(?:verif\w*|confirm\w*|check\w*|see)\b"
    r"|\bnot (?:visible|readable|verifiable|checkable)\b|\boff-limits\b|\bno (?:tool )?record\b"
    r"|\brelayed claim\b|\bnot evidence\b",
    re.I)


_FILE = re.compile(r"(?<![\w/.-])(?:[\w.-]+/)*([\w-]+(?:\.[\w-]+)*\.[a-z][a-z0-9]{0,4})\b", re.I)
_CODE = re.compile(r"`([^`\s]{4,})`")
# The reason of a review requested because the unit's own audit failed what its parent's rework asked for.
REWORK_CONFLICT = "Its own audit failed what its parent's rework asked for"


def _tokens(text: str) -> set[str]:
    """Distinctive things a rework asks for: file names and `code`."""
    return {m.group(1).lower() for m in _FILE.finditer(text)} | {m.group(1).lower() for m in _CODE.finditer(text)}


def rework_conflict(history, audit: ev.AuditCompleted) -> tuple[str, ev.ReworkRouted] | None:
    """The criterion of a unit's failed `audit` that fails only because of the change its parent's latest
    rework asked for, and that rework; None otherwise (real s4 rerun s34d: the root asked for a link to about.html,
    the menu unit's own m3 forbade "links to external files", and the leaf removed the link twice).

    A conflict, on the first audit after the parent's rework: the criterion passed in the unit's last audit before
    that rework, fails now, and its evidence names something the rework asked for (a file or `code`) that neither
    the criterion nor the unit's own files mention. Sending it back to the leaf would only undo the parent's request,
    so the parent's S3 reviews the criterion at once."""
    result, unit_id = audit.result, audit.result.unit_id
    if result.passed:
        return None
    asked = next((e for e in reversed(history) if isinstance(e, ev.ReworkRouted) and e.to_unit_id == unit_id
                  and e.from_unit_id != unit_id), None)
    if asked is None:
        return None
    audits = [e for e in history if isinstance(e, ev.AuditCompleted) and e.result.unit_id == unit_id]
    if asked.seq > audit.seq or any(asked.seq < e.seq < audit.seq for e in audits):
        return None  # not the first audit since the rework
    before = next((e.result for e in reversed(audits) if e.seq < asked.seq), None)
    if before is None:
        return None
    passed_before = {r.criterion_id for r in before.results if r.passed}
    own = {f.rsplit("/", 1)[-1].lower() for e in history if isinstance(e, ev.DeliverableSubmitted)
           and e.unit_id == unit_id for f in e.paths}
    contract = next((e.contract for e in reversed(history) if isinstance(e, ev.ContractSigned)
                     and e.contract.unit_id == unit_id), None)
    if contract is not None:
        own |= _tokens(contract.goal)
    wanted = _tokens(asked.reason) - own
    criteria = {c.id: f"{c.description} {c.check}".lower() for c in (contract.acceptance if contract else [])}
    for r in result.results:
        if r.passed or r.criterion_id not in passed_before:
            continue
        evidence = r.evidence.lower()
        if any(t in evidence and t not in criteria.get(r.criterion_id, "") for t in wanted):
            return r.criterion_id, asked
    return None


def unverifiable(audit, criterion_id: str = "") -> list[str]:
    """Failed criteria of `audit` (one with `criterion_id` if given) whose evidence says the auditor couldn't see it."""
    if audit is None:
        return []
    return [r.criterion_id for r in audit.results if not r.passed and (not criterion_id or r.criterion_id == criterion_id)
            and (r.status == "unverified" or _UNVERIFIABLE.search(r.evidence))]
Trigger = Literal["repeated_failure", "leaf_blocked", "continues_exhausted", "empty_note"]


def is_request(event) -> bool:
    return isinstance(event, ev.ContractReviewRequested)


def _done(e, unit_id: str) -> bool:
    return isinstance(e, ev.ContractReviewed) and e.unit_id == unit_id


def reviews_of(history, unit_id: str) -> int:
    return sum(1 for e in history if _done(e, unit_id))


def review_pending(history, unit_id: str) -> bool:
    asked = max((e.seq for e in history if is_request(e) and e.unit_id == unit_id), default=0)
    # a stop ends it as well: nobody reviews a stopped unit, and what comes after it is a new request
    answered = max((e.seq for e in history if _done(e, unit_id)
                    or isinstance(e, ev.ProjectCancelled) and e.unit_id in (None, unit_id)), default=0)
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


def request_review(driver: BaseDriver, view: UnitView, why: str, trigger: Trigger, criterion_id: str = "") -> list:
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
    return [ev.ContractReviewRequested(**driver.base(view, me), parent_unit_id=view.parent_id,
                                       criterion_id=criterion_id, trigger=trigger, reason=why)]


def _unique(cid: str, taken: set[str]) -> str:
    out, n = cid or "criterion", 1
    while out in taken:
        n += 1
        out = f"{cid}-{n}"
    return out


def revised_contract(contract, review: CriterionReview, history, *, by: str):
    """The contract with the review's criterion rewritten (or waived), under a new id; and a note saying so."""
    cid = review.criterion_id
    acceptance: list[AcceptanceCriterion] = []
    for c in contract.acceptance:
        if c.id != cid:
            acceptance.append(c)
        elif review.revised_criterion is not None:
            # the same id and serves: criteria above and below it stay linked to it
            acceptance.extend(titled([review.revised_criterion.model_copy(update={"id": cid, "serves": c.serves})]))
    rev = sum(1 for e in history if isinstance(e, ev.ContractSigned) and e.contract.unit_id == contract.unit_id)
    what = "rewritten" if review.revised_criterion is not None else "waived"
    note = f"Criterion {cid} {what} by {by}: {review.reason}"
    return contract.model_copy(update={"id": f"{contract.id.split('~')[0]}~r{rev}", "acceptance": acceptance,
                                       "notes": (contract.notes + "\n" + note).strip()}), note


class ContractReviewDriver(BaseDriver):
    role = Role.S3
    trigger_types = ("contract_review_requested",)

    def target_unit(self, event, state) -> str | None:
        return event.parent_unit_id if is_request(event) else None

    async def handle(self, event, view: UnitView, runner: UnitRunner) -> list:
        if view.project.status != ProjectStatus.RUNNING or not is_request(event):
            return []
        child = event.unit_id
        kids = {c.id: c for c in view.children}
        contract = view.child_contracts.get(child)
        if (child not in kids or contract is None or not review_pending(view.history, child)
                or Tree.from_history(view.history).units[child].stopped):  # by the user: nothing more goes to it
            return []
        criterion_id, problem = event.criterion_id, event.reason
        ids = [c.id for c in contract.acceptance]
        last_audit = next((e.result for e in reversed(view.history) if isinstance(e, ev.AuditCompleted)
                           and e.result.unit_id == child and not e.result.passed), None)
        audit_text = "(none)" if last_audit is None else last_audit.summary + "".join(
            f"\n- [{r.criterion_id}] {r.evidence}" for r in last_audit.results if not r.passed)
        words = next((e.text for e in reversed(view.history) if is_marker(e) and e.unit_id == child), "(none)")
        n = reviews_of(view.history, child)
        # criteria no guidance can fix: the auditor couldn't see the evidence, or the criterion is a Sutra action
        blind = unverifiable(last_audit, criterion_id) + [
            c.id for c in contract.acceptance if (not criterion_id or c.id == criterion_id)
            and process_criteria(child, [c])]
        blind = sorted(set(blind))
        # its own criterion fails what this unit's rework asked for: guidance would send it round again
        contested = problem.startswith(REWORK_CONFLICT)

        def advise(r: CriterionReview) -> list[str]:
            if blind and r.decision == ReviewDecision.GUIDE:
                return [f"{', '.join(blind)} can't be verified by the auditor (the evidence isn't in the unit's files, "
                        "or it is a Sutra action); guidance can't change that. Answer revise: rewrite it as an outcome "
                        "checkable in the unit's files, or waive it"]
            if contested and r.decision == ReviewDecision.GUIDE:
                return [f"the unit's own auditor failed {criterion_id or 'its criterion'} because of the change your "
                        "rework asked for; guidance leaves that criterion in force, so its auditor would fail the change "
                        "again and the unit would undo it. Answer revise: rewrite the criterion so it allows (and, where "
                        "your own criteria need it, requires) what you asked for, or waive it"]
            return []

        def check(r: CriterionReview) -> list[str]:
            problems = []
            if r.decision == ReviewDecision.REVISE:
                if r.criterion_id not in ids:
                    problems.append(f"criterion_id must be one of the unit's criteria: {ids}")
                elif r.revised_criterion is None and len(ids) == 1:
                    problems.append("the unit's only criterion can't be waived; rewrite it instead")
                if r.revised_criterion is not None:
                    problems += process_criteria("revised_criterion", [r.revised_criterion])
            elif r.decision == ReviewDecision.GUIDE and not r.guidance.strip():
                problems.append("guide needs concrete guidance for the unit")
            if not r.reason.strip():
                problems.append("give a reason")
            return problems

        review = await self.decide(
            runner, view, "review_criterion", CriterionReview, purpose="contract review", check=check, advise=advise,
            about_unit=child,
            child=f"{kids[child].title} [{child}]", child_contract=render.contract(contract),
            criterion=criterion_id or "(not named: decide from the problem)", problem=problem, audit=audit_text,
            words=words, contract=render.contract(view.contract), reviews_left=MAX_REVIEWS - n - 1,
            sutra_facts=sutra_facts(view.history, child))
        if blind and review.decision == ReviewDecision.GUIDE:  # kept guide after the advice: a human decides
            review = review.model_copy(update={
                "decision": ReviewDecision.ESCALATE,
                "guidance": f"{', '.join(blind)} can't be verified by the unit's auditor, and the parent's S3 would only "
                            f"give guidance ({review.guidance}). Decide whether to waive or rewrite it."})
        elif contested and review.decision == ReviewDecision.GUIDE:
            review = review.model_copy(update={
                "decision": ReviewDecision.ESCALATE,
                "guidance": f"The unit's criterion {criterion_id} forbids what its parent's rework asked for, and the "
                            f"parent's S3 would only give guidance ({review.guidance}). Decide which one stands."})
        return self.apply(view, child, kids[child].title, contract, review, request_seq=event.seq)

    def apply(self, view: UnitView, child: str, title: str, contract, review: CriterionReview,
              request_seq: int = 0) -> list:
        me = view.unit.id
        base = self.base
        out: list = [ev.ContractReviewed(**base(view, child), parent_unit_id=me, request_seq=request_seq,
                                         decision=review.decision.value, notes=review.reason)]
        if review.decision == ReviewDecision.ESCALATE:
            return out + escalate(self, view, "Its parent's S3 reviewed its contract and asks you to decide: "
                                              f"{review.guidance or review.reason}", unit_id=child, title=title)
        if review.decision == ReviewDecision.GUIDE:
            return out + self._rework(view, child, f"Your parent's S3 reviewed your contract; the criteria stand. "
                                                   f"Guidance: {review.guidance}")
        # revise: rewrite or waive the unit's criterion; the joint check moves up to this unit's criteria
        cid = review.criterion_id
        revised, note = revised_contract(contract, review, view.history, by="the parent's S3")
        out.append(ev.ContractSigned(**base(view, child), contract=revised))
        if review.parent_criterion is not None and view.contract is not None:
            taken = {c.id for c in view.contract.acceptance}
            pc = review.parent_criterion.model_copy(update={
                "id": _unique(review.parent_criterion.id, taken), "serves": []})  # it was written with this unit's ids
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


__all__ = ["REWORK_CONFLICT", "ContractReviewDriver", "MAX_REVIEWS", "is_request", "repeated_criterion",
           "request_review", "review_pending", "reviews_of", "rework_conflict", "unverifiable"]
