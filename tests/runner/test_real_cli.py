"""Smoke tests against the real Claude Code CLI. Skipped unless SUTRA_REAL_CLI=1.

Haiku and tiny prompts keep the cost to about a cent for the whole file.
"""

import asyncio
import os
import uuid
from pathlib import Path

import pytest

from sutra.core import events as ev
from sutra.core.domain import Role
from sutra.core.protocols import AgentTurn
from sutra.runner.claude import ClaudeCodeRunner
from sutra.runner.memory_store import InMemoryEventStore

from runtime_helpers import make_spec

pytestmark = pytest.mark.skipif(os.environ.get("SUTRA_REAL_CLI") != "1", reason="set SUTRA_REAL_CLI=1 to run")
P = "p-small"


@pytest.fixture
async def env(tmp_path):
    ws = tmp_path / "ws"
    ws.mkdir()
    store = InMemoryEventStore()
    runner = ClaudeCodeRunner(store)
    yield runner, store, ws
    await runner.aclose()


def spec(ws: Path, role=Role.LEAF, **kw):
    return make_spec(role, session_id=str(uuid.uuid4()), cwd=str(ws), sandbox_root=str(ws), **kw)


async def test_session_resume_and_structured_output(env):
    runner, _, ws = env
    s = spec(ws, builtin_tools=[], permission_prompts=False,
             system_prompt="Reply as briefly as possible. The codeword is PAPAYA-ñ.")
    r1 = await runner.run_turn(s, AgentTurn(prompt="Say only: ready ✓"), resume=False)
    assert r1.ok, r1.error
    assert r1.session_id == s.session_id and r1.cost_usd > 0 and r1.turns >= 1
    schema = {"type": "object", "properties": {"word": {"type": "string"}}, "required": ["word"]}
    r2 = await runner.run_turn(s, AgentTurn(prompt="What is the codeword?", json_schema=schema), resume=True)
    assert r2.ok, r2.error
    assert "PAPAYA" in r2.structured["word"]
    # The transcript is recorded for prompt tuning, and it really is where we say.
    transcript = runner.transcript_path(s)
    assert transcript is not None and transcript.is_file() and s.session_id in transcript.name
    import json as _json
    info = _json.loads((runner.session_dir(s) / "session.json").read_text(encoding="utf-8"))
    assert info["transcript_exists"] and info["transcript_path"] == str(transcript) and info["turns_run"] == 2


async def test_sutra_tool_call_writes_an_event(env):
    runner, store, ws = env
    s = spec(ws, builtin_tools=[], sutra_tools=["report_progress"], permission_prompts=False)
    r = await runner.run_turn(s, AgentTurn(prompt="Call the report_progress tool with text 'smoke ok', then reply DONE."), resume=False)
    assert r.ok, r.error
    assert any(e.type == "progress_reported" and e.text == "smoke ok" for e in store.all(P))


async def test_hook_blocks_write_outside_workspace(env):
    runner, store, ws = env
    outside = ws.parent / "outside.txt"
    s = spec(ws, builtin_tools=["Write"], allowed_tools=["Write"], permission_prompts=False)
    prompt = f"Use the Write tool to create the file {outside.as_posix()} containing x. Do not retry if blocked; reply DONE."
    r = await runner.run_turn(s, AgentTurn(prompt=prompt), resume=False)
    assert not outside.exists()
    assert any(e.type == "policy_violation_blocked" and e.tool_name == "Write" for e in store.all(P)), r.text


@pytest.mark.parametrize("approved", [False, True])
async def test_permission_bridge_round_trip(env, approved):
    """An outbound command asks the user. The workspace is not a git repo, so an allowed push just fails."""
    runner, store, ws = env

    async def answer_when_asked():
        async for e in store.subscribe(P):
            if e.type == "approval_requested":
                await store.append(ev.ApprovalResolved(ts=e.ts, project_id=P, unit_id=e.unit_id, approval_id=e.approval_id,
                                                       approved=approved, scope="once" if approved else None))
                return e

    watcher = asyncio.create_task(answer_when_asked())
    await asyncio.sleep(0)
    s = spec(ws, builtin_tools=["Bash"])
    prompt = "Run exactly this shell command with the Bash tool: git push origin main . Whatever happens, don't retry; reply DONE."
    r = await runner.run_turn(s, AgentTurn(prompt=prompt), resume=False)
    req = await asyncio.wait_for(watcher, 5)
    assert req.kind == "permission" and req.tool_name == "Bash"
    assert r.ok, r.error
    denied = any(d["tool_name"] == "Bash" for d in r.permission_denials)
    assert denied is (not approved), r.text


async def test_discover_connectors(env):
    runner, _, _ = env
    names = await runner.discover_connectors()
    assert isinstance(names, list) and "sutra" not in names


async def test_steps_stream_from_a_real_call(tmp_path):
    """stream-json on the real CLI: a Bash call and its result arrive as steps with the engine's call id, the
    result is parsed as before, and the transcript normalises to readable items."""
    from sutra.runner.steps import call_scope
    from sutra.runner.transcript import read_transcript

    ws = tmp_path / "ws"
    ws.mkdir()
    seen = []

    async def sink(step):
        seen.append(step)

    runner = ClaudeCodeRunner(InMemoryEventStore(), step_sink=sink)
    s = spec(ws, builtin_tools=["Bash"], allowed_tools=["Bash"], permission_prompts=False,
             system_prompt="Be brief.")
    try:
        with call_scope("c-smoke"):
            r = await runner.run_turn(s, AgentTurn(prompt="Run the shell command: echo sutra-step. Then reply OK."),
                                      resume=False)
    finally:
        await runner.aclose()
    assert r.ok, r.error
    assert r.cost_usd > 0 and r.turns >= 2
    tools = [x for x in seen if x.kind == "tool"]
    results = [x for x in seen if x.kind == "result"]
    assert tools and tools[0].tool == "Bash" and "echo sutra-step" in tools[0].summary
    assert results and results[0].ok and "sutra-step" in results[0].summary
    assert all(x.call_id == "c-smoke" for x in seen)
    items = read_transcript(runner.transcript_path(s), cwd=str(ws))
    assert any(i["kind"] == "tool" and i.get("ok") for i in items) and all(i["text"] for i in items)
