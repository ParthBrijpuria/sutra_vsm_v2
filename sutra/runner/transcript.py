"""Readable feed items from a raw Claude Code transcript (docs/vsm-view.md, Role panel).

The CLI's session transcript (`<config dir>/projects/<cwd slug>/<session id>.jsonl`) mixes the
conversation with bookkeeping lines (`api-request-blob`, `queue-operation`, `cost-state`,
`attachment`, ...). `normalize_transcript` keeps the conversation and folds each tool call with its
result into one item:

    {"role": "user" | "assistant" | "system", "kind": "text" | "tool", "text": str, "ts": str,
     "tool"?: str, "ok"?: bool, "detail"?: str}

- `text` items: the prompt sent, and the agent's narration, in full (secrets masked).
- `tool` items: `text` is the one-line summary used for live steps (command, path with its action,
  query or URL); `ok` comes from the result's is_error (absent while no result was seen); `detail` is
  the start of the result's output (`DETAIL_CHARS`, secrets masked).
- `system` items: errors the CLI wrote into the transcript (API errors, a hook's message).

It also accepts the runner's stream-json lines, which have the same `assistant`/`user` shape.
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from datetime import datetime
from pathlib import Path
from typing import Any

from sutra.runner.steps import result_text, summarize_tool, utc_ts
from sutra.workspace.hook import redact

DETAIL_CHARS = 4000
_SKIP_SYSTEM = {"init", "stop_hook_summary", "thinking_tokens", "turn_duration", "compact_boundary"}


def _parse(line: str | dict[str, Any]) -> dict[str, Any] | None:
    if isinstance(line, dict):
        return line
    line = line.strip()
    if not line.startswith("{"):
        return None
    try:
        obj = json.loads(line)
    except json.JSONDecodeError:
        return None
    return obj if isinstance(obj, dict) else None


def _in_range(ts: str, since: str | None, until: str | None) -> bool:
    if not ts:
        return True  # a line without a time is kept with its neighbours
    norm = _norm_ts(ts)
    return (since is None or norm >= since) and (until is None or norm < until)


def _norm_ts(ts: str) -> str:
    try:
        return utc_ts(datetime.fromisoformat(ts.replace("Z", "+00:00")))
    except ValueError:
        return ts


def normalize_transcript(lines: Iterable[str | dict[str, Any]], *, cwd: str | None = None,
                         since: datetime | None = None, until: datetime | None = None,
                         include_sidechains: bool = False) -> list[dict[str, Any]]:
    """Feed items for the lines of one transcript, oldest first. `since`/`until` keep lines with
    since <= timestamp < until (a call's window, from its AgentCallStarted and AgentCallFinished)."""
    lo = utc_ts(since) if since is not None else None
    hi = utc_ts(until) if until is not None else None
    items: list[dict[str, Any]] = []
    tools: dict[str, dict[str, Any]] = {}  # tool_use_id -> its item, to fold the result in
    for raw in lines:
        obj = _parse(raw)
        if obj is None:
            continue
        kind = obj.get("type")
        if kind not in ("user", "assistant", "system"):
            continue
        if obj.get("isSidechain") and not include_sidechains:
            continue
        ts = str(obj.get("timestamp") or "")
        if not _in_range(ts, lo, hi):
            continue
        if kind == "system":
            text = _system_text(obj)
            if text:
                items.append({"role": "system", "kind": "text", "text": redact(text), "ts": ts})
            continue
        if obj.get("isMeta"):
            continue
        message = obj.get("message")
        if not isinstance(message, dict):
            continue
        content = message.get("content")
        if isinstance(content, str):
            if content.strip():
                items.append({"role": kind, "kind": "text", "text": redact(content), "ts": ts})
            continue
        if not isinstance(content, list):
            continue
        for block in content:
            if not isinstance(block, dict):
                continue
            t = block.get("type")
            if t == "text":
                text = str(block.get("text") or "")
                if text.strip():
                    role = "system" if kind == "assistant" and obj.get("error") else kind
                    items.append({"role": role, "kind": "text", "text": redact(text), "ts": ts})
            elif t == "tool_use" and kind == "assistant":
                name = str(block.get("name") or "")
                item = {"role": "assistant", "kind": "tool", "tool": name,
                        "text": summarize_tool(name, block.get("input"), cwd), "ts": ts}
                items.append(item)
                tools[str(block.get("id") or "")] = item
            elif t == "tool_result":
                uid = str(block.get("tool_use_id") or "")
                output = result_text(block.get("content"))
                detail = redact(output[:DETAIL_CHARS]) + ("…" if len(output) > DETAIL_CHARS else "")
                ok = not bool(block.get("is_error"))
                item = tools.get(uid)
                if item is not None:
                    item["ok"] = ok
                    item["detail"] = detail
                else:  # its call is outside the window: show the result alone
                    items.append({"role": "user", "kind": "tool", "tool": "", "text": "tool result",
                                  "ok": ok, "detail": detail, "ts": ts})
    return items


def _system_text(obj: dict[str, Any]) -> str:
    if obj.get("subtype") in _SKIP_SYSTEM:
        return ""
    for key in ("content", "error", "message"):
        value = obj.get(key)
        if isinstance(value, str) and value.strip():
            return value
    return ""


def read_transcript(path: str | Path, **kwargs: Any) -> list[dict[str, Any]]:
    """`normalize_transcript` of a transcript file (missing file: no items)."""
    try:
        text = Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    return normalize_transcript(text.splitlines(), **kwargs)
