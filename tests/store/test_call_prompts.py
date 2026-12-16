"""Each call's prompt is kept as it was sent, even when its session gets another system prompt later."""

from __future__ import annotations

from sutra.store.sqlite import SqliteEventStore


async def test_each_call_keeps_its_own_prompt_and_prompts_are_stored_once(tmp_path):
    store = await SqliteEventStore.open(tmp_path / "sutra.db")
    try:
        common = dict(json_schema=None, session_id="s-1")
        await store.record_call_prompt("p", "c-1", system_prompt="v1", message="first", resume=False, **common)
        await store.record_call_prompt("p", "c-2", system_prompt="v2", message="second", resume=True, **common)
        await store.record_call_prompt("p", "c-3", system_prompt="v1", message="third", resume=True, **common)
        assert (await store.call_prompt("p", "c-1"))["system_prompt"] == "v1"
        two = await store.call_prompt("p", "c-2")
        assert (two["system_prompt"], two["message"], two["resume"]) == ("v2", "second", True)
        assert (await store.call_prompt("p", "c-3"))["system_prompt_hash"] == (
            await store.call_prompt("p", "c-1"))["system_prompt_hash"]
        async with store._db.execute("SELECT COUNT(*) FROM prompt_texts") as cur:
            assert (await cur.fetchone())[0] == 2
        assert await store.call_prompt("p", "c-9") is None
        assert await store.call_prompt("other", "c-1") is None
    finally:
        await store.close()
