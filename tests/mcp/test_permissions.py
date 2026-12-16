import asyncio
from datetime import datetime, timezone

import pytest

from sutra.core import events as ev
from sutra.core.domain import Role
from sutra.core.events import ApprovalScope
from sutra.mcp.handlers import ToolContext
from sutra.mcp.permissions import PermissionBridge, needs_approval
from sutra.runner.memory_store import InMemoryEventStore

T = datetime(2026, 12, 16, 10, 0, tzinfo=timezone.utc)
P = "p-1"


@pytest.mark.parametrize("tool,inp,ask", [
    ("Read", {}, False),
    ("Write", {"file_path": "x"}, False),
    ("WebFetch", {"url": "u"}, False),
    ("Bash", {"command": "pytest -q"}, False),
    ("Bash", {"command": "git push origin main"}, True),
    ("Bash", {"command": "curl -X POST https://api.example.com"}, True),
    ("PowerShell", {"command": "Invoke-RestMethod https://x -Method Post -Body $b"}, True),
    ("Bash", {"command": "npm publish"}, True),
    ("mcp__claude_ai_Gmail__search_threads", {}, False),
    ("mcp__claude_ai_Gmail__get_message", {}, False),
    ("mcp__claude_ai_Gmail__send_message", {}, True),
    ("mcp__claude_ai_Gmail__trash_thread", {}, True),
    ("mcp__sutra__report_progress", {}, False),
    ("SomethingNew", {}, True),
])
def test_needs_approval(tool, inp, ask):
    assert needs_approval(tool, inp) is ask


def ctx(unit="u-a"):
    return ToolContext(project_id=P, unit_id=unit, role=Role.LEAF)


def ids():
    n = iter(range(1, 1000))
    return lambda prefix: f"{prefix}-{next(n)}"


@pytest.fixture
def env():
    store = InMemoryEventStore()
    return store, PermissionBridge(store, clock=lambda: T, new_id=ids(), recheck_seconds=0.05)


SEND = {"tool_name": "mcp__claude_ai_Gmail__send_message", "input": {"to": "a@b.c"}, "tool_use_id": "t1"}


async def resolve_when_asked(store, approved=True, scope=None, note=""):
    for _ in range(200):
        asked = [e for e in store.all(P) if e.type == "approval_requested"]
        resolved = {e.approval_id for e in store.all(P) if e.type == "approval_resolved"}
        pending = [e for e in asked if e.approval_id not in resolved]
        if pending:
            await store.append(ev.ApprovalResolved(ts=T, project_id=P, unit_id=pending[0].unit_id,
                approval_id=pending[0].approval_id, approved=approved, scope=scope, note=note))
            return pending[0]
        await asyncio.sleep(0.01)
    raise AssertionError("never asked")


async def test_free_tools_never_ask(env):
    store, bridge = env
    out = await bridge.decide(ctx(), {"tool_name": "Write", "input": {"file_path": "a"}})
    assert out == {"behavior": "allow", "updatedInput": {"file_path": "a"}}
    assert store.all(P) == []


async def test_outbound_waits_for_user_then_allows_once(env):
    store, bridge = env
    task = asyncio.create_task(bridge.decide(ctx(), SEND))
    req = await resolve_when_asked(store, approved=True, scope=ApprovalScope.ONCE)
    assert req.kind == "permission" and req.tool_name == SEND["tool_name"] and req.tool_input == SEND["input"]
    assert "once" in req.options and "deny" in req.options
    assert (await asyncio.wait_for(task, 2))["behavior"] == "allow"
    # Once means once: the next call asks again.
    task = asyncio.create_task(bridge.decide(ctx(), SEND))
    await resolve_when_asked(store, approved=False, note="not now")
    out = await asyncio.wait_for(task, 2)
    assert out["behavior"] == "deny" and "not now" in out["message"]


async def test_unit_scope_covers_only_that_unit(env):
    store, bridge = env
    task = asyncio.create_task(bridge.decide(ctx("u-a"), SEND))
    await resolve_when_asked(store, scope=ApprovalScope.UNIT)
    await task
    n = len(store.all(P))
    assert (await bridge.decide(ctx("u-a"), SEND))["behavior"] == "allow"
    assert len(store.all(P)) == n  # no new request
    task = asyncio.create_task(bridge.decide(ctx("u-b"), SEND))
    req = await resolve_when_asked(store, scope=ApprovalScope.ONCE)
    assert req.unit_id == "u-b"
    await task


async def test_run_scope_covers_every_unit(env):
    store, bridge = env
    task = asyncio.create_task(bridge.decide(ctx("u-a"), SEND))
    await resolve_when_asked(store, scope=ApprovalScope.RUN)
    await task
    assert (await bridge.decide(ctx("u-z"), SEND))["behavior"] == "allow"
    # A different tool still asks.
    other = {"tool_name": "mcp__claude_ai_Gmail__trash_thread", "input": {}}
    task = asyncio.create_task(bridge.decide(ctx("u-z"), other))
    await resolve_when_asked(store, approved=False)
    assert (await task)["behavior"] == "deny"


async def test_only_the_requesting_unit_waits(env):
    store, bridge = env
    waiting = asyncio.create_task(bridge.decide(ctx("u-a"), SEND))
    await asyncio.sleep(0.05)
    assert not waiting.done()
    assert (await bridge.decide(ctx("u-b"), {"tool_name": "Read", "input": {}}))["behavior"] == "allow"
    await resolve_when_asked(store)
    await asyncio.wait_for(waiting, 2)
