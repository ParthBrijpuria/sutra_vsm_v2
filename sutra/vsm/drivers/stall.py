"""No leaf turn ends in silence (orchestrator, after the first real s1 run).

A leaf works through its tools, and its driver can't see what a turn did: the view is a snapshot
from before the turn. So the judgement runs after the turn's events are in. Every leaf turn ends
with a marker event (`ProgressReported` "Worker's report: [status] words", written by the job that
ran the turn). `LeafWatchDriver` wakes on that marker: an event is applied before the jobs it
triggers are dispatched, so its view holds everything the turn did (tool events come before) and
everything the leaf job returned with the marker (an escalation). It asks whether the unit still
owes a deliverable and is waiting on nothing:

- it submitted a deliverable since its latest assignment (start, rework, change, rejected split,
  or a human's answer to an escalation): fine;
- it only had to look at an input that changed after it delivered: Sutra submits its files again for it;
- a split proposal, a budget request or a reported limit is pending, S2 blocks it on an input, an approval it asked for is pending, or its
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

import re
from pathlib import Path

from pydantic import ValidationError

from sutra.core import events as ev
from sutra.core import limits
from sutra.core.changes import Changes
from sutra.core.documents import Verdict
from sutra.core.domain import ProjectStatus, Role, UnitKind, UnitState
from sutra.core.protocols import AgentResult
from sutra.core.views import UnitRunner, UnitView
from sutra.vsm.decisions import LeafOutcome, LeafStatus
from sutra.vsm import attachments
from sutra.vsm.drivers.base import BaseDriver
from sutra.vsm.drivers.escalation import DELIVER, OPTIONS, STUCK_PREFIX, WORDS_PREFIX, escalate, is_marker, marker_words
from sutra.vsm.drivers.review import request_review, review_pending
from sutra.vsm.history import Tree
from sutra.vsm.manifest import manifest_help
from sutra.vsm.render import OUTBOUND_RULE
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


def after_turn(driver: BaseDriver, view: UnitView, result: AgentResult, runner: UnitRunner) -> list:
    """Events after a leaf turn: the escalation at once when it says it is blocked, then always the
    turn-ended marker with the leaf's status and own words (what LeafWatchDriver wakes on)."""
    outcome = outcome_of(result)
    words = words_of(result, outcome)
    status = outcome.status.value if outcome is not None else "no report"
    out: list = []
    if outcome is not None and outcome.status == LeafStatus.BLOCKED:
        if awaiting_approval(words) and approval_corrections(view.history, view.unit.id) == 0:
            pass  # a misunderstanding, not a block: LeafWatch corrects it on the marker below
        elif _reported(runner, view.unit.id):
            pass  # what blocks it is what it reported: that is decided already
        elif platform_fault(words):  # a Sutra tool failed: a fault in Sutra, not in the contract
            out += escalate(driver, view, "This is a fault in Sutra, not a problem with the unit's contract: one of "
                                          f"Sutra's tools failed. What the unit reported: {words}",
                            heading=f"{view.unit.title}{PLATFORM_TITLE}")
        else:  # its parent reviews first (a human at the root)
            out += request_review(driver, view, f"It reports it is blocked: {words}", "leaf_blocked")
    out.append(ev.ProgressReported(**driver.base(view, view.unit.id), text=f"{WORDS_PREFIX}[{status}] {words}"))
    return out


def _reported(runner: UnitRunner, me: str) -> bool:
    """Whether the turn that just ended reported a limit (the driver's view is from before it)."""
    now = getattr(runner, "view", None)  # the engine's runner only
    last = next((e for e in reversed(now().history if now else []) if e.unit_id == me and (
        isinstance(e, ev.LimitReported) or isinstance(e, ev.AgentCallStarted) and e.role == Role.LEAF)), None)
    return isinstance(last, ev.LimitReported)


# ------------------------------------------------------------ no tight loops (real s3 run 1)
# A blocked unit's escalation, answered "continue" with no note, led to a review that escalated again, which
# was answered the same way: 580 approval pairs in 3 minutes. An empty answer may move things on once; given
# again with nothing changed since, the unit is held until a human gives a note or stops it.
PLATFORM_TITLE = ": a Sutra tool failed"
_TOOLS = ("report_limit", "request_budget", "propose_split", "submit_deliverable", "publish_interface", "post_to_s2", "raise_conflict",
          "report_progress", "check_manifest", "read_contract", "raise_signal", "request_approval")
_FAULT = re.compile(r"\b(?:" + "|".join(_TOOLS) + r")\b[^.]{0,120}?\b(?:error|errors|errored|exception|failed|fails|"
                    r"crash(?:ed|es)?|traceback|broken)\b|\b(?:sutra|mcp) tool\b[^.]{0,60}?\b(?:error|failed|fails|"
                    r"exception)\b", re.I)


# Real s5 run: the leaf read the outbound policy as "wait until someone approves", reported waiting, then blocked, and
# never ran the command (so the permission prompt that asks the human never fired). That is a misunderstanding to
# correct, not a reason to review the contract or ask the human.
APPROVAL_PURPOSE = "approval guidance"
_APPROVAL_WAIT = re.compile(
    r"\b(?:wait\w*|blocked|pending|held|need\w*|requires?|until|before)\b[^.;]{0,60}?\b(?:approv\w*|permission|"
    r"go-ahead|sign-?off|consent)\b|\bapprov\w*\b[^.;]{0,40}?\b(?:not (?:yet )?(?:been )?given|needed|required|missing|"
    r"pending)\b", re.I)


def awaiting_approval(words: str) -> bool:
    """The leaf says it is waiting for someone to approve an action (it should just run it)."""
    return _APPROVAL_WAIT.search(words) is not None


def approval_corrections(history, me: str) -> int:
    return sum(1 for e in history if isinstance(e, ev.AgentCallStarted) and e.unit_id == me
               and e.purpose == APPROVAL_PURPOSE)


async def correct_approval_wait(driver: BaseDriver, view: UnitView, runner: UnitRunner, words: str) -> list:
    """One turn that tells the leaf to run the action itself: Sutra asks the human when it does."""
    result = await driver.act(runner, view, "approval", purpose=APPROVAL_PURPOSE, schema=OUTCOME_SCHEMA,
                              left=words or "(you didn't say)", outbound_rule=OUTBOUND_RULE,
                              situation=leaf_situation(view))
    return after_turn(driver, view, result, runner)


def platform_fault(words: str) -> bool:
    """The leaf says one of Sutra's own tools failed (not that its contract is wrong)."""
    return _FAULT.search(words) is not None


def _changes(e, me: str) -> bool:
    """Events that give a blocked unit something new: its work, contract, inputs, instructions or children."""
    match e:
        case ev.DeliverableSubmitted() | ev.ContractSigned() | ev.UnitUnblocked() | ev.SplitDecided() \
                | ev.BudgetRequestDecided() \
                | ev.ChildIdentityWritten() | ev.UnitCreated() if e.unit_id == me:
            return True
        case ev.LimitDecided() if e.unit_id == me and e.decided_by != "sutra" and e.remedy not in limits.ELSEWHERE:
            return True
        case ev.UnitReleased() if e.unit_id == me and e.by == "note":
            return True
        case ev.ReworkRouted() if e.to_unit_id == me:
            return True
        case ev.ChangeRouted() if e.route.to_existing_child == me:
            return True
        case ev.S2MessagePosted() if me in e.delivered_to:
            return True
        case ev.UnitCreated() if e.parent_id == me:
            return True
    return False


def changed_since_empty_answer(history, me: str, now_seq: int) -> bool:
    """False when an earlier stuck escalation of this unit was also answered "continue" with no note and nothing
    has changed for the unit since: the same empty answer to the same situation."""
    prev = [e for e in history if isinstance(e, ev.ApprovalResolved) and e.seq < now_seq and e.approved
            and e.approval_id.startswith(f"{STUCK_PREFIX}{me}-") and not (e.note or "").strip()]
    if not prev:
        return True
    return any(_changes(e, me) for e in history if prev[-1].seq < e.seq < now_seq)


def is_held(history, me: str) -> bool:
    held = max((e.seq for e in history if isinstance(e, ev.UnitHeld) and e.unit_id == me), default=0)
    released = max((e.seq for e in history if isinstance(e, ev.UnitReleased) and e.unit_id == me), default=0)
    return held > released


def hold(driver: BaseDriver, view: UnitView) -> list:
    """Hold the unit for a human (core `UnitHeld`, shown as "Waiting for your note"): once, never re-raised
    before a `UnitReleased`. The reason is what the unit last said it is blocked on."""
    me = view.unit.id
    if is_held(view.history, me):
        return []
    words = next((marker_words(e.text) for e in reversed(view.history) if is_marker(e) and e.unit_id == me), "")
    reason = (f"\"{view.unit.title}\" can't go on without you: {words}" if words
              else f"\"{view.unit.title}\" can't go on without you.")
    return [ev.UnitHeld(**driver.base(view, me), reason=reason[:800])]


class HoldReleaseDriver(BaseDriver):
    """Code only: new work reaching a held unit (a rework, a change, a re-signed contract, an unblock, an S2
    message, a split decision, a new child) releases the hold (`UnitReleased(by="new_work")`), so the unit
    doesn't keep showing "Waiting for your note". The new work starts its own turn."""

    role = Role.S2  # not the leaf's session lock: the release mustn't wait for the leaf's turn
    trigger_types = ("deliverable_submitted", "contract_signed", "unit_unblocked", "split_decided",
                     "child_identity_written", "unit_created", "rework_routed", "change_routed", "s2_message_posted")

    def target_unit(self, event, state):
        match event:
            case ev.ReworkRouted():
                return event.to_unit_id
            case ev.ChangeRouted():
                return event.route.to_existing_child
            case ev.S2MessagePosted():
                return list(event.delivered_to) or None
            case ev.UnitCreated():
                return event.parent_id
        return event.unit_id

    async def handle(self, event, view: UnitView, runner: UnitRunner) -> list:
        me = view.unit.id
        if is_held(view.history, me) and _changes(event, me):
            return [ev.UnitReleased(**self.base(view, me), by="new_work")]
        return []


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
            latest, what = e, ("your split plan was sent back to be corrected" if e.verdict.again
                               else "your split proposal was rejected and you continue as one unit")
        elif isinstance(e, ev.UnitReleased) and e.unit_id == me and e.by == "note":
            latest, what = e, f"a human sent you a note: {e.note}"
        elif isinstance(e, ev.ApprovalResolved) and e.approval_id.startswith(f"{STUCK_PREFIX}{me}-") and e.approved:
            latest, what = e, f"a human answered your escalation: {e.note or '(no note)'}"
    return latest, what


def unit_reopened(history, me: str) -> ev.UnitStateChanged:
    return next(e for e in reversed(history) if isinstance(e, ev.UnitStateChanged) and e.unit_id == me
                and e.state == UnitState.WORKING)


def waiting_on(history, me: str, since: int) -> str | None:
    """Why this leaf needn't act now, or None when it owes a deliverable and nothing will wake it."""
    if any(isinstance(e, ev.DeliverableSubmitted) and e.unit_id == me and e.seq > since for e in history):
        return "submitted"
    proposed = max((e.seq for e in history if isinstance(e, ev.SplitProposed) and e.unit_id == me), default=0)
    decided = max((e.seq for e in history if isinstance(e, ev.SplitDecided) and e.unit_id == me), default=0)
    if proposed > decided:
        return "split proposal pending"
    asked_for = max((e.seq for e in history if isinstance(e, ev.BudgetRequested) and e.unit_id == me), default=0)
    answered = max((e.seq for e in history if isinstance(e, ev.BudgetRequestDecided) and e.unit_id == me), default=0)
    if asked_for > answered:
        return "budget request pending"
    if limits.waits_for(history, me) == limits.REPORT:
        return "reported limit pending"
    limit_answered = max((e.seq for e in history if isinstance(e, ev.LimitDecided) and e.unit_id == me
                          and e.remedy not in limits.ELSEWHERE), default=0)
    blocked = max((e.seq for e in history if isinstance(e, ev.UnitBlocked) and e.unit_id == me), default=0)
    unblocked = max((e.seq for e in history if isinstance(e, ev.UnitUnblocked) and e.unit_id == me), default=0)
    if blocked > unblocked:
        return "waiting for inputs"
    began = max((e.seq for e in history if isinstance(e, ev.AgentCallStarted) and e.unit_id == me and e.role == Role.LEAF),
                default=0)
    human = max((e.seq for e in history if isinstance(e, ev.ApprovalResolved) and e.approved
                 and e.approval_id.startswith(f"{STUCK_PREFIX}{me}-")), default=0)
    if began < max(proposed and decided, asked_for and answered, limit_answered, blocked and unblocked, human):
        return "its next turn is due"  # the answer came before this turn's end was looked at, and starts one itself
    # a signal has already held this unit at the engine's gate, or lets it go on; its answer wakes nobody
    asked = {e.approval_id for e in history if isinstance(e, ev.ApprovalRequested) and e.unit_id == me
             and e.kind != ev.ApprovalKind.SIGNAL}
    resolved = {e.approval_id for e in history if isinstance(e, ev.ApprovalResolved)}
    if asked - resolved:
        return "approval pending"
    if review_pending(history, me):
        return "contract review pending"
    if is_held(history, me):
        return "held for a human note"
    return None


class LeafWatchDriver(BaseDriver):
    """Runs after every leaf turn (see the module docstring)."""

    role = Role.LEAF
    trigger_types = ("progress_reported", "approval_resolved", "unit_released")

    def target_unit(self, event, state) -> str | None:
        if is_marker(event) or isinstance(event, ev.UnitReleased):
            return event.unit_id
        if isinstance(event, ev.ApprovalResolved) and event.approval_id.startswith(STUCK_PREFIX):
            ap = state.approvals.get(event.approval_id)
            return ap.request.unit_id if ap is not None else None
        return None

    async def handle(self, event, view: UnitView, runner: UnitRunner) -> list:
        if view.unit.kind != UnitKind.LEAF or view.project.status != ProjectStatus.RUNNING:
            return []
        me = view.unit.id
        if isinstance(event, ev.UnitReleased):
            if event.unit_id != me or event.by != "note" or not event.note.strip():
                return []  # stop: the human decided; new work: it starts its own turn
            held = max((e.seq for e in view.history if isinstance(e, ev.UnitHeld) and e.unit_id == me
                        and e.seq < event.seq), default=0)
            result = await self.act(runner, view, "guidance", purpose="human guidance", schema=OUTCOME_SCHEMA,
                                    note=event.note, situation=leaf_situation(view),
                                    attached=attachments.for_message(view.history, [], event.seq, held))
            return after_turn(self, view, result, runner)
        if isinstance(event, ev.ApprovalResolved):
            if not event.approved or event.choice == DELIVER or not event.approval_id.startswith(f"{STUCK_PREFIX}{me}-"):
                return []  # "stop this unit", or the files as they are: the human decided; nothing more from Sutra
            if not (event.note or "").strip():
                request = next((e for e in view.history if isinstance(e, ev.ApprovalRequested)
                                and e.approval_id == event.approval_id), None)
                if (request is not None and awaiting_approval(request.detail)
                        and approval_corrections(view.history, me) < 2):
                    # it waits for an approval nobody gives in advance: "continue" means run the action now
                    words = next((marker_words(e.text) for e in reversed(view.history) if is_marker(e)
                                  and e.unit_id == me), request.detail)
                    return await correct_approval_wait(self, view, runner, words)
                if not changed_since_empty_answer(view.history, me, event.seq):
                    return hold(self, view)  # the same answer to the same situation: wait for a note or a stop
                platform = request is not None and request.title.endswith(PLATFORM_TITLE)
                if view.parent_id is not None and not platform:
                    # "continue" with nothing new would rerun the same thing: the parent decides instead
                    return request_review(self, view, "A human answered its escalation \"continue\" without a note, "
                                                      "so its parent decides what changes.", "empty_note")
            asked = next((e.seq for e in view.history if isinstance(e, ev.ApprovalRequested)
                          and e.approval_id == event.approval_id), 0)
            result = await self.act(runner, view, "guidance", purpose="human guidance", schema=OUTCOME_SCHEMA,
                                    note=event.note or "(no note: try again)", situation=leaf_situation(view),
                                    attached=attachments.for_message(view.history, [event.approval_id], event.seq,
                                                                     asked))
            return after_turn(self, view, result, runner)
        if not (is_marker(event) and event.unit_id == me):
            return []
        if any(is_marker(e) and e.unit_id == me and e.seq > event.seq for e in view.history):
            return []  # it had another turn since: that one is judged

        assignment, what = _assignment(view.history, me, view.parent_id is None)
        if assignment is None:
            return []  # never given work (should not happen for a leaf that ran)
        changes = Changes(view.history)
        if changes.waiting(me):
            return []  # a change came in during that turn and has its own
        since = max(assignment.seq, changes.last_taken(me))
        why = waiting_on(view.history, me, since)
        unit = Tree.from_history(view.history).units[me]
        if why == "submitted" and unit.state == UnitState.WORKING and unit.last_working_seq > unit.last_submitted_seq:
            # an input changed after it had delivered (`lifecycle.change_notices`) and it has looked: its files as they
            # are go to its S3*, which checks them again if that input's content is new
            if not event.text.startswith((f"{WORDS_PREFIX}[{LeafStatus.NEEDS_MORE_TURNS}]",
                                          f"{WORDS_PREFIX}[{LeafStatus.BLOCKED}]")):
                last = next(e for e in reversed(view.history) if isinstance(e, ev.DeliverableSubmitted)
                            and e.unit_id == me)
                return [ev.DeliverableSubmitted(**self.base(view, me), summary=last.summary, paths=list(last.paths))]
            assignment, what = unit_reopened(view.history, me), "an input of yours changed"
            why = waiting_on(view.history, me, assignment.seq)
        if why is not None:
            return []
        last_words = marker_words(event.text)
        if awaiting_approval(last_words) and approval_corrections(view.history, me) == 0:
            return await correct_approval_wait(self, view, runner, last_words)
        continues = [e for e in view.history if isinstance(e, ev.AgentCallStarted) and e.unit_id == me
                     and e.role == Role.LEAF and e.purpose == CONTINUE_PURPOSE and e.seq > assignment.seq]
        if len(continues) >= LEAF_CONTINUES:
            return request_review(self, view, f"It ended {len(continues) + 1} turns in a row without submitting its "
                                        f"deliverable. Its last words: {last_words or '(none)'}", "continues_exhausted")
        result = await self.act(
            runner, view, "continue", purpose=CONTINUE_PURPOSE, schema=OUTCOME_SCHEMA,
            missing=f"You haven't called submit_deliverable since {what}",
            left=last_words or "(you didn't say)", tries_left=LEAF_CONTINUES - len(continues) - 1)
        return after_turn(self, view, result, runner)


__all__ = ["HoldReleaseDriver", "hold", "is_held", "OPTIONS", "STUCK_PREFIX", "WORDS_PREFIX", "is_marker", "LEAF_CONTINUES", "LeafWatchDriver", "OUTCOME_SCHEMA", "after_turn", "escalate", "leaf_situation",
           "waiting_on"]
