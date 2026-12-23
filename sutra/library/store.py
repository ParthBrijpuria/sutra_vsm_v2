"""The library's storage: `<home>/library/library.db`, and each item's files under `<home>/library/items/<id>/`.

Search uses SQLite's FTS5; a Python build without it falls back to plain substring search, with the same results for
whole words. Small, synchronous operations under a lock (safe from any thread), like the observer's store.
"""

from __future__ import annotations

import hashlib
import json
import logging
import shutil
import sqlite3
import threading
from datetime import UTC, datetime
from pathlib import Path

from sutra.library.match import CLOSE, closeness, words
from sutra.library.models import Draft, Item, Match

log = logging.getLogger("sutra.library")

SCHEMA = """
CREATE TABLE IF NOT EXISTS items (
    id TEXT PRIMARY KEY, kind TEXT NOT NULL, project_id TEXT NOT NULL, project_name TEXT NOT NULL,
    title TEXT NOT NULL, what TEXT NOT NULL, goal TEXT NOT NULL, summary TEXT NOT NULL DEFAULT '',
    data_json TEXT NOT NULL DEFAULT '{}', digest TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS reuses (
    item_id TEXT NOT NULL, project_id TEXT NOT NULL, project_name TEXT NOT NULL, at TEXT NOT NULL,
    PRIMARY KEY (item_id, project_id));
CREATE TABLE IF NOT EXISTS seen (project_id TEXT PRIMARY KEY, seq INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS removed (item_id TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""
FTS = "CREATE VIRTUAL TABLE IF NOT EXISTS items_fts USING fts5(id UNINDEXED, body, tokenize='porter unicode61')"
CANDIDATES = 60
MAX_MATCHES = 5
MAX_ARTIFACTS = 2  # per earlier project, so one big project can't crowd out its own method and lessons
KIND_ORDER = {"artifact": 0, "method": 1, "lesson": 2}  # existing artifact, then method or script, then lessons


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _body(i: Item) -> str:
    return "\n".join([i.title, i.what, i.goal, i.summary, i.project_name])


class LibraryStore:
    def __init__(self, root: str | Path, *, fts: bool = True) -> None:
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._db = sqlite3.connect(self.root / "library.db", check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._db.executescript(SCHEMA)
        self._db.execute("INSERT OR IGNORE INTO meta VALUES ('since', ?)", (_now(),))
        self.fts = fts and self._open_fts()
        self._db.commit()

    def _open_fts(self) -> bool:
        try:
            self._db.execute(FTS)
            count = "SELECT (SELECT COUNT(*) FROM items) = (SELECT COUNT(*) FROM items_fts)"
            if not self._db.execute(count).fetchone()[0]:  # items stored while FTS5 was missing
                self._db.execute("DELETE FROM items_fts")
                for i in self._items("SELECT * FROM items"):
                    self._db.execute("INSERT INTO items_fts VALUES (?, ?)", (i.id, _body(i)))
        except sqlite3.OperationalError as exc:
            log.info("no FTS5 in this SQLite (%s): the library searches without it", exc)
            return False
        return True

    def close(self) -> None:
        with self._lock:
            self._db.close()

    # ------------------------------------------------------------ reading
    def _items(self, sql: str, args: tuple = ()) -> list[Item]:
        out = []
        for r in self._db.execute(sql, args).fetchall():
            by = [x["project_name"] for x in self._db.execute(
                "SELECT project_name FROM reuses WHERE item_id = ? ORDER BY at DESC", (r["id"],))]
            out.append(Item(id=r["id"], kind=r["kind"], project_id=r["project_id"], project_name=r["project_name"],
                            title=r["title"], what=r["what"], goal=r["goal"], summary=r["summary"],
                            data=json.loads(r["data_json"]), created_at=r["created_at"], updated_at=r["updated_at"],
                            reused=len(by), reused_by=by))
        return out

    def get(self, item_id: str) -> Item | None:
        with self._lock:
            return next(iter(self._items("SELECT * FROM items WHERE id = ?", (item_id,))), None)

    def files_dir(self, item_id: str) -> Path:
        return self.root / "items" / item_id / "files"

    def _ranked(self, terms: list[str], *, every: bool) -> list[Item]:
        """Items with any (or every) of these words, best first."""
        if self.fts:
            query = (" AND " if every else " OR ").join(f'"{t}"*' for t in terms)
            return self._items("SELECT items.* FROM items_fts JOIN items ON items.id = items_fts.id "
                               "WHERE items_fts MATCH ? ORDER BY items_fts.rank LIMIT ?", (query, CANDIDATES))
        found = []
        for i in self._items("SELECT * FROM items ORDER BY updated_at DESC"):
            body = _body(i).lower()
            hits = sum(t in body for t in terms)
            if hits == len(terms) or (hits and not every):
                found.append((hits, i))
        return [i for _, i in sorted(found, key=lambda x: -x[0])][:CANDIDATES]

    def search(self, text: str = "", kind: str | None = None) -> list[Item]:
        """For a person looking: every word must be there (as a word's start); without text, newest first."""
        terms = [w for w in "".join(c if c.isalnum() else " " for c in text.lower()).split()]
        with self._lock:
            found = (self._ranked(terms, every=True) if terms
                     else self._items("SELECT * FROM items ORDER BY updated_at DESC, title"))
        return [i for i in found if kind is None or i.kind == kind]

    def find(self, goal: str, summary: str = "", *, exclude_project: str = "") -> list[Match]:
        """The few items close to a new goal, best first; nothing when nothing is close (see `match`)."""
        terms = list(dict.fromkeys([*words(goal), *words(goal).values(), *words(summary).values()]))
        if not terms:
            return []
        with self._lock:
            candidates = self._ranked(terms, every=False)
        matches = []
        for i in candidates:
            score, why = closeness(goal, summary, i)
            if score >= CLOSE and i.project_id != exclude_project:
                matches.append(Match(item=i, score=round(score, 3), why=why))
        best: dict[str, float] = {}
        for m in matches:
            best[m.item.project_id] = max(best.get(m.item.project_id, 0), m.score)
        matches.sort(key=lambda m: m.item.updated_at, reverse=True)  # equally close: the newest project first
        newest = list(dict.fromkeys(m.item.project_id for m in matches))
        matches.sort(key=lambda m: (-best[m.item.project_id], newest.index(m.item.project_id), KIND_ORDER[m.item.kind], -m.score))
        out: list[Match] = []
        for m in matches:
            same = [x for x in out if x.item.project_id == m.item.project_id and x.item.kind == "artifact"]
            if m.item.kind != "artifact" or len(same) < MAX_ARTIFACTS:
                out.append(m)
        return out[:MAX_MATCHES]

    # ------------------------------------------------------------ writing
    def save(self, project_id: str, drafts: list[Draft], *, replace: bool) -> list[str]:
        """Store a project's items. The same item again is an update; with `replace`, the project's items that are
        no longer among the drafts go. What the user deleted stays deleted."""
        saved = []
        with self._lock, self._db:  # all of it or nothing
            removed = {r[0] for r in self._db.execute("SELECT item_id FROM removed")}
            for d in drafts:
                if d.item.id in removed:
                    continue
                digest = _digest(d)
                if d.item.kind == "artifact" and digest and self._db.execute(
                        "SELECT 1 FROM items WHERE digest = ? AND project_id != ?", (digest, project_id)).fetchone():
                    continue  # reused as it was: the original is already here
                self._copy(d)
                i, now = d.item, _now()
                self._db.execute(
                    "INSERT INTO items VALUES (?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET "
                    "project_name=excluded.project_name, title=excluded.title, what=excluded.what, goal=excluded.goal, "
                    "summary=excluded.summary, data_json=excluded.data_json, digest=excluded.digest, "
                    "updated_at=excluded.updated_at",
                    (i.id, i.kind, i.project_id, i.project_name, i.title, i.what, i.goal, i.summary,
                     json.dumps(i.data, ensure_ascii=False), digest, now, now))
                if self.fts:
                    self._db.execute("DELETE FROM items_fts WHERE id = ?", (i.id,))
                    self._db.execute("INSERT INTO items_fts VALUES (?, ?)", (i.id, _body(i)))
                saved.append(i.id)
            if replace:
                for (old,) in self._db.execute("SELECT id FROM items WHERE project_id = ?", (project_id,)).fetchall():
                    if old not in saved:
                        self._drop(old)
        return saved

    def _copy(self, d: Draft) -> None:
        target = self.files_dir(d.item.id)
        shutil.rmtree(target, ignore_errors=True)
        kept = []
        for src, rel in d.files:
            try:
                (target / rel).parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(src, target / rel)
                kept.append({"path": rel, "size": src.stat().st_size})
            except OSError as exc:  # gone or held open: the item is still worth keeping
                log.warning("library: %s not copied: %s", src, exc)
        d.item.data["files"] = kept

    def _drop(self, item_id: str) -> None:
        self._db.execute("DELETE FROM items WHERE id = ?", (item_id,))
        if self.fts:
            self._db.execute("DELETE FROM items_fts WHERE id = ?", (item_id,))
        shutil.rmtree(self.files_dir(item_id).parent, ignore_errors=True)

    def delete(self, item_id: str) -> bool:
        with self._lock:
            if self.get(item_id) is None:
                return False
            self._drop(item_id)
            self._db.execute("DELETE FROM reuses WHERE item_id = ?", (item_id,))
            self._db.execute("INSERT OR IGNORE INTO removed VALUES (?)", (item_id,))
            self._db.commit()
            return True

    def record_reuse(self, item_id: str, project_id: str, project_name: str) -> None:
        """Once per project, however often it is recorded."""
        with self._lock:
            self._db.execute("INSERT OR IGNORE INTO reuses VALUES (?,?,?,?)", (item_id, project_id, project_name, _now()))
            self._db.commit()

    # ------------------------------------------------------------ what was already looked at
    @property
    def since(self) -> datetime:
        with self._lock:
            return datetime.fromisoformat(self._db.execute("SELECT value FROM meta WHERE key = 'since'").fetchone()[0])

    def seen(self, project_id: str) -> int:
        with self._lock:
            row = self._db.execute("SELECT seq FROM seen WHERE project_id = ?", (project_id,)).fetchone()
            return row[0] if row else 0

    def mark_seen(self, project_id: str, seq: int) -> None:
        with self._lock:
            self._db.execute("INSERT OR REPLACE INTO seen VALUES (?, ?)", (project_id, seq))
            self._db.commit()


def _digest(d: Draft) -> str:
    """The same for the same contents, wherever the files lie. Empty without files."""
    try:
        parts = sorted(hashlib.sha256(src.read_bytes()).hexdigest() for src, _ in d.files)
    except OSError:
        return ""
    return hashlib.sha256("".join(parts).encode()).hexdigest() if parts else ""
