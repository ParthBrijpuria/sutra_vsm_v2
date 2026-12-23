"""Live steps: the stream-json runner, the step builder, secret masking and the step store (docs/vsm-view.md)."""

import asyncio
import json
import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import os

import pytest

from sutra.core.api import AgentStep, StreamMessage
from sutra.core.domain import Role
from sutra.core.protocols import AgentTurn, RunErrorKind
from sutra.runner.claude import ClaudeCodeRunner
from sutra.runner.memory_store import InMemoryEventStore
from sutra.runner.parse import extract_result_json, parse_cli_output
from sutra.runner.steps import (
    StepBuilder,
    StepRecorder,
    StepStore,
    call_scope,
    clip,
    current_call_id,
    summarize_tool,
)
from sutra.store import SqliteEventStore, StoreHub

from runtime_helpers import make_spec

FAKE = str(Path(__file__).with_name("fake_claude.py"))
STREAM = Path(__file__).with_name("fixtures") / "stream"
FIXTURES = sorted(STREAM.glob("*.jsonl"))
CWD = "C:/work/rec"
T0 = datetime(2026, 12, 17, 10, 0, tzinfo=timezone.utc)


def builder(call_id="c-1", unit_id="u-root", role=Role.LEAF, cwd=CWD, start=T0):
    ticks = iter(range(10_000))
    return StepBuilder(project_id="p-small", unit_id=unit_id, role=role, call_id=call_id, cwd=cwd,
                       clock=lambda: start + timedelta(seconds=next(ticks)))


def steps_of(path, b=None):
    b = b or builder()
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        out += b.feed_line(line)
    return out


# ---------------------------------------------------------------- building steps from recorded output
def test_recorded_tool_run_becomes_steps():
    """Real Haiku run: narration, Read, Bash that fails, Grep (results arrive out of order), Write, narration."""
    got = [(s.index, s.kind, s.tool, s.ok, s.summary) for s in steps_of(STREAM / "tools.jsonl")]
    assert got[:8] == [
        (0, "text", "", None, "I'll read a.txt, run the failing command, search the folder for 'hello', then write b.txt."),
        (1, "tool", "Read", None, "read a.txt"),
        (2, "result", "Read", True, "1 hello world"),
        (3, "tool", "Bash", None, "echo hi && cat missing_file.txt"),
        (4, "tool", "Grep", None, "search 'hello' in ."),
        (5, "result", "Grep", True, "a.txt:1:hello world"),
        (6, "result", "Bash", False, "Exit code 1"),
        (7, "tool", "Write", None, "write b.txt"),
    ]
    assert got[8][1:3] == ("result", "Write") and got[8][3] is True
    assert got[9][1] == "text" and got[9][4] == "DONE"  # only the first line of the narration
    # pairs: every result names the tool_use it answers
    s = steps_of(STREAM / "tools.jsonl")
    assert s[6].tool_use_id == s[3].tool_use_id


@pytest.mark.parametrize("path", FIXTURES, ids=lambda p: p.name)
def test_every_fixture_builds_valid_steps(path):
    for s in steps_of(path):
        assert len(s.summary) <= 200 and s.call_id == "c-1"
        AgentStep.model_validate_json(s.model_dump_json())


def test_error_runs_have_no_tool_steps():
    assert steps_of(STREAM / "budget.jsonl") == []
    s = steps_of(STREAM / "badmodel.jsonl")  # the CLI's synthetic assistant message is narration
    assert [x.kind for x in s] == ["text"] and "nosuchmodel" in s[0].summary


def test_non_json_and_unknown_lines_are_ignored():
    b = builder()
    assert b.feed_line("Warning: no stdin data received") == []
    assert b.feed_line('{"type": "rate_limit_event", "rate_limit_info": {"status": "allowed"}}') == []
    assert b.feed_line('{"type": "assistant", "message": {"content": "plain"}}') == []
    assert b.feed_line("{not json") == []
    assert b.feed_line('{"type": "assistant", "message": {"content": [{"type": "thinking", "thinking": "x"}]}}') == []


# ---------------------------------------------------------------- summaries
@pytest.mark.parametrize("name, tool_input, expected", [
    ("Bash", {"command": "npm test -- --watch=false", "description": "run tests"}, "npm test -- --watch=false"),
    ("PowerShell", {"command": "Get-ChildItem\n  -Recurse"}, "Get-ChildItem -Recurse"),
    ("Read", {"file_path": "C:/work/rec/src/app.py"}, "read src/app.py"),
    pytest.param("Read", {"file_path": "C:\\work\\rec\\src\\app.py"}, "read src/app.py",
                 marks=pytest.mark.skipif(os.name != "nt", reason="backslash paths come only from the Windows CLI")),
    ("Read", {"file_path": "C:/elsewhere/x.txt"}, "read C:/elsewhere/x.txt"),
    ("Write", {"file_path": "C:/work/rec/output/index.html", "content": "<html>"}, "write output/index.html"),
    ("Edit", {"file_path": "C:/work/rec/a.py", "old_string": "a", "new_string": "b"}, "edit a.py"),
    ("Glob", {"pattern": "**/*.py", "path": "C:/work/rec/src"}, "find **/*.py in src"),
    ("Grep", {"pattern": "TODO"}, "search 'TODO'"),
    ("WebFetch", {"url": "https://example.com/docs", "prompt": "summarise"}, "fetch https://example.com/docs"),
    ("WebSearch", {"query": "vite config base path"}, "web search 'vite config base path'"),
    ("Task", {"description": "Find the bug", "prompt": "..."}, "sub-agent: Find the bug"),
    ("TodoWrite", {"todos": [{}, {}, {}]}, "to-do list: 3 items"),
    ("mcp__sutra__report_progress", {"summary": "half done"}, 'report_progress {"summary": "half done"}'),
    ("mcp__other__thing", {}, "mcp__other__thing"),
])
def test_tool_summaries(name, tool_input, expected):
    assert summarize_tool(name, tool_input, CWD) == expected


def test_summaries_are_cut_to_200():
    s = summarize_tool("Bash", {"command": "echo " + "a" * 500})
    assert len(s) == 200 and s.endswith("…")


@pytest.mark.parametrize("command, secret", [
    ('curl -H "Authorization: Bearer abcdef1234567890" https://api.x.com', "abcdef1234567890"),
    ("curl -H 'Authorization: token ghp_aaaaaaaaaaaaaaaaaaaaaaaaaaaa' x", "ghp_aaaaaaaaaaaaaaaaaaaaaaaaaaaa"),
    ("export ANTHROPIC_API_KEY=sk-ant-api03-abcdefghijklmnop", "sk-ant-api03-abcdefghijklmnop"),
    ("git push https://ghp_bbbbbbbbbbbbbbbbbbbbbbbbbbbb@github.com/x/y", "ghp_bbbbbbbbbbbbbbbbbbbbbbbbbbbb"),
    ("mysql --password hunter22 -u root", "hunter22"),
    ("python app.py password=hunter22", "hunter22"),
    ("curl -u admin:s3cretpw https://x", "s3cretpw"),
    ("echo sk-proj-ABCDEFGHIJKLMNOPQRSTUVWX", "sk-proj-ABCDEFGHIJKLMNOPQRSTUVWX"),
])
def test_secrets_are_masked_in_every_step_kind(command, secret):
    assert secret not in summarize_tool("Bash", {"command": command})
    assert "[redacted]" in summarize_tool("Bash", {"command": command})
    b = builder()
    text = b.feed({"type": "assistant", "message": {"content": [{"type": "text", "text": f"Running {command}"}]}})
    result = b.feed({"type": "user", "message": {"content": [
        {"type": "tool_result", "tool_use_id": "t", "content": [{"type": "text", "text": command}]}]}})
    assert secret not in text[0].summary and secret not in result[0].summary


def test_clip_collapses_whitespace():
    assert clip("a\n\n  b\tc") == "a b c"


# ---------------------------------------------------------------- call id
def test_call_scope():
    assert current_call_id() is None
    with call_scope("c-abc"):
        assert current_call_id() == "c-abc"
    assert current_call_id() is None


# ---------------------------------------------------------------- the step store
async def test_store_by_call_and_by_time(tmp_path):
    db = tmp_path / ".sutra" / "sutra.db"
    store = await StepStore.open(db)
    try:
        a = steps_of(STREAM / "tools.jsonl", builder("c-a", start=T0))
        b = steps_of(STREAM / "tools.jsonl", builder("c-b", unit_id="u-x", role=Role.S3, start=T0 + timedelta(hours=1)))
        await store.add(*b, *a)
        got = await store.for_call("p-small", "c-a")
        assert got == a  # round trip, in order
        assert await store.for_call("other-project", "c-a") == []
        window = await store.between("p-small", T0 + timedelta(seconds=2), T0 + timedelta(seconds=5))
        assert [s.index for s in window] == [2, 3, 4]
        assert {s.call_id for s in await store.between("p-small", T0 + timedelta(minutes=30))} == {"c-b"}
        assert {s.call_id for s in await store.between("p-small", unit_id="u-x")} == {"c-b"}
        assert len(await store.between("p-small", limit=3)) == 3
        await store.add(a[0])  # the same step again replaces, never duplicates
        assert len(await store.for_call("p-small", "c-a")) == len(a)
    finally:
        await store.close()
    con = sqlite3.connect(db)
    idx = {r[0]: r[1] for r in con.execute("SELECT name, sql FROM sqlite_master WHERE type = 'index'")}
    con.close()
    assert "(call_id, ts)" in idx["steps_call_ts"]


async def test_steps_share_the_projects_database_with_its_events(tmp_path):
    db = tmp_path / ".sutra" / "sutra.db"
    events = await SqliteEventStore.open(db)
    hub = StoreHub()
    hub.add("p-small", events)
    recorder = StepRecorder.for_event_store(hub)
    seen = []
    recorder.add_listener(seen.append)
    recorder.add_listener(lambda s: 1 / 0)  # a broken listener changes nothing
    try:
        for s in steps_of(STREAM / "tools.jsonl"):
            await recorder(s)
        assert len(await recorder.for_call("p-small", "c-1")) == len(seen) == 10
        assert await recorder.for_call("p-unknown", "c-1") == []  # a project that isn't open keeps nothing
        assert len(await events.read("p-small")) == 0  # steps are not events
    finally:
        await recorder.aclose()
        await events.close()


async def test_in_memory_store_streams_but_keeps_nothing():
    recorder = StepRecorder.for_event_store(InMemoryEventStore())
    seen = []
    recorder.add_listener(seen.append)
    await recorder(steps_of(STREAM / "tools.jsonl")[0])
    assert len(seen) == 1 and await recorder.for_call("p-small", "c-1") == []


def test_stream_message_carries_a_step():
    step = steps_of(STREAM / "tools.jsonl")[1]
    frame = StreamMessage(kind="agent_step", agent_step=step)
    back = StreamMessage.model_validate_json(frame.model_dump_json())
    assert back.kind == "agent_step" and back.agent_step == step and back.event is None


# ---------------------------------------------------------------- the runner
@pytest.fixture
def make_runner(tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_CLAUDE_LOG", str(tmp_path / "calls.jsonl"))
    made = []

    def make(store=None, **kw):
        r = ClaudeCodeRunner(store or InMemoryEventStore(), claude_command=[sys.executable, FAKE],
                             state_dir=tmp_path / "state", **kw)
        made.append(r)
        return r

    yield make


def test_args_ask_for_stream_json_with_verbose(make_runner, tmp_path):
    r = make_runner()
    spec = make_spec(cwd=str(tmp_path))
    args = r.build_args(spec, AgentTurn(prompt="p"), resume=False, files=r._write_session_files(spec))
    i = args.index("--output-format")
    assert args[i + 1] == "stream-json" and "--verbose" in args


@pytest.mark.parametrize("path", FIXTURES, ids=lambda p: p.name)
async def test_result_is_identical_to_the_json_output_format(make_runner, tmp_path, monkeypatch, path):
    """The same run read as stream-json gives the AgentResult that `--output-format json` (its result line
    alone) gave before: cost, turns, session, errors, rate limits."""
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "replay")
    monkeypatch.setenv("FAKE_CLAUDE_REPLAY", str(path))
    r = make_runner()
    spec = make_spec(cwd=str(tmp_path))
    try:
        got = await r.run_turn(spec, AgentTurn(prompt="p"), resume=False)
    finally:
        await r.aclose()
    text = path.read_text(encoding="utf-8")
    raw = extract_result_json(text)
    as_json = json.dumps(raw)  # what --output-format json printed: the result object alone
    expected = parse_cli_output(as_json, "", 1 if raw.get("is_error") else 0, session_id=spec.session_id)
    only_in_the_stream = {"context_tokens", "context_window"}
    assert got.model_dump(exclude=only_in_the_stream) == expected.model_dump(exclude=only_in_the_stream)
    if path.name == "rate_limit.jsonl":
        assert got.error_kind is RunErrorKind.RATE_LIMIT and got.retry_after_seconds == 45
    if path.name == "budget.jsonl":
        assert got.error_kind is RunErrorKind.BUDGET and got.cost_usd == pytest.approx(0.0009665)
    if path.name == "badmodel.jsonl":
        assert got.error_kind is RunErrorKind.API
    if not got.ok:  # the raw output of a failed call is still saved, now as NDJSON
        saved = json.loads(next((r.session_dir(spec) / "errors").glob("*.json")).read_text(encoding="utf-8"))
        assert saved["stdout"].count("\n") >= 2 and '"type": "result"' in saved["stdout"]


async def test_steps_reach_the_sink_while_the_call_runs(make_runner, tmp_path, monkeypatch):
    go = tmp_path / "go"
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "live")
    monkeypatch.setenv("FAKE_CLAUDE_GO", str(go))
    seen: list[AgentStep] = []
    arrived = asyncio.Event()

    async def sink(step):
        seen.append(step)
        arrived.set()

    r = make_runner(step_sink=sink)
    spec = make_spec(cwd=str(tmp_path))
    try:
        with call_scope("c-live"):
            task = asyncio.create_task(r.run_turn(spec, AgentTurn(prompt="p"), resume=False))
        await asyncio.wait_for(arrived.wait(), 20)
        assert not task.done()  # the CLI is still running: the step came live
        assert [(s.kind, s.tool, s.summary, s.call_id) for s in seen] == [("tool", "Bash", "npm test", "c-live")]
        go.write_text("go")
        result = await asyncio.wait_for(task, 20)
    finally:
        await r.aclose()
    assert result.ok and result.text == "done" and result.cost_usd == 0.002
    assert [(s.index, s.kind, s.ok, s.summary) for s in seen][1] == (1, "result", True, "3 passed")
    assert all(s.unit_id == spec.unit_id and s.role is spec.role for s in seen)


async def test_runner_keeps_steps_in_the_projects_database(make_runner, tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "replay")
    monkeypatch.setenv("FAKE_CLAUDE_REPLAY", str(STREAM / "tools.jsonl"))
    events = await SqliteEventStore.open(tmp_path / "ws" / ".sutra" / "sutra.db")
    r = make_runner(store=events)
    try:
        with call_scope("c-db"):
            result = await r.run_turn(make_spec(cwd=str(tmp_path)), AgentTurn(prompt="p"), resume=False)
        stored = await r.steps.for_call("p-small", "c-db")
    finally:
        await r.aclose()
        await events.close()
    assert result.ok
    assert [s.kind for s in stored] == ["text", "tool", "result", "tool", "tool", "result", "result", "tool",
                                        "result", "text"]


async def test_a_failing_sink_never_fails_the_call(make_runner, tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "replay")
    monkeypatch.setenv("FAKE_CLAUDE_REPLAY", str(STREAM / "tools.jsonl"))

    async def broken(step):
        raise RuntimeError("disk full")

    r = make_runner(step_sink=broken)
    try:
        result = await r.run_turn(make_spec(cwd=str(tmp_path)), AgentTurn(prompt="p"), resume=False)
    finally:
        await r.aclose()
    assert result.ok and result.cost_usd == pytest.approx(0.00297127)


async def test_a_huge_line_is_read_whole(make_runner, tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "huge_line")
    seen = []

    async def sink(step):
        seen.append(step)

    r = make_runner(step_sink=sink)
    try:
        result = await r.run_turn(make_spec(cwd=str(tmp_path)), AgentTurn(prompt="p"), resume=False)
    finally:
        await r.aclose()
    assert result.ok and [s.summary for s in seen] == ["first line"]


async def test_without_a_call_scope_steps_still_share_one_call_id(make_runner, tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "replay")
    monkeypatch.setenv("FAKE_CLAUDE_REPLAY", str(STREAM / "tools.jsonl"))
    seen = []

    async def sink(step):
        seen.append(step)

    r = make_runner(step_sink=sink)
    try:
        await r.run_turn(make_spec(cwd=str(tmp_path)), AgentTurn(prompt="p"), resume=False)
    finally:
        await r.aclose()
    assert len({s.call_id for s in seen}) == 1 and seen[0].call_id.startswith("x-")


# ---------------------------------------------------------------- classification without a result line
def test_informational_stream_lines_are_not_a_rate_limit():
    out = ('{"type":"system","subtype":"init","session_id":"s"}\n'
           '{"type":"rate_limit_event","rate_limit_info":{"status":"allowed","rateLimitType":"seven_day"}}\n'
           '{"type":"assistant","message":{"content":[{"type":"tool_use","id":"t","name":"Bash",'
           '"input":{"command":"curl -H \'Authorization: x\' https://x"}}]}}\n')
    r = parse_cli_output(out, "", 1)
    assert not r.ok and r.error_kind is RunErrorKind.CRASH


def test_an_assistant_error_without_a_result_line_is_classified():
    out = ('{"type":"rate_limit_event","rate_limit_info":{"status":"rejected"}}\n'
           '{"type":"assistant","error":"rate_limit","message":{"content":[{"type":"text",'
           '"text":"API Error: 429 Too Many Requests. Try again in 30 seconds."}]}}\n')
    r = parse_cli_output(out, "", 1)
    assert r.error_kind is RunErrorKind.RATE_LIMIT and r.retry_after_seconds == 30
