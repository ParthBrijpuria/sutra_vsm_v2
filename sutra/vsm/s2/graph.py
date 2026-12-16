"""S2 dependency graph: blocks operational units until their inputs exist (Q37, Q37a).

Nodes are a unit's operational units. Each interface adds provider -> consumer edges.
A consumer is blocked until every interface it consumes has been published. An interface
that would close a cycle is refused, because no order could ever release it.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field


class CycleError(ValueError):
    """Adding an interface would create a dependency cycle."""

    def __init__(self, interface_id: str, cycle: list[str]):
        self.interface_id = interface_id
        self.cycle = cycle
        super().__init__(f"interface {interface_id!r} would create a cycle: {' -> '.join(cycle)}")


@dataclass
class _Edge:
    interface_id: str
    provider: str
    consumer: str


@dataclass
class DependencyGraph:
    units: set[str] = field(default_factory=set)
    _edges: list[_Edge] = field(default_factory=list)
    _published: set[str] = field(default_factory=set)
    _consumes: dict[str, set[str]] = field(default_factory=lambda: defaultdict(set))

    def copy(self) -> DependencyGraph:
        g = DependencyGraph(units=set(self.units), _edges=list(self._edges), _published=set(self._published))
        for k, v in self._consumes.items():
            g._consumes[k] = set(v)
        return g

    # ------------------------------------------------------------ building
    def add_unit(self, unit_id: str) -> None:
        self.units.add(unit_id)

    def add_interface(self, interface_id: str, provider: str, consumers: list[str]) -> None:
        """Register provider -> consumer edges. Raises CycleError and changes nothing on a cycle."""
        for consumer in consumers:
            if consumer == provider:
                raise CycleError(interface_id, [provider, provider])
            path = self._path(consumer, provider)
            if path is not None:
                raise CycleError(interface_id, [provider, *path])
        self.units.add(provider)
        for consumer in consumers:
            self.units.add(consumer)
            self._edges.append(_Edge(interface_id, provider, consumer))
            self._consumes[consumer].add(interface_id)

    def _successors(self, unit_id: str) -> set[str]:
        return {e.consumer for e in self._edges if e.provider == unit_id}

    def _path(self, start: str, goal: str) -> list[str] | None:
        """A path start -> ... -> goal over existing edges, or None."""
        stack: list[tuple[str, list[str]]] = [(start, [start])]
        seen: set[str] = set()
        while stack:
            node, path = stack.pop()
            if node == goal:
                return path
            if node in seen:
                continue
            seen.add(node)
            for nxt in sorted(self._successors(node)):
                stack.append((nxt, [*path, nxt]))
        return None

    # ------------------------------------------------------------ block and release
    def blocked_on(self, unit_id: str) -> list[str]:
        """Interface ids this unit still waits for, sorted."""
        return sorted(self._consumes.get(unit_id, set()) - self._published)

    def is_blocked(self, unit_id: str) -> bool:
        return bool(self.blocked_on(unit_id))

    def is_published(self, interface_id: str) -> bool:
        return interface_id in self._published

    def publish(self, interface_id: str) -> list[str]:
        """Mark an interface published. Returns the units this release unblocks, sorted."""
        was_blocked = {u for u in self.units if self.is_blocked(u)}
        self._published.add(interface_id)
        return sorted(u for u in was_blocked if not self.is_blocked(u))

    def ready_units(self) -> list[str]:
        return sorted(u for u in self.units if not self.is_blocked(u))

    def topological_order(self) -> list[str]:
        """Units in an order that respects every dependency (ties broken by id)."""
        indegree = {u: 0 for u in self.units}
        pairs = {(e.provider, e.consumer) for e in self._edges}
        for _, consumer in pairs:
            indegree[consumer] += 1
        order: list[str] = []
        ready = sorted(u for u, d in indegree.items() if d == 0)
        while ready:
            node = ready.pop(0)
            order.append(node)
            for provider, consumer in sorted(pairs):
                if provider == node:
                    indegree[consumer] -= 1
                    if indegree[consumer] == 0:
                        ready.append(consumer)
                        ready.sort()
        return order

    def consumers_of(self, interface_id: str) -> list[str]:
        return sorted({e.consumer for e in self._edges if e.interface_id == interface_id})
