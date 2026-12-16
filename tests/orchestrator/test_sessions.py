"""Session specs: which tools a role's CLI session may use without the permission bridge."""

from __future__ import annotations

import asyncio

from sutra.core import events as e
from sutra.core.domain import Role
from sutra.mcp.handlers import ToolContext
from sutra.mcp.permissions import PermissionBridge
from sutra.orchestrator.sessions import build_spec


async def test_no_role_pre_approves_shell_commands(make_engine, new_project):
    orch = await new_project(make_engine())
    for role in Role:
        spec = build_spec(orch.state, "u-root", role, "prompt", orch.settings, [])
        assert not {"Bash", "PowerShell"} & set(spec.allowed_tools), role
    s3_star = build_spec(orch.state, "u-root", Role.S3_STAR, "prompt", orch.settings, [])
    assert {"Bash", "PowerShell"} <= set(s3_star.builtin_tools)  # S3* may still run checks
    assert "Read" in s3_star.allowed_tools


async def test_an_s3_star_outbound_command_reaches_the_bridge_and_asks(make_engine, new_project):
    orch = await new_project(make_engine())
    bridge = PermissionBridge(orch.store, recheck_seconds=0.05)
    ctx = ToolContext(project_id=orch.project_id, unit_id="u-root", role=Role.S3_STAR)

    checks = await bridge.decide(ctx, {"tool_name": "Bash", "input": {"command": "uv run pytest -q"},
                                       "tool_use_id": "t1"})
    assert checks["behavior"] == "allow"  # ordinary checks run without asking
    assert orch.state.pending_approvals() == []

    asked = asyncio.create_task(bridge.decide(ctx, {"tool_name": "Bash", "input": {
        "command": "git push origin main"}, "tool_use_id": "t2"}))
    loop = asyncio.get_running_loop()
    end = loop.time() + 2
    while not orch.state.pending_approvals():
        assert loop.time() < end and not asked.done(), "the push was never asked about"
        await asyncio.sleep(0.01)
    [ap] = orch.state.pending_approvals()
    assert (ap.request.kind, ap.request.tool_name) == (e.ApprovalKind.PERMISSION, "Bash")
    await orch.resolve_approval(ap.id, approved=False, choice="deny")
    assert (await asyncio.wait_for(asked, 2))["behavior"] == "deny"
