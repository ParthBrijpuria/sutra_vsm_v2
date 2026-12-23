"""The library inside a running Sutra: follows the live event feed (like the observer), so the engine doesn't know it.

- a project becomes Ready: its deliverables, method and lessons go in; it fails (after the analysis): its lessons do;
- a design is approved: what it reuses counts as reused;
- at start: projects that finished while nobody was watching (a crash in between) are caught up. Projects that finished
  before this library existed are not added.
A library that breaks never stops a project: every step is logged and skipped on error.
"""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import Any

from sutra.core import events as ev
from sutra.core.domain import ProjectStatus
from sutra.library.harvest import harvest
from sutra.library.models import Match
from sutra.library.outcomes import NOTHING, UnitOutcome, outcomes, past_work
from sutra.library.store import LibraryStore

log = logging.getLogger("sutra.library")


def ends_work(e: Any) -> bool:
    """The moments worth storing: Ready, and Failed once its analysis is written."""
    return isinstance(e, ev.FailureAnalysed) or (
        isinstance(e, ev.ProjectStatusChanged) and e.status == ProjectStatus.READY)


def reused(history: list) -> list:
    """What the project's latest intake analysis takes from the library (use or adapt)."""
    analysis = next((e.analysis for e in reversed(history)
                     if isinstance(e, ev.AnalysisRecorded) and e.analysis.reuse), None)
    return [r for r in analysis.reuse if r.use != "ignore"] if analysis else []


class Library:
    def __init__(self, engine: Any, home: str | Path) -> None:
        self.engine = engine
        self.root = Path(home) / "library"
        self._store: LibraryStore | None = None
        self._feed: asyncio.Task | None = None
        self._outcomes: dict[str, tuple[int, list[UnitOutcome]]] = {}  # project -> its last seq, and what that gives
        for driver in engine.drivers:
            if hasattr(driver, "library"):  # S4's intake driver asks it what we already have
                driver.library = self
            if hasattr(driver, "past_work"):  # whoever estimates asks what similar work took
                driver.past_work = self.past_work

    @property
    def enabled(self) -> bool:
        return self.engine.settings.library_enabled

    @property
    def store(self) -> LibraryStore:
        if self._store is None:
            self._store = LibraryStore(self.root)
        return self._store

    def find(self, goal: str, summary: str = "", *, exclude_project: str = "") -> list[Match]:
        return self.store.find(goal, summary, exclude_project=exclude_project) if self.enabled else []

    def past_work(self, goal: str, model: str) -> str:
        """What similar units of finished projects used, as one prompt line. A log that can't be read is left out."""
        if not self.enabled:
            return NOTHING
        for pid, orch in list(self.engine.projects.items()):
            if self._outcomes.get(pid, (None,))[0] != orch.state.last_seq:
                try:
                    found = outcomes(orch.state.history)
                except Exception:  # noqa: BLE001  one odd project must not stop the others
                    log.warning("library: no outcomes from %s", pid, exc_info=True)
                    found = []
                self._outcomes[pid] = (orch.state.last_seq, found)
        return past_work([o for _, found in self._outcomes.values() for o in found], goal, model)

    # ------------------------------------------------------------ the feed
    def start(self) -> None:
        if self._feed is None:
            sub = self.engine.hub.subscribe(None)  # before the catch-up: no gap
            self._feed = asyncio.create_task(self._watch(sub), name="library-feed")

    async def aclose(self) -> None:
        if self._feed is not None:
            self._feed.cancel()
            await asyncio.gather(self._feed, return_exceptions=True)
            self._feed = None
        if self._store is not None:
            self._store.close()
            self._store = None

    async def _watch(self, sub: Any) -> None:
        try:
            for pid, orch in list(self.engine.projects.items()):
                await self._try(self._catch_up, pid, orch)
            async for e in sub:
                if ends_work(e):
                    await self._try(self.add, e.project_id, e.seq)
                elif isinstance(e, ev.DesignDecided) and e.approved:
                    await self._try(self._count_reuse, e.project_id)
        finally:
            sub.close()

    async def _try(self, step: Any, pid: str, *args: Any) -> None:
        try:
            await step(pid, *args)
        except Exception:  # noqa: BLE001  one odd project must not stop the others
            log.warning("library: project %s skipped", pid, exc_info=True)

    async def _catch_up(self, pid: str, orch: Any) -> None:
        last = next((e for e in reversed(orch.state.history) if ends_work(e)), None)
        if last is not None and last.ts > self.store.since and last.seq > self.store.seen(pid):
            await self.add(pid, last.seq)

    async def add(self, pid: str, seq: int) -> list[str]:
        """Store what the project left behind as of event `seq`. While the library is off nothing is stored, now or
        when it is turned on again."""
        saved: list[str] = []
        if self.enabled:
            history = [e for e in await self.engine.hub.read(pid) if e.seq <= seq]
            workspace = next(e.workspace for e in history if isinstance(e, ev.ProjectCreated))
            ready = any(isinstance(e, ev.ProjectStatusChanged) and e.seq == seq for e in history)
            drafts = await asyncio.to_thread(harvest, history, workspace)
            saved = await asyncio.to_thread(lambda: self.store.save(pid, drafts, replace=ready))
            await self._count_reuse(pid, history)  # again, in case the approval was missed
        self.store.mark_seen(pid, seq)
        return saved

    async def _count_reuse(self, pid: str, history: list | None = None) -> None:
        history = history if history is not None else await self.engine.hub.read(pid)
        if not any(isinstance(e, ev.DesignDecided) and e.approved for e in history):
            return
        name = next(e.name for e in history if isinstance(e, ev.ProjectCreated))
        for r in reused(history):
            self.store.record_reuse(r.item_id, pid, name)
