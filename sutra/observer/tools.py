"""The observer's read-only tools (docs/observer.md, "Ask"): what the ask agent can look at, through the
`sutra-observer` MCP server. Everything here reads; nothing writes. Workspace files follow the sandbox's read
rules (never `.sutra/`, never a credential store, nothing outside the workspace) and every text that leaves is
secrets-masked."""

from __future__ import annotations

import fnmatch
import json
import re
import sqlite3
from pathlib import Path
from typing import Any

from sutra.core import events as e
from sutra.core.events import parse_event
from sutra.observer.steps import build_steps, compact_event, flow
from sutra.observer.store import OBSERVER_DB, ObserverStore
from sutra.store.calls import CallRecord, unit_calls
from sutra.store.projection import ProjectState
from sutra.workspace.hook import redact
from sutra.workspace.sandbox import STATE_DIR, Sandbox

MAX_EVENTS = 200
TRANSCRIPT_PAGE = 40
FILE_LINES = 400
MAX_FILES = 500
SKIP_DIRS = {".sutra", ".git", "node_modules", "__pycache__", ".venv", "venv"}
_ENV_SECRET = re.compile(r"(?im)^(\s*[\w.-]*(?:secret|token|password|passwd|api[_-]?key|access[_-]?key|private[_-]?key)"
                         r"[\w.-]*\s*[:=]\s*)(\S.*)$")


class ToolError(ValueError):
    """A refused or impossible tool call; its message goes back to the agent."""


def mask(text: str) -> str:
    """Secrets masked: known token shapes, credentials in commands and URLs, and KEY=value lines naming a secret."""
    return _ENV_SECRET.sub(lambda m: m.group(1) + "[redacted]", redact(text or ""))


def _mask_any(value: Any) -> Any:
    if isinstance(value, str):
        return mask(value)
    if isinstance(value, list):
        return [_mask_any(v) for v in value]
    if isinstance(value, dict):
        return {k: _mask_any(v) for k, v in value.items()}
    return value


def load_state(workspace: str | Path) -> ProjectState:
    """The run's events, read from its sutra.db read-only (never through the engine)."""
    db = Path(workspace) / STATE_DIR / "sutra.db"
    con = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)
    try:
        state = ProjectState()
        for (data,) in con.execute("SELECT data FROM events ORDER BY seq"):
            state.apply(parse_event(data))
        return state
    finally:
        con.close()


class ObserverTools:
    """One project's read-only tools. `state` may be passed in (the server shares the engine's projection);
    otherwise it is read from the run's sutra.db on each call."""

    def __init__(self, workspace: str | Path, project_id: str, *, claude_projects_dir: str | Path | None = None,
                 state: ProjectState | None = None, store: ObserverStore | None = None, home: str | None = None) -> None:
        self.workspace = Path(workspace).resolve()
        self.project_id = project_id
        self.claude_projects_dir = Path(claude_projects_dir) if claude_projects_dir else None
        self._state = state
        self._store = store
        self._sandbox = Sandbox(str(self.workspace), **({"home": home} if home else {}))

    # ------------------------------------------------------------ sources
    @property
    def state(self) -> ProjectState:
        return self._state if self._state is not None else load_state(self.workspace)

    def store(self) -> ObserverStore | None:
        if self._store is not None:
            return self._store
        db = self.workspace / STATE_DIR / OBSERVER_DB
        return ObserverStore(db, read_only=True) if db.exists() else None

    def _calls(self, state: ProjectState) -> list[CallRecord]:
        units = list(dict.fromkeys(ev.unit_id for ev in state.history
                                   if isinstance(ev, e.AgentCallStarted) and ev.unit_id))
        return sorted((c for u in units for c in unit_calls(state, u)), key=lambda c: c.started_seq)

    # ------------------------------------------------------------ the log
    def query_events(self, types: list[str] | None = None, unit_id: str | None = None, role: str | None = None,
                     seq_from: int | None = None, seq_to: int | None = None, limit: int = 100) -> dict[str, Any]:
        limit = max(1, min(MAX_EVENTS, int(limit)))
        wanted = set(types or [])
        out = []
        for ev in self.state.history:
            if wanted and ev.type not in wanted:
                continue
            if unit_id and ev.unit_id != unit_id:
                continue
            if role and getattr(ev, "role", None) != role:
                continue
            if seq_from is not None and ev.seq < seq_from:
                continue
            if seq_to is not None and ev.seq > seq_to:
                continue
            out.append(_mask_any(compact_event(ev)))
            if len(out) >= limit:
                break
        return {"events": out, "truncated": len(out) >= limit}

    def list_calls(self, unit_id: str | None = None, role: str | None = None) -> dict[str, Any]:
        calls = [c for c in self._calls(self.state)
                 if (unit_id is None or c.unit_id == unit_id) and (role is None or c.role.value == role)]
        return {"calls": [{"call_id": c.call_id, "role": c.role.value, "unit_id": c.unit_id, "purpose": c.purpose,
                           "seq_from": c.started_seq, "seq_to": c.events_to_seq, "ok": c.ok,
                           "cost_usd": c.cost_usd, "turns": c.turns} for c in calls]}

    def get_call(self, call_id: str, part: str = "summary", page: int = 0) -> dict[str, Any]:
        state = self.state
        record = next((c for c in self._calls(state) if c.call_id == call_id), None)
        if record is None:
            raise ToolError(f"unknown call {call_id}")
        head = {"call_id": call_id, "role": record.role.value, "unit_id": record.unit_id, "purpose": record.purpose}
        if part == "summary":
            store = self.store()
            summary = store.summary(self.project_id, call_id) if store else None
            return {**head, "summary": summary or None, "ok": record.ok, "cost_usd": record.cost_usd,
                    "turns": record.turns, "seq_from": record.started_seq, "seq_to": record.events_to_seq}
        if part == "events":
            seqs = {s.step_id: s for s in build_steps(state)}.get(f"call:{call_id}")
            wanted = set(seqs.event_seqs) if seqs else set()
            return {**head, "events": [_mask_any(compact_event(ev)) for ev in state.history if ev.seq in wanted]}
        if part == "transcript":
            items = self.call_transcript(state, record)
            start = max(0, page) * TRANSCRIPT_PAGE
            return {**head, "page": page, "pages": max(1, -(-len(items) // TRANSCRIPT_PAGE)),
                    "items": _mask_any(items[start:start + TRANSCRIPT_PAGE])}
        if part in ("prompt", "message"):
            sent = self.call_prompt(call_id)
            if sent is None:
                raise ToolError("this call's prompt wasn't recorded")
            text = sent["system_prompt"] if part == "prompt" else sent["message"]
            return {**head, part: mask(text or "")}
        raise ToolError("part must be summary, transcript, prompt, message or events")

    def call_transcript(self, state: ProjectState, record: CallRecord) -> list[dict[str, Any]]:
        from sutra.runner.claude import cwd_slug
        from sutra.runner.transcript import read_transcript

        if self.claude_projects_dir is None or record.unit_id not in state.units:
            return []
        cwd = self.workspace / state.units[record.unit_id].path
        path = self.claude_projects_dir / cwd_slug(cwd) / f"{record.session_id}.jsonl"
        if not path.exists():
            path = next(iter(self.claude_projects_dir.glob(f"*/{record.session_id}.jsonl")), None)
        if path is None:
            return []
        return read_transcript(path, cwd=str(cwd), since=record.started_at, until=record.finished_at)

    def call_prompt(self, call_id: str) -> dict[str, Any] | None:
        db = self.workspace / STATE_DIR / "sutra.db"
        con = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)
        try:
            row = con.execute(
                "SELECT t.text, c.message FROM call_prompts c JOIN prompt_texts t ON t.hash = c.system_hash "
                "WHERE c.project_id = ? AND c.call_id = ?", (self.project_id, call_id)).fetchone()
        except sqlite3.Error:
            row = None
        finally:
            con.close()
        return None if row is None else {"system_prompt": row[0], "message": row[1]}

    def get_flow(self, level_unit_id: str | None = None) -> dict[str, Any]:
        state = self.state
        store = self.store()
        try:
            f = flow(state, level_unit_id, captions=store.captions(self.project_id) if store else None,
                     cards=store.cards(self.project_id) if store else None)
        except KeyError as exc:
            raise ToolError(str(exc)) from exc
        data = f.model_dump(mode="json", exclude={"meter"})
        for s in data["steps"]:  # the map: no event lists, they are one query_events away
            s.pop("event_seqs", None)
        return _mask_any(data)

    # ------------------------------------------------------------ workspace files (read-only)
    def _inside(self, raw: str) -> Path:
        if not raw or "\0" in raw:
            raise ToolError("give a path relative to the workspace")
        target = (self.workspace / raw).resolve()
        if not target.is_relative_to(self.workspace):
            raise ToolError(f"{raw} is outside the workspace")
        rel = target.relative_to(self.workspace)
        if rel.parts and rel.parts[0] == STATE_DIR:
            raise ToolError(f"{raw} is inside .sutra/, which is Sutra's own state")
        if (reason := self._sandbox.check_path(str(target), "read", None)) is not None:
            raise ToolError(reason)
        return target

    def list_files(self, glob: str = "**/*") -> dict[str, Any]:
        pattern = (glob or "**/*").replace("\\", "/").lstrip("/")
        out: list[dict[str, Any]] = []
        truncated = False
        for path in sorted(self.workspace.rglob("*")):
            rel = path.relative_to(self.workspace)
            if any(part in SKIP_DIRS for part in rel.parts) or not path.is_file():
                continue
            posix = rel.as_posix()
            short = pattern[3:] if pattern.startswith("**/") else pattern  # **/ also matches the top level
            if not (fnmatch.fnmatch(posix, pattern) or fnmatch.fnmatch(posix, short)
                    or fnmatch.fnmatch(path.name, short)):
                continue
            if len(out) >= MAX_FILES:
                truncated = True
                break
            out.append({"path": posix, "size": path.stat().st_size})
        return {"files": out, "truncated": truncated}

    def read_file(self, path: str, offset: int = 0, limit: int = FILE_LINES) -> dict[str, Any]:
        target = self._inside(path)
        if not target.is_file():
            raise ToolError(f"{path} doesn't exist")
        data = target.read_bytes()
        if b"\0" in data[:8192]:
            raise ToolError(f"{path} is a binary file ({len(data)} bytes)")
        lines = data.decode("utf-8", errors="replace").splitlines()
        offset, limit = max(0, int(offset)), max(1, min(FILE_LINES, int(limit)))
        chunk = lines[offset:offset + limit]
        return {"path": target.relative_to(self.workspace).as_posix(), "offset": offset, "lines": len(lines),
                "text": mask("\n".join(chunk)), "more": offset + limit < len(lines)}

    # ------------------------------------------------------------ dispatch (the MCP server and tests)
    def call(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        fn = {"query_events": self.query_events, "list_calls": self.list_calls, "get_call": self.get_call,
              "get_flow": self.get_flow, "list_files": self.list_files, "read_file": self.read_file}.get(name)
        if fn is None:
            raise ToolError(f"unknown tool {name}")
        return fn(**args)


def dumps(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False, default=str)


