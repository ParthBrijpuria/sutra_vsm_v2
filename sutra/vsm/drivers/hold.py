"""The root holds instead of looping (orchestrator, after real s2 attempt 3).

The root's audit failed seven times on its manifest with unchanged bytes. Each round S4 advised, S3 routed
the rework, the root re-integrated the same files and S3* audited them again at full cost. A human-approved
escalation ("manifest wording conflict, please confirm which wording") changed nothing. The root has no
parent to renegotiate with (`review.py`), so:

- When the root's audit fails again on identical work (the reused result from AuditDriver's waste guard),
  ReworkDriver calls `amend_or_hold`. Nothing is routed, nothing is re-audited. The root's S3 gets one turn,
  `amend_criteria`: is a criterion wrong for this work? If it proposes a revision, the human is asked to
  approve that concrete amendment (approval `ap-amend-<unit>-<seq>`, the amendment in `tool_input`).
  Otherwise, or once an amendment was already tried under this contract, the stuck escalation goes to the
  human with S3's words. While any approval for the unit is pending, it waits.
- `HoldDriver` applies the human's answer:
  - amendment accepted (approved, choice empty or not a refusal): `ContractReviewed(revise)`, the re-signed
    contract (`ContractSigned`), and the last submission submitted again, so it is audited once under the new
    contract;
  - amendment rejected: the criterion stays (`ContractReviewed(guide)`), and the unit reworks with the human's
    note (a leaf gets a rework; a viable unit integrates again with the note);
  - a stuck escalation answered "continue" on a viable unit integrates again with the human's note (leaves
    are handled by `LeafWatchDriver`).
"""

from __future__ import annotations

from sutra.core import events as ev
from sutra.core.documents import AuditResult
from sutra.core.domain import ProjectStatus, Role, UnitKind
from sutra.core.events import ApprovalKind
from sutra.core.views import UnitRunner, UnitView
from sutra.vsm import render
from sutra.vsm.decisions import CriterionReview, ReviewDecision
from sutra.vsm.drivers.base import BaseDriver
from sutra.vsm.drivers.escalation import STUCK_PREFIX, escalate
from sutra.vsm.drivers.review import revised_contract
from sutra.vsm.manifest import MANIFEST_RULE

AMEND_PREFIX = "ap-amend-"
AMEND_OPTIONS = ["accept the amendment", "reject the amendment and keep the criterion"]
_REFUSAL = ("reject", "keep", "deny", "no", "stop", "cancel")


def _pending(history, me: str) -> bool:
    asked = {e.approval_id for e in history if isinstance(e, ev.ApprovalRequested) and e.unit_id == me}
    resolved = {e.approval_id for e in history if isinstance(e, ev.ApprovalResolved)}
    return bool(asked - resolved)


def accepted(event: ev.ApprovalResolved) -> bool:
    return event.approved and not event.choice.strip().lower().startswith(_REFUSAL)


async def amend_or_hold(driver: BaseDriver, view: UnitView, runner: UnitRunner, result: AuditResult) -> list:
    me = view.unit.id
    if _pending(view.history, me):
        return []  # held: the human's decision comes first
    failed = [r for r in result.results if not r.passed]
    text = result.summary + "".join(f"\n- [{r.criterion_id}] {r.evidence}" for r in failed)
    since = max((e.seq for e in view.history if isinstance(e, ev.ContractSigned) and e.contract.unit_id == me),
                default=0)
    tried = any(isinstance(e, ev.ApprovalRequested) and e.approval_id.startswith(f"{AMEND_PREFIX}{me}-")
                and e.seq > since for e in view.history)
    why = f"Its deliverable failed its audit again on identical work, so another round would only repeat it.\n{text}"
    if tried or view.contract is None or not failed:
        return escalate(driver, view, why)
    ids = [c.id for c in view.contract.acceptance]

    def check(r: CriterionReview) -> list[str]:
        if r.decision == ReviewDecision.REVISE and r.criterion_id not in ids:
            return [f"criterion_id must be one of this unit's criteria: {ids}"]
        if r.decision == ReviewDecision.REVISE and r.revised_criterion is None and len(ids) == 1:
            return ["the only criterion can't be waived; rewrite it instead"]
        return []

    review = await driver.decide(runner, view, "amend_criteria", CriterionReview, role=Role.S3,
                                 purpose="criteria amendment", check=check, contract=render.contract(view.contract),
                                 audit=text, failed=", ".join(r.criterion_id for r in failed), rules=MANIFEST_RULE)
    if review.decision != ReviewDecision.REVISE:
        return escalate(driver, view, f"{why}\n\nIts S3 says: {review.guidance or review.reason}")
    old = next(c for c in view.contract.acceptance if c.id == review.criterion_id)
    new = review.revised_criterion
    seq = view.history[-1].seq if view.history else 0
    return [ev.ApprovalRequested(
        **driver.base(view, me), approval_id=f"{AMEND_PREFIX}{me}-{seq}", kind=ApprovalKind.ESCALATION,
        title=f"Amend criterion {old.id} of {view.unit.title}?",
        detail=(f"\"{view.unit.title}\" keeps failing its audit on unchanged work, and its S3 proposes to amend an "
                f"acceptance criterion.\n\nNow: [{old.id}] {old.description}\n"
                f"Proposed: {f'[{new.id or old.id}] {new.description}' if new else '(waived)'}\nWhy: {review.reason}\n\n"
                "Accept to re-sign the contract with the amendment and audit the work once more; reject to keep the "
                "criterion."),
        options=list(AMEND_OPTIONS), tool_input={"amendment": review.model_dump(mode="json")})]


class HoldDriver(BaseDriver):
    role = Role.S3
    trigger_types = ("approval_resolved",)

    def target_unit(self, event, state) -> str | None:
        if isinstance(event, ev.ApprovalResolved) and event.approval_id.startswith((AMEND_PREFIX, STUCK_PREFIX)):
            ap = state.approvals.get(event.approval_id)
            return ap.request.unit_id if ap is not None else None
        return None

    async def handle(self, event, view: UnitView, runner: UnitRunner) -> list:
        if view.project.status != ProjectStatus.RUNNING or not isinstance(event, ev.ApprovalResolved):
            return []
        me = view.unit.id
        request = next((e for e in view.history if isinstance(e, ev.ApprovalRequested)
                        and e.approval_id == event.approval_id), None)
        if request is None or request.unit_id != me:
            return []
        note = event.note.strip()
        if event.approval_id.startswith(STUCK_PREFIX):
            if view.unit.kind != UnitKind.VIABLE or not event.approved:
                return []  # leaves: LeafWatchDriver; "stop": the human decided
            return await self._again(view, runner, f"A human answered: {note or 'continue'}")
        review = CriterionReview.model_validate((request.tool_input or {}).get("amendment") or {})
        if not accepted(event) or view.contract is None:
            kept = f"The human kept criterion {review.criterion_id}." + (f" Their note: {note}" if note else "")
            return [ev.ContractReviewed(**self.base(view, me), parent_unit_id=me, request_seq=request.seq,
                                        decision="guide", notes=kept),
                    *await self._again(view, runner, kept)]
        revised, why = revised_contract(view.contract, review, view.history, by="its S3, approved by a human")
        out: list = [ev.ContractReviewed(**self.base(view, me), parent_unit_id=me, request_seq=request.seq,
                                         decision="revise", notes=why + (f" Human's note: {note}" if note else "")),
                     ev.ContractSigned(**self.base(view, me), contract=revised)]
        last = next((e for e in reversed(view.history) if isinstance(e, ev.DeliverableSubmitted) and e.unit_id == me),
                    None)
        if last is not None:  # audit the same work once more, under the amended contract
            out.append(ev.DeliverableSubmitted(**self.base(view, me), summary=last.summary, paths=list(last.paths)))
        else:
            out += await self._again(view, runner, why)
        return out

    async def _again(self, view: UnitView, runner: UnitRunner, reason: str) -> list:
        """Another round with the human's input: a leaf reworks; a viable unit integrates again."""
        me = view.unit.id
        if view.unit.kind == UnitKind.VIABLE:
            from sutra.vsm.drivers.control import integrate  # control imports this module

            return await integrate(self, view, runner, notes=reason)
        return [ev.ReworkRouted(**self.base(view, me), from_unit_id=me, to_unit_id=me, reason=reason)]


__all__ = ["AMEND_OPTIONS", "AMEND_PREFIX", "HoldDriver", "accepted", "amend_or_hold"]
