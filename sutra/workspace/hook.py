"""PreToolUse sandbox hook (Q22), run by the Claude CLI before each file or shell tool call.

    python -m sutra.workspace.hook --config <session dir>/hook.json

Reads the hook payload on stdin. Exit code 2 blocks the call, and stderr is shown to the
model (docs/cli-facts.md). Every block is reported to the engine as a
`policy_violation_blocked` event through the relay; if the relay can't be reached the
block still happens and is appended to `<session dir>/violations.log`.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from sutra.workspace.sandbox import SCRATCH_DIR, Sandbox

BLOCK_EXIT = 2


def run(payload: dict, cfg: dict, log_path: Path | None = None) -> tuple[int, str]:
    """Returns (exit code, stderr message). Pure apart from the violation report."""
    tool = str(payload.get("tool_name") or "")
    tool_input = payload.get("tool_input") or {}
    root = cfg["root"]
    cwd = payload.get("cwd") or root
    sandbox = Sandbox(root, tuple(cfg.get("write_roots") or ()))
    reason = sandbox.check_tool_call(tool, tool_input, cwd)
    if reason is None:
        return 0, ""
    message = (f"Blocked by Sutra: {reason}. You may read and run files anywhere except .sutra/ and credential "
               f"folders, but write only inside your own folder (and the interface folders you provide). Put "
               f"temporary files in {SCRATCH_DIR}/ inside your folder.")
    detail = f"{tool}: {reason}"
    reported = False
    relay = cfg.get("relay")
    if relay:
        try:
            from sutra.mcp.relay import relay_request_sync

            reply = relay_request_sync(relay["host"], int(relay["port"]), relay["token"], "violation",
                                       {"tool_name": tool, "detail": detail})
            reported = bool(reply.get("ok"))
        except OSError:
            reported = False
    if not reported and log_path is not None:
        with log_path.open("a", encoding="utf-8") as f:
            f.write(json.dumps({"tool_name": tool, "detail": detail}) + "\n")
    return BLOCK_EXIT, message


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="sutra-hook")
    parser.add_argument("--config", required=True)
    ns = parser.parse_args(argv)
    cfg_path = Path(ns.config)
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    try:
        payload = json.loads(sys.stdin.buffer.read().decode("utf-8") or "{}")
    except (json.JSONDecodeError, UnicodeDecodeError):
        print("Blocked by Sutra: unreadable hook input", file=sys.stderr)
        return BLOCK_EXIT
    code, message = run(payload, cfg, cfg_path.parent / "violations.log")
    if message:
        print(message, file=sys.stderr)
    return code


if __name__ == "__main__":
    sys.exit(main())
