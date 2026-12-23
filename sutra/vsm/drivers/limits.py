"""What to do about a limit a worker reports.

A worker that something stops calls `report_limit` (`LimitReported`): it says what stops it, not what structure it wants.
Its parent's S3 (by parent link, at any depth; a unit with no parent: its own) picks the simplest remedy that deals with it, in
one turn, `judge_limit`. Every remedy then goes a way that exists: the worker continues (`leaf.py`), in a new session for
`fresh_worker`; its contract is reviewed (`review.py`); or the user is asked (`escalation.py`).

Code answers without a turn when the same kind comes back and nothing is new since a "go on", and asks the user once a worker
has reported more often than `Settings.limit_reports`.
"""

from __future__ import annotations

from pydantic import Field

from sutra.core import events as ev
from sutra.core.documents import SPLITTABLE, Remedy
from sutra.core.domain import Model, ProjectStatus, Role
from sutra.core.limits import repeats
from sutra.core.views import UnitRunner, UnitView
from sutra.vsm import division, render
from sutra.vsm.drivers.base import BaseDriver
from sutra.vsm.drivers.escalation import escalate
from sutra.vsm.drivers.review import request_review
from sutra.vsm.feasibility import money
from sutra.vsm.situation import user_words


class LimitDecision(Model):
    """S3 on what stops a worker."""

    remedy: Remedy
    reason: str = Field(description="One plain line the worker and a person read")
    guidance: str = Field(default="", description="For guide and fresh_worker: exactly what the worker does now. For ask_user: "
                          "what the user must decide. Otherwise only if the worker needs it. Never mentions other units")


def checks(history, unit_id: str, last: int = 2) -> str:
    """The unit's latest checks: what failed, and what the auditor saw."""
    audits = [e.result for e in history if isinstance(e, ev.AuditCompleted) and e.result.unit_id == unit_id and not e.repeated]
    return "\n".join(f"{'Passed' if a.passed else 'Failed'}: {a.summary}" + "".join(
        f"\n- [{r.criterion_id}] {r.evidence}" for r in a.results if not r.passed) for a in audits[-last:]) or "(not checked yet)"


def facts_text(f: ev.LimitFacts) -> str:
    lines = [f"- Its memory: at most {f.context_used:,} of {f.context_window:,} tokens in one turn"
             if f.context_window else "- Its memory: not measured yet",
             f"- Used: {money(f.spent)}" + (f"; expected for the whole job: {money(f.expected)}" if f.expected else ""),
             f"- Turns it worked: {f.turns}. Files in its output: {f.files}",
             f"- Failed checks in a row: {f.failed_checks}" + (
                 f"; failed in both of the last two: {', '.join(f.same_failure)}" if f.same_failure else "")]
    if f.refused_before:
        lines.append(f"- It reported this kind before, and was told to go on: {f.refused_before} time(s)")
    return "\n".join(lines)


class LimitDriver(BaseDriver):
    role = Role.S3
    trigger_types = ("limit_reported",)

    def target_unit(self, event, state) -> str | None:
        unit = state.units.get(event.unit_id) if event.unit_id else None
        return (unit.parent_id or unit.id) if unit else None

    async def handle(self, event, view: UnitView, runner: UnitRunner) -> list:
        if view.project.status != ProjectStatus.RUNNING or not isinstance(event, ev.LimitReported):
            return []
        uid, limit = event.unit_id, event.limit
        worker = view.unit if uid == view.unit.id else next((c for c in view.children if c.id == uid), None)
        if worker is None or any(isinstance(e, ev.LimitDecided) and e.report_id == event.report_id for e in view.history):
            return []  # decided already, or its unit was stopped

        reported = sum(isinstance(e, ev.LimitReported) and e.unit_id == uid and e.seq <= event.seq for e in view.history)
        if reported > (most := view.settings.limit_reports):
            return self._apply(event, view, worker, LimitDecision(remedy=Remedy.ASK_USER, reason=(
                f"It has reported what stops it {reported} times, and Sutra asks you after {most}.")), "sutra")
        if repeats(view.history, event):
            return self._apply(event, view, worker, LimitDecision(remedy=Remedy.GO_ON, reason=(
                "You reported this before and were told to go on. Nothing is new since then: no check, no submission, no "
                "change to your contract or budget, no word from the user. That decision stands.")), "sutra")

        contract = view.contract if worker is view.unit else view.child_contracts.get(uid)
        refused = next(e.verdict.reason for e in reversed(view.history) if isinstance(e, ev.SplitDecided) and e.unit_id == uid
                       ) if division.refused_before(view.history, uid, limit) else ""

        def check(d: LimitDecision) -> list[str]:
            problems = [] if d.reason.strip() else ["give a reason"]
            if d.remedy in (Remedy.GUIDE, Remedy.FRESH_WORKER) and not d.guidance.strip():
                problems.append(f"{d.remedy.value} needs guidance: exactly what the worker does now")
            if d.remedy == Remedy.SPLIT and limit.kind not in SPLITTABLE:
                problems.append(f"a split doesn't solve {limit.kind.value}, only {', '.join(sorted(SPLITTABLE))}: pick another "
                                "remedy")
            if d.remedy == Remedy.SPLIT and refused:
                problems.append("its split for this limit was refused and nothing is new since then: pick another remedy")
            if d.remedy == Remedy.SPLIT and worker.depth >= view.settings.max_depth:
                problems.append("Sutra's safety limit on depth allows no split of this unit: pick another remedy")
            return problems

        d = await self.decide(
            runner, view, "judge_limit", LimitDecision, purpose="judge limit", check=check, whole=True,
            about_unit="" if worker is view.unit else uid, child=worker.title, child_contract=render.contract(contract),
            request=user_words(view, whole=True), kind=limit.kind.value, evidence=limit.evidence,
            threatens=", ".join(limit.threatens) or "(none named)", done=event.done, left=event.left,
            tried=event.tried or "(nothing named)", facts=facts_text(event.facts) + (
                f"\n- Its split for this limit was refused, and nothing is new since then: {refused}" if refused else ""), checks=checks(view.history, uid))
        return self._apply(event, view, worker, d, view.unit.id)

    def _apply(self, event: ev.LimitReported, view: UnitView, worker, d: LimitDecision, by: str) -> list:
        out: list = []
        its = view.model_copy(update={"unit": worker, "parent_id": worker.parent_id})  # what follows is about the worker
        why = f"What stops it: {event.limit.evidence}\n\n{d.reason}" + (f"\n\n{d.guidance}" if d.guidance else "")
        if d.remedy == Remedy.ASK_USER:
            out += escalate(self, its, why, heading=f"{worker.title} needs your answer")
        elif d.remedy == Remedy.REVIEW_CONTRACT:
            contract = view.contract if worker is view.unit else view.child_contracts.get(worker.id)
            ids = [c.id for c in contract.acceptance] if contract else []
            out += request_review(self, its, why, "leaf_blocked", next((t for t in event.limit.threatens if t in ids), ""))
        # last: it lets the worker look at what it waits for, so the question or the review must be there by then
        return [*out, ev.LimitDecided(**self.base(view, worker.id), report_id=event.report_id, remedy=d.remedy, reason=d.reason,
                                      guidance=d.guidance, decided_by=by)]


__all__ = ["LimitDecision", "LimitDriver", "checks", "facts_text"]
