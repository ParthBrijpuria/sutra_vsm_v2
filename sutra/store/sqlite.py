"""Append-only SQLite event store (Q19, Q39).

One database file per workspace (`<workspace>/.sutra/sutra.db`). The `events` table is
only ever INSERTed into; projections are rebuilt by replaying it (see `projection.py`).
`seq` is assigned here, strictly increasing per project, and an event is published to
subscribers only after its transaction has committed.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from pathlib import Path

import aiosqlite

from sutra.core.events import Event, dump_event, parse_event

SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
    project_id TEXT    NOT NULL,
    seq        INTEGER NOT NULL,
    type       TEXT    NOT NULL,
    unit_id    TEXT,
    ts         TEXT    NOT NULL,
    data       TEXT    NOT NULL,
    PRIMARY KEY (project_id, seq)
);
CREATE INDEX IF NOT EXISTS events_unit ON events (project_id, unit_id, seq);
CREATE TRIGGER IF NOT EXISTS events_no_update BEFORE UPDATE ON events
BEGIN SELECT RAISE(ABORT, 'the event log is append-only'); END;
CREATE TRIGGER IF NOT EXISTS events_no_delete BEFORE DELETE ON events
BEGIN SELECT RAISE(ABORT, 'the event log is append-only'); END;
"""

_CLOSED = object()


class Subscription:
    """An async iterator of live events. Close it (or break out of `async for`) to stop."""

    def __init__(self, hub: _Fanout, project_id: str | None) -> None:
        self._hub = hub
        self.project_id = project_id
        self.queue: asyncio.Queue = asyncio.Queue()
        self.closed = False

    def __aiter__(self) -> Subscription:
        return self

    async def __anext__(self) -> Event:
        if self.closed:
            raise StopAsyncIteration
        item = await self.queue.get()
        if item is _CLOSED:
            self.closed = True
            raise StopAsyncIteration
        return item

    def close(self) -> None:
        if not self.closed:
            self._hub.remove(self)
            self.queue.put_nowait(_CLOSED)

    def wants(self, event: Event) -> bool:
        return self.project_id is None or self.project_id == event.project_id

    async def aclose(self) -> None:
        self.close()


class _Fanout:
    """Delivers published events to subscribers. Shared by one store or a `StoreHub`."""

    def __init__(self) -> None:
        self.subs: list[Subscription] = []

    def add(self, project_id: str | None) -> Subscription:
        sub = Subscription(self, project_id)
        self.subs.append(sub)
        return sub

    def remove(self, sub: Subscription) -> None:
        if sub in self.subs:
            self.subs.remove(sub)

    def publish(self, event: Event) -> None:
        for sub in list(self.subs):
            if sub.wants(event):
                sub.queue.put_nowait(event)

    def close_all(self) -> None:
        for sub in list(self.subs):
            sub.close()


class SqliteEventStore:
    """`EventStore` over one SQLite file. Use `await SqliteEventStore.open(path)`."""

    def __init__(self, path: str | Path, db: aiosqlite.Connection) -> None:
        self.path = str(path)
        self._db = db
        self._lock = asyncio.Lock()
        self._fanouts: list[_Fanout] = [_Fanout()]

    @classmethod
    async def open(cls, path: str | Path) -> SqliteEventStore:
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        db = await aiosqlite.connect(str(path), isolation_level=None, timeout=30)
        await db.execute("PRAGMA journal_mode=WAL")
        await db.execute("PRAGMA synchronous=NORMAL")
        await db.executescript(SCHEMA)
        return cls(path, db)

    async def close(self) -> None:
        for f in self._fanouts:
            f.close_all()
        await self._db.close()

    # ------------------------------------------------------------ EventStore protocol
    async def append(self, event: Event) -> Event:
        return (await self.append_many([event]))[0]

    async def append_many(self, events: list[Event]) -> list[Event]:
        """Append several events in one transaction (all or nothing), in order."""
        stored: list[Event] = []
        async with self._lock:
            # BEGIN IMMEDIATE takes the write lock first, so seq stays correct even if
            # another process appends to the same file.
            await self._db.execute("BEGIN IMMEDIATE")
            try:
                next_seq: dict[str, int] = {}
                rows = []
                for event in events:
                    pid = event.project_id
                    if pid not in next_seq:
                        async with self._db.execute(
                            "SELECT COALESCE(MAX(seq), 0) FROM events WHERE project_id = ?", (pid,)
                        ) as cur:
                            next_seq[pid] = (await cur.fetchone())[0]
                    next_seq[pid] += 1
                    ev = event.model_copy(update={"seq": next_seq[pid]})
                    rows.append((pid, ev.seq, ev.type, ev.unit_id, ev.ts.isoformat(), dump_event(ev)))
                    stored.append(ev)
                await self._db.executemany(
                    "INSERT INTO events (project_id, seq, type, unit_id, ts, data) VALUES (?, ?, ?, ?, ?, ?)", rows
                )
                await self._db.execute("COMMIT")
            except BaseException:
                await self._db.execute("ROLLBACK")
                raise
        for ev in stored:
            for f in self._fanouts:
                f.publish(ev)
        return stored

    async def read(self, project_id: str, *, after_seq: int = 0) -> list[Event]:
        async with self._db.execute(
            "SELECT data FROM events WHERE project_id = ? AND seq > ? ORDER BY seq", (project_id, after_seq)
        ) as cur:
            return [parse_event(row[0]) async for row in cur]

    def subscribe(self, project_id: str | None = None) -> Subscription:
        return self._fanouts[0].add(project_id)

    # ------------------------------------------------------------ extras
    async def project_ids(self) -> list[str]:
        async with self._db.execute("SELECT DISTINCT project_id FROM events ORDER BY project_id") as cur:
            return [row[0] async for row in cur]

    async def last_seq(self, project_id: str) -> int:
        async with self._db.execute("SELECT COALESCE(MAX(seq), 0) FROM events WHERE project_id = ?", (project_id,)) as cur:
            return (await cur.fetchone())[0]

    def _attach(self, fanout: _Fanout) -> None:
        self._fanouts.append(fanout)

    def _detach(self, fanout: _Fanout) -> None:
        if fanout in self._fanouts:
            self._fanouts.remove(fanout)


class StoreHub:
    """Several stores (one per workspace) behind one live stream, for the API."""

    def __init__(self) -> None:
        self._fanout = _Fanout()
        self.stores: dict[str, SqliteEventStore] = {}

    def add(self, project_id: str, store: SqliteEventStore) -> None:
        self.stores[project_id] = store
        store._attach(self._fanout)

    def remove(self, project_id: str) -> None:
        store = self.stores.pop(project_id, None)
        if store is not None and store not in self.stores.values():
            store._detach(self._fanout)

    def store_for(self, project_id: str) -> SqliteEventStore:
        return self.stores[project_id]

    def subscribe(self, project_id: str | None = None) -> Subscription:
        return self._fanout.add(project_id)


async def stream_from(store: SqliteEventStore | StoreHub, project_id: str, after_seq: int = 0) -> AsyncIterator[Event]:
    """Backlog after `after_seq`, then live events, with no gap and no duplicate.

    Subscribes before reading the backlog, then drops live events already in the backlog.
    """
    target = store.store_for(project_id) if isinstance(store, StoreHub) else store
    sub = store.subscribe(project_id)
    try:
        last = after_seq
        for ev in await target.read(project_id, after_seq=after_seq):
            last = ev.seq
            yield ev
        async for ev in sub:
            if ev.seq > last:
                last = ev.seq
                yield ev
    finally:
        sub.close()
