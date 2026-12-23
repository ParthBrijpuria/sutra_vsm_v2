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
from sutra.core.changes import DONE_STATES
from sutra.core.domain import CheckLevel, Role, UnitState
from sutra.vsm.history import Tree, UnitRecord

CHANGE_NOTICE_TOPIC = "interface_changed"


def audit_level(tree: Tree, unit_id: str) -> str:
    return "root" if unit_id == tree.root_id else "unit"


def passed_events(tree: Tree, unit_id: str, base: Callable[[str | None], dict], reason: str = "") -> list[ev.EventBase]:
    """Events after the unit's own S3* passed its deliverable."""
    out: list[ev.EventBase] = []
    # its own children are now accepted as part of it
    for child in sorted(tree.children(unit_id), key=lambda u: u.id):
        if child.state == UnitState.DELIVERED:
            out.append(ev.CheckRecorded(**base(child.id), level=CheckLevel.PARENT, passed=True))
            out.append(ev.UnitStateChanged(**base(child.id), state=UnitState.ACCEPTED))
    out.append(ev.CheckRecorded(**base(unit_id), level=CheckLevel.UNIT, passed=True))
    out.append(ev.UnitStateChanged(**base(unit_id), state=UnitState.DELIVERED, reason=reason))
    if unit_id == tree.root_id:
        for u in [tree.units[unit_id], *sorted(tree.descendants(unit_id), key=lambda r: (r.depth, r.id))]:
            if u.state != UnitState.FINAL:
                out.append(ev.CheckRecorded(**base(u.id), level=CheckLevel.ROOT, passed=True))
                out.append(ev.UnitStateChanged(**base(u.id), state=UnitState.FINAL))
    return out


def _waits_for_inputs(history, unit_id: str) -> bool:
    waits = False
    for e in history:
        if e.unit_id == unit_id and isinstance(e, ev.UnitBlocked | ev.UnitUnblocked | ev.DeliverableSubmitted):
            if isinstance(e, ev.DeliverableSubmitted):
                return False
            waits = isinstance(e, ev.UnitBlocked)
    return waits


def change_notices(history, tree: Tree, unit_id: str, base: Callable[[str | None], dict]) -> list[ev.EventBase]:
    """Tell the consumers of what this unit provides that it changed: once, now that the unit's audit passed, and only
    when the published file is different (I6). A delivered consumer is reopened, so its parent waits for its answer;
    whether it must submit again is its own decision (`LeafWatchDriver`)."""
    parent = tree.units[unit_id].parent_id
    if parent is None:
        return []
    passed = max((e.seq for e in history if isinstance(e, ev.AuditCompleted) and e.result.unit_id == unit_id
                  and e.result.passed), default=0)
    specs = {e.interface.id: e.interface for e in history if isinstance(e, ev.InterfaceRegistered)
             and e.unit_id == parent}
    out: list[ev.EventBase] = []
    for iid, spec in sorted(specs.items()):
        published = [e for e in history if isinstance(e, ev.InterfacePublished) and e.valid and e.interface_id == iid
                     and e.unit_id == unit_id]
        if not published or published[-1].seq < passed:
            continue
        known = next((e for e in reversed(published) if e.seq < passed), published[0])
        new = published[-1]
        if new is known or (new.digest and new.digest == known.digest):
            continue
        text = (f"Input '{spec.name}' at {spec.path} changed. Read it again. If your files still fit it, change nothing "
                "and report \"submitted\". If they don't, update them and submit again.")
        told = []
        for consumer in sorted(set(spec.consumers) & tree.units.keys()):
            if tree.units[consumer].stopped:
                continue
            if not any(isinstance(e, ev.AgentCallStarted) and e.unit_id == consumer and e.seq < new.seq
                       for e in history):
                continue  # not started yet: it will read the new version
            if _waits_for_inputs(history, consumer):
                continue  # it has built nothing on this yet; it reads all its inputs when the last one arrives
            if tree.children(consumer):
                out += rework_events(tree, parent, consumer, text, base)
                continue
            told.append(consumer)
            if tree.units[consumer].state in DONE_STATES:
                out.append(ev.UnitStateChanged(**base(consumer), state=UnitState.WORKING,
                                               reason=f"Its input '{spec.name}' changed"))
        if told:
            out.append(ev.S2MessagePosted(**base(parent), topic=CHANGE_NOTICE_TOPIC, text=text, delivered_to=told))
    return out


def unread_notice(history, unit_id: str) -> bool:
    """An input of this unit changed and no turn of it has started since."""
    last = next((e for e in reversed(history) if (isinstance(e, ev.AgentCallStarted) and e.unit_id == unit_id
                 and e.role == Role.LEAF) or (isinstance(e, ev.S2MessagePosted) and e.topic == CHANGE_NOTICE_TOPIC
                                              and unit_id in e.delivered_to)), None)
    return isinstance(last, ev.S2MessagePosted)


def waits_for_stopped(history, tree: Tree, unit_id: str) -> set[str]:
    """The units the user stopped that were to make an input this unit still waits for: it won't come."""
    if not _waits_for_inputs(history, unit_id):
        return set()
    waiting = next(e.waiting_for for e in reversed(history) if isinstance(e, ev.UnitBlocked) and e.unit_id == unit_id)
    came = {e.interface_id for e in history if isinstance(e, ev.InterfacePublished) and e.valid}
    makers = {e.interface.provider for e in history if isinstance(e, ev.InterfaceRegistered)
              and e.interface.id in set(waiting) - came}
    return {m for m in makers if m in tree.units and tree.units[m].stopped}


def missing(tree: Tree, unit_id: str) -> list[UnitRecord]:
    """The direct children the user stopped before they were done: their work won't come."""
    return [k for k in tree.children(unit_id) if k.stopped and k.state not in DONE_STATES]


def all_in(tree: Tree, unit_id: str) -> bool:
    """Every direct child is Delivered or better, or was stopped by the user."""
    return all(k.stopped or k.state in DONE_STATES for k in tree.children(unit_id))


def ready_to_integrate(tree: Tree, unit_id: str) -> bool:
    """No direct child is still at work, and since the unit last submitted an integration a child delivered work that
    awaits acceptance, or was stopped."""
    kids, gone = tree.children(unit_id), missing(tree, unit_id)
    if not kids or not all_in(tree, unit_id):
        return False
    news = [k.stopped for k in gone]
    if any(k.state == UnitState.DELIVERED for k in kids):
        news.append(max(k.last_delivered_seq for k in kids))
    return tree.units[unit_id].last_submitted_seq < max(news, default=0)


def rework_events(tree: Tree, from_unit: str, to_unit: str, reason: str,
                  base: Callable[[str | None], dict], agreed: str = "") -> list[ev.EventBase]:
    """One level down (Q32): a failed parent check on the child, the rework, and Working."""
    out: list[ev.EventBase] = []
    child = tree.units[to_unit]
    if to_unit != from_unit:
        out.append(ev.CheckRecorded(**base(to_unit), level=CheckLevel.PARENT, passed=False))
    out.append(ev.ReworkRouted(**base(from_unit), from_unit_id=from_unit, to_unit_id=to_unit, reason=reason, agreed=agreed))
    if child.state != UnitState.WORKING:
        out.append(ev.UnitStateChanged(**base(to_unit), state=UnitState.WORKING, reason=f"Rework: {reason[:120]}"))
    return out


def basefn(project_id: str, now: Callable[[], datetime]) -> Callable[[str | None], dict]:
    return lambda unit_id: {"ts": now(), "project_id": project_id, "unit_id": unit_id}
