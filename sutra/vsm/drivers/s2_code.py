"""The code part of S2 reacting to the log (Q37, Q37a): no agent calls.

- InterfaceRegistered on a unit: each consumer still waiting gets UnitBlocked.
- InterfacePublished (valid) by an operational unit: consumers it releases get UnitUnblocked;
  a changed re-publish is announced to them once the provider's audit passed (`lifecycle.change_notices`).
- DeliverableSubmitted by an operational unit: whatever lies in the places it promised to its siblings, and is valid,
  is published by Sutra if the unit didn't (or changed it since), so nobody waits for a step an agent forgot.
- S2MessagePosted by an operational unit with no recipients yet (what `post_to_s2` writes): S2
  routes it. A message that names interfaces, in its topic or text, goes to the other parties of
  those interfaces; any other goes to every other operational unit. The routed copy is
  posted by the coordinating unit, so recipients never learn the sender.
"""

from __future__ import annotations

import asyncio
import re
from pathlib import Path

from sutra.core import events as ev
from sutra.core.domain import Role
from sutra.core.views import UnitRunner, UnitView
from sutra.vsm.drivers.base import BaseDriver
from sutra.vsm.interfaces import check_interface
from sutra.vsm.manifest import digest
from sutra.vsm.s2 import Coordinator


class S2CoordinationDriver(BaseDriver):
    role = Role.S2
    trigger_types = ("interface_registered", "interface_published", "s2_message_posted", "deliverable_submitted")

    def target_unit(self, event, state) -> str | None:
        if isinstance(event, ev.InterfaceRegistered):
            return event.unit_id
        if isinstance(event, ev.S2MessagePosted) and event.delivered_to:
            return None  # already routed
        unit = state.units.get(event.unit_id) if event.unit_id else None
        return unit.parent_id if unit else None

    def _before(self, view: UnitView, seq: int) -> Coordinator:
        return Coordinator.from_events(view.project.id, view.unit.id, [e for e in view.history if e.seq < seq],
                                       now=self.now)

    async def handle(self, event, view: UnitView, runner: UnitRunner) -> list:
        match event:
            case ev.InterfaceRegistered() if event.unit_id == view.unit.id:
                return self.blocks(view, event)
            case ev.InterfacePublished(valid=True):
                return self.release(view, event)
            case ev.DeliverableSubmitted():
                return await asyncio.to_thread(self.publish, view, event)
            case ev.S2MessagePosted(delivered_to=[]) if event.unit_id != view.unit.id:
                return self.route(view, event)
        return []

    def blocks(self, view: UnitView, event: ev.InterfaceRegistered) -> list:
        before = self._before(view, event.seq)
        was = {u: before.graph.blocked_on(u) for u in event.interface.consumers}
        before.apply(event)
        out = []
        for consumer in sorted(event.interface.consumers):
            waiting = before.graph.blocked_on(consumer)
            if waiting and waiting != was.get(consumer):
                out.append(ev.UnitBlocked(**self.base(view, consumer), waiting_for=waiting))
        return out

    def publish(self, view: UnitView, event: ev.DeliverableSubmitted) -> list:
        workspace, out = Path(view.project.workspace), []
        s2 = self._before(view, event.seq + 1)
        for spec in s2.registry.provided_by(event.unit_id):
            if not (workspace / spec.path).exists() or check_interface(view.history, event.unit_id, spec.id, spec.path,
                                                                       workspace):
                continue
            now = digest(workspace / spec.path)
            last = next((e for e in reversed(view.history) if isinstance(e, ev.InterfacePublished) and e.valid
                         and e.interface_id == spec.id), None)
            if last is None or last.digest not in ("", now):
                out.append(ev.InterfacePublished(**self.base(view, event.unit_id), interface_id=spec.id, path=spec.path,
                                                 valid=True, problems=[], digest=now))
        return out

    def release(self, view: UnitView, event: ev.InterfacePublished) -> list:
        s2 = self._before(view, event.seq)
        iid = event.interface_id
        if iid not in s2.registry or event.unit_id not in s2.children:
            return []
        return [ev.UnitUnblocked(**self.base(view, u)) for u in s2.graph.publish(iid)]

    def route(self, view: UnitView, event: ev.S2MessagePosted) -> list:
        s2 = self._before(view, event.seq + 1)
        sender = event.unit_id
        if sender not in s2.children:
            return []
        # about interfaces, by id anywhere in the message: only their parties are woken (real X2: a note about one
        # unit's files cost five others a turn each to answer "not mine")
        named = [s for s in s2.registry.all() if re.search(rf"(?<!\w){re.escape(s.id)}(?!\w)", f"{event.topic} {event.text}")]
        parties = {u for s in named for u in (s.provider, *s.consumers)} if named else set(s2.children)
        recipients = sorted(parties - {sender})
        if not recipients:
            return []
        return [ev.S2MessagePosted(**self.base(view, view.unit.id), topic=event.topic, text=event.text,
                                   delivered_to=recipients)]
