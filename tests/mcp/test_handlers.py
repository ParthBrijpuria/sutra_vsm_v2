from datetime import datetime, timezone

import pytest

from sutra.core import events as ev
from sutra.core.documents import Policy, PolicyLayerKind
from sutra.core.domain import Role
from sutra.core.tools import ROLE_TOOLS, TOOL_INPUTS
from sutra.mcp.handlers import SutraToolHandlers, ToolContext, ToolError
from sutra.runner.memory_store import InMemoryEventStore

T = datetime(2026, 12, 16, 10, 0, tzinfo=timezone.utc)
P = "p-1"


def ids():
    n = iter(range(1, 1000))
    return lambda prefix: f"{prefix}-{next(n)}"


@pytest.fixture
async def env():
    store = InMemoryEventStore()
    pol = Policy(kind=PolicyLayerKind.CHILD_IDENTITY)
    await store.append(ev.UnitCreated(ts=T, project_id=P, unit_id="u-root", parent_id=None, depth=0, title="Root", path="units/root", policy=pol))
    await store.append(ev.UnitCreated(ts=T, project_id=P, unit_id="u-a", parent_id="u-root", depth=1, title="A", path="units/root/a", policy=pol))
    return store, SutraToolHandlers(store, clock=lambda: T, new_id=ids())


def ctx(role=Role.LEAF, unit="u-a"):
    return ToolContext(project_id=P, unit_id=unit, role=role)


def test_every_role_tool_has_an_implementation():
    for role, tools in ROLE_TOOLS.items():
        for t in tools:
            assert t in TOOL_INPUTS and hasattr(SutraToolHandlers, f"_t_{t}"), (role, t)


async def test_report_progress_writes_event_attributed_to_session(env):
    store, h = env
    assert await h.call(ctx(), "report_progress", {"text": "half way"}) == {"ok": True}
    last = store.all(P)[-1]
    assert last.type == "progress_reported" and last.unit_id == "u-a" and last.text == "half way" and last.ts == T


async def test_role_gate(env):
    _, h = env
    with pytest.raises(ToolError, match="not available to the s4 role"):
        await h.call(ctx(Role.S4), "report_progress", {"text": "x"})
    with pytest.raises(ToolError, match="Unknown"):
        await h.call(ctx(), "rm_rf", {})
    with pytest.raises(ToolError, match="permission bridge"):
        await h.call(ctx(), "permission_prompt", {"tool_name": "Write", "input": {}})


async def test_invalid_input_is_explained(env):
    _, h = env
    with pytest.raises(ToolError, match="text"):
        await h.call(ctx(), "report_progress", {})
    with pytest.raises(ToolError, match="(?i)extra"):
        await h.call(ctx(), "report_progress", {"text": "x", "bogus": 1})
    with pytest.raises(ToolError, match="trigger"):
        await h.call(ctx(), "raise_signal", {"trigger": "bored", "detail": "x"})


async def test_read_contract(env):
    store, h = env
    out = await h.call(ctx(), "read_contract", {})
    assert out["contract"] is None and out["policy"]["kind"] == "child_identity"
    contract = {"id": "k-a", "unit_id": "u-a", "goal": "g", "acceptance": [], "budget": {"cost_usd": 1, "turns": 1, "seconds": 1}}
    await store.append(ev.ContractSigned(ts=T, project_id=P, unit_id="u-a", contract=contract))
    assert (await h.call(ctx(), "read_contract", {}))["contract"]["id"] == "k-a"


def child(title):
    return {"title": title, "goal": "g", "acceptance": [{"id": "a", "description": "d"}],
            "budget": {"cost_usd": 0.5, "turns": 10, "seconds": 60}}


async def test_propose_split(env):
    store, h = env
    await h.call(ctx(), "propose_split", {"reason": "big", "driver": "technology", "children": [child("x"), child("y")]})
    e = store.all(P)[-1]
    assert e.type == "split_proposed" and e.proposal.unit_id == "u-a" and not e.mid_work
    await h.call(ctx(), "report_progress", {"text": "started"})
    await h.call(ctx(), "propose_split", {"reason": "big", "driver": "market", "children": [child("x"), child("y")]})
    assert store.all(P)[-1].mid_work
    iface = {"id": "i-api", "name": "API", "description": "d", "path": "units/root/_interfaces/i-api/api.json",
             "provider": "be", "consumers": ["fe"]}
    if "interfaces" in TOOL_INPUTS["propose_split"].model_fields:
        await h.call(ctx(), "propose_split", {"reason": "big", "driver": "market", "children": [child("x"), child("y")],
                                              "interfaces": [iface]})
        assert store.all(P)[-1].proposal.interfaces[0].id == "i-api"
    with pytest.raises(ToolError, match="driver"):
        await h.call(ctx(), "propose_split", {"reason": "big", "driver": "vibes", "children": [child("x"), child("y")]})
    with pytest.raises(ToolError):
        await h.call(ctx(), "propose_split", {"reason": "big", "driver": "market", "children": [child("x")]})


async def test_post_to_s2_with_decision_goes_to_parent_board(env):
    store, h = env
    out = await h.call(ctx(), "post_to_s2", {"topic": "api", "text": "using REST",
        "decision": {"id": "", "text": "REST with JSON", "posted_by": "someone-else"}})
    msg, dec = store.all(P)[-2:]
    assert msg.type == "s2_message_posted"
    assert dec.type == "board_decision_posted" and dec.board_of == "u-root"
    assert dec.decision.posted_by == "u-a" and dec.decision.id == out["decision_id"] == "d-1"


async def test_conflicts_signals_approvals(env):
    store, h = env
    out = await h.call(ctx(), "raise_conflict", {"description": "both write index.html"})
    e = store.all(P)[-1]
    assert e.conflict.id == out["conflict_id"] and e.conflict.unit_ids == ["u-a"] and e.detected_by == "agent"
    await h.call(ctx(Role.S2, "u-root"), "resolve_conflict", {"conflict_id": out["conflict_id"], "resolution": "a owns it", "needs_contract_change": True})
    assert store.all(P)[-1].escalated_to_s3
    sig = await h.call(ctx(), "raise_signal", {"trigger": "low_budget", "detail": "10% left"})
    assert store.all(P)[-1].signal_id == sig["signal_id"]
    ap = await h.call(ctx(Role.S5, "u-root"), "request_approval", {"title": "Pick", "detail": "d", "options": ["a", "b"]})
    e = store.all(P)[-1]
    assert e.type == "approval_requested" and e.kind == "escalation" and e.approval_id == ap["approval_id"]


async def test_publish_interface_with_validator(env):
    store, _ = env

    async def validator(caller, interface_id, path):
        assert caller.unit_id == "u-a"
        return [] if path.endswith(".json") else ["not json"]

    h = SutraToolHandlers(store, clock=lambda: T, interface_validator=validator)
    assert (await h.call(ctx(), "publish_interface", {"interface_id": "i1", "path": "api.json"}))["ok"]
    out = await h.call(ctx(), "publish_interface", {"interface_id": "i1", "path": "api.txt"})
    e = store.all(P)[-1]
    assert not out["ok"] and not e.valid and e.problems == ["not json"]
