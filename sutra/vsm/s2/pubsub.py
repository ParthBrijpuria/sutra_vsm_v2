"""S2 publish/subscribe routing between a unit's operational units (Q37).

Operational units never address each other. A unit posts to a topic on its parent's S2;
S2 delivers to the subscribers. The delivery list never contains the sender, and what
subscribers receive carries no sender (ADR 0002).
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field


@dataclass(frozen=True)
class Delivery:
    topic: str
    text: str
    recipients: tuple[str, ...]


@dataclass
class MessageRouter:
    _subs: dict[str, set[str]] = field(default_factory=lambda: defaultdict(set))

    def subscribe(self, unit_id: str, topic: str) -> None:
        self._subs[topic].add(unit_id)

    def unsubscribe(self, unit_id: str, topic: str | None = None) -> None:
        topics = [topic] if topic is not None else list(self._subs)
        for t in topics:
            self._subs[t].discard(unit_id)

    def subscribers(self, topic: str) -> list[str]:
        return sorted(self._subs.get(topic, set()))

    def topics_of(self, unit_id: str) -> list[str]:
        return sorted(t for t, units in self._subs.items() if unit_id in units)

    def route(self, sender: str, topic: str, text: str) -> Delivery:
        recipients = tuple(u for u in self.subscribers(topic) if u != sender)
        return Delivery(topic, text, recipients)
