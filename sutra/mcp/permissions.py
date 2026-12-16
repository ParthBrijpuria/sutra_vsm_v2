"""The permission bridge behind `--permission-prompt-tool` (Q23, Q33).

The CLI calls Sutra's `permission_prompt` tool with {tool_name, input, tool_use_id} for
every tool that isn't pre-approved. Reads and in-workspace edits are free (the sandbox
hook has already blocked paths outside the workspace). Outbound or irreversible actions
ask the user: an `approval_requested` event (kind permission) is written, and the call
waits for the matching `approval_resolved`. Only the requesting CLI process waits, so
only that unit pauses.

Grants for the "unit" and "run" scopes are rebuilt from the event log on every request,
so they survive a restart. A grant covers one tool name.

The tool must return a dict (docs/cli-facts.md):
    {"behavior": "allow", "updatedInput": {...}}  or  {"behavior": "deny", "message": "..."}
"""

from __future__ import annotations

import asyncio
import contextlib
import re
from typing import Any

from sutra.core import events as ev
from sutra.core.events import ApprovalKind, ApprovalScope
from sutra.core.protocols import EventStore
from sutra.core.tools import PermissionPromptIn
from sutra.mcp.handlers import Clock, IdFactory, ToolContext, short_id, utc_now

FREE_BUILTINS = {
    "Read", "Glob", "Grep", "LS", "NotebookRead", "WebSearch", "WebFetch", "TodoWrite",
    "Write", "Edit", "MultiEdit", "NotebookEdit",  # confined to the workspace by the hook
    "Task", "Agent", "ToolSearch",
}
SHELL_TOOLS = {"Bash", "PowerShell"}

# Connector tools whose name starts with one of these verbs only read.
_READ_VERB = re.compile(r"^(get|list|search|read|fetch|query|find|describe|lookup|view|show|count|check|download)(_|-|$)", re.I)

# Shell commands that reach outside the machine or can't be undone. Best effort.
_OUTBOUND_SHELL = re.compile(
    r"""
    \bgit\s+push\b | \bgit\s+remote\s+(add|set-url)\b |
    \b(npm|pnpm|yarn)\s+publish\b | \btwine\s+upload\b | \bcargo\s+publish\b | \bgh\s+(pr|issue|release|repo)\s+(create|merge|delete|edit|close)\b |
    \bcurl\b[^|;&]*\s(-X\s*(POST|PUT|PATCH|DELETE)|--request\s+(POST|PUT|PATCH|DELETE)|-d\b|--data\b|-F\b|--form\b|-T\b|--upload-file\b) |
    \bwget\b[^|;&]*--post | \bInvoke-(WebRequest|RestMethod)\b[^|;&]*-Method\s+(Post|Put|Patch|Delete) |
    \b(ssh|scp|sftp|rsync|ftp)\s | \bSend-MailMessage\b | \bsendmail\b |
    \bdocker\s+push\b | \bkubectl\s+(apply|delete)\b | \b(terraform|pulumi)\s+(apply|destroy|up)\b |
    \brm\s+-[a-z]*r[a-z]*f?\s+(/|~|\*)\s*$ | \bformat\s+[a-z]: | \bshutdown\b | \bRemove-Item\b[^|;&]*-Recurse[^|;&]*\s[A-Za-z]:\\?\s*$
    """,
    re.I | re.X,
)


def needs_approval(tool_name: str, tool_input: dict[str, Any] | None) -> bool:
    """Q23: reads are free; anything outbound or irreversible asks. Unknown tools ask."""
    if tool_name in FREE_BUILTINS:
        return False
    if tool_name in SHELL_TOOLS:
        return bool(_OUTBOUND_SHELL.search(str((tool_input or {}).get("command") or "")))
    if tool_name.startswith("mcp__sutra__"):
        return False
    if tool_name.startswith("mcp__"):
        action = tool_name.split("__", 2)[-1]
        return not _READ_VERB.match(action)
    return True


def describe(tool_name: str, tool_input: dict[str, Any]) -> str:
    if tool_name in SHELL_TOOLS:
        return f"Run: {tool_input.get('command', '')}"
    if tool_name.startswith("mcp__"):
        _, server, action = (tool_name.split("__", 2) + ["", ""])[:3]
        return f"{action.replace('_', ' ')} via {server.replace('_', ' ')}"
    return f"Use {tool_name}"


def _allow(tool_input: dict[str, Any]) -> dict[str, Any]:
    return {"behavior": "allow", "updatedInput": tool_input}


def _deny(message: str) -> dict[str, Any]:
    return {"behavior": "deny", "message": message}


class PermissionBridge:
    def __init__(
        self,
        store: EventStore,
        *,
        clock: Clock = utc_now,
        new_id: IdFactory = short_id,
        recheck_seconds: float = 2.0,
    ) -> None:
        self.store = store
        self.clock = clock
        self.new_id = new_id
        self.recheck_seconds = recheck_seconds

    async def decide(self, ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
        req = PermissionPromptIn.model_validate(args)
        if not needs_approval(req.tool_name, req.input):
            return _allow(req.input)
        if await self._granted(ctx, req.tool_name):
            return _allow(req.input)

        approval_id = self.new_id("perm")
        changed = asyncio.Event()
        watcher = asyncio.create_task(self._watch(ctx.project_id, changed))
        try:
            await self.store.append(
                ev.ApprovalRequested(
                    ts=self.clock(), project_id=ctx.project_id, unit_id=ctx.unit_id,
                    approval_id=approval_id, kind=ApprovalKind.PERMISSION,
                    title=describe(req.tool_name, req.input),
                    detail=f"{ctx.role.value} of {ctx.unit_id} wants to use {req.tool_name}",
                    tool_name=req.tool_name, tool_input=req.input,
                    options=[s.value for s in ApprovalScope] + ["deny"],
                )
            )
            resolved = await self._wait_for(ctx.project_id, approval_id, changed)
        finally:
            watcher.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await watcher
        if resolved.approved:
            return _allow(req.input)
        note = f": {resolved.note}" if resolved.note else ""
        return _deny(f"The user denied this action{note}. Don't retry it; continue without it or report the blocker.")

    # ------------------------------------------------------------ internals
    async def _granted(self, ctx: ToolContext, tool_name: str) -> bool:
        events = await self.store.read(ctx.project_id)
        requests = {
            e.approval_id: e for e in events
            if e.type == "approval_requested" and e.kind == ApprovalKind.PERMISSION
        }
        for e in events:
            if e.type != "approval_resolved" or not e.approved or e.approval_id not in requests:
                continue
            r = requests[e.approval_id]
            if r.tool_name != tool_name:
                continue
            if e.scope == ApprovalScope.RUN:
                return True
            if e.scope == ApprovalScope.UNIT and r.unit_id == ctx.unit_id:
                return True
        return False

    async def _watch(self, project_id: str, changed: asyncio.Event) -> None:
        async for _ in self.store.subscribe(project_id):
            changed.set()

    async def _wait_for(self, project_id: str, approval_id: str, changed: asyncio.Event) -> Any:
        after = 0
        while True:
            for e in await self.store.read(project_id, after_seq=after):
                after = max(after, e.seq)
                if e.type == "approval_resolved" and e.approval_id == approval_id:
                    return e
            changed.clear()
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(changed.wait(), self.recheck_seconds)
