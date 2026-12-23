"""Public interface check for other areas (orchestrator answer to VSM Q10).

Runtime's MCP server calls `check_interface` when a leaf calls `publish_interface`, so the
shape rules live in one place (S2's registry).
"""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

from sutra.core.events import EventBase, UnitCreated
from sutra.vsm.manifest import files_in
from sutra.vsm.s2 import Coordinator


def check_interface(events: Iterable[EventBase], unit_id: str, interface_id: str, path: str,
                    workspace: str | Path) -> list[str]:
    """Problems with `unit_id` publishing `interface_id` at `path` (relative to the workspace).

    Empty list = valid. Checks: the interface is registered with the unit's parent, the unit is
    its provider, the path is the contracted one, the file (or a folder with files) exists, and JSON content matches
    the declared shape.
    """
    history = list(events)
    created = next((e for e in history if isinstance(e, UnitCreated) and e.unit_id == unit_id), None)
    if created is None or created.parent_id is None:
        return [f"unit {unit_id!r} has no coordinating parent"]
    s2 = Coordinator.from_events(created.project_id, created.parent_id, history)
    if interface_id not in s2.registry:
        return [f"unknown interface {interface_id!r}"]
    if s2.registry.get(interface_id).provider != unit_id:
        return ["this unit does not provide this interface"]
    found = Path(workspace) / path
    folder = found.is_dir() and bool(files_in(found))
    return s2.registry.check(interface_id, path, b"" if folder else found.read_bytes() if found.is_file() else None,
                             folder=folder)
