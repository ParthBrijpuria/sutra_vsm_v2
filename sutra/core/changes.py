"""Where the running change requests are: which units they reached, which turns took them up, and whether a unit's
work answers them. One fold over the event log, used by the engine (when may the next change start, when may the
project be Ready) and the drivers (what must a turn include, which submission may be audited).

A change travels as `ChangeRouted` events. A unit without units of its own takes it up with a turn that names the
route (`AgentCallStarted.handles`); a unit with units of its own passes it on to them.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable

from sutra.core import events as ev
from sutra.core.domain import ProjectStatus, Role, UnitState

DONE_STATES = (UnitState.DELIVERED, UnitState.ACCEPTED, UnitState.FINAL)
CHANGE_PURPOSE = "change request"  # the purpose of a leaf's change turn


class Changes:
    def __init__(self, history: Iterable[ev.EventBase]) -> None:
        self.root: str | None = None
        self.running: set[str] = set()
        self.taken: dict[int, int] = {}  # seq of a ChangeRouted -> seq of the first turn that took it up
        self._began: dict[str, int] = {}  # a worker's call -> when it started
        self._kids: dict[str, list[str]] = defaultdict(list)
        self._parent: dict[str, str] = {}
        self._stopped: set[str] = set()  # by the user: nothing more comes from them
        self._state: dict[str, UnitState] = {}
        self._sent: dict[str, int] = {}  # unit -> its last submission
        self._delivered: dict[str, int] = {}
        self._reopened: dict[str, int] = {}  # unit -> when it was last sent back to work
        self._proposed: dict[str, int] = {}  # unit -> its last split proposal
        self._reached: dict[str, list] = defaultdict(list)  # unit -> ChangeRouted to it; at the root also the start
        self._passed_on: dict[tuple[str, str], int] = {}  # (unit, change) -> when it last routed it
        for e in history:
            self._apply(e)

    def _apply(self, e: ev.EventBase) -> None:
        match e:
            case ev.UnitCreated():
                self._state[e.unit_id] = UnitState.WORKING
                if e.parent_id is None:
                    self.root = e.unit_id
                else:
                    self._kids[e.parent_id].append(e.unit_id)
                    self._parent[e.unit_id] = e.parent_id
            case ev.UnitStateChanged():
                self._state[e.unit_id] = e.state
                if e.state == UnitState.DELIVERED:
                    self._delivered[e.unit_id] = e.seq
                elif e.state == UnitState.WORKING:
                    self._reopened[e.unit_id] = e.seq
            case ev.DeliverableSubmitted():
                self._sent[e.unit_id] = e.seq
            case ev.SplitProposed():
                self._proposed[e.unit_id] = e.seq
            case ev.ChangeRequestStarted():
                self.running.add(e.change_request_id)
                if self.root is not None:
                    self._reached[self.root].append(e)
            case ev.ChangeRouted(route=r):
                self._passed_on[(r.at_unit_id, e.change_request_id)] = e.seq
                if r.to_existing_child:
                    self._stopped.discard(r.to_existing_child)  # it works again
                    self._reached[r.to_existing_child].append(e)
            case ev.AgentCallStarted(role=Role.LEAF):
                self._began[e.call_id] = e.seq
                for seq in e.handles:
                    self.taken.setdefault(seq, e.seq)
                if not e.handles and e.purpose == CHANGE_PURPOSE:  # a log of v0.1
                    for r in self._reached[e.unit_id]:
                        self.taken.setdefault(r.seq, e.seq)
            case ev.AgentCallFinished(role=Role.LEAF) if e.error.startswith("interrupted"):  # Sutra stopped or restarted
                began = self._began.get(e.call_id, 0)
                if max(self._sent.get(e.unit_id, 0), self._proposed.get(e.unit_id, 0)) < began:  # nothing came of it
                    self.taken = {seq: at for seq, at in self.taken.items() if at != began}
            case ev.ChangeRequestCompleted():
                self.running.discard(e.change_request_id)
            case ev.ProjectCancelled(unit_id=str()):
                self._stopped.add(e.unit_id)
            case ev.ProjectStatusChanged(status=ProjectStatus.FAILED) | ev.ProjectCancelled(unit_id=None):
                self.running.clear()

    def waiting(self, unit: str) -> list[ev.ChangeRouted]:
        """Changes routed to this unit that no turn of it has taken up."""
        return [e for e in self._reached[unit] if isinstance(e, ev.ChangeRouted)
                and e.change_request_id in self.running and e.seq not in self.taken]

    def last_taken(self, unit: str) -> int:
        """The latest turn of this unit that took up a change (0: none)."""
        return max((self.taken.get(e.seq, 0) for e in self._reached[unit]), default=0)

    def unrouted(self, unit: str) -> dict[str, list]:
        """Per change: what reached this unit and it still has to pass on (to its units, or the root to itself)."""
        out: dict[str, list] = defaultdict(list)
        up: str | None = unit
        while up is not None:
            if up in self._stopped:
                return {}
            up = self._parent.get(up)
        for e in self._reached[unit]:
            if e.change_request_id not in self.running or self._passed_on.get((unit, e.change_request_id), 0) > e.seq:
                continue
            if isinstance(e, ev.ChangeRouted) and (
                    not self._kids[unit]  # it makes the change itself
                    or self.taken.get(e.seq, self._proposed.get(unit, 0)) < self._proposed.get(unit, 0)):
                continue  # it knew the change when it proposed the split
            out[e.change_request_id].append(e)
        return dict(out)

    def all_routed(self) -> bool:
        return not any(self.unrouted(u) for u in list(self._reached))

    def answered(self, unit: str, sent: int | None = None) -> bool:
        """Does the work this unit submitted (at `sent`, default its last) include every running change that reached
        it or a unit below it? A unit the user stopped is not waited for."""
        if not self.running:
            return True
        sent = self._sent.get(unit, 0) if sent is None else sent
        if self.unrouted(unit):
            return False
        kids = self._kids[unit]
        if not kids:
            return not self.waiting(unit) and self.last_taken(unit) <= sent
        return all(k in self._stopped or self._state[k] in DONE_STATES and (not sent or self._delivered.get(k, 0) < sent)
                   and self.answered(k) for k in kids)

    def outdated(self, unit: str, sent: int | None = None) -> bool:
        """Will another submission replace the one at `sent` (default its last)? A change reached the unit or its units
        since, it was sent back to its work, or a unit below it is at work."""
        sent = self._sent.get(unit, 0) if sent is None else sent
        return (not self.answered(unit, sent) or self._reopened.get(unit, 0) > sent
                or any(k not in self._stopped and (self._state[k] not in DONE_STATES or self.outdated(k))
                       for k in self._kids[unit]))


__all__ = ["CHANGE_PURPOSE", "Changes", "DONE_STATES"]
