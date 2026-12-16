"""The code part of S2 reacting to the log (Q37, Q37a): no agent calls.

- InterfaceRegistered on a unit: each consumer still waiting gets UnitBlocked.
- InterfacePublished (valid) by an operational unit: consumers it releases get UnitUnblocked;
  a re-publish of an interface consumers already had is announced to them (S2MessagePosted on
  topic `interface_changed`, naming neither the provider nor its folder).
- S2MessagePosted by an operational unit with no recipients yet (what `post_to_s2` writes): S2
  routes it. Topics are interface ids: a message on an interface's topic goes to the other parties
  of that interface; any other topic goes to every other operational unit. The routed copy is
  posted by the coordinating unit, so recipients never learn the sender.
"""

from __future__ import annotations

from sutra.core import events as ev
from sutra.core.domain import Role
from sutra.core.views import UnitRunner, UnitView
from sutra.vsm.drivers.base import BaseDriver
from sutra.vsm.s2 import Coordinator
from sutra.vsm.s2.coordinator import CHANGE_NOTICE_TOPIC


class S2CoordinationDriver(BaseDriver):
    role = Role.S2
    trigger_types = ("interface_registered", "interface_published", "s2_message_posted")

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

    def release(self, view: UnitView, event: ev.InterfacePublished) -> list:
        s2 = self._before(view, event.seq)
        iid = event.interface_id
        if iid not in s2.registry or event.unit_id not in s2.children:
            return []
        already = s2.registry.is_published(iid)
        out: list = [ev.UnitUnblocked(**self.base(view, u)) for u in s2.graph.publish(iid)]
        if already:
            spec = s2.registry.get(iid)
            if spec.consumers:
                out.append(ev.S2MessagePosted(
                    **self.base(view, view.unit.id), topic=CHANGE_NOTICE_TOPIC,
                    text=f"Input '{spec.name}' at {spec.path} was published again and may have changed. "
                         "Re-read it before relying on it.",
                    delivered_to=sorted(spec.consumers)))
        return out

    def route(self, view: UnitView, event: ev.S2MessagePosted) -> list:
        s2 = self._before(view, event.seq + 1)
        sender = event.unit_id
        if sender not in s2.children:
            return []
        if event.topic in s2.registry:
            spec = s2.registry.get(event.topic)
            parties = {spec.provider, *spec.consumers}
        else:
            parties = set(s2.children)
        recipients = sorted(parties - {sender})
        if not recipients:
            return []
        return [ev.S2MessagePosted(**self.base(view, view.unit.id), topic=event.topic, text=event.text,
                                   delivered_to=recipients)]
