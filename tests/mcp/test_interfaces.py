"""publish_interface through the default adapter to VSM's check_interface (VSM Q10)."""

from pathlib import Path

import pytest

from sutra.core.domain import Role
from sutra.core.events import parse_event
from sutra.mcp.handlers import SutraToolHandlers, ToolContext
from sutra.runner.memory_store import InMemoryEventStore

pytest.importorskip("sutra.vsm.interfaces")

SPLIT = Path(__file__).resolve().parents[2] / "fixtures" / "events" / "split.jsonl"
API = "units/root/_interfaces/i-api/api.json"


@pytest.fixture
async def env(tmp_path):
    store = InMemoryEventStore()
    for line in SPLIT.read_text(encoding="utf-8").splitlines():
        e = parse_event(line)
        if e.type == "project_created":
            e = e.model_copy(update={"workspace": str(tmp_path)})
        if e.type in ("project_created", "unit_created", "interface_registered", "contract_signed"):
            await store.append(e)
    return store, SutraToolHandlers(store), tmp_path


def ctx(unit):
    return ToolContext(project_id="p-split", unit_id=unit, role=Role.LEAF)


async def test_provider_publishes_valid_interface(env):
    store, h, ws = env
    (ws / API).parent.mkdir(parents=True)
    (ws / API).write_text('{"openapi": "3.0.0"}')
    out = await h.call(ctx("u-be"), "publish_interface", {"interface_id": "i-api", "path": API})
    assert out == {"ok": True, "problems": []}
    assert store.all("p-split")[-1].valid


async def test_problems_come_from_vsm(env):
    store, h, ws = env
    missing = await h.call(ctx("u-be"), "publish_interface", {"interface_id": "i-api", "path": API})
    assert not missing["ok"] and missing["problems"]  # file not there yet
    wrong_unit = await h.call(ctx("u-fe"), "publish_interface", {"interface_id": "i-api", "path": API})
    assert "does not provide" in wrong_unit["problems"][0]
    e = store.all("p-split")[-1]
    assert e.type == "interface_published" and not e.valid and e.problems == wrong_unit["problems"]


async def test_a_folder_can_be_published(env):
    """Real X2: contracts asked for a folder of briefs and every publish of it said "nothing found"."""
    store, h, ws = env
    (ws / API).mkdir(parents=True)  # the contracted path is a folder
    call = ctx("u-be"), "publish_interface", {"interface_id": "i-api", "path": API}
    assert not (await h.call(*call))["ok"]  # empty
    (ws / API / "a.md").write_text("one")
    assert await h.call(*call) == {"ok": True, "problems": []}
    first = store.all("p-split")[-1].digest
    (ws / API / "a.md").write_text("two")
    await h.call(*call)
    assert first and store.all("p-split")[-1].digest not in ("", first)  # a change is seen as one
