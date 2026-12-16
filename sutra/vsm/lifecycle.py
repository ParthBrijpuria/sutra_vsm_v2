"""The unit lifecycle (Q28, Q30, Q32): Working -> Delivered -> Accepted -> Final.

- Delivered: the unit's own S3* passed its deliverable (check "unit").
- Accepted: the parent's S3* passed the parent's integrated deliverable, which includes this
  unit's work (check "parent").
- Final: the root's S3* passed the root deliverable (check "root" on every unit not yet Final).
A rejection from above sends a unit back to Working (the engine's projection clears its checks).
These functions are pure: given the tree folded from history, they return the events to append.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime

from sutra.core import events as ev
from sutra.core.domain import CheckLevel, UnitState
from sutra.vsm.history import Tree

DONE_STATES = (UnitState.DELIVERED, UnitState.ACCEPTED, UnitState.FINAL)


def audit_level(tree: Tree, unit_id: str) -> str:
    return "root" if unit_id == tree.root_id else "unit"


def passed_events(tree: Tree, unit_id: str, base: Callable[[str | None], dict]) -> list[ev.EventBase]:
    """Events after the unit's own S3* passed its deliverable."""
    out: list[ev.EventBase] = []
    # its own children are now accepted as part of it
    for child in sorted(tree.children(unit_id), key=lambda u: u.id):
        if child.state == UnitState.DELIVERED:
            out.append(ev.CheckRecorded(**base(child.id), level=CheckLevel.PARENT, passed=True))
            out.append(ev.UnitStateChanged(**base(child.id), state=UnitState.ACCEPTED))
    out.append(ev.CheckRecorded(**base(unit_id), level=CheckLevel.UNIT, passed=True))
    out.append(ev.UnitStateChanged(**base(unit_id), state=UnitState.DELIVERED))
    if unit_id == tree.root_id:
        for u in [tree.units[unit_id], *sorted(tree.descendants(unit_id), key=lambda r: (r.depth, r.id))]:
            if u.state != UnitState.FINAL:
                out.append(ev.CheckRecorded(**base(u.id), level=CheckLevel.ROOT, passed=True))
                out.append(ev.UnitStateChanged(**base(u.id), state=UnitState.FINAL))
    return out


def ready_to_integrate(tree: Tree, unit_id: str) -> bool:
    """All direct children are Delivered or better, at least one awaits acceptance, and the unit
    hasn't submitted an integration since the last child delivery."""
    kids = tree.children(unit_id)
    if not kids or any(k.state not in DONE_STATES for k in kids):
        return False
    if not any(k.state == UnitState.DELIVERED for k in kids):
        return False
    latest_delivery = max(k.last_delivered_seq for k in kids)
    return tree.units[unit_id].last_submitted_seq < latest_delivery


def rework_events(tree: Tree, from_unit: str, to_unit: str, reason: str,
                  base: Callable[[str | None], dict]) -> list[ev.EventBase]:
    """One level down (Q32): a failed parent check on the child, the rework, and Working."""
    out: list[ev.EventBase] = []
    child = tree.units[to_unit]
    if to_unit != from_unit:
        out.append(ev.CheckRecorded(**base(to_unit), level=CheckLevel.PARENT, passed=False))
    out.append(ev.ReworkRouted(**base(from_unit), from_unit_id=from_unit, to_unit_id=to_unit, reason=reason))
    if child.state != UnitState.WORKING:
        out.append(ev.UnitStateChanged(**base(to_unit), state=UnitState.WORKING, reason=f"Rework: {reason[:120]}"))
    return out


def working_events(tree: Tree, unit_id: str, reason: str, base: Callable[[str | None], dict]) -> list[ev.EventBase]:
    if tree.units[unit_id].state == UnitState.WORKING:
        return []
    return [ev.UnitStateChanged(**base(unit_id), state=UnitState.WORKING, reason=reason)]


def basefn(project_id: str, now: Callable[[], datetime]) -> Callable[[str | None], dict]:
    return lambda unit_id: {"ts": now(), "project_id": project_id, "unit_id": unit_id}
