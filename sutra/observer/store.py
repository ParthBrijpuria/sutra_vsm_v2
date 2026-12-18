"""The observer's own store: `<workspace>/.sutra/observer.db`, a separate SQLite file next to the run's `sutra.db`
(docs/observer.md, "Store"). Deleting it loses captions, cards, summaries, the meter and threads, nothing else:
everything regenerates. The run's event log is never written from here."""

from __future__ import annotations

import json
import sqlite3
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sutra.observer.context import Meter, ThreadMessage

OBSERVER_DB = "observer.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS captions (
    project_id TEXT NOT NULL, step_id TEXT NOT NULL, importance TEXT NOT NULL, caption TEXT NOT NULL,
    model TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL, PRIMARY KEY (project_id, step_id));
CREATE TABLE IF NOT EXISTS cards (
    project_id TEXT NOT NULL, lane_key TEXT NOT NULL, line TEXT NOT NULL, through_seq INTEGER NOT NULL,
    PRIMARY KEY (project_id, lane_key));
CREATE TABLE IF NOT EXISTS summaries (
    project_id TEXT NOT NULL, call_id TEXT NOT NULL, asked TEXT NOT NULL, did TEXT NOT NULL, decided TEXT NOT NULL,
    produced TEXT NOT NULL, links_json TEXT NOT NULL DEFAULT '[]', PRIMARY KEY (project_id, call_id));
CREATE TABLE IF NOT EXISTS meter (
    project_id TEXT PRIMARY KEY, cap_usd REAL NOT NULL, spent_usd REAL NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS meter_log (
    project_id TEXT NOT NULL, kind TEXT NOT NULL, cost_usd REAL NOT NULL, ts TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS progress (
    project_id TEXT PRIMARY KEY, captioned_through_seq INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS threads (
    thread_id INTEGER PRIMARY KEY AUTOINCREMENT, project_id TEXT NOT NULL, place TEXT NOT NULL,
    created_at TEXT NOT NULL, UNIQUE (project_id, place));
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT, thread_id INTEGER NOT NULL, role TEXT NOT NULL, text_md TEXT NOT NULL,
    evidence_json TEXT NOT NULL DEFAULT '[]', as_of_seq INTEGER NOT NULL DEFAULT 0, cost_usd REAL NOT NULL DEFAULT 0,
    ts TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS errors (
    project_id TEXT NOT NULL, ts TEXT NOT NULL, kind TEXT NOT NULL, detail TEXT NOT NULL);
"""


def _now() -> str:
    return datetime.now(UTC).isoformat()


class ObserverStore:
    """One project's observer.db. Small, synchronous writes under a lock (safe from any thread)."""

    def __init__(self, path: str | Path, *, default_cap_usd: float = 1.0, read_only: bool = False) -> None:
        self.path = Path(path)
        self.default_cap_usd = default_cap_usd
        if read_only:
            self._db = sqlite3.connect(f"file:{self.path.as_posix()}?mode=ro", uri=True, check_same_thread=False)
        else:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self._db = sqlite3.connect(self.path, check_same_thread=False)
            self._db.executescript(SCHEMA)
        self._lock = threading.Lock()

    @classmethod
    def for_workspace(cls, workspace: str | Path, **kw: Any) -> ObserverStore:
        return cls(Path(workspace) / ".sutra" / OBSERVER_DB, **kw)

    def close(self) -> None:
        with self._lock:
            self._db.close()

    def _rows(self, sql: str, args: tuple = ()) -> list[tuple]:
        with self._lock:
            return self._db.execute(sql, args).fetchall()

    def _write(self, sql: str, rows: list[tuple] | tuple) -> None:
        with self._lock, self._db:
            if isinstance(rows, list):
                self._db.executemany(sql, rows)
            else:
                self._db.execute(sql, rows)

    # ------------------------------------------------------------ captions, cards, summaries
    def captions(self, project_id: str) -> dict[str, tuple[str, str]]:
        return {sid: (imp, cap) for sid, imp, cap in self._rows(
            "SELECT step_id, importance, caption FROM captions WHERE project_id = ?", (project_id,))}

    def put_captions(self, project_id: str, items: list[tuple[str, str, str]], model: str = "") -> None:
        now = _now()
        self._write("INSERT OR REPLACE INTO captions VALUES (?, ?, ?, ?, ?, ?)",
                    [(project_id, sid, imp, cap, model, now) for sid, imp, cap in items])

    def cards(self, project_id: str) -> dict[str, str]:
        return dict(self._rows("SELECT lane_key, line FROM cards WHERE project_id = ?", (project_id,)))

    def put_cards(self, project_id: str, items: list[tuple[str, str]], through_seq: int) -> None:
        self._write("INSERT OR REPLACE INTO cards VALUES (?, ?, ?, ?)",
                    [(project_id, key, line, through_seq) for key, line in items])

    def summary(self, project_id: str, call_id: str) -> dict[str, Any] | None:
        rows = self._rows("SELECT asked, did, decided, produced, links_json FROM summaries "
                          "WHERE project_id = ? AND call_id = ?", (project_id, call_id))
        if not rows:
            return None
        asked, did, decided, produced, links = rows[0]
        return {"call_id": call_id, "asked": asked, "did": did, "decided": decided, "produced": produced,
                "links": json.loads(links)}

    def put_summary(self, project_id: str, call_id: str, *, asked: str, did: str, decided: str, produced: str,
                    links: list | None = None) -> None:
        self._write("INSERT OR REPLACE INTO summaries VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (project_id, call_id, asked, did, decided, produced, json.dumps(links or [])))

    # ------------------------------------------------------------ progress
    def captioned_through(self, project_id: str) -> int:
        rows = self._rows("SELECT captioned_through_seq FROM progress WHERE project_id = ?", (project_id,))
        return rows[0][0] if rows else 0

    def set_captioned_through(self, project_id: str, seq: int) -> None:
        self._write("INSERT OR REPLACE INTO progress VALUES (?, ?)", (project_id, seq))

    def has_data(self, project_id: str) -> bool:
        return bool(self._rows("SELECT 1 FROM progress WHERE project_id = ?", (project_id,)))

    # ------------------------------------------------------------ the meter (never the project's budget)
    def meter(self, project_id: str) -> Meter:
        rows = self._rows("SELECT cap_usd, spent_usd FROM meter WHERE project_id = ?", (project_id,))
        cap, spent = rows[0] if rows else (self.default_cap_usd, 0.0)
        return Meter(spent_usd=round(spent, 4), cap_usd=round(cap, 4), capped=spent >= cap - 1e-9)

    def remaining(self, project_id: str) -> float:
        m = self.meter(project_id)
        return max(0.0, m.cap_usd - m.spent_usd)

    def _ensure_meter(self, project_id: str) -> None:
        self._write("INSERT OR IGNORE INTO meter VALUES (?, ?, 0)", (project_id, self.default_cap_usd))

    def charge(self, project_id: str, kind: str, cost_usd: float) -> Meter:
        self._ensure_meter(project_id)
        cost = max(0.0, float(cost_usd))
        with self._lock, self._db:
            self._db.execute("UPDATE meter SET spent_usd = spent_usd + ? WHERE project_id = ?", (cost, project_id))
            self._db.execute("INSERT INTO meter_log VALUES (?, ?, ?, ?)", (project_id, kind, cost, _now()))
        return self.meter(project_id)

    def raise_cap(self, project_id: str, add_usd: float) -> Meter:
        self._ensure_meter(project_id)
        self._write("UPDATE meter SET cap_usd = cap_usd + ? WHERE project_id = ?", (max(0.0, add_usd), project_id))
        return self.meter(project_id)

    # ------------------------------------------------------------ threads
    def thread_id(self, project_id: str, place: str, *, create: bool = True) -> int | None:
        rows = self._rows("SELECT thread_id FROM threads WHERE project_id = ? AND place = ?", (project_id, place))
        if rows or not create:
            return rows[0][0] if rows else None
        self._write("INSERT OR IGNORE INTO threads (project_id, place, created_at) VALUES (?, ?, ?)",
                    (project_id, place, _now()))
        return self.thread_id(project_id, place, create=False)

    def messages(self, project_id: str, place: str) -> list[ThreadMessage]:
        tid = self.thread_id(project_id, place, create=False)
        if tid is None:
            return []
        return [ThreadMessage(role=role, text_md=text, evidence=json.loads(ev), as_of_seq=seq, cost_usd=cost,
                              ts=datetime.fromisoformat(ts))
                for role, text, ev, seq, cost, ts in self._rows(
                    "SELECT role, text_md, evidence_json, as_of_seq, cost_usd, ts FROM messages "
                    "WHERE thread_id = ? ORDER BY id", (tid,))]

    def add_message(self, project_id: str, place: str, msg: ThreadMessage) -> ThreadMessage:
        tid = self.thread_id(project_id, place)
        ts = msg.ts or datetime.now(UTC)
        self._write("INSERT INTO messages (thread_id, role, text_md, evidence_json, as_of_seq, cost_usd, ts) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (tid, msg.role, msg.text_md, json.dumps(msg.evidence), msg.as_of_seq, msg.cost_usd, ts.isoformat()))
        return msg.model_copy(update={"ts": ts})

    # ------------------------------------------------------------ errors
    def log_error(self, project_id: str, kind: str, detail: str) -> None:
        self._write("INSERT INTO errors VALUES (?, ?, ?, ?)", (project_id, _now(), kind, detail[:4000]))

    def errors(self, project_id: str) -> list[tuple[str, str, str]]:
        return self._rows("SELECT ts, kind, detail FROM errors WHERE project_id = ? ORDER BY rowid", (project_id,))
