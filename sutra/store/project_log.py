"""A project's event log plus its live projection, kept in step on every append."""

from __future__ import annotations

from sutra.core.events import Event
from sutra.store.projection import ProjectState
from sutra.store.sqlite import SqliteEventStore


class ProjectLog:
    """Append through this to keep `state` current. `open` replays the log (crash recovery, Q39)."""

    def __init__(self, store: SqliteEventStore, project_id: str, state: ProjectState) -> None:
        self.store = store
        self.project_id = project_id
        self.state = state

    @classmethod
    async def open(cls, store: SqliteEventStore, project_id: str) -> ProjectLog:
        return cls(store, project_id, ProjectState.from_events(await store.read(project_id)))

    async def append(self, *events: Event) -> list[Event]:
        for ev in events:
            if ev.project_id != self.project_id:
                raise ValueError(f"event for {ev.project_id} appended to {self.project_id}")
        stored = await self.store.append_many(list(events))
        for ev in stored:
            self.state.apply(ev)
        return stored

    async def catch_up(self) -> None:
        """Apply events appended to the store by someone else since our last seq."""
        for ev in await self.store.read(self.project_id, after_seq=self.state.last_seq):
            self.state.apply(ev)
