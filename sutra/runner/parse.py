"""Parse Claude Code CLI output into `AgentResult` (docs/cli-facts.md).

Every fact about the CLI's output shape that Sutra relies on lives here, and the
rate-limit / error classification lives in exactly one function: `classify_error`.
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from typing import Any

from sutra.core.protocols import AgentResult, RunErrorKind

DEFAULT_RATE_LIMIT_BACKOFF_S = 60
OVERLOAD_BACKOFF_S = 30


class CliOutputError(ValueError):
    """No result object could be found in the CLI's stdout."""


def _iter_json_objects(text: str):
    """Yield every top-level JSON object found in `text`, tolerating junk around them."""
    decoder = json.JSONDecoder()
    i = text.find("{")
    while i != -1:
        try:
            obj, end = decoder.raw_decode(text, i)
        except json.JSONDecodeError:
            i = text.find("{", i + 1)
            continue
        if isinstance(obj, dict):
            yield obj
        i = text.find("{", end)


def extract_result_json(stdout: str) -> dict[str, Any]:
    """Find the CLI's result object in stdout.

    Handles `--output-format json` (one object, possibly preceded by a warning such as
    "no stdin data received") and `stream-json` NDJSON (the last `type == "result"` line).

    A background command that ends after the agent's answer starts another round in the same process, with its
    own result line. Cost is a running total, so the last line has it all; turns and duration are per round,
    so they are added up.
    """
    objects = list(_iter_json_objects(stdout or ""))
    if not objects:
        raise CliOutputError("no JSON object in CLI output")
    results = [o for o in objects if o.get("type") == "result"]
    if len(results) > 1:
        return {**results[-1], **{k: sum(int(r.get(k) or 0) for r in results) for k in ("num_turns", "duration_ms")}}
    if results:
        return results[0]
    # Older/other shapes: a lone object that looks like a result.
    for o in reversed(objects):
        if "is_error" in o or ("session_id" in o and "result" in o):
            return o
    raise CliOutputError("no result object in CLI output")


_RESET_PATTERNS = [
    # "resets at 2026-12-16T14:00:00Z" / "reset at ..."
    re.compile(r"reset(?:s)?\s+(?:at\s+)?(\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2})?(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?)", re.I),
    # "try again in 30 seconds" / "retry after 2 minutes"
    re.compile(r"(?:in|after)\s+(\d+)\s*(seconds?|secs?|s|minutes?|mins?|m|hours?|hrs?|h)\b", re.I),
    # unix epoch seconds after a pipe: "Claude AI usage limit reached|1734357600"
    re.compile(r"\|(\d{10})\b"),
]


def _parse_retry_after(text: str, now: datetime | None = None) -> int | None:
    now = now or datetime.now(timezone.utc)
    m = _RESET_PATTERNS[0].search(text)
    if m:
        raw = m.group(1).replace(" ", "T").replace("Z", "+00:00")
        try:
            at = datetime.fromisoformat(raw)
            if at.tzinfo is None:
                at = at.replace(tzinfo=timezone.utc)
            return max(1, int((at - now).total_seconds()))
        except ValueError:
            pass
    m = _RESET_PATTERNS[1].search(text)
    if m:
        n, unit = int(m.group(1)), m.group(2).lower()
        mult = 3600 if unit.startswith("h") else 60 if unit.startswith("m") else 1
        return max(1, n * mult)
    m = _RESET_PATTERNS[2].search(text)
    if m:
        at = datetime.fromtimestamp(int(m.group(1)), timezone.utc)
        return max(1, int((at - now).total_seconds()))
    return None


_RATE_TEXT = re.compile(r"rate[ _-]?limit|usage[ _-]?limit|too many requests", re.I)
_OVERLOAD_TEXT = re.compile(r"overloaded", re.I)
_AUTH_API_ERRORS = {"no_credential", "invalid_credential", "authentication_error", "permission_error"}
_AUTH_TEXT = re.compile(
    r"not logged in|please run /login|invalid api key|authentication|unauthori[sz]ed|oauth token|credential",
    re.I,
)
_BUDGET_TEXT = re.compile(r"max[ _-]?budget|budget exceeded|exceeded .*budget", re.I)


def classify_error(
    raw: dict[str, Any] | None,
    stderr: str = "",
    exit_code: int | None = None,
    *,
    now: datetime | None = None,
) -> tuple[RunErrorKind, int | None]:
    """Classify a failed CLI call. THE single place rate-limit detection lives (F5).

    Returns (kind, retry_after_seconds). Rate limits always get a retry time: the parsed
    reset time when present, otherwise DEFAULT_RATE_LIMIT_BACKOFF_S.
    """
    raw = raw or {}
    status = raw.get("api_error_status")
    api_error = str(raw.get("api_error") or "")  # e.g. "no_credential" (verified: not logged in)
    text = " ".join(
        str(x) for x in (raw.get("result") or "", raw.get("api_error_type") or "", api_error,
                         raw.get("subtype") or "", stderr or "")
    )
    if status == 529 or _OVERLOAD_TEXT.search(text):
        # Server overload: transient, so a shorter queue pause than a rate limit.
        return RunErrorKind.RATE_LIMIT, _parse_retry_after(text, now) or OVERLOAD_BACKOFF_S
    if status == 429 or _RATE_TEXT.search(text):
        return RunErrorKind.RATE_LIMIT, _parse_retry_after(text, now) or DEFAULT_RATE_LIMIT_BACKOFF_S
    if status in (401, 403) or api_error in _AUTH_API_ERRORS or _AUTH_TEXT.search(text):
        return RunErrorKind.AUTH, None
    if _BUDGET_TEXT.search(text) or raw.get("subtype") == "error_max_budget_usd":
        return RunErrorKind.BUDGET, None
    if status is not None or raw.get("terminal_reason") == "api_error" or api_error:
        return RunErrorKind.API, None
    return RunErrorKind.CRASH, None


def parse_result_object(raw: dict[str, Any], *, session_id: str = "", stderr: str = "", exit_code: int | None = 0) -> AgentResult:
    """Turn a parsed result object into an `AgentResult`. `is_error` wins over `subtype`."""
    is_error = bool(raw.get("is_error")) or (exit_code not in (0, None) and raw.get("is_error") is None)
    structured = raw.get("structured_output")
    result = AgentResult(
        ok=not is_error,
        text=raw.get("result") or "",
        structured=structured if isinstance(structured, dict) else None,
        session_id=raw.get("session_id") or session_id,
        cost_usd=float(raw.get("total_cost_usd") or 0.0),
        session_total_usd=float(raw["total_cost_usd"]) if raw.get("total_cost_usd") else None,
        turns=int(raw.get("num_turns") or 0),
        duration_ms=int(raw.get("duration_ms") or 0),
        permission_denials=list(raw.get("permission_denials") or []),
    )
    if is_error:
        kind, retry = classify_error(raw, stderr, exit_code)
        result.error_kind = kind
        result.retry_after_seconds = retry
        result.error = (raw.get("result") or stderr or "CLI call failed").strip()
    return result


def parse_cli_output(stdout: str, stderr: str = "", exit_code: int | None = 0, *, session_id: str = "") -> AgentResult:
    """Parse a whole CLI invocation. Never raises: unparseable output becomes a crash result."""
    try:
        raw = extract_result_json(stdout)
    except CliOutputError as exc:
        text = _fallback_text(stdout)
        kind, retry = classify_error(None, f"{stderr}\n{text}", exit_code)
        detail = (stderr or "").strip() or text.strip()[:500] or (stdout or "").strip()[:500] or str(exc)
        return AgentResult(
            ok=False, session_id=session_id, error_kind=kind, error=detail, retry_after_seconds=retry
        )
    return parse_result_object(raw, session_id=session_id, stderr=stderr, exit_code=exit_code)


def _fallback_text(stdout: str) -> str:
    """What to classify when there is no result line. stream-json stdout always carries informational lines
    (`rate_limit_event` with status "allowed", init, tool calls) whose text would match the rate-limit and
    auth patterns, so keep only lines that are not JSON, plus the text of assistant messages marked as
    errors (the CLI's synthetic "API Error: ..." message)."""
    keep: list[str] = []
    for line in (stdout or "").splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        try:
            obj = json.loads(stripped) if stripped.startswith("{") else None
        except json.JSONDecodeError:
            obj = None
        if not isinstance(obj, dict):
            keep.append(line)
            continue
        if obj.get("type") == "assistant" and obj.get("error"):
            content = (obj.get("message") or {}).get("content")
            texts = [b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text"] \
                if isinstance(content, list) else []
            keep.append(f"{obj.get('error')} {' '.join(texts)}".strip())
    return "\n".join(keep)


def context_facts(stdout: str) -> dict[str, int | None]:
    """How full the call's context got (its largest request) and how much its model holds. For any output, also of a
    call that was stopped half-way; the size of the window comes with the result line."""
    tokens = window = None
    model = ""
    for line in (stdout or "").split("\n"):
        if '"usage"' not in line:
            continue  # most lines; some are megabytes long
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        if obj.get("type") == "assistant" and not obj.get("parent_tool_use_id"):  # a subagent has a context of its own
            message = obj.get("message") or {}
            usage = message.get("usage") or {}
            held = sum(int(usage.get(k) or 0) for k in
                       ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"))
            if held:  # 0: the CLI's own error message, not a request
                tokens, model = max(tokens or 0, held), message.get("model")
        elif obj.get("type") == "result":
            for name, used in (obj.get("modelUsage") or {}).items():
                if model and model in (name, used.get("canonicalModel")):
                    window = used.get("contextWindow")
    return {"context_tokens": tokens, "context_window": window}


def parse_init_line(line: str | dict[str, Any]) -> list[str] | None:
    """Connector (MCP server) names from a stream-json `system/init` line, or None if not one."""
    if isinstance(line, str):
        line = line.strip()
        if not line.startswith("{"):
            return None
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            return None
    else:
        obj = line
    if obj.get("type") != "system" or obj.get("subtype") != "init":
        return None
    names = []
    for server in obj.get("mcp_servers") or []:
        name = server.get("name") if isinstance(server, dict) else server
        if name:
            names.append(str(name))
    return names
