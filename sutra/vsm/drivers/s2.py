"""The judgement part of S2 (Q37b, Q37c): the automatic check of `decision` posts and the
resolution of conflicts in meaning. Everything else in S2 is code (sutra.vsm.s2).

- BoardDecisionPosted tagged `decision` on a unit's board: S2 (Haiku) compares it with the
  decisions in force; a conflict becomes ConflictRaised(detected_by="auto_check").
- ConflictRaised on a unit: S2 proposes a resolution. Without a contract, budget or interface
  change it is settled (ConflictResolved, and the resolution is posted to the board tagged
  `resolution`, which is not re-checked). Otherwise it is escalated: S3 decides (Q37c).
"""

from __future__ import annotations

from sutra.core import events as ev
from sutra.core.documents import BoardDecision
from sutra.core.domain import Role
from sutra.core.views import UnitRunner, UnitView
from sutra.vsm.decisions import ConflictResolution, DecisionCheck
from sutra.vsm.drivers.base import BaseDriver
from sutra.vsm.s2 import Coordinator
from sutra.vsm.s2.board import DECISION_TAG

RESOLUTION_TAG = "resolution"


class S2Driver(BaseDriver):
    role = Role.S2
    trigger_types = ("board_decision_posted", "conflict_raised")

    def target_unit(self, event, state) -> str | None:
        if isinstance(event, ev.BoardDecisionPosted):
            return event.board_of
        return event.unit_id

    def _coordinator(self, view: UnitView, before_seq: int) -> Coordinator:
        history = [e for e in view.history if e.seq < before_seq] if before_seq else view.history
        return Coordinator.from_events(view.project.id, view.unit.id, history, now=self.now)

    async def handle(self, event, view: UnitView, runner: UnitRunner) -> list:
        match event:
            case ev.BoardDecisionPosted(board_of=b, decision=d) if b == view.unit.id and d.tag == DECISION_TAG:
                return await self.check_decision(view, runner, event)
            case ev.ConflictRaised() if event.unit_id == view.unit.id:
                return await self.resolve(view, runner, event)
        return []

    async def check_decision(self, view: UnitView, runner: UnitRunner, event: ev.BoardDecisionPosted) -> list:
        s2 = self._coordinator(view, event.seq)
        check = s2.board.post(event.decision)
        if check is None:
            return []
        existing = {d.id: d for d in check.existing}
        result = await self.decide(
            runner, view, "check_decision", DecisionCheck, purpose="decision check",
            check=lambda r: [f"unknown decision ids: {[i for i in r.conflicting_ids if i not in existing]}"]
            if any(i not in existing for i in r.conflicting_ids) else [],
            new_decision=f"[{event.decision.id}] {event.decision.text}",
            existing="\n".join(f"{d.id}: {d.text}" for d in check.existing),
        )
        if not result.conflicts:
            return []
        return s2.conflict_from_check(check, result.conflicting_ids, result.description or "Conflicting decisions",
                                      result.proposed_fix, result.needs_contract_change)

    async def resolve(self, view: UnitView, runner: UnitRunner, event: ev.ConflictRaised) -> list:
        s2 = self._coordinator(view, 0)
        cf = event.conflict
        if cf.id not in s2.open_conflicts:
            return []
        decisions = "\n".join(f"{d.id}: {d.text}" for d in s2.board.in_force()) or "(none)"
        interfaces = "\n".join(f"- {s.name} [{s.id}] at {s.path}: {s.description}" for s in s2.registry.all()) \
            or "(none)"
        conflict_text = cf.description + (f"\nProposed fix so far: {cf.proposed_fix}" if cf.proposed_fix else "")
        res = await self.decide(runner, view, "resolve_conflict", ConflictResolution, purpose="resolve conflict",
                                conflict=conflict_text, decisions=decisions, interfaces=interfaces)
        escalate = res.needs_contract_change or cf.needs_contract_change
        out = s2.resolve_conflict(cf.id, res.resolution, escalate=escalate, withdraw=res.replaces_decision_ids)
        if not escalate:
            decision = BoardDecision(id=f"{cf.id}-res", text=res.resolution, tag=RESOLUTION_TAG,
                                     posted_by=view.unit.id)
            out.append(ev.BoardDecisionPosted(**self.base(view, view.unit.id), decision=decision,
                                              board_of=view.unit.id))
        return out


__all__ = ["S2Driver", "RESOLUTION_TAG"]
