"""Transcript normalisation: raw CLI transcript JSONL -> readable feed items (docs/vsm-view.md, Role panel)."""

import json
from datetime import datetime, timezone
from pathlib import Path

from sutra.runner.claude import claude_projects_dir
from sutra.runner.transcript import normalize_transcript, read_transcript

STREAM = Path(__file__).with_name("fixtures") / "stream"


def line(**kw):
    return json.dumps(kw)


# The shapes of a real session transcript (CLI 2.1.349), cut down.
TRANSCRIPT = [
    line(type="custom-title", customTitle="x", sessionId="s"),
    line(type="queue-operation", operation="enqueue", timestamp="2026-12-17T10:00:00.000Z", content="the prompt"),
    line(type="user", timestamp="2026-12-17T10:00:00.100Z", isSidechain=False,
         message={"role": "user", "content": "Build the about page. Token: ghp_aaaaaaaaaaaaaaaaaaaaaaaaaaaa"}),
    line(type="user", timestamp="2026-12-17T10:00:00.150Z", isMeta=True, message={"role": "user", "content": "<meta>"}),
    line(type="attachment", timestamp="2026-12-17T10:00:00.200Z", attachment={"type": "environment"}),
    line(type="assistant", timestamp="2026-12-17T10:00:01.000Z", isSidechain=False,
         message={"role": "assistant", "content": [{"type": "thinking", "thinking": "hmm"},
                                                   {"type": "text", "text": "I'll write the page.\nThen test it."}]}),
    line(type="api-request-blob", message={"role": "assistant", "content": [{"type": "text", "text": "dup"}]}),
    line(type="assistant", timestamp="2026-12-17T10:00:02.000Z",
         message={"role": "assistant", "content": [
             {"type": "tool_use", "id": "t1", "name": "Write",
              "input": {"file_path": "C:/ws/units/root/output/about.html", "content": "<h1>About</h1>"}},
             {"type": "tool_use", "id": "t2", "name": "Bash", "input": {"command": "npm test"}}]}),
    line(type="user", timestamp="2026-12-17T10:00:03.000Z", message={"role": "user", "content": [
        {"type": "tool_result", "tool_use_id": "t2", "content": "Exit code 1\n1 failed", "is_error": True}]}),
    line(type="user", timestamp="2026-12-17T10:00:03.500Z", message={"role": "user", "content": [
        {"type": "tool_result", "tool_use_id": "t1", "content": [{"type": "text", "text": "File created"}]}]}),
    line(type="assistant", timestamp="2026-12-17T10:00:04.000Z", isSidechain=True,
         message={"role": "assistant", "content": [{"type": "text", "text": "sub-agent chatter"}]}),
    line(type="system", subtype="stop_hook_summary", timestamp="2026-12-17T10:00:05.000Z", hookCount=1),
    line(type="system", subtype="api_error", timestamp="2026-12-17T10:00:05.500Z", content="API Error: overloaded"),
    line(type="assistant", timestamp="2026-12-17T10:00:06.000Z", error="rate_limit",
         message={"role": "assistant", "content": [{"type": "text", "text": "API Error: 429"}]}),
    line(type="cost-state", totalCostUSD=0.1),
    "not json at all",
]


def test_conversation_kept_bookkeeping_dropped_tools_folded():
    items = normalize_transcript(TRANSCRIPT, cwd="C:/ws/units/root")
    assert [(i["role"], i["kind"], i.get("tool"), i.get("ok"), i["text"]) for i in items] == [
        ("user", "text", None, None, "Build the about page. Token: [redacted]"),
        ("assistant", "text", None, None, "I'll write the page.\nThen test it."),
        ("assistant", "tool", "Write", True, "write output/about.html"),
        ("assistant", "tool", "Bash", False, "npm test"),
        ("system", "text", None, None, "API Error: overloaded"),
        ("system", "text", None, None, "API Error: 429"),
    ]
    assert items[3]["detail"] == "Exit code 1\n1 failed" and items[2]["detail"] == "File created"
    assert items[0]["ts"] == "2026-12-17T10:00:00.100Z"
    assert all(i["text"] for i in items)  # no empty rows (the old Transcript tab's bug)


def test_sidechains_on_request():
    items = normalize_transcript(TRANSCRIPT, include_sidechains=True)
    assert any(i["text"] == "sub-agent chatter" for i in items)


def test_a_calls_window():
    items = normalize_transcript(TRANSCRIPT, since=datetime(2026, 12, 17, 10, 0, 1, tzinfo=timezone.utc),
                                 until=datetime(2026, 12, 17, 10, 0, 3, 200_000, tzinfo=timezone.utc))
    assert [i["text"] for i in items] == ["I'll write the page.\nThen test it.", "write C:/ws/units/root/output/about.html",
                                          "npm test"]
    assert "ok" not in items[1] and items[2]["ok"] is False  # t1's result is after the window


def test_a_result_whose_call_is_outside_the_window_still_shows():
    items = normalize_transcript(TRANSCRIPT, since=datetime(2026, 12, 17, 10, 0, 3, tzinfo=timezone.utc),
                                 until=datetime(2026, 12, 17, 10, 0, 3, 600_000, tzinfo=timezone.utc))
    assert [(i["kind"], i["ok"], i["detail"]) for i in items] == [("tool", False, "Exit code 1\n1 failed"),
                                                                    ("tool", True, "File created")]


def test_long_results_are_cut():
    lines = [line(type="assistant", message={"content": [{"type": "tool_use", "id": "t", "name": "Read",
                                                          "input": {"file_path": "a"}}]}),
             line(type="user", message={"content": [{"type": "tool_result", "tool_use_id": "t", "content": "y" * 9000}]})]
    item = normalize_transcript(lines)[0]
    assert len(item["detail"]) == 4001 and item["detail"].endswith("…")


def test_stream_json_output_normalises_too():
    items = read_transcript(STREAM / "tools.jsonl", cwd="C:/work/rec")
    tools = [(i["tool"], i["ok"], i["text"]) for i in items if i["kind"] == "tool"]
    assert tools == [("Read", True, "read a.txt"), ("Bash", False, "echo hi && cat missing_file.txt"),
                     ("Grep", True, "search 'hello' in ."), ("Write", True, "write b.txt")]
    assert read_transcript(STREAM / "missing.jsonl") == []


def test_projects_dir_honours_claude_config_dir(monkeypatch, tmp_path):
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "cfg"))
    assert claude_projects_dir() == tmp_path / "cfg" / "projects"
    monkeypatch.delenv("CLAUDE_CONFIG_DIR")
    assert claude_projects_dir() == Path.home() / ".claude" / "projects"
