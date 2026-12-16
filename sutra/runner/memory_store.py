"""A minimal in-memory `EventStore` for tests and scripted runs.

Test double only: the real store (SQLite, replay, projections) belongs to the Engine
thread in `sutra/store/`. This exists so `FakeRunner` and the MCP handlers can be
exercised without it.
"""

from __future__ import annotations

import asyncio
from collections import defaultdict
from collections.abc import AsyncIterator
from typing import Any


class InMemoryEventStore:
    def __init__(self) -> None:
        self._events: dict[str, list[Any]] = defaultdict(list)
        self._subscribers: list[tuple[str | None, asyncio.Queue]] = []

    async def append(self, event: Any) -> Any:
        log = self._events[event.project_id]
        stored = event.model_copy(update={"seq": len(log) + 1})
        log.append(stored)
        for project_id, queue in list(self._subscribers):
            if project_id is None or project_id == stored.project_id:
                queue.put_nowait(stored)
        return stored

    async def read(self, project_id: str, *, after_seq: int = 0) -> list[Any]:
        return [e for e in self._events.get(project_id, []) if e.seq > after_seq]

    async def subscribe(self, project_id: str | None = None) -> AsyncIterator[Any]:
        queue: asyncio.Queue = asyncio.Queue()
        entry = (project_id, queue)
        self._subscribers.append(entry)
        try:
            while True:
                yield await queue.get()
        finally:
            self._subscribers.remove(entry)

    def all(self, project_id: str) -> list[Any]:
        return list(self._events.get(project_id, []))
