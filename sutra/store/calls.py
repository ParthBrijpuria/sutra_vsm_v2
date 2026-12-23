"""A unit's agent calls, read from the event log (docs/vsm-view.md, the role panel).

Each `AgentCallStarted` / `AgentCallFinished` pair is one call. Its events are the unit's events from its
start up to the next call on the unit: calls on one unit run one at a time (any-time calls excepted), so
that range holds what the call's tools appended while it ran and what its driver submitted after it.
"""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel

from sutra.core import events as e
from sutra.core.domain import Role
from sutra.store.projection import ProjectState


class CallRecord(BaseModel):
    call_id: str
    unit_id: str
    role: Role
    purpose: str
    model: str
    session_id: str
    started_at: datetime
    finished_at: datetime | None = None  # None while it runs
    duration_ms: int | None = None
    turns: int | None = None
    cost_usd: float | None = None
    ok: bool | None = None  # None while it runs
    error: str = ""
    started_seq: int
    finished_seq: int | None = None
    parent_call_id: str = ""  # the call whose job this call does a part of, or joins
    part: str = ""  # the part's title
    events_to_seq: int  # the call's events: this unit's events with started_seq <= seq <= events_to_seq


def unit_calls(state: ProjectState, unit_id: str, role: Role | None = None) -> list[CallRecord]:
    """The unit's calls (one role's, if given), oldest first."""
    calls: dict[str, CallRecord] = {}
    starts: list[int] = []  # seqs of every call started on this unit, any role
    for ev in state.history:
        if ev.unit_id != unit_id:
            continue
        if isinstance(ev, e.AgentCallStarted):
            starts.append(ev.seq)
            calls[ev.call_id] = CallRecord(
                call_id=ev.call_id, unit_id=unit_id, role=ev.role, purpose=ev.purpose, model=ev.model,
                session_id=ev.session_id, started_at=ev.ts, started_seq=ev.seq, events_to_seq=state.last_seq,
                parent_call_id=ev.parent_call_id, part=ev.part)
        elif isinstance(ev, e.AgentCallFinished) and ev.call_id in calls:
            c = calls[ev.call_id]
            c.finished_at, c.finished_seq, c.ok, c.error = ev.ts, ev.seq, ev.ok, ev.error
            c.duration_ms, c.turns, c.cost_usd = ev.duration_ms, ev.turns, ev.cost_usd
            if c.part:
                c.events_to_seq = ev.seq  # parts run side by side: what follows may be another's
    for c in calls.values():
        later = [s for s in starts if s > c.started_seq]
        if later and c.finished_seq is not None and not c.part:
            c.events_to_seq = max(c.finished_seq, later[0] - 1)
    return [c for c in calls.values() if role is None or c.role == role]


def find_call(state: ProjectState, call_id: str) -> CallRecord | None:
    started = next((ev for ev in state.history if isinstance(ev, e.AgentCallStarted) and ev.call_id == call_id), None)
    if started is None or started.unit_id is None:
        return None
    return next(c for c in unit_calls(state, started.unit_id) if c.call_id == call_id)
