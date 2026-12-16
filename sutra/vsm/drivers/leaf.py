"""The leaf unit's driver: starts and resumes the work (Q20, Q41).

The leaf acts through Sutra MCP tools (report_progress, publish_interface, post_to_s2,
raise_conflict, propose_split, submit_deliverable). Those tool calls become events in the
MCP server, so this driver returns no events of its own: it only runs the turns.

Wakes on:
- ChildIdentityWritten for this unit (its first turn; the engine gates on it), or the root's
  ContractSigned when the root does the work itself
- UnitUnblocked: inputs became available
- SplitDecided on this unit with verdict reject: keep working as one unit
- ReworkRouted to this unit: fix and resubmit
- S2MessagePosted delivered to this unit: coordination notices (one job per recipient)
- ChangeRouted to this unit: make its part of a change request
"""

from __future__ import annotations

from pydantic import ValidationError

from sutra.core import events as ev
from sutra.core.documents import Verdict
from sutra.core.domain import ProjectStatus, Role, UnitKind
from sutra.core.views import UnitRunner, UnitView
from sutra.vsm.drivers.base import BaseDriver
from sutra.vsm.decisions import LeafOutcome, LeafStatus
from sutra.vsm.manifest import manifest_help
from sutra.vsm.situation import child_view, situation
from sutra.vsm.structured import answer_of, schema_of


class LeafDriver(BaseDriver):
    role = Role.LEAF
    trigger_types = ("child_identity_written", "contract_signed", "unit_unblocked", "split_decided",
                     "rework_routed", "s2_message_posted", "change_routed")

    def target_unit(self, event, state) -> str | None:
        if isinstance(event, ev.ReworkRouted):
            return event.to_unit_id
        if isinstance(event, ev.S2MessagePosted):
            return list(event.delivered_to) or None  # one job per recipient (orchestrator Q8)
        if isinstance(event, ev.ChangeRouted):
            return event.route.to_existing_child
        return event.unit_id

    async def handle(self, event, view: UnitView, runner: UnitRunner) -> list:
        if view.unit.kind != UnitKind.LEAF or view.project.status != ProjectStatus.RUNNING:
            return []
        me = view.unit.id
        match event:
            case ev.ChildIdentityWritten() if event.unit_id == me:
                await self._run(view, runner, "start", purpose="start work")
            case ev.ContractSigned() if event.unit_id == me and view.parent_id is None:
                await self._run(view, runner, "start", purpose="start work")
            case ev.UnitUnblocked() if event.unit_id == me:
                cv = child_view(view)
                inputs = "\n".join(f"- {i.name} at {i.path}" for i in (cv.inputs if cv else ()) if i.published)
                await self._run(view, runner, "unblocked", purpose="inputs available", cv=cv,
                                inputs=inputs or "(see your situation)")
            case ev.SplitDecided(verdict=v) if event.unit_id == me and v.verdict == Verdict.REJECT:
                await self._run(view, runner, "split_decided", purpose="split rejected", verdict="rejected",
                                reason=v.reason, next_step="Continue the work as one unit within your contract.")
            case ev.ReworkRouted() if event.to_unit_id == me:
                await self._run(view, runner, "rework", purpose="rework", reason=event.reason)
            case ev.ChangeRouted(route=route) if route.to_existing_child == me:
                await self._run(view, runner, "change_request", purpose="change request", change=route.reason)
            case ev.S2MessagePosted() if me in event.delivered_to:
                await self._run(view, runner, "notice", purpose="coordination notice",
                                notices=f"[{event.topic}] {event.text}")
        return []

    async def _run(self, view: UnitView, runner: UnitRunner, turn: str, *, purpose: str, cv=None, **values) -> None:
        """One leaf turn, then up to LEAF_CONTINUES `continue` turns while the leaf reports it isn't
        finished. A turn with no readable outcome counts as finished (the leaf acted through its tools)."""
        here = situation(view, cv)
        if view.parent_id is None:  # the root does the work itself: it also writes the deliverable manifest
            here += "\n\n" + manifest_help()
        result = await self.act(runner, view, turn, purpose=purpose, schema=OUTCOME_SCHEMA, situation=here, **values)
        for _ in range(LEAF_CONTINUES):
            outcome = _outcome(result)
            if outcome is None or outcome.status != LeafStatus.NEEDS_MORE_TURNS:
                return
            result = await self.act(runner, view, "continue", purpose="continue work", schema=OUTCOME_SCHEMA,
                                    left=outcome.note or "(you didn't say)")


LEAF_CONTINUES = 3
OUTCOME_SCHEMA = schema_of(LeafOutcome)


def _outcome(result) -> LeafOutcome | None:
    raw = answer_of(result)
    if raw is None:
        return None
    try:
        return LeafOutcome.model_validate(raw)
    except ValidationError:
        return None
