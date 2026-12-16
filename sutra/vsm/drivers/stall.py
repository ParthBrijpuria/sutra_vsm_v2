"""No leaf turn ends in silence (orchestrator, after the first real s1 run).

A leaf works through its tools, and its driver can't see what a turn did: the view is a snapshot
from before the turn. So the judgement runs after the turn's events are in. Every leaf turn ends
with a marker event (`ProgressReported` "Leaf's report: [status] words", written by the job that
ran the turn). `LeafWatchDriver` wakes on that marker: an event is applied before the jobs it
triggers are dispatched, so its view holds everything the turn did (tool events come before) and
everything the leaf job returned with the marker (an escalation). It asks whether the unit still
owes a deliverable and is waiting on nothing:

- it submitted a deliverable since its latest assignment (start, rework, change, rejected split,
  or a human's answer to an escalation): fine;
- a split proposal is pending, S2 blocks it on an input, an approval it asked for is pending, or its
  parent is reviewing its contract: fine, something will wake it;
- otherwise it gets a `continue` turn that says plainly what's missing, up to LEAF_CONTINUES in a
  row; after that, or as soon as the leaf reports it is blocked, its parent's S3 reviews its contract
  (`review.py`: revise the criterion, guide the leaf or ask a human); at the root, or after the parent's
  reviews run out, an escalation approval goes to the human with the leaf's own words. The human's
  answer (their note) comes back as a `guidance` turn; "continue" with an empty note goes to the parent.

"Missing outcome = done" holds only when a submission happened: the events decide, not the
leaf's report. A unit is never left idle with nothing running and nothing waiting on the user.
"""

from __future__ import annotations

from pathlib import Path

from pydantic import ValidationError

from sutra.core import events as ev
from sutra.core.documents import Verdict
from sutra.core.domain import ProjectStatus, Role, UnitKind
from sutra.core.protocols import AgentResult
from sutra.core.views import UnitRunner, UnitView
from sutra.vsm.decisions import LeafOutcome, LeafStatus
from sutra.vsm.drivers.base import BaseDriver
from sutra.vsm.drivers.escalation import OPTIONS, STUCK_PREFIX, WORDS_PREFIX, escalate, is_marker, marker_words
from sutra.vsm.drivers.review import request_review, review_pending
from sutra.vsm.manifest import manifest_help
from sutra.vsm.situation import situation
from sutra.vsm.structured import answer_of, schema_of

LEAF_CONTINUES = 3
OUTCOME_SCHEMA = schema_of(LeafOutcome)
CONTINUE_PURPOSE = "continue work"


def leaf_situation(view: UnitView, cv=None) -> str:
    here = situation(view, cv)
    if view.parent_id is None:  # the root does the work itself: it also writes the deliverable manifest
        here += "\n\n" + manifest_help(Path(view.project.workspace) / view.unit.path)
    return here


def outcome_of(result: AgentResult) -> LeafOutcome | None:
    raw = answer_of(result)
    if raw is None:
        return None
    try:
        return LeafOutcome.model_validate(raw)
    except ValidationError:
        return None


def words_of(result: AgentResult, outcome: LeafOutcome | None) -> str:
    text = (outcome.note if outcome and outcome.note else "") or (result.text or "").strip()
    return " ".join(text.split())[:600] or "(it said nothing)"


def after_turn(driver: BaseDriver, view: UnitView, result: AgentResult) -> list:
    """Events after a leaf turn: the escalation at once when it says it is blocked, then always the
    turn-ended marker with the leaf's status and own words (what LeafWatchDriver wakes on)."""
    outcome = outcome_of(result)
    words = words_of(result, outcome)
    status = outcome.status.value if outcome is not None else "no report"
    out: list = []
    if outcome is not None and outcome.status == LeafStatus.BLOCKED:  # its parent reviews first (a human at the root)
        out += request_review(driver, view, f"It reports it is blocked: {words}", "leaf_blocked")
    out.append(ev.ProgressReported(**driver.base(view, view.unit.id), text=f"{WORDS_PREFIX}[{status}] {words}"))
    return out


# ------------------------------------------------------------ reading the log
def _assignment(history, me: str, is_root: bool):
    """The latest event that gave this leaf work it must deliver, and what it was."""
    latest, what = None, ""
    for e in history:
        if isinstance(e, ev.ChildIdentityWritten) and e.unit_id == me:
            latest, what = e, "you started the work"
        elif isinstance(e, ev.ContractSigned) and e.unit_id == me and is_root:
            latest, what = e, "you started the work"
        elif isinstance(e, ev.ReworkRouted) and e.to_unit_id == me:
            latest, what = e, f"your deliverable was sent back for rework. Why:\n{e.reason}"
        elif isinstance(e, ev.ChangeRouted) and e.route.to_existing_child == me:
            latest, what = e, f"a change was routed to you:\n{e.route.reason}"
        elif isinstance(e, ev.SplitDecided) and e.unit_id == me and e.verdict.verdict == Verdict.REJECT:
            latest, what = e, "your split proposal was rejected and you continue as one unit"
        elif isinstance(e, ev.ApprovalResolved) and e.approval_id.startswith(f"{STUCK_PREFIX}{me}-") and e.approved:
            latest, what = e, f"a human answered your escalation: {e.note or '(no note)'}"
    return latest, what


def waiting_on(history, me: str, since: int) -> str | None:
    """Why this leaf needn't act now, or None when it owes a deliverable and nothing will wake it."""
    if any(isinstance(e, ev.DeliverableSubmitted) and e.unit_id == me and e.seq > since for e in history):
        return "submitted"
    proposed = max((e.seq for e in history if isinstance(e, ev.SplitProposed) and e.unit_id == me), default=0)
    decided = max((e.seq for e in history if isinstance(e, ev.SplitDecided) and e.unit_id == me), default=0)
    if proposed > decided:
        return "split proposal pending"
    blocked = max((e.seq for e in history if isinstance(e, ev.UnitBlocked) and e.unit_id == me), default=0)
    unblocked = max((e.seq for e in history if isinstance(e, ev.UnitUnblocked) and e.unit_id == me), default=0)
    if blocked > unblocked:
        return "waiting for inputs"
    asked = {e.approval_id for e in history if isinstance(e, ev.ApprovalRequested) and e.unit_id == me}
    resolved = {e.approval_id for e in history if isinstance(e, ev.ApprovalResolved)}
    if asked - resolved:
        return "approval pending"
    if review_pending(history, me):
        return "contract review pending"
    return None


class LeafWatchDriver(BaseDriver):
    """Runs after every leaf turn (see the module docstring)."""

    role = Role.LEAF
    trigger_types = ("progress_reported", "approval_resolved")

    def target_unit(self, event, state) -> str | None:
        if is_marker(event):
            return event.unit_id
        if isinstance(event, ev.ApprovalResolved) and event.approval_id.startswith(STUCK_PREFIX):
            ap = state.approvals.get(event.approval_id)
            return ap.request.unit_id if ap is not None else None
        return None

    async def handle(self, event, view: UnitView, runner: UnitRunner) -> list:
        if view.unit.kind != UnitKind.LEAF or view.project.status != ProjectStatus.RUNNING:
            return []
        me = view.unit.id
        if isinstance(event, ev.ApprovalResolved):
            if not event.approved or not event.approval_id.startswith(f"{STUCK_PREFIX}{me}-"):
                return []  # "stop this unit": the human decided; nothing more from Sutra
            if not (event.note or "").strip() and view.parent_id is not None:
                # "continue" with nothing new would rerun the same thing: the parent decides instead
                return request_review(self, view, "A human answered its escalation \"continue\" without a note, "
                                                  "so its parent decides what changes.", "empty_note")
            result = await self.act(runner, view, "guidance", purpose="human guidance", schema=OUTCOME_SCHEMA,
                                    note=event.note or "(no note: try again)", situation=leaf_situation(view))
            return after_turn(self, view, result)
        if not (is_marker(event) and event.unit_id == me):
            return []

        assignment, what = _assignment(view.history, me, view.parent_id is None)
        if assignment is None:
            return []  # never given work (should not happen for a leaf that ran)
        if waiting_on(view.history, me, assignment.seq) is not None:
            return []
        continues = [e for e in view.history if isinstance(e, ev.AgentCallStarted) and e.unit_id == me
                     and e.role == Role.LEAF and e.purpose == CONTINUE_PURPOSE and e.seq > assignment.seq]
        last_words = marker_words(event.text)
        if len(continues) >= LEAF_CONTINUES:
            return request_review(self, view, f"It ended {len(continues) + 1} turns in a row without submitting its "
                                        f"deliverable. Its last words: {last_words or '(none)'}", "continues_exhausted")
        result = await self.act(
            runner, view, "continue", purpose=CONTINUE_PURPOSE, schema=OUTCOME_SCHEMA,
            missing=f"You haven't called submit_deliverable since {what}",
            left=last_words or "(you didn't say)", tries_left=LEAF_CONTINUES - len(continues) - 1)
        return after_turn(self, view, result)


__all__ = ["OPTIONS", "STUCK_PREFIX", "WORDS_PREFIX", "is_marker", "LEAF_CONTINUES", "LeafWatchDriver", "OUTCOME_SCHEMA", "after_turn", "escalate", "leaf_situation",
           "waiting_on"]
