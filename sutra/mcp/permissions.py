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
from collections.abc import Iterable, Iterator
from typing import Any
from urllib.parse import urlsplit

from sutra.core import events as ev
from sutra.core.events import ApprovalKind, ApprovalScope
from sutra.core.protocols import EventStore
from sutra.core.tools import PermissionPromptIn
from sutra.mcp.handlers import Clock, IdFactory, ToolContext, short_id, utc_now
from sutra.workspace.sandbox import (
    POSIX_SHELLS,
    POSIX_VALUE_FLAGS,
    POWERSHELLS,
    PREFIX_WORDS,
    Tok,
    command_name,
    nested_script,
    split_heredocs,
    tokenize_stripped,
)

FREE_BUILTINS = {
    "Read", "Glob", "Grep", "LS", "NotebookRead", "WebSearch", "WebFetch", "TodoWrite",
    "Write", "Edit", "MultiEdit", "NotebookEdit",  # confined to the workspace by the hook
    "Task", "Agent", "ToolSearch",
}
SHELL_TOOLS = {"Bash", "PowerShell"}

# Connector tools whose name starts with one of these verbs only read.
_READ_VERB = re.compile(r"^(get|list|search|read|fetch|query|find|describe|lookup|view|show|count|check|download)(_|-|$)", re.I)

# ------------------------------------------------------------------ shell commands that ask
# Commands that run the command in their arguments, after options of their own.
_WRAPPERS = {"sudo", "doas", "env", "xargs", "timeout", "nice", "nohup", "stdbuf", "find", "start", "start-process",
             "saps", "call", "winpty", "npx", "bunx", "pipx", "uv", "poetry"}
_REMOTE_TOOLS = {"ssh", "scp", "sftp", "rsync", "ftp", "sendmail", "send-mailmessage"}
_SHUTDOWN = {"shutdown", "reboot", "stop-computer", "restart-computer"}
_PUBLISH = {"npm": "publish", "pnpm": "publish", "yarn": "publish", "cargo": "publish", "uv": "publish",
            "twine": "upload", "docker": "push"}
_INFRA = {"kubectl": {"apply", "delete"}, "terraform": {"apply", "destroy", "up"}, "pulumi": {"apply", "destroy", "up"}}
_POWERSHELL_WEB = {"invoke-webrequest", "iwr", "invoke-restmethod", "irm"}
_SENDS = {"post", "put", "patch", "delete"}
# Options before the subcommand that take a value: `git -C dir push`, `npm --prefix dir publish`.
_GLOBAL_OPTIONS = {"-C", "-c", "--git-dir", "--work-tree", "--prefix", "--dir", "-R", "--repo", "-n", "--namespace",
                   "--context"}
_CURL_BODY = ("--data", "--form", "--json", "--upload-file")
_CURL_VALUES = "oHAeuwmbcKxXdFTE"  # curl's one-letter options that take a value
_UNKNOWN = "$..."  # stands in for a command substitution


def outbound_reason(command: str, *, powershell: bool = False) -> tuple[str, str] | None:
    """(the part that asks, why) for a shell command that reaches outside this computer or can't be undone, else
    None. Best effort. Looks at command names and their arguments, also inside `bash -c "..."`, `$(...)` and a
    heredoc fed to a shell; never at heredoc bodies, program text or other quoted strings."""
    text, bodies = split_heredocs(command)
    text, scripts = _lift_substitutions(text, backticks=not powershell)
    scripts += [body for line, body in bodies if any(_is_bare_shell(w) for w in _simple_commands(line, {}))]
    previous: list[str] = []
    for words in _simple_commands(text, {}):
        for i in _starts(words):
            name, args = command_name(words[i]), words[i + 1:]
            if why := _why(name, args):
                part = " ".join(" ".join(words).split())
                return (part if len(part) <= 100 else part[:99].rstrip() + "…"), why
            if script := nested_script(name, args):
                scripts.append(script)
        if _is_bare_shell(words):
            scripts.append(" ".join(previous[1:]))  # echo "git push" | bash
        previous = words
    for script in scripts:
        if found := outbound_reason(script, powershell=powershell):
            return found
    return None


def _is_bare_shell(words: list[str]) -> bool:
    return command_name(words[0]) in POSIX_SHELLS | POWERSHELLS and all(w.startswith("-") for w in words[1:])


def _lift_substitutions(text: str, *, backticks: bool) -> tuple[str, list[str]]:
    """The text with every `$(...)`, `@(...)` and `` `...` `` outside single quotes replaced by `_UNKNOWN`, and
    the commands that were in them."""
    out: list[str] = []
    inner: list[str] = []
    quote = ""
    i = 0
    while i < len(text):
        c = text[i]
        if c == "\\" and quote != "'" and text[i + 1:i + 2] in ('"', "$", "`"):
            out.append(text[i:i + 2])
            i += 2
            continue
        if c == "#" and not quote and (i == 0 or text[i - 1] in " \t\n;"):  # a comment may hold an apostrophe
            while i < len(text) and text[i] != "\n":
                i += 1
            continue
        if c in "'\"" and quote in ("", c):
            quote = "" if quote else c
        opens = text[i + 1:i + 2] == "(" and (c == "$" or c in "@]" and not quote)
        if opens and quote != "'":
            depth, j = 1, i + 2
            while j < len(text) and depth:
                depth += {"(": 1, ")": -1}.get(text[j], 0)
                j += 1
            inner.append(text[i + 2:j - 1 if not depth else j])
            out.append(_UNKNOWN if c != "]" else "]")
            i = j
            continue
        if c == "`" and backticks and quote != "'" and (j := text.find("`", i + 1)) > 0:
            inner.append(text[i + 1:j])
            out.append(_UNKNOWN)
            i = j + 1
            continue
        out.append(c)
        i += 1
    return "".join(out), inner


def _simple_commands(text: str, values: dict[str, str]) -> Iterator[list[str]]:
    """The words of every simple command, with simple variables (`BASE=http://localhost`) filled in. Brackets
    nest: `irm $url -Body ($x | ConvertTo-Json) -Method Post` is one command around another."""
    stack: list[list[Tok]] = []
    seg: list[Tok] = []
    for tok in [*tokenize_stripped(text), Tok("\n", "sep")]:
        hashtable = tok.kind == "word" and not tok.quoted and tok.text.endswith("@{")  # `-Headers @{ a = 1 }`
        if tok.kind == "open" or tok.text == "{" and tok.kind == "sep" or hashtable:
            stack.append([*seg, Tok("(...)")])
            seg = []
        elif tok.kind == "close" or tok.text == "}" and tok.kind == "sep":
            if seg:
                yield from _words(seg, values)
            seg = stack.pop() if stack else []
        elif tok.kind == "sep":
            if seg:
                yield from _words(seg, values)
            seg = []
        else:
            seg.append(tok)
    for seg in stack:  # a bracket that never closed
        yield from _words(seg, values)


def _words(seg: list[Tok], values: dict[str, str]) -> Iterator[list[str]]:
    """The command's words without redirections, assignments and shell keywords; assignments go to `values`."""

    def fill(t: Tok) -> str:
        if t.literal:
            return t.text
        return re.sub(r"\$\{?(\w+)\}?", lambda m: values.get(m.group(1).lower(), m.group(0)), t.text)

    toks = [t for i, t in enumerate(seg) if t.kind == "word" and (i == 0 or not seg[i - 1].kind.startswith("redir"))]
    while toks:
        first = toks[0]
        if not first.lead_quoted and (m := re.match(r"\$?([A-Za-z_]\w*)=(.*)", first.text, re.S)):
            values[m.group(1).lower()] = fill(Tok(m.group(2)))
            if first.text.startswith("$") and len(toks) > 1:  # PowerShell's `$r=Invoke-RestMethod ...`
                toks[0] = Tok(m.group(2))
                break
            toks = toks[1:]
        elif len(toks) > 2 and re.fullmatch(r"\$[\w:]+", first.text) and toks[1].text in ("=", "+="):
            values[first.text[1:].lower()] = fill(toks[2]) if len(toks) == 3 else first.text
            toks = toks[2:]
        elif first.text.lower() in PREFIX_WORDS - _WRAPPERS:
            toks = toks[1:]
        else:
            break
    if toks:
        yield [fill(t) for t in toks]


def _starts(words: list[str]) -> Iterable[int]:
    """Where a command can start: the first word, and for a wrapper (`timeout 60 git push`) any later one."""
    name = command_name(words[0])
    if name in _WRAPPERS:
        return range(len(words))
    if re.fullmatch(r"py|python[\d.]*", name) and words[1:2] == ["-m"] and len(words) > 2:
        return (2,)
    return (0,)


def _why(cmd: str, args: list[str]) -> str | None:
    low = [a.lower() for a in args]
    sub = _subcommand(args)
    if cmd == "git":
        if sub[:1] == ["push"]:
            return "sends commits to a remote repository"
        if sub[:1] == ["remote"] and sub[1:2] in (["add"], ["set-url"]):
            return "changes which remote repository this one talks to"
    elif cmd in _PUBLISH and sub[:1] == [_PUBLISH[cmd]]:
        return "publishes to a public registry"
    elif cmd == "gh" and sub[:1] and sub[0] in ("pr", "issue", "release", "repo") and sub[1:2] and sub[1] in (
            "create", "merge", "delete", "edit", "close"):
        return "changes something on GitHub"
    elif cmd in _INFRA and sub[:1] and sub[0] in _INFRA[cmd]:
        return "changes running infrastructure"
    elif cmd in _REMOTE_TOOLS and args:
        return "connects to another computer" if "mail" not in cmd else "sends an email"
    elif cmd in _SHUTDOWN:
        return "turns off or restarts this computer"
    elif cmd == "format" and any(re.fullmatch(r"[a-z]:", a) for a in low):
        return "erases a drive"
    elif cmd == "rm" and any(re.fullmatch(r"-[a-z]*r[a-z]*|--recursive", a) for a in low) and {"/", "~", "*", "/*", "~/*"} & set(args):
        return "deletes everything in a folder"
    elif cmd == "remove-item" and any(len(a) > 1 and "-recurse".startswith(a) for a in low) and any(
            re.fullmatch(r"[a-z]:[\\/]?", a) for a in low):
        return "deletes a whole drive"
    elif cmd in ("curl", "wget", *_POWERSHELL_WEB):
        sends, urls = _web_request(cmd, args)
        if sends and not (urls and all(_is_local(u) for u in urls)):
            return "sends data to a server outside this computer"
    return None


def _subcommand(args: list[str]) -> list[str]:
    """The arguments that aren't options: `["push", "origin"]` for `git -C dir push origin`."""
    out = []
    skip = False
    for a in args:
        if skip:
            skip = False
        elif a in _GLOBAL_OPTIONS and not out:
            skip = True
        elif not a.startswith("-"):
            out.append(a.lower())
    return out


def _web_request(cmd: str, args: list[str]) -> tuple[bool, list[str]]:
    """(does it send something, the URLs it goes to)."""
    values = POSIX_VALUE_FLAGS.get(cmd, set())
    sends = False
    urls = []
    i = 0
    while i < len(args):
        a, following = args[i], args[i + 1] if i + 1 < len(args) else ""
        low = a.lower()
        i += 1
        if cmd in _POWERSHELL_WEB or low.startswith("-method"):  # in PowerShell 5 `curl` is Invoke-WebRequest
            if not a.startswith("-"):
                urls.append(a)
                continue
            name, _, value = low.partition(":")
            if not value and not following.startswith("-"):
                value, i = following, i + 1
            if len(name) > 2 and "-method".startswith(name):
                sends = sends or value.lower() in _SENDS
            elif name in ("-uri", "-url"):
                urls.append(value)
        elif a.startswith("--"):
            name, eq, value = low.partition("=")
            if not eq and a in values | {"--url"}:
                value, i = following, i + 1
            sends = sends or name.startswith(_CURL_BODY) or name.startswith("--post") or (
                name in ("--request", "--method") and value.lower() in _SENDS)
            if name == "--url":
                urls.append(value)
        elif a.startswith("-") and len(a) > 1:
            if cmd == "wget":
                i += a in values
                continue
            for j, letter in enumerate(a[1:], start=2):  # `-sX POST`, `-XPOST`, `-sd @file`
                sends = sends or letter in "dFT"
                if letter in _CURL_VALUES:
                    value = a[j:] or following
                    i += not a[j:]
                    sends = sends or letter == "X" and value.lower() in _SENDS
                    break
        else:
            urls.append(a)
    return sends, urls


def _is_local(url: str) -> bool:
    try:
        host = urlsplit(url if "://" in url else f"//{url}").hostname or ""
    except ValueError:
        return False
    return host in ("localhost", "::1", "0.0.0.0") or bool(re.fullmatch(r"127(?:\.\d{1,3}){3}", host))


def needs_approval(tool_name: str, tool_input: dict[str, Any] | None) -> bool:
    """Q23: reads are free; anything outbound or irreversible asks. Unknown tools ask."""
    if tool_name in FREE_BUILTINS:
        return False
    if tool_name in SHELL_TOOLS:
        return _shell_reason(tool_name, tool_input) is not None
    if tool_name.startswith("mcp__sutra__"):
        return False
    if tool_name.startswith("mcp__"):
        action = tool_name.split("__", 2)[-1]
        return not _READ_VERB.match(action)
    return True


def _shell_reason(tool_name: str, tool_input: dict[str, Any] | None) -> tuple[str, str] | None:
    return outbound_reason(str((tool_input or {}).get("command") or ""), powershell=tool_name == "PowerShell")


def describe(tool_name: str, tool_input: dict[str, Any]) -> str:
    """The approval's title. For a command only the part that asks: the card shows the whole command below."""
    if tool_name in SHELL_TOOLS:
        found = _shell_reason(tool_name, tool_input)
        return f"Run: {found[0] if found else tool_input.get('command', '')}"
    if tool_name.startswith("mcp__"):
        _, server, action = (tool_name.split("__", 2) + ["", ""])[:3]
        return f"{action.replace('_', ' ')} via {server.replace('_', ' ')}"
    return f"Use {tool_name}"


def explain(ctx: ToolContext, tool_name: str, tool_input: dict[str, Any]) -> str:
    who = f"{ctx.role.value} of {ctx.unit_id}"
    found = _shell_reason(tool_name, tool_input) if tool_name in SHELL_TOOLS else None
    return f"{who} needs permission because this {found[1]}" if found else f"{who} wants to use {tool_name}"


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
                    detail=explain(ctx, req.tool_name, req.input),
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
