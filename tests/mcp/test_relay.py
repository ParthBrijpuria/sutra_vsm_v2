"""The relay end to end: the real MCP server process talking stdio, forwarding to the relay."""

import asyncio
import json
import sys
from pathlib import Path
from datetime import datetime, timezone

import pytest
from mcp.client.session import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client

from sutra.core import events as ev
from sutra.core.domain import Role
from sutra.core.tools import ROLE_TOOLS
from sutra.mcp.handlers import SutraToolHandlers, ToolContext
from sutra.mcp.permissions import PermissionBridge
from sutra.mcp.relay import RelayClient, ToolRelay, relay_request_sync
from sutra.runner.memory_store import InMemoryEventStore

T = datetime(2026, 12, 16, 10, 0, tzinfo=timezone.utc)
P = "p-1"


@pytest.fixture
async def relay():
    store = InMemoryEventStore()
    handlers = SutraToolHandlers(store, clock=lambda: T)
    r = ToolRelay(handlers, PermissionBridge(store, clock=lambda: T))
    await r.start()
    yield r, store
    await r.stop()


@pytest.mark.parametrize("role", list(Role))
async def test_server_builds_for_every_role(role):
    """In-process: every role's tool signatures build from the contracts (catches contract drift)."""
    from sutra.mcp.server import build_server

    server = build_server([*ROLE_TOOLS[role], "permission_prompt"], RelayClient("127.0.0.1", 1, "t"))
    names = {t.name for t in await server.list_tools()}
    assert names == set(ROLE_TOOLS[role]) | {"permission_prompt"}


async def test_tool_call_attributed_by_token(relay):
    r, store = relay
    token = r.register(ToolContext(P, "u-a", Role.LEAF))
    reply = await RelayClient(r.host, r.port, token).request("tool", {"text": "hi"}, tool="report_progress")
    assert reply == {"ok": True, "result": {"ok": True}}
    assert store.all(P)[-1].unit_id == "u-a"


async def test_bad_token_and_tool_errors(relay):
    r, store = relay
    bad = await RelayClient(r.host, r.port, "nope").request("tool", {"text": "hi"}, tool="report_progress")
    assert not bad["ok"] and "token" in bad["error"]
    token = r.register(ToolContext(P, "u-a", Role.S4))
    denied = await RelayClient(r.host, r.port, token).request("tool", {"text": "hi"}, tool="report_progress")
    assert not denied["ok"] and "not available" in denied["error"]
    r.unregister(token)
    gone = await RelayClient(r.host, r.port, token).request("tool", {}, tool="read_contract")
    assert not gone["ok"]
    assert store.all(P) == []


async def test_violation_from_sync_client(relay):
    import asyncio

    r, store = relay
    token = r.register(ToolContext(P, "u-a", Role.LEAF))
    reply = await asyncio.to_thread(relay_request_sync, r.host, r.port, token, "violation",
                                    {"tool_name": "Write", "detail": "Write: x is outside the workspace"})
    assert reply["ok"]
    e = store.all(P)[-1]
    assert e.type == "policy_violation_blocked" and e.tool_name == "Write" and e.unit_id == "u-a"


REPO = Path(__file__).resolve().parents[2]
STARTUP_TIMEOUT_S = 60  # spawn + import + MCP initialize, generous for a loaded machine
TEST_TIMEOUT_S = 120


async def _wait_relay_ready(r) -> None:
    """The relay listens on a free port chosen by the OS; check it accepts connections."""
    for _ in range(50):
        try:
            _, w = await asyncio.open_connection(r.host, r.port)
            w.close()
            return
        except OSError:
            await asyncio.sleep(0.1)
    raise AssertionError("relay never accepted connections")


async def test_real_mcp_server_process(relay, tmp_path):
    r, store = relay
    await _wait_relay_ready(r)
    token = r.register(ToolContext(P, "u-a", Role.LEAF))
    cfg = tmp_path / "sutra-mcp.json"
    cfg.write_text(json.dumps({
        "project_id": P, "unit_id": "u-a", "role": "leaf", "tools": ROLE_TOOLS[Role.LEAF],
        "permission_prompts": True, "relay": {"host": r.host, "port": r.port, "token": token},
    }))
    params = StdioServerParameters(
        command=sys.executable, args=["-m", "sutra.mcp.server", "--config", str(cfg)], cwd=str(REPO),
        env={"PYTHONPATH": str(REPO), "PYTHONUNBUFFERED": "1", "PYTHONIOENCODING": "utf-8"},
    )
    errlog_path = tmp_path / "server-stderr.txt"
    # One retry, only for a slow or failed startup; a wrong answer after startup fails at once.
    # (Exceptions may arrive wrapped in an ExceptionGroup by anyio, so a flag decides, not the type.)
    for attempt in (1, 2):
        state = {"started": False}
        with errlog_path.open("w", encoding="utf-8") as errlog:
            try:
                async with asyncio.timeout(TEST_TIMEOUT_S):
                    await _exercise_server(params, errlog, store, state)
                return
            except BaseException as exc:  # noqa: BLE001
                if isinstance(exc, (KeyboardInterrupt, asyncio.CancelledError)):
                    raise
                errlog.flush()
                if not state["started"] and attempt == 1:
                    continue
                what = "failed" if state["started"] else "never started"
                raise AssertionError(f"MCP server {what}; its stderr:\n{errlog_path.read_text(encoding='utf-8')}") from exc


async def _exercise_server(params, errlog, store, state):
    # stdio_client terminates the server's process tree when this block exits, including
    # on timeout or failure, so no server outlives the test.
    async with stdio_client(params, errlog=errlog) as (read, write):
        async with ClientSession(read, write, read_timeout_seconds=STARTUP_TIMEOUT_S) as session:
            async with asyncio.timeout(STARTUP_TIMEOUT_S):
                await session.initialize()
            state["started"] = True
            names = {t.name for t in (await session.list_tools()).tools}
            assert names == set(ROLE_TOOLS[Role.LEAF]) | {"permission_prompt"}

            res = await session.call_tool("report_progress", {"text": "via MCP"})
            assert not res.is_error
            assert store.all(P)[-1].text == "via MCP"

            bad = await session.call_tool("report_progress", {})
            assert bad.is_error

            perm = await session.call_tool("permission_prompt", {"tool_name": "Read", "input": {"file_path": "a"}, "tool_use_id": "t"})
            # JSON text only, no structured content (the CLI rejects structured content here).
            assert perm.structured_content is None
            assert json.loads(perm.content[0].text) == {"behavior": "allow", "updatedInput": {"file_path": "a"}}
