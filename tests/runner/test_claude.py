import asyncio
import json
import os
import sys
from pathlib import Path

import pytest

from sutra.core.domain import Role
from sutra.core.protocols import AgentRunner, AgentTurn, RunErrorKind
from sutra.core.tools import ROLE_TOOLS
from sutra.runner.claude import ClaudeCodeRunner, _target_of_shim, connector_disallow_list
from sutra.runner.memory_store import InMemoryEventStore

from runtime_helpers import make_spec

FAKE = str(Path(__file__).with_name("fake_claude.py"))


@pytest.fixture
def runner(tmp_path, monkeypatch):
    log = tmp_path / "calls.jsonl"
    monkeypatch.setenv("FAKE_CLAUDE_LOG", str(log))
    r = ClaudeCodeRunner(InMemoryEventStore(), claude_command=[sys.executable, FAKE], state_dir=tmp_path / "state")
    r.test_log = log
    yield r


def calls(runner):
    return [json.loads(l) for l in runner.test_log.read_text().splitlines()]



def test_is_an_agent_runner():
    assert isinstance(ClaudeCodeRunner(InMemoryEventStore(), claude_command=["x"]), AgentRunner)


def test_connector_disallow_list():
    got = connector_disallow_list(["claude.ai Gmail", "claude.ai Slack", "sutra"], ["claude.ai Gmail"])
    assert got == ["mcp__claude_ai_Slack"]


def test_shim_resolution(tmp_path):
    exe = tmp_path / "node_modules" / "@anthropic-ai" / "claude-code" / "bin" / "claude.exe"
    exe.parent.mkdir(parents=True)
    exe.write_bytes(b"")
    shim = tmp_path / "claude.CMD"
    shim.write_text('@ECHO off\r\n"%dp0%\\node_modules\\@anthropic-ai\\claude-code\\bin\\claude.exe"   %*\r\n')
    assert _target_of_shim(shim) == exe


async def test_args_and_session_files(runner, tmp_path):
    spec = make_spec(
        Role.LEAF, cwd=str(tmp_path), sandbox_root=str(tmp_path), builtin_tools=["default"],
        sutra_tools=ROLE_TOOLS[Role.LEAF], disallowed_tools=["mcp__claude_ai_Slack"], allowed_tools=["Read"],
        effort="low",
    )
    await runner.relay.start()
    try:
        files = runner._write_session_files(spec)
        args = runner.build_args(spec, AgentTurn(prompt="p", json_schema={"type": "object"}, max_cost_usd=0.5),
                                 resume=False, files=files)
    finally:
        await runner.aclose()
    a = " ".join(args)
    for must in ("--strict-mcp-config", "--setting-sources project", "--disable-slash-commands",
                 "--session-id sess-u-root-leaf", "--model haiku", "--disallowedTools mcp__claude_ai_Slack",
                 "--permission-prompt-tool mcp__sutra__permission_prompt", '--json-schema {"type":"object"}',
                 "--max-budget-usd 0.5000", "--effort low", "--append-system-prompt-file"):
        assert must in a, must
    assert "--tools" not in args  # "default" keeps the built-in set
    allowed = args[args.index("--allowedTools") + 1].split(",")
    assert allowed[0] == "Read" and "mcp__sutra__submit_deliverable" in allowed
    assert "mcp__sutra__permission_prompt" not in allowed
    mcp = json.loads(files.mcp_config.read_text())["mcpServers"]["sutra"]
    assert mcp["args"][:2] == ["-m", "sutra.mcp.server"]
    server_cfg = json.loads(Path(mcp["args"][3]).read_text())
    assert server_cfg["unit_id"] == "u-root" and server_cfg["role"] == "leaf" and server_cfg["relay"]["token"]
    hooks = json.loads(files.settings.read_text())["hooks"]["PreToolUse"][0]
    assert "Write" in hooks["matcher"] and "Bash" in hooks["matcher"]
    assert "sutra.workspace.hook" in hooks["hooks"][0]["command"]
    assert files.system_prompt.read_text() == "You are a test."


async def test_resume_and_no_tools(runner, tmp_path):
    spec = make_spec(Role.S2, cwd=str(tmp_path), builtin_tools=[], permission_prompts=False)
    await runner.relay.start()
    try:
        files = runner._write_session_files(spec)
        args = runner.build_args(spec, AgentTurn(prompt="p"), resume=True, files=files)
    finally:
        await runner.aclose()
    assert args[args.index("--resume") + 1] == spec.session_id and "--session-id" not in args
    assert args[args.index("--tools") + 1] == ""
    assert "--permission-prompt-tool" not in args and "--settings" not in args


async def test_run_turn_sends_prompt_on_stdin_and_parses(runner, tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "ok")
    spec = make_spec(cwd=str(tmp_path))
    try:
        r = await runner.run_turn(spec, AgentTurn(prompt="héllo & \"quotes\" | pipes %PATH%"), resume=False)
    finally:
        await runner.aclose()
    assert r.ok and r.text == 'echo:héllo & "quotes" | pipes %PATH%'
    assert r.session_id == spec.session_id and r.cost_usd == 0.001 and r.turns == 2
    c = calls(runner)[0]
    assert Path(c["cwd"]) == tmp_path
    assert not runner.relay._sessions  # tokens forgotten after the turn


async def test_run_turn_error_is_classified(runner, tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "error")
    try:
        r = await runner.run_turn(make_spec(cwd=str(tmp_path)), AgentTurn(prompt="p"), resume=False)
    finally:
        await runner.aclose()
    assert not r.ok and r.error_kind is RunErrorKind.RATE_LIMIT and r.retry_after_seconds


async def test_missing_cli_is_a_crash_result(tmp_path):
    r = ClaudeCodeRunner(InMemoryEventStore(), claude_command=[str(tmp_path / "nope.exe")], state_dir=tmp_path)
    try:
        res = await r.run_turn(make_spec(cwd=str(tmp_path)), AgentTurn(prompt="p"), resume=False)
    finally:
        await r.aclose()
    assert not res.ok and res.error_kind is RunErrorKind.CRASH


def _alive(pid: int) -> bool:
    if os.name == "nt":
        import subprocess
        out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True).stdout
        return str(pid) in out
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


async def test_cancel_kills_the_process_tree(runner, tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "sleep")
    a = asyncio.create_task(runner.run_turn(make_spec(unit_id="u-a", cwd=str(tmp_path)), AgentTurn(prompt="p"), resume=False))
    try:
        for _ in range(100):
            await asyncio.sleep(0.1)
            if runner.test_log.exists() and any("child_pid" in l for l in runner.test_log.read_text().splitlines()):
                break
        child = next(json.loads(l)["child_pid"] for l in runner.test_log.read_text().splitlines() if "child_pid" in l)
        await runner.cancel("p-small", "u-other")
        assert not a.done()
        await runner.cancel("p-small", "u-a")
        r = await asyncio.wait_for(a, 15)
        assert not r.ok and r.error == "cancelled"
        await asyncio.sleep(0.5)
        assert not _alive(child)
    finally:
        await runner.aclose()


async def test_discover_connectors_reads_init_line(runner, monkeypatch):
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "init")
    try:
        names = await asyncio.wait_for(runner.discover_connectors(), 20)
    finally:
        await runner.aclose()
    assert names == ["claude.ai Gmail", "claude.ai Slack"]
