"""Live steps of a running agent call (docs/vsm-view.md, decisions 10 and 22-24).

The runner reads the CLI's stream-json output line by line. `StepBuilder` turns each line into
`AgentStep`s: one per tool call, one per tool result and one per narration block (its first line).
They go to a `StepSink`. The usual sink is a `StepRecorder`, which writes them to the project's step
store (a `steps` table in the project's database, not the event log) and hands them to live listeners
(the `/api/stream` frames of kind `agent_step`).

The engine names each call (`AgentCallStarted.call_id`, made in `metered.py`). The runner protocol has
no call id, so the engine sets it around `run_turn` with `call_scope(call_id)` and the runner reads it
with `current_call_id()`.
"""

from __future__ import annotations

import contextvars
import json
import logging
import os
from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import aiosqlite

from sutra.core.api import AgentStep
from sutra.core.domain import Role
from sutra.workspace.hook import redact

log = logging.getLogger(__name__)

SUMMARY_CHARS = 200

StepSink = Callable[[AgentStep], Awaitable[None]]
StepListener = Callable[[AgentStep], None]

# ---------------------------------------------------------------- the call id
_CALL_ID: contextvars.ContextVar[str | None] = contextvars.ContextVar("sutra_call_id", default=None)


@contextmanager
def call_scope(call_id: str) -> Iterator[None]:
    """Name the agent call that `run_turn` makes inside this block (the engine's `AgentCallStarted.call_id`)."""
    token = _CALL_ID.set(call_id)
    try:
        yield
    finally:
        _CALL_ID.reset(token)


def current_call_id() -> str | None:
    return _CALL_ID.get()


def utc_ts(at: datetime | None = None) -> str:
    """The step store's time format: UTC ISO 8601 to the millisecond, so text order is time order."""
    at = at or datetime.now(timezone.utc)
    if at.tzinfo is None:
        at = at.replace(tzinfo=timezone.utc)
    return at.astimezone(timezone.utc).isoformat(timespec="milliseconds")


# ---------------------------------------------------------------- summaries
def clip(text: str, limit: int = SUMMARY_CHARS) -> str:
    """Secrets masked, whitespace collapsed to one line, cut to `limit` characters with an ellipsis."""
    one = " ".join(redact(text or "").split())
    return one if len(one) <= limit else one[: limit - 1].rstrip() + "…"


def first_line(text: str) -> str:
    for line in (text or "").splitlines():
        if line.strip():
            return line.strip()
    return ""


def _rel(path: str, cwd: str | None) -> str:
    """A path inside the call's folder shown relative to it; any other path as given."""
    if not path or not cwd:
        return path or ""
    try:
        full = os.path.normcase(os.path.abspath(path))
        base = os.path.normcase(os.path.abspath(cwd))
        if full == base:
            return "."
        if full.startswith(base.rstrip("\\/") + os.sep):
            return os.path.relpath(os.path.abspath(path), os.path.abspath(cwd)).replace("\\", "/")
    except (ValueError, OSError):
        pass
    return path


_SUTRA_PREFIX = "mcp__sutra__"


def summarize_tool(name: str, tool_input: dict[str, Any] | None, cwd: str | None = None) -> str:
    """One line for a tool call: the command, the path with its action, the query or the URL (decision 23)."""
    i = tool_input if isinstance(tool_input, dict) else {}

    def s(key: str) -> str:
        v = i.get(key)
        return v if isinstance(v, str) else ""

    in_path = (lambda p: f" in {_rel(p, cwd)}" if p else "")
    if name in ("Bash", "PowerShell"):
        text = s("command")
    elif name == "Read":
        text = f"read {_rel(s('file_path'), cwd)}"
    elif name == "Write":
        text = f"write {_rel(s('file_path'), cwd)}"
    elif name in ("Edit", "MultiEdit"):
        text = f"edit {_rel(s('file_path'), cwd)}"
    elif name == "NotebookEdit":
        text = f"edit {_rel(s('notebook_path'), cwd)}"
    elif name == "Glob":
        text = f"find {s('pattern')}{in_path(s('path'))}"
    elif name == "Grep":
        text = f"search {s('pattern')!r}{in_path(s('path'))}"
    elif name == "WebFetch":
        text = f"fetch {s('url')}"
    elif name == "WebSearch":
        text = f"web search {s('query')!r}"
    elif name in ("Task", "Agent"):
        text = f"sub-agent: {s('description') or first_line(s('prompt'))}"
    elif name == "TodoWrite":
        todos = i.get("todos")
        text = f"to-do list: {len(todos)} items" if isinstance(todos, list) else "to-do list"
    else:
        short = name[len(_SUTRA_PREFIX):] if name.startswith(_SUTRA_PREFIX) else name
        args = json.dumps(i, ensure_ascii=False, separators=(", ", ": ")) if i else ""
        text = f"{short} {args}".strip()
    return clip(text or name)


def result_text(content: Any) -> str:
    """The text of a tool_result's content (a string, or a list of blocks)."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for block in content:
            if isinstance(block, dict):
                if block.get("type") == "text":
                    parts.append(str(block.get("text") or ""))
                elif block.get("type") == "image":
                    parts.append("[image]")
            elif isinstance(block, str):
                parts.append(block)
        return "\n".join(parts)
    return "" if content is None else str(content)


# ---------------------------------------------------------------- building steps from stream-json lines
class StepBuilder:
    """Turns one call's stream-json lines into steps. One builder per agent call (across a recovery retry,
    so the index keeps counting)."""

    def __init__(self, *, project_id: str, unit_id: str, role: Role, call_id: str, cwd: str | None = None,
                 clock: Callable[[], datetime] | None = None) -> None:
        self.project_id, self.unit_id, self.role, self.call_id, self.cwd = project_id, unit_id, role, call_id, cwd
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.index = 0
        self.tools: dict[str, str] = {}  # tool_use_id -> tool name

    def feed_line(self, line: str | bytes) -> list[AgentStep]:
        if isinstance(line, bytes):
            line = line.decode("utf-8", errors="replace")
        line = line.strip()
        if not line.startswith("{"):
            return []
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            return []
        return self.feed(obj) if isinstance(obj, dict) else []

    def feed(self, obj: dict[str, Any]) -> list[AgentStep]:
        kind = obj.get("type")
        if kind not in ("assistant", "user"):
            return []
        message = obj.get("message")
        content = message.get("content") if isinstance(message, dict) else None
        if not isinstance(content, list):
            return []
        steps: list[AgentStep] = []
        for block in content:
            if not isinstance(block, dict):
                continue
            t = block.get("type")
            if kind == "assistant" and t == "text":
                line = first_line(str(block.get("text") or ""))
                if line:
                    steps.append(self._step("text", summary=clip(line)))
            elif kind == "assistant" and t == "tool_use":
                name = str(block.get("name") or "")
                uid = str(block.get("id") or "")
                self.tools[uid] = name
                steps.append(self._step("tool", tool=name, tool_use_id=uid,
                                        summary=summarize_tool(name, block.get("input"), self.cwd)))
            elif kind == "user" and t == "tool_result":
                uid = str(block.get("tool_use_id") or "")
                failed = bool(block.get("is_error"))
                text = first_line(result_text(block.get("content")))
                steps.append(self._step("result", tool=self.tools.get(uid, ""), tool_use_id=uid,
                                        summary=clip(text or ("failed" if failed else "done")), ok=not failed))
        return steps

    def _step(self, kind: str, *, summary: str, tool: str = "", tool_use_id: str = "", ok: bool | None = None) -> AgentStep:
        step = AgentStep(project_id=self.project_id, unit_id=self.unit_id, role=self.role, call_id=self.call_id,
                         index=self.index, ts=self.clock(), kind=kind, tool=tool, tool_use_id=tool_use_id,
                         summary=summary, ok=ok)
        self.index += 1
        return step


# ---------------------------------------------------------------- the step store
STEPS_SCHEMA = """
CREATE TABLE IF NOT EXISTS steps (
    project_id  TEXT    NOT NULL,
    call_id     TEXT    NOT NULL,
    idx         INTEGER NOT NULL,
    unit_id     TEXT    NOT NULL,
    role        TEXT    NOT NULL,
    ts          TEXT    NOT NULL,
    kind        TEXT    NOT NULL,
    tool        TEXT    NOT NULL DEFAULT '',
    tool_use_id TEXT    NOT NULL DEFAULT '',
    summary     TEXT    NOT NULL,
    ok          INTEGER,
    PRIMARY KEY (project_id, call_id, idx)
);
CREATE INDEX IF NOT EXISTS steps_call_ts ON steps (call_id, ts);
CREATE INDEX IF NOT EXISTS steps_project_ts ON steps (project_id, ts);
"""

_COLUMNS = "project_id, call_id, idx, unit_id, role, ts, kind, tool, tool_use_id, summary, ok"


def _row(step: AgentStep) -> tuple:
    return (step.project_id, step.call_id, step.index, step.unit_id, step.role.value, utc_ts(step.ts), step.kind,
            step.tool, step.tool_use_id, step.summary, None if step.ok is None else int(step.ok))


def _step(row: tuple) -> AgentStep:
    project_id, call_id, idx, unit_id, role, ts, kind, tool, tool_use_id, summary, ok = row
    return AgentStep(project_id=project_id, call_id=call_id, index=idx, unit_id=unit_id, role=Role(role),
                     ts=datetime.fromisoformat(ts), kind=kind, tool=tool, tool_use_id=tool_use_id, summary=summary,
                     ok=None if ok is None else bool(ok))


class StepStore:
    """The `steps` table in one project database (`<workspace>/.sutra/sutra.db`), on its own connection.
    Steps are not events: they are never replayed into state, only shown (live and on replay)."""

    def __init__(self, path: str, db: aiosqlite.Connection) -> None:
        self.path = path
        self._db = db

    @classmethod
    async def open(cls, path: str | Path) -> StepStore:
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        db = await aiosqlite.connect(str(path), isolation_level=None, timeout=30)
        await db.execute("PRAGMA journal_mode=WAL")
        await db.execute("PRAGMA synchronous=NORMAL")
        await db.executescript(STEPS_SCHEMA)
        return cls(str(path), db)

    async def close(self) -> None:
        await self._db.close()

    async def add(self, *steps: AgentStep) -> None:
        if steps:
            await self._db.executemany(
                f"INSERT OR REPLACE INTO steps ({_COLUMNS}) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [_row(s) for s in steps])

    async def for_call(self, project_id: str, call_id: str) -> list[AgentStep]:
        """Every step of one call, in order."""
        async with self._db.execute(
            f"SELECT {_COLUMNS} FROM steps WHERE project_id = ? AND call_id = ? ORDER BY ts, idx",
            (project_id, call_id),
        ) as cur:
            return [_step(r) for r in await cur.fetchall()]

    async def between(self, project_id: str, since: datetime | None = None, until: datetime | None = None, *,
                      unit_id: str | None = None, limit: int = 5000) -> list[AgentStep]:
        """Steps with since <= ts < until (either end open), optionally of one unit, oldest first."""
        sql = f"SELECT {_COLUMNS} FROM steps WHERE project_id = ?"
        args: list[Any] = [project_id]
        if since is not None:
            sql += " AND ts >= ?"
            args.append(utc_ts(since))
        if until is not None:
            sql += " AND ts < ?"
            args.append(utc_ts(until))
        if unit_id is not None:
            sql += " AND unit_id = ?"
            args.append(unit_id)
        sql += " ORDER BY ts, call_id, idx LIMIT ?"
        args.append(int(limit))
        async with self._db.execute(sql, args) as cur:
            return [_step(r) for r in await cur.fetchall()]


class StepRecorder:
    """The usual `StepSink`: stores each step in its project's step store and hands it to live listeners.

    `db_path_for(project_id)` names the project's database; None (or an unknown project) means the step is
    only streamed, not kept. A failing store or listener never stops the call."""

    def __init__(self, db_path_for: Callable[[str], str | Path | None] | None = None) -> None:
        self.db_path_for = db_path_for or (lambda _pid: None)
        self.listeners: set[StepListener] = set()
        self._stores: dict[str, StepStore] = {}

    @classmethod
    def for_event_store(cls, store: Any) -> StepRecorder:
        """Steps go into the same database file as the project's events: a `StoreHub` (one store per project)
        or a single `SqliteEventStore`. Any other store (in memory) keeps no steps."""

        def path_for(project_id: str) -> str | None:
            target = store
            if hasattr(store, "store_for"):
                try:
                    target = store.store_for(project_id)
                except KeyError:
                    return None
            path = getattr(target, "path", None)
            return path if isinstance(path, str) and path != ":memory:" else None

        return cls(path_for)

    def add_listener(self, listener: StepListener) -> None:
        self.listeners.add(listener)

    def remove_listener(self, listener: StepListener) -> None:
        self.listeners.discard(listener)

    async def __call__(self, step: AgentStep) -> None:
        try:
            store = await self.store_for(step.project_id)
            if store is not None:
                await store.add(step)
        except Exception:  # noqa: BLE001 - a step that can't be kept is still shown live
            log.warning("could not store a step of call %s", step.call_id, exc_info=True)
        for listener in list(self.listeners):
            try:
                listener(step)
            except Exception:  # noqa: BLE001 - a closed stream must not break the call
                log.debug("step listener failed", exc_info=True)

    async def store_for(self, project_id: str) -> StepStore | None:
        path = self.db_path_for(project_id)
        if path is None:
            return None
        key = str(path)
        store = self._stores.get(key)
        if store is None:
            store = self._stores[key] = await StepStore.open(key)
        return store

    async def for_call(self, project_id: str, call_id: str) -> list[AgentStep]:
        store = await self.store_for(project_id)
        return await store.for_call(project_id, call_id) if store is not None else []

    async def between(self, project_id: str, since: datetime | None = None, until: datetime | None = None, *,
                      unit_id: str | None = None, limit: int = 5000) -> list[AgentStep]:
        store = await self.store_for(project_id)
        return await store.between(project_id, since, until, unit_id=unit_id, limit=limit) if store is not None else []

    async def aclose(self) -> None:
        for store in self._stores.values():
            try:
                await store.close()
            except Exception:  # noqa: BLE001
                pass
        self._stores.clear()
