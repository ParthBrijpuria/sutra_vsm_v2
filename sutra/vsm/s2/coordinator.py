"""The code part of one unit's S2: coordinates that unit's operational units (Q37, ADR 0002).

A `Coordinator` exists for every viable unit. It is rebuilt from the event log with
`apply()` (so crash recovery and replay give the same state), and each operation returns
the events to append. It never reveals siblings: `view_for()` is the only thing an
operational unit's prompt may be built from, and it carries no provider, consumer or author.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime

from sutra.core.documents import BoardDecision, Conflict, InterfaceSpec
from sutra.core.events import (
    BoardDecisionPosted,
    ConflictRaised,
    ConflictResolved,
    Event,
    InterfacePublished,
    InterfaceRegistered,
    S2MessagePosted,
    UnitBlocked,
    UnitCreated,
    UnitUnblocked,
)
from sutra.vsm.s2.board import BoardEntry, CheckRequest, DecisionBoard
from sutra.vsm.s2.graph import CycleError, DependencyGraph
from sutra.vsm.s2.ownership import FileOwnership, OwnershipConflict
from sutra.vsm.s2.pubsub import MessageRouter
from sutra.vsm.s2.registry import InterfaceRegistry

CHANGE_NOTICE_TOPIC = "interface_changed"
INTERFACES_DIR = "_interfaces"


def neutral_interface_path(parent_path: str, interface_id: str, filename: str) -> str:
    """Where an interface should live: under the parent's folder, not the provider's.

    A path inside the provider's unit folder would tell consumers which sibling made it
    (ADR 0002), so S3 places interfaces at ``<parent>/_interfaces/<id>/<filename>``.
    """
    return f"{parent_path.rstrip('/')}/{INTERFACES_DIR}/{interface_id}/{filename}"


class NotAChild(ValueError):
    pass


@dataclass(frozen=True)
class InterfaceView:
    """An interface as an operational unit sees it: no provider, no consumers."""

    id: str
    name: str
    description: str
    path: str
    shape: dict
    published: bool


@dataclass(frozen=True)
class ChildView:
    """Everything S2 lets one operational unit know (Q41)."""

    unit_id: str
    inputs: tuple[InterfaceView, ...]
    outputs: tuple[InterfaceView, ...]
    waiting_for: tuple[str, ...]
    decisions: tuple[BoardEntry, ...]
    owned_paths: tuple[str, ...]
    topics: tuple[str, ...]


def _now() -> datetime:
    return datetime.now(UTC)


@dataclass
class Coordinator:
    project_id: str
    unit_id: str  # the viable unit whose S2 this is
    now: Callable[[], datetime] = _now
    new_id: Callable[[str], str] = lambda prefix: f"{prefix}-{uuid.uuid4().hex[:8]}"
    children: set[str] = field(default_factory=set)
    graph: DependencyGraph = field(default_factory=DependencyGraph)
    registry: InterfaceRegistry = field(default_factory=InterfaceRegistry)
    ownership: FileOwnership = field(default_factory=FileOwnership)
    board: DecisionBoard = field(default_factory=DecisionBoard)
    router: MessageRouter = field(default_factory=MessageRouter)
    open_conflicts: dict[str, Conflict] = field(default_factory=dict)

    # ------------------------------------------------------------ replay
    @classmethod
    def from_events(cls, project_id: str, unit_id: str, events: Iterable[Event], **kw) -> Coordinator:
        c = cls(project_id=project_id, unit_id=unit_id, **kw)
        for e in events:
            c.apply(e)
        return c

    def apply(self, event: Event) -> None:
        """Fold one event into S2 state. Events that aren't about this S2 are ignored."""
        if event.project_id != self.project_id:
            return
        match event:
            case UnitCreated(parent_id=parent) if parent == self.unit_id and event.unit_id:
                self._add_child(event.unit_id, event.path)
            case InterfaceRegistered(interface=spec) if self._mine(spec, event.unit_id):
                self._add_interface(spec)
            case InterfacePublished(interface_id=iid, valid=True) if iid in self.registry:
                self.registry.mark_published(iid)
                self.graph.publish(iid)
            case BoardDecisionPosted(board_of=board, decision=d) if board == self.unit_id:
                if self.board.get(d.id) is None:
                    self.board.post(d)
            case ConflictRaised(conflict=cf) if event.unit_id == self.unit_id:
                self.open_conflicts[cf.id] = cf
            case ConflictResolved(conflict_id=cid) if event.unit_id == self.unit_id:
                for did in event.replaces:
                    self.board.withdraw(did)
                if not event.escalated_to_s3:
                    self.open_conflicts.pop(cid, None)
            case _:
                pass

    def _mine(self, spec: InterfaceSpec, event_unit: str | None) -> bool:
        return event_unit == self.unit_id or spec.provider in self.children

    def _add_child(self, child_id: str, path: str) -> None:
        self.children.add(child_id)
        self.graph.add_unit(child_id)
        if path:
            self.ownership.claim(child_id, path)

    def _add_interface(self, spec: InterfaceSpec) -> None:
        """Graph edges, registry entry and the provider's claim on the interface path."""
        if spec.id not in self.registry:
            self.graph.add_interface(spec.id, spec.provider, list(spec.consumers))
        self.registry.register(spec)
        if self.ownership.owner_of(spec.path) is None:
            self.ownership.claim(spec.provider, spec.path)

    def _require_child(self, unit_id: str) -> None:
        if unit_id not in self.children:
            raise NotAChild(f"{unit_id!r} is not an operational unit of {self.unit_id!r}")

    def _base(self, unit_id: str | None) -> dict:
        return {"ts": self.now(), "project_id": self.project_id, "unit_id": unit_id}

    # ------------------------------------------------------------ interfaces
    def register_interfaces(self, specs: list[InterfaceSpec]) -> list[Event]:
        """Register the interfaces of an approved split or first structure.

        Validates every spec before changing anything: provider and consumers must be
        operational units of this unit, the path must not sit in another unit's folder, and
        no spec may close a dependency cycle. The provider is given ownership of the path.
        Returns InterfaceRegistered events plus UnitBlocked for each newly blocked consumer.
        """
        trial = self.graph.copy()
        for spec in specs:
            self._require_child(spec.provider)
            for consumer in spec.consumers:
                self._require_child(consumer)
            owner = self.ownership.owner_of(spec.path)
            if owner is not None and owner != spec.provider:
                raise OwnershipConflict(spec.path, owner)
            trial.add_interface(spec.id, spec.provider, list(spec.consumers))  # may raise CycleError

        before = {u: set(self.graph.blocked_on(u)) for u in self.children}
        out: list[Event] = []
        for spec in specs:
            self._add_interface(spec)
            out.append(InterfaceRegistered(**self._base(self.unit_id), interface=spec))
        for unit in sorted(self.children):
            waiting = self.graph.blocked_on(unit)
            if waiting and set(waiting) != before.get(unit, set()):
                out.append(UnitBlocked(**self._base(unit), waiting_for=waiting))
        return out

    def initial_blocks(self) -> list[Event]:
        """UnitBlocked for every operational unit currently waiting (e.g. after replay)."""
        return [
            UnitBlocked(**self._base(u), waiting_for=self.graph.blocked_on(u))
            for u in sorted(self.children)
            if self.graph.is_blocked(u)
        ]

    def publish(self, unit_id: str, interface_id: str, path: str, content: str | bytes | None) -> list[Event]:
        """An operational unit publishes an interface. Shape is enforced; changes are announced."""
        self._require_child(unit_id)
        if interface_id not in self.registry:
            return [InterfacePublished(**self._base(unit_id), interface_id=interface_id, path=path,
                                       valid=False, problems=[f"unknown interface {interface_id!r}"])]
        outcome = self.registry.publish(interface_id, path, content, provider=unit_id)
        out: list[Event] = [InterfacePublished(**self._base(unit_id), interface_id=interface_id, path=path,
                                               valid=outcome.valid, problems=outcome.problems)]
        if not outcome.valid:
            return out
        for released in self.graph.publish(interface_id):
            out.append(UnitUnblocked(**self._base(released)))
        if outcome.notify:
            spec = self.registry.get(interface_id)
            out.append(S2MessagePosted(
                **self._base(self.unit_id), topic=CHANGE_NOTICE_TOPIC,
                text=f"Input '{spec.name}' at {spec.path} has changed. Re-read it before relying on it.",
                delivered_to=outcome.notify,
            ))
        return out

    # ------------------------------------------------------------ messages and board
    def subscribe(self, unit_id: str, topic: str) -> None:
        self._require_child(unit_id)
        self.router.subscribe(unit_id, topic)

    def post_message(self, sender: str, topic: str, text: str) -> list[Event]:
        self._require_child(sender)
        d = self.router.route(sender, topic, text)
        return [S2MessagePosted(**self._base(sender), topic=topic, text=text, delivered_to=list(d.recipients))]

    def post_decision(self, sender: str, text: str, tag: str = "decision",
                      decision_id: str | None = None) -> tuple[list[Event], CheckRequest | None]:
        """Post to the board. The returned check request (if any) goes to the S2 Haiku check."""
        self._require_child(sender)
        decision = BoardDecision(id=decision_id or self.new_id("b"), text=text, tag=tag, posted_by=sender)
        check = self.board.post(decision)
        return [BoardDecisionPosted(**self._base(sender), decision=decision, board_of=self.unit_id)], check

    # ------------------------------------------------------------ conflicts
    def raise_conflict(self, sender: str, description: str) -> list[Event]:
        """An operational unit flags a conflict (Q37b: agents can always flag one)."""
        self._require_child(sender)
        cf = Conflict(id=self.new_id("cf"), description=description, unit_ids=[sender])
        self.open_conflicts[cf.id] = cf
        return [ConflictRaised(**self._base(self.unit_id), conflict=cf, detected_by="agent")]

    def conflict_from_check(self, check: CheckRequest, conflicting_ids: list[str], description: str,
                            proposed_fix: str = "", needs_contract_change: bool = False) -> list[Event]:
        """The Haiku check found the new decision conflicts with decisions in force."""
        units = [check.new.posted_by]
        for did in conflicting_ids:
            d = self.board.get(did)
            if d is not None and d.posted_by not in units:
                units.append(d.posted_by)
        cf = Conflict(id=self.new_id("cf"), description=description, unit_ids=units,
                      proposed_fix=proposed_fix, needs_contract_change=needs_contract_change)
        self.open_conflicts[cf.id] = cf
        return [ConflictRaised(**self._base(self.unit_id), conflict=cf, detected_by="auto_check")]

    def resolve_conflict(self, conflict_id: str, resolution: str, *, escalate: bool,
                         withdraw: list[str] | None = None) -> list[Event]:
        """Record S2's resolution. `escalate` when a contract, budget or interface would change:
        S2 proposes and the parent's S3 decides (Q37c)."""
        if conflict_id not in self.open_conflicts:
            raise KeyError(conflict_id)
        replaces: list[str] = []
        if not escalate:
            self.open_conflicts.pop(conflict_id)
            replaces = [d for d in withdraw or [] if self.board.get(d) is not None]
            for did in replaces:
                self.board.withdraw(did)
        return [ConflictResolved(**self._base(self.unit_id), conflict_id=conflict_id,
                                 resolution=resolution, escalated_to_s3=escalate, replaces=replaces)]

    # ------------------------------------------------------------ views
    def _iview(self, spec: InterfaceSpec) -> InterfaceView:
        return InterfaceView(spec.id, spec.name, spec.description, spec.path, dict(spec.shape),
                             self.registry.is_published(spec.id))

    def view_for(self, unit_id: str) -> ChildView:
        self._require_child(unit_id)
        return ChildView(
            unit_id=unit_id,
            inputs=tuple(self._iview(s) for s in self.registry.consumed_by(unit_id)),
            outputs=tuple(self._iview(s) for s in self.registry.provided_by(unit_id)),
            waiting_for=tuple(self.graph.blocked_on(unit_id)),
            decisions=tuple(self.board.view()),
            owned_paths=tuple(self.ownership.claims_of(unit_id)),
            topics=tuple(self.router.topics_of(unit_id)),
        )

    def can_write(self, unit_id: str, path: str) -> bool:
        return self.ownership.can_write(unit_id, path)


__all__ = ["neutral_interface_path", "INTERFACES_DIR", "Coordinator", "ChildView", "InterfaceView", "CycleError", "NotAChild", "CHANGE_NOTICE_TOPIC"]
