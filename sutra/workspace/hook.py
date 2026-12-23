"""PreToolUse sandbox hook (Q22), run by the Claude CLI before each file or shell tool call.

    python <package>/sutra/workspace/hook.py --config <session dir>/hook.json

Reads the hook payload on stdin. Exit code 2 blocks the call, and stderr is shown to the
model (docs/cli-facts.md). Every block is reported to the engine as a
`policy_violation_blocked` event through the relay; if the relay can't be reached the
block still happens and is appended to `<session dir>/violations.log`.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

if __name__ == "__main__":  # run by path, so the agent's environment needs no PYTHONPATH
    sys.path[0] = str(Path(__file__).resolve().parents[2])

from sutra.workspace.sandbox import SCRATCH_DIR, Sandbox

BLOCK_EXIT = 2
DETAIL_SUBJECT_CHARS = 200
REDACTED = "[redacted]"

# Secrets that may appear in a blocked command, replaced before it is stored in an event.
_SECRET_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    # header values: Authorization, Cookie, X-Api-Key, ...-Token, ...-Secret
    (re.compile(r"((?:authorization|proxy-authorization|cookie|set-cookie|x-[\w-]*(?:key|token|secret)|[\w-]*api-key)"
                r"\s*:\s*)[^\"'\r\n]+", re.I), r"\1" + REDACTED),
    (re.compile(r"\b(bearer|basic|token)\s+[A-Za-z0-9._~+/=-]{8,}", re.I), r"\1 " + REDACTED),
    # key=value and --key value for secret-sounding names
    (re.compile(r"((?:password|passwd|pass(?!thru)|pwd|secret|token|api[_-]?key|apikey|access[_-]?key|client[_-]?secret|"
                r"auth|credentials?|private[_-]?key)[\w-]*\s*[=:]\s*)(\"[^\"]*\"|'[^']*'|[^\s;&|]+)", re.I),
     r"\1" + REDACTED),
    (re.compile(r"(--?(?:password|passwd|pass(?!thru)|token|secret|api-key|apikey|auth|access-key|client-secret)[\w-]*\s+)"
                r"(\"[^\"]*\"|'[^']*'|[^\s;&|]+)", re.I), r"\1" + REDACTED),
    (re.compile(r"(-u\s+[^\s:]+:)([^\s]+)"), r"\1" + REDACTED),  # curl -u user:password
    # credentials in URLs: scheme://user:password@host
    (re.compile(r"(\b[a-z][a-z0-9+.-]*://[^/\s:@]+:)[^@\s/]+@", re.I), r"\1" + REDACTED + "@"),
    # well-known token shapes
    (re.compile(r"\b(?:sk-ant-[\w-]{10,}|sk-[A-Za-z0-9_-]{20,}|gh[pousr]_[A-Za-z0-9]{20,}|github_pat_\w{20,}|"
                r"xox[abprs]-[\w-]{10,}|AKIA[0-9A-Z]{16}|AIza[\w-]{30,}|glpat-[\w-]{20,}|npm_[A-Za-z0-9]{30,}|"
                r"eyJ[\w-]{10,}\.[\w-]{10,}\.[\w-]{10,})"), REDACTED),
]


def redact(text: str) -> str:
    """The text with anything that looks like a secret replaced by [redacted]."""
    for pattern, repl in _SECRET_PATTERNS:
        text = pattern.sub(repl, text)
    return text


def violation_detail(tool: str, tool_input: dict, reason: str) -> str:
    """`<tool>: <reason> — `<command or path>`` for the policy_violation_blocked event, so Engine can tell
    a destructive or outbound action (sutra.orchestrator.signals.dangerous). Secrets are redacted, then the
    subject is put on one line and cut to about 200 characters."""
    subject = ""
    for key in ("command", "file_path", "notebook_path", "path"):
        value = tool_input.get(key)
        if isinstance(value, str) and value.strip():
            subject = value
            break
    if not subject:
        return f"{tool}: {reason}"
    subject = " ".join(redact(subject).split()).replace("`", "'")
    if len(subject) > DETAIL_SUBJECT_CHARS:
        subject = subject[: DETAIL_SUBJECT_CHARS - 1].rstrip() + "…"
    return f"{tool}: {reason} — `{subject}`"


class _Processes:
    """`CallProcesses`, imported only when a command stops a program: the hook runs before every tool call."""

    def __init__(self, job: str) -> None:
        self.job = job

    def __getattr__(self, name: str):
        from sutra.runner.procs import CallProcesses

        return getattr(CallProcesses(self.job), name)


def run(payload: dict, cfg: dict, log_path: Path | None = None) -> tuple[int, str]:
    """Returns (exit code, stderr message). Pure apart from the violation report."""
    tool = str(payload.get("tool_name") or "")
    tool_input = payload.get("tool_input") or {}
    root = cfg["root"]
    cwd = payload.get("cwd") or root
    sandbox = Sandbox(root, tuple(cfg.get("write_roots") or ()), processes=_Processes(cfg["job"]) if cfg.get("job") else None)
    reason = sandbox.check_tool_call(tool, tool_input, cwd)
    if reason is None:
        return 0, ""
    message = (f"Blocked by Sutra: {reason}. You may read and run files anywhere except .sutra/ and credential "
               f"folders, but write only inside your own folder (and the interface folders you provide). Put "
               f"temporary files in {SCRATCH_DIR}/ inside your folder.")
    detail = violation_detail(tool, tool_input if isinstance(tool_input, dict) else {}, reason)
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
