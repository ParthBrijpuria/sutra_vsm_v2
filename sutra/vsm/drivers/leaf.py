"""The leaf unit's driver: starts and resumes the work (Q20, Q41).

The leaf acts through Sutra MCP tools (report_progress, publish_interface, post_to_s2,
raise_conflict, report_limit, propose_split, submit_deliverable). Those tool calls become events in the
MCP server, so this driver returns no events of its own for the work; it only runs the turns.
When the leaf reports it is blocked, it returns the escalation to the human (see `stall.py`).

Wakes on:
- ChildIdentityWritten for this unit (its first turn; the engine gates on it), or the root's
  ContractSigned when the root does the work itself
- UnitUnblocked: inputs became available
- SplitDecided on this unit with verdict reject: keep working as one unit, or correct the plan and propose again
- LimitDecided on this unit: what to do about what it said stops it. After "fresh_worker" its next turn starts a new
  session, so that turn hands over what the old one did
- ReworkRouted to this unit: fix and resubmit
- S2MessagePosted delivered to this unit: coordination notices (one job per recipient)
- ChangeRouted to this unit: make its part of a change request
"""

from __future__ import annotations

from dataclasses import dataclass

from sutra.core import events as ev
from sutra.core import limits
from sutra.core.changes import CHANGE_PURPOSE, Changes
from sutra.core.documents import Remedy, Verdict
from sutra.core.domain import ProjectStatus, Role, UnitKind
from sutra.core.views import UnitRunner, UnitView
from sutra.vsm import render
from sutra.vsm.drivers.base import BaseDriver
from sutra.vsm.drivers.limits import checks
from sutra.vsm.drivers.stall import OUTCOME_SCHEMA, after_turn, leaf_situation
from sutra.vsm.history import has_child_identity
from sutra.vsm.situation import child_view


@dataclass
class Wake:
    """One reason to wake a leaf: the prompt turn it asks for and that turn's own values, the main one first."""

    turn: str
    values: dict[str, str]


# Each turn's purpose, the most important first: the others are folded into it.
PURPOSES = {"fresh_worker": "fresh worker", "start": "start work", "rework": "rework", "change_request": CHANGE_PURPOSE,
            "unblocked": "inputs available", "split_decided": "split rejected", "budget_decided": "budget decided",
            "limit_decided": "limit decided", "notice": "coordination notice"}
HEADS = {"rework": "Your deliverable was sent back for rework. Why: ", "change_request": "A change for you: ",
         "unblocked": "Inputs you were waiting for are available: ",
         "split_decided": "Your split proposal was not approved. Why: ",
         "budget_decided": "Your budget request was decided: ", "limit_decided": "What you reported was decided: ",
         "notice": "Notice: "}
# What the worker does after each decision on its limit.
NEXT = {
    Remedy.GO_ON: "Nothing here stops one worker: go on and finish the work. Report it again only when something new shows it.",
    Remedy.GUIDE: "Go on, and do this:",
    Remedy.BUDGET: "Call request_budget now, with a new estimate of your whole job, and end the turn.",
    Remedy.SPLIT: "Call propose_split for this limit and end the turn: its plan is judged next. Settle first what the parts share "
                  "and write it in settled. If that does most of the job, finish the job yourself instead."}


def _still_settled(history, me: str) -> str:
    """What a refused split of this worker had settled all the same: it was told to the session that proposed it."""
    said = next((e.verdict.reason for e in reversed(history) if isinstance(e, ev.SplitDecided) and e.unit_id == me), "")
    plan = next((e.proposal.handed_on() for e in reversed(history) if isinstance(e, ev.SplitProposed) and e.unit_id == me), "")
    return f"\n\n{plan}" if plan and plan in said else ""


def obsolete(history, me: str, rework: ev.ReworkRouted) -> bool:
    """A rework is obsolete once work submitted after it passed the audit it came from: the unit's own (its own
    failure, or its parent's guidance on its contract), or its parent's."""
    own = rework.from_unit_id == me or any(
        isinstance(e, ev.ContractReviewed) and e.unit_id == me and 0 < rework.seq - e.seq <= 2 for e in history)
    judge = me if own else rework.from_unit_id
    sent = next((e.seq for e in history if isinstance(e, ev.DeliverableSubmitted) and e.unit_id == judge
                 and e.seq > rework.seq), None)
    return sent is not None and any(isinstance(e, ev.AuditCompleted) and e.result.unit_id == judge
                                    and e.result.passed and e.seq > sent for e in history)


class LeafDriver(BaseDriver):
    role = Role.LEAF
    trigger_types = ("child_identity_written", "contract_signed", "unit_unblocked", "split_decided",
                     "budget_request_decided", "limit_decided", "rework_routed", "s2_message_posted", "change_routed")

    def target_unit(self, event, state) -> str | None:
        if isinstance(event, ev.ReworkRouted):
            return event.to_unit_id
        if isinstance(event, ev.S2MessagePosted):
            return list(event.delivered_to) or None  # one job per recipient (orchestrator Q8)
        if isinstance(event, ev.ChangeRouted):
            return event.route.to_existing_child
        return event.unit_id

    async def handle(self, event, view: UnitView, runner: UnitRunner) -> list:
        return await self.handle_all([event], view, runner)

    async def handle_all(self, events: list, view: UnitView, runner: UnitRunner) -> list:
        """Everything that waited for this unit, in one turn: the engine passes the wake-ups that came in while the
        unit was busy. The most important one picks the turn; the others are told in its situation."""
        if view.unit.kind != UnitKind.LEAF or view.project.status != ProjectStatus.RUNNING:
            return []
        me = view.unit.id
        changes = Changes(view.history)
        routed = changes.waiting(me)  # each change is told once, in the first turn that starts after it came
        events = [e for e in events if e.seq not in changes.taken and e.seq not in {r.seq for r in routed}
                  and not isinstance(e, ev.LimitDecided)] + routed
        if (decided := limits.untold(view.history, me)) is not None:  # so it is in the first turn after it, whatever starts that
            events.append(decided)
        if (view.parent_id is not None and not has_child_identity(view.history, me)
                and all(isinstance(e, ev.ChangeRouted) for e in events)):
            return []  # not started: the first turn reads the changed contract
        wakes = [w for e in events if (w := self._wake(e, view)) is not None
                 and not (isinstance(e, ev.ReworkRouted) and obsolete(view.history, me, e))]
        if not wakes:
            return []
        turn = min((w.turn for w in wakes), key=list(PURPOSES).index)
        first = [w for w in wakes if w.turn == turn]
        values = {k: "\n\n".join(dict.fromkeys(w.values[k] for w in first)) for k in first[0].values}
        others = "\n".join(f"- {HEADS[w.turn]}{next(iter(w.values.values()), '')}" for w in wakes if w.turn not in (turn, "start"))
        return await self._run(view, runner, turn, purpose=PURPOSES[turn], others=others,
                               handles=[e.seq for e in events if isinstance(e, (ev.ChangeRouted, ev.LimitDecided))], **values)

    def _wake(self, event, view: UnitView) -> Wake | None:
        me = view.unit.id
        match event:
            case ev.ChildIdentityWritten() if event.unit_id == me:
                return Wake("start", {})
            case ev.ContractSigned() if event.unit_id == me and view.parent_id is None and not any(
                    isinstance(e, ev.ContractSigned) and e.unit_id == me and e.seq < event.seq for e in view.history):
                return Wake("start", {})
            case ev.UnitUnblocked() if event.unit_id == me:
                cv = child_view(view)
                inputs = "\n".join(f"- {i.name} at {i.path}" for i in (cv.inputs if cv else ()) if i.published)
                return Wake("unblocked", {"inputs": f"{inputs}\nRead them as they are now: some may have changed since you "
                                                    "last looked." if inputs else "(see your situation)"})
            case ev.SplitDecided(verdict=v) if event.unit_id == me and v.verdict == Verdict.REJECT:
                return Wake("split_decided", {
                    "reason": f"{v.reason}\n\n" + (
                        "Correct the plan as this says, call propose_split again with the whole plan, and end the turn. If the "
                        "correction shows that you can do the job alone after all, finish it yourself."
                        if v.again else "Continue the work as one unit within your contract."),
                    "verdict": "the plan is sent back to be corrected" if v.again else "rejected"})
            case ev.BudgetRequestDecided() if event.unit_id == me:
                said = (f"granted {render.budget(event.granted)}" if event.granted is not None else "refused")
                return Wake("budget_decided", {"decision": said, "reason": event.reason})
            case ev.LimitDecided() if event.unit_id == me:
                report = limits.report_of(view.history, event)
                limit = f"{report.limit.kind.value}: {report.limit.evidence}"
                if event.remedy == Remedy.FRESH_WORKER:
                    return Wake("fresh_worker", {"guidance": event.guidance + _still_settled(view.history, me), "limit": limit, "done": report.done, "left": report.left,
                                                 "tried": report.tried or "(nothing named)", "checks": checks(view.history, me)})
                return Wake("limit_decided", {"decision": f"{event.reason}\n{NEXT[event.remedy]}\n{event.guidance}".strip(),
                                              "limit": limit})
            case ev.ReworkRouted() if event.to_unit_id == me:
                return Wake("rework", {"reason": event.reason})
            case ev.ChangeRouted(route=route) if route.to_existing_child == me:
                return Wake("change_request", {"change": route.reason})
            case ev.S2MessagePosted() if me in event.delivered_to:
                return Wake("notice", {"notices": f"[{event.topic}] {event.text}"})
        return None

    async def _run(self, view: UnitView, runner: UnitRunner, turn: str, *, purpose: str, others: str = "",
                   handles: list[int], **values) -> list:
        """One leaf turn. Whether it delivered is judged after its events are in, by `LeafWatchDriver`
        (continue turns, then an escalation). A leaf that says it is blocked is escalated at once."""
        result = await self.act(runner, view, turn, purpose=purpose, schema=OUTCOME_SCHEMA, handles=handles,
                                situation=(f"This came in as well; take care of all of it in this turn:\n{others}\n\n"
                                           if others else "") + leaf_situation(view), **values)
        return after_turn(self, view, result, runner)
