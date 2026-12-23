"""S2 interface registry: shape checks on publish and change notices to consumers (Q37a).

S2 enforces an interface's shape (and that it is published where the contract says),
and only announces changes: a consumer is told that an input it already received has
changed, but is never told who changed it (ADR 0002).
"""

from __future__ import annotations

import hashlib
import json
import posixpath
from dataclasses import dataclass, field

from sutra.core.documents import InterfaceSpec
from sutra.vsm.s2.shape import check_shape


class UnknownInterface(KeyError):
    pass


def normalise_path(path: str) -> str:
    p = path.replace("\\", "/").strip()
    return posixpath.normpath(p) if p else p


@dataclass
class PublishOutcome:
    interface_id: str
    valid: bool
    problems: list[str]
    changed: bool = False  # a previously valid version existed with different content
    notify: list[str] = field(default_factory=list)  # consumers to send a change notice to


@dataclass
class _Entry:
    spec: InterfaceSpec
    content_hash: str | None = None  # hash of the last valid publish


@dataclass
class InterfaceRegistry:
    _entries: dict[str, _Entry] = field(default_factory=dict)

    def register(self, spec: InterfaceSpec) -> list[str]:
        """Register or update a spec. On an update of a published interface, returns the
        consumers to notify (a contract change decided by S3, Q37c)."""
        old = self._entries.get(spec.id)
        if old is None:
            self._entries[spec.id] = _Entry(spec)
            return []
        changed = old.spec.model_dump() != spec.model_dump()
        old.spec = spec
        if changed and old.content_hash is not None:
            return sorted(spec.consumers)
        return []

    def get(self, interface_id: str) -> InterfaceSpec:
        try:
            return self._entries[interface_id].spec
        except KeyError as e:
            raise UnknownInterface(interface_id) from e

    def __contains__(self, interface_id: str) -> bool:
        return interface_id in self._entries

    def all(self) -> list[InterfaceSpec]:
        return [e.spec for _, e in sorted(self._entries.items())]

    def provided_by(self, unit_id: str) -> list[InterfaceSpec]:
        return [s for s in self.all() if s.provider == unit_id]

    def consumed_by(self, unit_id: str) -> list[InterfaceSpec]:
        return [s for s in self.all() if unit_id in s.consumers]

    def is_published(self, interface_id: str) -> bool:
        e = self._entries.get(interface_id)
        return e is not None and e.content_hash is not None

    def check(self, interface_id: str, path: str, content: str | bytes | None, *,
              folder: bool = False) -> list[str]:
        """Problems with publishing `content` at `path` for this interface (empty = valid). A folder has no shape."""
        spec = self.get(interface_id)
        problems: list[str] = []
        if normalise_path(path) != normalise_path(spec.path):
            problems.append(f"published at {path!r} but the contract says {spec.path!r}")
        if content is None:
            problems.append(f"nothing found at {path!r}")
            return problems
        if spec.shape and not folder:
            try:
                value = json.loads(content)
            except (ValueError, UnicodeDecodeError) as e:
                problems.append(f"not valid JSON: {e}")
                return problems
            problems.extend(check_shape(value, spec.shape))
        return problems

    def publish(
        self, interface_id: str, path: str, content: str | bytes | None, *, provider: str | None = None
    ) -> PublishOutcome:
        spec = self.get(interface_id)
        problems = self.check(interface_id, path, content)
        if provider is not None and provider != spec.provider:
            problems.insert(0, "this unit does not provide this interface")
        if problems:
            return PublishOutcome(interface_id, valid=False, problems=problems)
        raw = content.encode() if isinstance(content, str) else content
        digest = hashlib.sha256(raw or b"").hexdigest()
        entry = self._entries[interface_id]
        changed = entry.content_hash is not None and entry.content_hash != digest
        entry.content_hash = digest
        return PublishOutcome(
            interface_id, valid=True, problems=[], changed=changed,
            notify=sorted(spec.consumers) if changed else [],
        )

    def mark_published(self, interface_id: str, content_hash: str = "replayed") -> None:
        """Replay helper: record a valid publish whose content is not available."""
        self._entries[interface_id].content_hash = content_hash
