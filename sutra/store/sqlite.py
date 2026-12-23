"""Append-only SQLite event store (Q19, Q39).

One database file per workspace (`<workspace>/.sutra/sutra.db`). The `events` table is
only ever INSERTed into; projections are rebuilt by replaying it (see `projection.py`).
`seq` is assigned here, strictly increasing per project, and an event is published to
subscribers only after its transaction has committed.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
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

-- Orchestrator bookkeeping, not part of the event log: which events have been reacted to, and
-- which role-driver jobs they started, so a restart re-runs only unfinished work (Q39).
CREATE TABLE IF NOT EXISTS dispatch_cursor (
    project_id TEXT PRIMARY KEY,
    seq        INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS jobs (
    project_id TEXT    NOT NULL,
    seq        INTEGER NOT NULL,
    role       TEXT    NOT NULL,
    unit_id    TEXT    NOT NULL,
    status     TEXT    NOT NULL DEFAULT 'pending',
    error      TEXT    NOT NULL DEFAULT '',
    PRIMARY KEY (project_id, seq, role, unit_id)
);

-- What each agent call was sent, for the role panel's Instructions and Message (docs/vsm-view.md):
-- the system prompt by hash (sessions repeat it), the message per call.
CREATE TABLE IF NOT EXISTS prompt_texts (
    hash TEXT PRIMARY KEY,
    text TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS call_prompts (
    project_id    TEXT NOT NULL,
    call_id       TEXT NOT NULL,
    system_hash   TEXT NOT NULL,
    message       TEXT NOT NULL,
    json_schema   TEXT,
    resume        INTEGER NOT NULL,
    session_id    TEXT NOT NULL,
    PRIMARY KEY (project_id, call_id)
);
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
        async with self._lock:  # a write cut off in the middle keeps the file locked for whoever opens it next
            await self._db.close()

    # ------------------------------------------------------------ EventStore protocol
    async def append(self, event: Event) -> Event:
        return (await self.append_many([event]))[0]

    async def append_many(self, events: list[Event], *, handled: tuple[int, list[tuple[str, str]]] | None = None
                          ) -> list[Event]:
        """Append several events in one transaction (all or nothing), in order. `handled`: the event they react to and
        the jobs it starts, recorded with them (`record_dispatch`), so a crash can't make it react twice.

        Shielded: if the caller is cancelled, the transaction still finishes and the events are published.
        """
        return await asyncio.shield(asyncio.ensure_future(self._append_many(events, handled)))

    async def _append_many(self, events: list[Event], handled=None) -> list[Event]:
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
                if handled is not None:
                    await self._mark(events[0].project_id, *handled)
                await self._db.execute("COMMIT")
            except BaseException:
                await self._db.execute("ROLLBACK")
                raise
        for ev in stored:
            for f in self._fanouts:
                f.publish(ev)
        return stored

    # Reads outside a transaction use `execute_fetchall`, in one step: a SELECT still open when the steps' connection
    # writes keeps an old snapshot, and the next BEGIN IMMEDIATE here fails at once with "database is locked".
    async def read(self, project_id: str, *, after_seq: int = 0) -> list[Event]:
        rows = await self._db.execute_fetchall(
            "SELECT data FROM events WHERE project_id = ? AND seq > ? ORDER BY seq", (project_id, after_seq))
        return [parse_event(row[0]) for row in rows]

    def subscribe(self, project_id: str | None = None) -> Subscription:
        return self._fanouts[0].add(project_id)

    # ------------------------------------------------------------ extras
    async def project_ids(self) -> list[str]:
        return [row[0] for row in await self._db.execute_fetchall(
            "SELECT DISTINCT project_id FROM events ORDER BY project_id")]

    async def last_seq(self, project_id: str) -> int:
        [row] = await self._db.execute_fetchall("SELECT COALESCE(MAX(seq), 0) FROM events WHERE project_id = ?", (project_id,))
        return row[0]

    # ------------------------------------------------------------ dispatch bookkeeping
    async def dispatch_cursor(self, project_id: str) -> int:
        rows = await self._db.execute_fetchall("SELECT seq FROM dispatch_cursor WHERE project_id = ?", (project_id,))
        return rows[0][0] if rows else 0

    async def record_dispatch(self, project_id: str, seq: int, jobs: list[tuple[str, str]]) -> None:
        """Atomically mark `seq` as reacted to and record the (driver, unit_id) jobs it started."""
        await asyncio.shield(asyncio.ensure_future(self._record_dispatch(project_id, seq, jobs)))

    async def _record_dispatch(self, project_id: str, seq: int, jobs: list[tuple[str, str]]) -> None:
        async with self._lock:
            await self._db.execute("BEGIN IMMEDIATE")
            try:
                await self._mark(project_id, seq, jobs)
                await self._db.execute("COMMIT")
            except BaseException:
                await self._db.execute("ROLLBACK")
                raise

    async def _mark(self, project_id: str, seq: int, jobs: list[tuple[str, str]]) -> None:
        await self._db.executemany(
            "INSERT OR IGNORE INTO jobs (project_id, seq, role, unit_id) VALUES (?, ?, ?, ?)",
            [(project_id, seq, role, unit_id) for role, unit_id in jobs],
        )
        await self._db.execute(
            "INSERT INTO dispatch_cursor (project_id, seq) VALUES (?, ?) "
            "ON CONFLICT(project_id) DO UPDATE SET seq = MAX(seq, excluded.seq)",
            (project_id, seq),
        )

    async def finish_job(self, project_id: str, seq: int, role: str, unit_id: str, *, error: str = "") -> None:
        async with self._lock:
            await self._db.execute(
                "UPDATE jobs SET status = ?, error = ? WHERE project_id = ? AND seq = ? AND role = ? AND unit_id = ?",
                ("failed" if error else "done", error, project_id, seq, role, unit_id),
            )

    async def pending_jobs(self, project_id: str) -> list[tuple[int, str, str]]:
        """(seq, role, unit_id) of jobs recorded but not finished, oldest first."""
        return [tuple(row) for row in await self._db.execute_fetchall(
            "SELECT seq, role, unit_id FROM jobs WHERE project_id = ? AND status = 'pending' ORDER BY seq, role",
            (project_id,))]

    async def failed_jobs(self, project_id: str, seq: int, unit_id: str) -> list[str]:
        """Driver keys of the jobs for (`seq`, `unit_id`) that ended with an error."""
        return [row[0] for row in await self._db.execute_fetchall(
            "SELECT role FROM jobs WHERE project_id = ? AND seq = ? AND unit_id = ? AND status = 'failed' ORDER BY role",
            (project_id, seq, unit_id))]

    async def reopen_job(self, project_id: str, seq: int, role: str, unit_id: str) -> None:
        """Mark a failed job pending again (a user retry): a restart before it finishes re-runs it."""
        async with self._lock:
            await self._db.execute(
                "UPDATE jobs SET status = 'pending', error = '' WHERE project_id = ? AND seq = ? AND role = ? "
                "AND unit_id = ?", (project_id, seq, role, unit_id))

    # ------------------------------------------------------------ what each call was sent
    async def record_call_prompt(self, project_id: str, call_id: str, *, system_prompt: str, message: str,
                                 json_schema: dict | None, resume: bool, session_id: str) -> None:
        h = hashlib.sha256(system_prompt.encode("utf-8")).hexdigest()
        schema = json.dumps(json_schema) if json_schema is not None else None
        async with self._lock:
            await self._db.execute("BEGIN IMMEDIATE")
            try:
                await self._db.execute("INSERT OR IGNORE INTO prompt_texts (hash, text) VALUES (?, ?)",
                                       (h, system_prompt))
                await self._db.execute(
                    "INSERT OR REPLACE INTO call_prompts (project_id, call_id, system_hash, message, json_schema, "
                    "resume, session_id) VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (project_id, call_id, h, message, schema, int(resume), session_id))
                await self._db.execute("COMMIT")
            except BaseException:
                await self._db.execute("ROLLBACK")
                raise

    async def call_prompt(self, project_id: str, call_id: str) -> dict | None:
        """{system_prompt, system_prompt_hash, message, json_schema, resume, session_id} as sent, or None."""
        rows = await self._db.execute_fetchall(
            "SELECT t.text, c.system_hash, c.message, c.json_schema, c.resume, c.session_id FROM call_prompts c "
            "JOIN prompt_texts t ON t.hash = c.system_hash WHERE c.project_id = ? AND c.call_id = ?",
            (project_id, call_id))
        if not rows:
            return None
        [row] = rows
        return {"system_prompt": row[0], "system_prompt_hash": row[1], "message": row[2],
                "json_schema": json.loads(row[3]) if row[3] else None, "resume": bool(row[4]),
                "session_id": row[5]}

    def _attach(self, fanout: _Fanout) -> None:
        self._fanouts.append(fanout)

    def _detach(self, fanout: _Fanout) -> None:
        if fanout in self._fanouts:
            self._fanouts.remove(fanout)


class StoreHub:
    """Several stores (one per workspace) behind one `EventStore`, routed by project id.

    The engine hands this to the runner (`ClaudeCodeRunner(engine.hub)`), so tool calls relayed from
    the MCP server and hook processes are written by the engine's own store for that project.
    """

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

    async def append(self, event: Event) -> Event:
        return await self._route(event.project_id).append(event)

    async def append_many(self, events: list[Event]) -> list[Event]:
        if len({ev.project_id for ev in events}) > 1:
            raise ValueError("append_many takes events of one project")
        return await self._route(events[0].project_id).append_many(events) if events else []

    async def read(self, project_id: str, *, after_seq: int = 0) -> list[Event]:
        return await self._route(project_id).read(project_id, after_seq=after_seq)

    def _route(self, project_id: str) -> SqliteEventStore:
        store = self.stores.get(project_id)
        if store is None:
            raise KeyError(f"project {project_id} is not open")
        return store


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
