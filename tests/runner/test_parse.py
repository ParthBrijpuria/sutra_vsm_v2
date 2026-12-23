import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from sutra.core.protocols import RunErrorKind
from sutra.runner.parse import (
    DEFAULT_RATE_LIMIT_BACKOFF_S,
    classify_error,
    context_facts,
    extract_result_json,
    parse_cli_output,
    parse_init_line,
)

RECORDED = Path(__file__).resolve().parents[2] / "fixtures" / "fake_cli" / "recorded"
ALL_RECORDED = sorted(RECORDED.glob("*.json"))


@pytest.mark.parametrize("path", ALL_RECORDED, ids=lambda p: p.name)
def test_every_recorded_file_parses(path):
    text = path.read_text(encoding="utf-8")
    raw = json.loads(text)
    r = parse_cli_output(text, exit_code=1 if raw["is_error"] else 0)
    assert r.session_id == raw["session_id"]
    assert r.cost_usd == pytest.approx(raw["total_cost_usd"])
    assert r.turns == raw["num_turns"]
    assert r.ok is (not raw["is_error"])


def test_recorded_set_is_complete():
    assert {p.name for p in ALL_RECORDED} >= {
        "success.json", "structured_output.json", "permission_denial.json", "api_error_404.json"
    }


def test_success():
    r = parse_cli_output((RECORDED / "success.json").read_text(encoding="utf-8"))
    assert r.ok and r.text == "OK" and r.error_kind is None and r.duration_ms == 1115


def test_structured_output():
    r = parse_cli_output((RECORDED / "structured_output.json").read_text(encoding="utf-8"))
    assert r.ok and r.structured["verdict"] == "counter"


def test_permission_denial():
    r = parse_cli_output((RECORDED / "permission_denial.json").read_text(encoding="utf-8"))
    assert r.ok
    assert len(r.permission_denials) == 1 and r.permission_denials[0]["tool_name"] == "Write"


def test_api_error_is_error_beats_subtype():
    r = parse_cli_output((RECORDED / "api_error_404.json").read_text(encoding="utf-8"), exit_code=1)
    assert not r.ok
    assert r.error_kind is RunErrorKind.API
    assert "not-a-real-model" in r.error
    assert r.retry_after_seconds is None


def test_stdin_warning_prefix_is_skipped():
    body = (RECORDED / "success.json").read_text(encoding="utf-8")
    out = "Warning: no stdin data received in 3s, proceeding without it. {weird}\n" + body
    assert parse_cli_output(out).text == "OK"


def test_stream_json_takes_result_line():
    init = {"type": "system", "subtype": "init", "mcp_servers": [{"name": "sutra", "status": "connected"}]}
    asst = {"type": "assistant", "message": {"content": [{"type": "text", "text": "hi"}]}}
    res = json.loads((RECORDED / "success.json").read_text(encoding="utf-8"))
    out = "\n".join(json.dumps(o) for o in (init, asst, res))
    assert extract_result_json(out)["result"] == "OK"


def test_garbage_is_a_crash():
    r = parse_cli_output("", stderr="node: segfault", exit_code=3, session_id="s1")
    assert not r.ok and r.error_kind is RunErrorKind.CRASH and r.session_id == "s1"
    assert "segfault" in r.error


def test_rate_limit_in_stderr_without_json():
    r = parse_cli_output("", stderr="API Error: 429 rate limit exceeded", exit_code=1)
    assert r.error_kind is RunErrorKind.RATE_LIMIT
    assert r.retry_after_seconds == DEFAULT_RATE_LIMIT_BACKOFF_S


NOW = datetime(2026, 12, 16, 12, 0, 0, tzinfo=timezone.utc)


@pytest.mark.parametrize(
    "raw,stderr,kind,retry",
    [
        ({"is_error": True, "api_error_status": 429, "result": "x"}, "", RunErrorKind.RATE_LIMIT, 60),
        ({"is_error": True, "api_error_status": 529, "result": "Overloaded"}, "", RunErrorKind.RATE_LIMIT, 30),
        ({"is_error": True, "result": "Usage limit reached. Resets at 2026-12-16T14:00:00Z"}, "", RunErrorKind.RATE_LIMIT, 7200),
        ({"is_error": True, "result": "Rate limited, try again in 5 minutes"}, "", RunErrorKind.RATE_LIMIT, 300),
        ({"is_error": True, "result": "Claude AI usage limit reached|1797436800"}, "", RunErrorKind.RATE_LIMIT, None),
        ({"is_error": True, "api_error_status": 401, "result": "x"}, "", RunErrorKind.AUTH, None),
        ({"is_error": True, "result": "Not logged in · Please run /login"}, "", RunErrorKind.AUTH, None),
        ({"is_error": True, "subtype": "error_max_budget_usd", "result": ""}, "", RunErrorKind.BUDGET, None),
        ({"is_error": True, "api_error_status": 500, "result": "boom"}, "", RunErrorKind.API, None),
        ({"is_error": True, "result": "something odd"}, "", RunErrorKind.CRASH, None),
    ],
)
def test_classify_error(raw, stderr, kind, retry):
    got_kind, got_retry = classify_error(raw, stderr, 1, now=NOW)
    assert got_kind is kind
    if retry is not None:
        assert got_retry == retry
    if kind is RunErrorKind.RATE_LIMIT:
        assert got_retry and got_retry > 0


def test_parse_init_line():
    line = json.dumps({
        "type": "system", "subtype": "init",
        "mcp_servers": [{"name": "claude.ai Gmail", "status": "connected"}, {"name": "sutra", "status": "connected"}],
    })
    assert parse_init_line(line) == ["claude.ai Gmail", "sutra"]
    assert parse_init_line('{"type":"assistant"}') is None
    assert parse_init_line("Warning: blah") is None


# Real shape captured 2026-12-16 (CLI 2.1.346) with an empty CLAUDE_CONFIG_DIR, trimmed.
NOT_LOGGED_IN = {"type": "result", "subtype": "success", "is_error": True, "api_error_status": None,
                 "api_error": "no_credential", "terminal_reason": "api_error", "num_turns": 1, "total_cost_usd": 0,
                 "session_id": "a20c8434-0637-4e2a-975c-3357b4ab1a6d", "result": "Not logged in \u00b7 Please run /login"}


def test_real_not_logged_in_shape_is_auth():
    r = parse_cli_output(json.dumps(NOT_LOGGED_IN), exit_code=1)
    assert not r.ok and r.error_kind is RunErrorKind.AUTH and r.retry_after_seconds is None
    # Even without the text, the api_error field alone decides.
    assert classify_error({**NOT_LOGGED_IN, "result": ""}, "", 1)[0] is RunErrorKind.AUTH


@pytest.mark.parametrize("stderr", [
    "No conversation found with session ID: 11111111-2222-4333-8444-555555555555",  # real, stdout empty
    "Error: Session ID 7d4fc570-e5d8-48d4-b0c0-3a996785c30b is already in use.",   # real (on stdout)
])
def test_real_session_errors_are_crashes(stderr):
    r = parse_cli_output("", stderr=stderr, exit_code=1)
    assert not r.ok and r.error_kind is RunErrorKind.CRASH and stderr in r.error


def test_large_output_parses():
    big = "x{y}" * 1_500_000  # ~6 MB of text with braces inside the result
    body = json.dumps({"type": "result", "is_error": False, "result": big, "session_id": "s",
                       "total_cost_usd": 0.1, "num_turns": 3})
    r = parse_cli_output("Warning: something {odd}\n" + body)
    assert r.ok and len(r.text) == len(big)


def test_context_is_the_largest_request_of_the_call_itself():
    text = (Path(__file__).parent / "fixtures" / "stream" / "tools.jsonl").read_text(encoding="utf-8")
    assert context_facts(text) == {"context_tokens": 2 + 9976 + 273, "context_window": 1_000_000}

    def says(tokens, **kw):
        return json.dumps({"type": "assistant", "message": {"model": "big", "usage": {"input_tokens": tokens}}, **kw})
    result = json.dumps({"type": "result", "usage": {}, "modelUsage": {
        "small": {"contextWindow": 200}, "big[1m]": {"contextWindow": 1000, "canonicalModel": "big"}}})
    # The agent compacted (its last request is smaller), and a subagent's context is not the agent's.
    log = [says(500), says(90), says(900, parent_tool_use_id="toolu_1"), result]
    assert context_facts("\n".join(log)) == {"context_tokens": 500, "context_window": 1000}
    assert context_facts(log[0] + "\n" + log[1][:-20]) == {"context_tokens": 500, "context_window": None}
    assert context_facts("") == {"context_tokens": None, "context_window": None}
