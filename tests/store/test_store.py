"""SqliteEventStore: append-only log, seq, read, live subscribe, reopen."""

from __future__ import annotations

import asyncio
import sqlite3
from datetime import UTC, datetime, timezone

import pytest

from sutra.core import events as e
from sutra.core.api import AgentStep
from sutra.core.domain import Role
from sutra.runner.steps import StepStore
from sutra.store import SqliteEventStore, StoreHub, stream_from

TS = datetime(2026, 12, 16, 10, 0, tzinfo=timezone.utc)


def progress(project_id: str, text: str, unit_id: str = "u-root") -> e.ProgressReported:
    return e.ProgressReported(ts=TS, project_id=project_id, unit_id=unit_id, text=text)


@pytest.fixture
async def store(tmp_path):
    s = await SqliteEventStore.open(tmp_path / ".sutra" / "sutra.db")
    yield s
    await s.close()


async def test_append_assigns_increasing_seq_per_project(store):
    a1 = await store.append(progress("p1", "a"))
    b1 = await store.append(progress("p2", "b"))
    a2 = await store.append(progress("p1", "c"))
    assert (a1.seq, b1.seq, a2.seq) == (1, 1, 2)
    assert [ev.text for ev in await store.read("p1")] == ["a", "c"]
    assert [ev.seq for ev in await store.read("p1", after_seq=1)] == [2]
    assert await store.project_ids() == ["p1", "p2"]


async def test_incoming_seq_is_ignored(store):
    ev = progress("p1", "x").model_copy(update={"seq": 99})
    assert (await store.append(ev)).seq == 1


async def test_append_many_is_atomic(store):
    await store.append(progress("p1", "first"))
    bad = progress("p1", "bad")
    object.__setattr__(bad, "ts", "not a datetime")  # breaks serialisation inside the transaction
    with pytest.raises(Exception):
        await store.append_many([progress("p1", "ok"), bad])
    assert [ev.text for ev in await store.read("p1")] == ["first"]
    assert (await store.append(progress("p1", "next"))).seq == 2


async def test_reactions_and_the_handled_mark_are_stored_together_or_not_at_all(store):
    await store.append(progress("p1", "first"))
    with pytest.raises(Exception):
        await store.append_many([progress("p1", "reaction")], handled=(1, [("leaf", object())]))  # can't be stored
    assert len(await store.read("p1")) == 1 and await store.dispatch_cursor("p1") == 0
    await store.append_many([progress("p1", "reaction")], handled=(1, [("leaf", "u-a")]))
    assert len(await store.read("p1")) == 2 and await store.dispatch_cursor("p1") == 1
    assert await store.pending_jobs("p1") == [(1, "leaf", "u-a")]


async def test_log_is_append_only(tmp_path, store):
    await store.append(progress("p1", "a"))
    con = sqlite3.connect(store.path)
    with pytest.raises(sqlite3.DatabaseError, match="append-only"):
        con.execute("UPDATE events SET type = 'x'")
    with pytest.raises(sqlite3.DatabaseError, match="append-only"):
        con.execute("DELETE FROM events")
    con.close()


async def test_reopen_keeps_events_and_seq(tmp_path):
    path = tmp_path / "db.sqlite"
    s1 = await SqliteEventStore.open(path)
    await s1.append(progress("p1", "a"))
    await s1.append(progress("p1", "b"))
    await s1.close()
    s2 = await SqliteEventStore.open(path)
    assert [ev.text for ev in await s2.read("p1")] == ["a", "b"]
    assert (await s2.append(progress("p1", "c"))).seq == 3
    await s2.close()


async def test_two_connections_share_seq(tmp_path):
    """Another process (e.g. an MCP server) appending to the same file keeps seq consistent."""
    path = tmp_path / "db.sqlite"
    s1 = await SqliteEventStore.open(path)
    s2 = await SqliteEventStore.open(path)
    await asyncio.gather(*[(s1 if i % 2 else s2).append(progress("p1", str(i))) for i in range(20)])
    seqs = [ev.seq for ev in await s1.read("p1")]
    assert seqs == list(range(1, 21))
    await s1.close()
    await s2.close()


async def test_subscribe_receives_live_events(store):
    sub_all = store.subscribe()
    sub_p1 = store.subscribe("p1")
    await store.append(progress("p1", "a"))
    await store.append(progress("p2", "b"))
    assert (await asyncio.wait_for(sub_all.__anext__(), 1)).text == "a"
    assert (await asyncio.wait_for(sub_all.__anext__(), 1)).text == "b"
    assert (await asyncio.wait_for(sub_p1.__anext__(), 1)).text == "a"
    assert sub_p1.queue.empty()
    sub_all.close()
    sub_p1.close()
    with pytest.raises(StopAsyncIteration):
        await sub_all.__anext__()


async def test_stream_from_sends_backlog_then_live_without_gaps(store):
    for i in range(3):
        await store.append(progress("p1", f"old{i}"))
    got: list[str] = []

    async def consume():
        async for ev in stream_from(store, "p1", after_seq=1):
            got.append(ev.text)
            if len(got) == 4:
                return

    task = asyncio.create_task(consume())
    await asyncio.sleep(0)
    await store.append(progress("p1", "new0"))
    await store.append(progress("p1", "new1"))
    await asyncio.wait_for(task, 2)
    assert got == ["old1", "old2", "new0", "new1"]


async def test_hub_merges_stores(tmp_path):
    s1 = await SqliteEventStore.open(tmp_path / "a.db")
    s2 = await SqliteEventStore.open(tmp_path / "b.db")
    hub = StoreHub()
    hub.add("p1", s1)
    hub.add("p2", s2)
    sub = hub.subscribe()
    await s1.append(progress("p1", "a"))
    await s2.append(progress("p2", "b"))
    texts = [(await asyncio.wait_for(sub.__anext__(), 1)).text for _ in range(2)]
    assert texts == ["a", "b"]
    assert hub.store_for("p2") is s2
    sub.close()
    await s1.close()
    await s2.close()


async def test_dispatch_bookkeeping_survives_reopen(tmp_path):
    path = tmp_path / "db.sqlite"
    s = await SqliteEventStore.open(path)
    assert await s.dispatch_cursor("p1") == 0
    await s.record_dispatch("p1", 3, [("s3", "u-root"), ("leaf", "u-a")])
    await s.record_dispatch("p1", 2, [])  # the cursor never moves back
    await s.finish_job("p1", 3, "s3", "u-root")
    await s.close()
    s = await SqliteEventStore.open(path)
    assert await s.dispatch_cursor("p1") == 3
    assert await s.pending_jobs("p1") == [(3, "leaf", "u-a")]
    await s.finish_job("p1", 3, "leaf", "u-a", error="boom")
    assert await s.pending_jobs("p1") == []
    await s.close()


async def test_hub_is_an_event_store_routed_by_project(tmp_path):
    from sutra.core.protocols import EventStore

    s1 = await SqliteEventStore.open(tmp_path / "a.db")
    s2 = await SqliteEventStore.open(tmp_path / "b.db")
    hub = StoreHub()
    hub.add("p1", s1)
    hub.add("p2", s2)
    assert isinstance(hub, EventStore)
    await hub.append(progress("p1", "a"))
    await hub.append_many([progress("p2", "b"), progress("p2", "c")])
    assert [ev.text for ev in await s1.read("p1")] == ["a"]
    assert [ev.seq for ev in await hub.read("p2", after_seq=1)] == [2]
    with pytest.raises(KeyError):
        await hub.append(progress("p3", "x"))
    await s1.close()
    await s2.close()


async def test_a_read_never_blocks_a_write_while_steps_are_written(tmp_path):
    """A SELECT left open between two chunks keeps an old snapshot: once the steps' own connection has written, the next
    BEGIN IMMEDIATE is "database is locked" at once, whatever the timeout (seen in a dry run: a driver failed, the run hung)."""
    store, steps = await SqliteEventStore.open(tmp_path / "s.db"), await StepStore.open(tmp_path / "s.db")
    await store.append_many([progress("p1", str(i)) for i in range(150)])
    step = AgentStep(project_id="p1", call_id="c", index=0, unit_id="u-a", role=Role.LEAF, ts=datetime.now(UTC), kind="text",
                     summary="x")
    stop = asyncio.Event()

    async def again(job):
        while not stop.is_set():
            await job()

    others = [asyncio.create_task(again(job)) for job in (
        lambda: store.read("p1"), lambda: store.pending_jobs("p1"), lambda: steps.for_call("p1", "c"), lambda: steps.add(step))]
    try:
        for i in range(60):
            await store.append(progress("p1", f"more {i}"))
    finally:
        stop.set()
        done = await asyncio.gather(*others, return_exceptions=True)
        await store.close()
        await steps.close()
    assert done == [None] * 4
