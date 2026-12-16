import json
import os

import pytest

from sutra.workspace import hook
from sutra.workspace.sandbox import check_command, check_tool_call


@pytest.fixture
def ws(tmp_path):
    root = tmp_path / "ws"
    (root / "units" / "a").mkdir(parents=True)
    (root / ".sutra").mkdir()
    return str(root)


@pytest.mark.parametrize("tool,inp,blocked", [
    ("Write", {"file_path": "units/a/x.md"}, False),
    ("Write", {"file_path": "../outside.txt"}, True),
    ("Read", {"file_path": ".sutra/sutra.db"}, True),
    ("Edit", {"file_path": "units/../../x"}, True),
    ("Glob", {"pattern": "**/*.py"}, False),
    ("Glob", {"pattern": "*", "path": "/"}, True),
    ("Grep", {"pattern": "x", "path": "units"}, False),
    ("NotebookEdit", {"notebook_path": "units/a/n.ipynb"}, False),
    ("WebFetch", {"url": "https://example.com"}, False),
    ("mcp__sutra__report_progress", {"text": "x"}, False),
])
def test_file_tools(ws, tool, inp, blocked):
    assert (check_tool_call(tool, inp, ws) is not None) is blocked


def test_absolute_paths(ws, tmp_path):
    assert check_tool_call("Write", {"file_path": os.path.join(ws, "output", "r.md")}, ws) is None
    assert check_tool_call("Write", {"file_path": str(tmp_path / "evil.txt")}, ws) is not None
    # A sibling folder sharing the prefix is outside.
    assert check_tool_call("Write", {"file_path": ws + "2/x"}, ws) is not None


@pytest.mark.parametrize("cmd,blocked", [
    ("python -m pytest -q", False),
    ("ls units/a && cat units/a/x.md", False),
    ("echo hi > /dev/null", False),
    ("npm install && npm run build", False),
    ("cat ../secret.txt", True),
    ("cd .. && ls", True),
    ("type C:\\Windows\\System32\\drivers\\etc\\hosts", True),
    ("cat ~/.ssh/id_rsa", True),
    ("Get-Content $env:USERPROFILE\\notes.txt", True),
    ("rm -rf .sutra", True),
    ("cat \\\\server\\share\\x", True),
])
def test_commands(ws, cmd, blocked):
    assert (check_command(cmd, ws) is not None) is blocked, check_command(cmd, ws)


def test_command_with_absolute_path_inside_is_fine(ws):
    inside = os.path.join(ws, "units", "a", "x.py").replace("\\", "/")
    assert check_command(f"python {inside}", ws) is None


def test_bash_tool_uses_cwd(ws):
    sub = os.path.join(ws, "units", "a")
    assert check_tool_call("Bash", {"command": "cat ../b/x"}, ws, cwd=sub) is None
    assert check_tool_call("Bash", {"command": "cat ../../../x"}, ws, cwd=sub) is not None


def test_hook_blocks_and_logs_when_relay_is_down(ws, tmp_path):
    log = tmp_path / "violations.log"
    cfg = {"root": ws, "relay": {"host": "127.0.0.1", "port": 1, "token": "t"}}
    code, msg = hook.run({"tool_name": "Write", "tool_input": {"file_path": "../x"}, "cwd": ws}, cfg, log)
    assert code == 2 and "Blocked by Sutra" in msg
    assert json.loads(log.read_text())["tool_name"] == "Write"
    code, msg = hook.run({"tool_name": "Write", "tool_input": {"file_path": "ok.txt"}, "cwd": ws}, cfg, log)
    assert (code, msg) == (0, "")
