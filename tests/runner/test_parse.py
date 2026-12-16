import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from sutra.core.protocols import RunErrorKind
from sutra.runner.parse import (
    DEFAULT_RATE_LIMIT_BACKOFF_S,
    classify_error,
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
        ({"is_error": True, "api_error_status": 529, "result": "Overloaded"}, "", RunErrorKind.RATE_LIMIT, 60),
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
