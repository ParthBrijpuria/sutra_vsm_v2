import asyncio
import json
import os
import sys
from pathlib import Path

import pytest

from sutra.core.domain import Role
from sutra.core.protocols import AgentRunner, AgentTurn, RunErrorKind
from sutra.core.tools import ROLE_TOOLS
from sutra.runner.claude import ClaudeCodeRunner, _target_of_shim, connector_disallow_list, cwd_slug, find_transcript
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


@pytest.mark.skipif(os.name != "nt", reason="npm's .CMD shims exist only on Windows")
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


from runner_alive import alive as _alive  # noqa: E402


def test_cwd_slug_matches_the_cli():
    # Verified on the real CLI: every non-alphanumeric character becomes '-'.
    if os.name == "nt":
        assert cwd_slug("C:\\Users\\Parth\\Desktop\\sutra_vsm_2") == "C--Users-Parth-Desktop-sutra-vsm-2"
    else:
        assert cwd_slug("/home/parth/sutra_vsm_2") == "-home-parth-sutra-vsm-2"


async def test_first_turn_retry_resumes_an_existing_session(runner, tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "dup")
    spec = make_spec(cwd=str(tmp_path))
    try:
        r = await runner.run_turn(spec, AgentTurn(prompt="p"), resume=False)
    finally:
        await runner.aclose()
    assert r.ok and r.text == "resumed"
    c = calls(runner)
    assert "--session-id" in c[0]["args"] and "--resume" in c[1]["args"]
    info = json.loads((runner.session_dir(spec) / "session.json").read_text())
    assert info["recoveries"] == ["session already existed: resumed it"]


async def test_lost_session_starts_again(runner, tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "missing")
    try:
        r = await runner.run_turn(make_spec(cwd=str(tmp_path)), AgentTurn(prompt="p"), resume=True)
    finally:
        await runner.aclose()
    assert r.ok and r.text == "fresh"


async def test_timeout_kills_the_tree(tmp_path, monkeypatch):
    log = tmp_path / "calls.jsonl"
    monkeypatch.setenv("FAKE_CLAUDE_LOG", str(log))
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "sleep")
    r = ClaudeCodeRunner(InMemoryEventStore(), claude_command=[sys.executable, FAKE], state_dir=tmp_path / "s",
                         call_timeout_seconds=3)
    try:
        res = await asyncio.wait_for(r.run_turn(make_spec(cwd=str(tmp_path)), AgentTurn(prompt="p"), resume=False), 30)
    finally:
        await r.aclose()
    assert not res.ok and res.error_kind is RunErrorKind.CRASH and "timed out" in res.error
    child = next(json.loads(l)["child_pid"] for l in log.read_text().splitlines() if "child_pid" in l)
    await asyncio.sleep(0.5)
    assert not _alive(child)


async def test_large_stdout(runner, tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "big")
    try:
        r = await runner.run_turn(make_spec(cwd=str(tmp_path)), AgentTurn(prompt="p"), resume=False)
    finally:
        await runner.aclose()
    assert r.ok and len(r.text) == 5_000_000


async def test_session_record_and_transcript(runner, tmp_path, monkeypatch):
    cfg = tmp_path / "claude-config"
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(cfg))
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "ok")
    spec = make_spec(cwd=str(tmp_path))
    transcript = cfg / "projects" / cwd_slug(tmp_path) / f"{spec.session_id}.jsonl"
    transcript.parent.mkdir(parents=True)
    transcript.write_text("{}\n")
    try:
        await runner.run_turn(spec, AgentTurn(prompt="p"), resume=False)
    finally:
        await runner.aclose()
    info = json.loads((runner.session_dir(spec) / "session.json").read_text())
    assert info["transcript_path"] == str(transcript) and info["transcript_exists"]
    assert info["unit_id"] == "u-root" and info["role"] == "leaf" and info["turns_run"] == 1
    assert runner.transcript_path(spec) == transcript
    # Created in another cwd (a resume from elsewhere keeps writing there): found by id.
    other = cfg / "projects" / "elsewhere" / "sid-x.jsonl"
    other.parent.mkdir()
    other.write_text("{}")
    assert find_transcript("sid-x", tmp_path) == other


async def test_failures_are_captured_raw(runner, tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "error")
    spec = make_spec(cwd=str(tmp_path))
    try:
        await runner.run_turn(spec, AgentTurn(prompt="p"), resume=False)
    finally:
        await runner.aclose()
    saved = json.loads((runner.session_dir(spec) / "errors" / "0001.json").read_text())
    assert saved["classified_as"] == "rate_limit" and "Rate limit reached" in saved["stdout"]


async def test_no_builtin_tools_replaces_the_default_system_prompt(runner, tmp_path):
    await runner.relay.start()
    try:
        s2 = make_spec(Role.S2, cwd=str(tmp_path), builtin_tools=[])
        leaf = make_spec(Role.LEAF, cwd=str(tmp_path), builtin_tools=["default"])
        a2 = runner.build_args(s2, AgentTurn(prompt="p"), resume=False, files=runner._write_session_files(s2))
        al = runner.build_args(leaf, AgentTurn(prompt="p"), resume=False, files=runner._write_session_files(leaf))
    finally:
        await runner.aclose()
    assert "--system-prompt-file" in a2 and "--append-system-prompt-file" not in a2
    assert "--append-system-prompt-file" in al


async def test_hook_write_roots_are_the_unit_folder_and_its_provided_interfaces(tmp_path):
    """docs/sandbox.md: the hook config carries where the session may write."""
    from datetime import datetime, timezone

    from sutra.core import events as ev
    from sutra.core.documents import InterfaceSpec

    store = InMemoryEventStore()
    t = datetime(2026, 12, 16, tzinfo=timezone.utc)
    for iid, provider in (("api-contract", "u-backend"), ("ui-spec", "u-frontend")):
        await store.append(ev.InterfaceRegistered(ts=t, project_id="p-small", unit_id="u-root", interface=InterfaceSpec(
            id=iid, name=iid, description="d", path=f"units/root/_interfaces/{iid}/{iid}.json",
            provider=provider, consumers=[])))
    ws = tmp_path / "ws"
    unit = ws / "units" / "root" / "u-backend"
    unit.mkdir(parents=True)
    r = ClaudeCodeRunner(store, claude_command=["x"], state_dir=tmp_path / "state")
    spec = make_spec(Role.LEAF, unit_id="u-backend", cwd=str(unit), sandbox_root=str(ws))
    await r.relay.start()
    try:
        roots = await r._write_roots(spec)
        files = r._write_session_files(spec, write_roots=roots)
    finally:
        await r.aclose()
    cfg = json.loads((files.dir / "hook.json").read_text(encoding="utf-8"))
    assert cfg["root"] == str(ws)
    assert [Path(p) for p in cfg["write_roots"]] == [unit, ws / "units/root/_interfaces/api-contract"]


async def test_processes_a_turn_starts_do_not_outlive_it(runner, tmp_path, monkeypatch):
    """A turn that starts a background `python -m http.server` (and an orphaned grandchild that a
    parent-chain kill can't find) leaves no process behind once the call ends (Job Object)."""
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "spawn")
    try:
        res = await asyncio.wait_for(
            runner.run_turn(make_spec(cwd=str(tmp_path)), AgentTurn(prompt="p"), resume=False), 60)
    finally:
        await runner.aclose()
    assert res.ok and res.text == "server started"
    logged = [json.loads(l) for l in runner.test_log.read_text().splitlines()]
    pids = [x[k] for x in logged for k in ("child_pid", "orphan_pid") if k in x]
    assert len(pids) == 2, logged
    for _ in range(50):
        if not any(_alive(p) for p in pids):
            break
        await asyncio.sleep(0.1)
    assert not any(_alive(p) for p in pids), [p for p in pids if _alive(p)]


def test_process_job_kills_only_its_own_tree():
    """Closing one job kills its tree and leaves an unrelated process alone (no kills by name or pattern)."""
    import subprocess

    from sutra.runner.procs import ProcessJob, new_group_kwargs

    sleep = [sys.executable, "-c", "import time; time.sleep(60)"]
    mine = subprocess.Popen(sleep, **new_group_kwargs())  # spawned the way the runner spawns the CLI
    other = subprocess.Popen(sleep, **new_group_kwargs())
    try:
        job = ProcessJob()
        assert job.assign(mine.pid)
        job.close()
        job.close()  # idempotent
        assert mine.wait(timeout=10) is not None
        assert other.poll() is None
    finally:
        for p in (mine, other):
            p.kill()
            p.wait()


@pytest.mark.skipif(os.name == "nt", reason="process groups are POSIX")
def test_process_job_refuses_its_own_process_group():
    """A child left in Sutra's own process group is never assigned: killing that group would kill Sutra."""
    import subprocess

    from sutra.runner.procs import ProcessJob

    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])  # no new session
    try:
        job = ProcessJob()
        assert job.assign(child.pid) is False
        job.close()  # kills nothing, least of all this test
        assert child.poll() is None
    finally:
        child.kill()
        child.wait()


async def test_a_call_without_claude_installed_fails_cleanly(tmp_path, monkeypatch):
    """Sutra starts without Claude Code; a turn before setup is an AUTH result (not retried), never an exception."""
    import sutra.runner.claude as claude_mod

    monkeypatch.setattr(claude_mod.shutil, "which", lambda name: None)
    r = ClaudeCodeRunner(InMemoryEventStore(), state_dir=tmp_path / "state")
    try:
        result = await r.run_turn(make_spec(cwd=str(tmp_path)), AgentTurn(prompt="p"), resume=False)
    finally:
        await r.aclose()
    assert not result.ok and result.error_kind == RunErrorKind.AUTH and "isn't installed" in result.error
