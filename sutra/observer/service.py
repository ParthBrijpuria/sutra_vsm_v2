"""The observer at work (docs/observer.md): captions after each finished call, questions about the run, the meter.

Hard rules: it never appends to the run's event log, never enqueues engine jobs, never writes in the workspace
except its own `.sutra/observer.db`, and the run never waits on it. Its calls go through `ObserverRunner`, never
`MeteredRunner` or the ledger; what they cost goes on its own meter (`settings.observer_cap_usd` per project).
"""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from collections.abc import Callable
from typing import Any

from sutra.core import events as e
from sutra.observer import agents
from sutra.observer.context import AskContext, CaptionContext, Meter, Step, StepContext, ThreadMessage
from sutra.observer.runner import ObserverCallError
from sutra.observer.steps import _subtree_owner, build_steps, compact_event, flow, lane_of
from sutra.observer.store import OBSERVER_DB, ObserverStore
from sutra.observer.tools import ObserverTools, mask
from sutra.workspace.sandbox import STATE_DIR
from sutra.store.calls import CallRecord, unit_calls

log = logging.getLogger("sutra.observer")

BATCH_STEPS = 20  # steps per caption call (a backfill runs several)
TRANSCRIPT_CHARS = 6000
MIN_CALL_USD = 0.005  # less than this left on the meter: treat as capped
NO_EVIDENCE = "\n\n_No evidence found in the log for this answer._"


class ObserverCapped(Exception):
    """The observer's meter is at its cap: raise it to ask again."""


class ObserverUnavailable(Exception):
    """No observer runner is configured."""


class _CostTap:
    """The runner the agents see: records what each call cost (the agents return only the parsed document)."""

    def __init__(self, inner: Any) -> None:
        self.inner = inner
        self.cost = 0.0

    async def run(self, prompt: str, message: str, **kw: Any):
        try:
            parsed, cost = await self.inner.run(prompt, message, **kw)
        except ObserverCallError as exc:
            self.cost += exc.cost_usd
            raise
        self.cost += cost
        return parsed, cost


def _transcript_text(items: list[dict[str, Any]], limit: int = TRANSCRIPT_CHARS) -> str:
    lines = []
    for it in items:
        kind = it.get("kind") or it.get("type") or ""
        text = it.get("text") or it.get("summary") or it.get("name") or ""
        if not text and it.get("input") is not None:
            text = str(it.get("input"))
        if text:
            lines.append(f"[{kind}] {str(text).strip()}")
    out = mask("\n".join(lines))
    return out if len(out) <= limit else out[: limit // 2] + "\n…[trimmed]…\n" + out[-limit // 2:]


class Observer:
    """One per Sutra process. `runner` is an unscoped ClaudeObserverRunner (or a fake with `run`, and optionally
    `scope(workspace, project_id)`); `agents_module` lets tests swap VSM's agents."""

    def __init__(self, engine: Any, runner: Any, *, claude_projects_dir: Any = None, agents_module: Any = agents,
                 settings: Callable[[], Any] | None = None) -> None:
        self.engine = engine
        self.runner = runner
        self.claude_projects_dir = claude_projects_dir
        self.agents = agents_module
        self._settings = settings or (lambda: engine.settings)
        self._stores: dict[str, ObserverStore] = {}
        self._tasks: dict[str, asyncio.Task] = {}
        self._again: set[str] = set()
        self._noted: dict[str, str] = {}
        self._skipped: dict[str, set[str]] = {}  # steps a caption job returned nothing for (not retried this run)
        self._feed: asyncio.Task | None = None
        self.listeners: set[Callable[[str, dict[str, Any]], None]] = set()

    # ------------------------------------------------------------ plumbing
    def _orch(self, pid: str) -> Any:
        orch = self.engine.projects.get(pid)
        if orch is None:
            raise KeyError(pid)
        return orch

    def store(self, pid: str) -> ObserverStore:
        st = self._stores.get(pid)
        if st is None:
            ws = self._orch(pid).state.project.workspace
            cap = float(getattr(self._settings(), "observer_cap_usd", 1.0))
            st = self._stores[pid] = ObserverStore.for_workspace(ws, default_cap_usd=cap)
        return st

    def _model(self, kind: str) -> str:
        models = getattr(self._settings(), "observer_models", None) or {}
        return models.get(kind) or {"caption": "haiku", "ask": "sonnet"}[kind]

    def _runner_for(self, pid: str) -> _CostTap:
        scope = getattr(self.runner, "scope", None)
        inner = scope(self._orch(pid).state.project.workspace, pid) if scope else self.runner
        return _CostTap(inner)

    def tools(self, pid: str) -> ObserverTools:
        s = self._orch(pid).state
        return ObserverTools(s.project.workspace, pid, claude_projects_dir=self.claude_projects_dir, state=s,
                             store=self.store(pid))

    def publish(self, pid: str, kind: str, **body: Any) -> None:
        frame = {"type": "observer", "kind": kind, "project_id": pid, **body}
        for fn in list(self.listeners):
            try:
                fn(pid, frame)
            except Exception:  # noqa: BLE001  a closed stream must not break the observer
                log.debug("observer listener failed", exc_info=True)

    def meter(self, pid: str) -> Meter:
        return self.store(pid).meter(pid)

    def _charge(self, pid: str, kind: str, cost: float) -> Meter:
        m = self.store(pid).charge(pid, kind, cost)
        self.publish(pid, "meter", meter=m.model_dump())
        return m

    def _capped(self, pid: str) -> bool:
        return self.store(pid).remaining(pid) < MIN_CALL_USD

    # ------------------------------------------------------------ the trigger (the live event feed)
    def start(self) -> None:
        if self._feed is None:
            self._feed = asyncio.create_task(self._watch(), name="observer-feed")
        for pid, orch in list(self.engine.projects.items()):  # projects already observed: finish their captions
            try:
                ws = orch.state.project.workspace if orch.state.project else None
                if ws and (Path(ws) / STATE_DIR / OBSERVER_DB).exists() and self.pending_steps(pid):
                    self.kick(pid)
            except Exception:  # noqa: BLE001  one odd project must not stop the others
                log.warning("observer start for %s failed", pid, exc_info=True)

    async def _watch(self) -> None:
        sub = self.engine.hub.subscribe(None)
        try:
            async for ev in sub:
                if isinstance(ev, e.AgentCallFinished):
                    self.kick(ev.project_id)
        finally:
            sub.close()

    def note(self, pid: str, kind: str, reason: str) -> None:
        """Why the observer didn't caption: the server log and observer.db, once per reason per project."""
        if self._noted.get(pid) == reason:
            return
        self._noted[pid] = reason
        log.warning("observer %s for %s: %s", kind, pid, reason)
        try:
            self.store(pid).log_error(pid, kind, reason)
        except Exception:  # noqa: BLE001  a project that isn't loaded has no store to write to
            log.debug("could not record observer note", exc_info=True)

    def kick(self, pid: str) -> None:
        """Caption what's new. One job per project at a time; a kick while one runs makes it go again after."""
        if self.runner is None:  # no observer runner configured (tests, or a build without the CLI)
            self.note(pid, "caption", "no observer runner (a fake runner, or the CLI isn't configured)")
            return
        task = self._tasks.get(pid)
        if task is not None and not task.done():
            self._again.add(pid)
            return
        self._tasks[pid] = asyncio.create_task(self._caption_loop(pid), name=f"observer-caption-{pid}")

    async def _caption_loop(self, pid: str) -> None:
        try:
            while True:
                self._again.discard(pid)
                more = await self.caption_once(pid)
                if not more and pid not in self._again:
                    return
        except Exception as exc:  # noqa: BLE001  the run never notices the observer failing
            log.warning("observer caption job for %s failed: %s", pid, exc)
            try:
                self.store(pid).log_error(pid, "caption", repr(exc))
            except Exception:  # noqa: BLE001
                pass

    async def aclose(self) -> None:
        tasks = [t for t in [self._feed, *self._tasks.values()] if t is not None and not t.done()]
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        for st in self._stores.values():
            st.close()
        self._stores.clear()

    # ------------------------------------------------------------ captions
    def pending_steps(self, pid: str, steps: list[Step] | None = None) -> list[Step]:
        """Finished steps with no caption yet, oldest first (a call still running waits for its finish)."""
        state = self._orch(pid).state
        done = self.store(pid).captions(pid)
        skipped = self._skipped.get(pid, set())
        running = set(state.calls_in_flight)
        return [s for s in (steps if steps is not None else build_steps(state))
                if s.step_id not in done and s.step_id not in skipped and not (s.call_id and s.call_id in running)]

    def caption_context(self, pid: str, batch: list[Step]) -> CaptionContext:
        state = self._orch(pid).state
        root = state.project.root_unit_id
        by_seq = {ev.seq: ev for ev in state.history}
        records: dict[str, CallRecord] = {}
        for uid in {s.unit_id for s in batch if s.kind == "call" and s.unit_id}:
            records.update({c.call_id: c for c in unit_calls(state, uid)})
        tools = ObserverTools(state.project.workspace, pid, claude_projects_dir=self.claude_projects_dir, state=state)
        cards = self.store(pid).cards(pid)
        items: list[StepContext] = []
        lanes: dict[str, str] = {}
        for s in batch:
            events = [by_seq[q] for q in s.event_seqs if q in by_seq]
            level = s.unit_id if s.unit_id in state.units else root
            lane = lane_of(state, s, events, level) or "s3"
            key = f"{level}/{lane}"
            lanes[key] = _lane_title(state, level, lane)
            parent = state.units[level].parent_id if level in state.units else None
            if parent:  # the unit's lane one level up: its card says what the unit did
                owner = _subtree_owner(state, s.unit_id, parent)
                if owner:
                    lanes[f"{parent}/unit:{owner}"] = state.units[owner].title
            transcript = ""
            if s.kind == "call" and s.call_id in records:
                try:
                    transcript = _transcript_text(tools.call_transcript(state, records[s.call_id]))
                except Exception:  # noqa: BLE001  a missing or odd transcript: caption from the events
                    transcript = ""
            items.append(StepContext(step=s.model_copy(update={"lane_id": lane}), lane_key=key, transcript=transcript,
                                     events=[mask_event(compact_event(ev)) for ev in events]))
        identity = state.identity.summary or state.identity.statement if state.identity else ""
        return CaptionContext(project_id=pid, goal=state.project.goal, identity_summary=identity, steps=items,
                              cards={k: v for k, v in cards.items() if k in lanes}, lanes=lanes,
                              max_cost_usd=min(agents.CAPTION_MAX_USD, self.store(pid).remaining(pid)))

    async def caption_once(self, pid: str) -> bool:
        """One caption call over the oldest uncaptioned steps. True when more are waiting."""
        if pid not in self.engine.projects:
            log.warning("observer caption for %s: project not loaded", pid)
            return False
        store = self.store(pid)
        if self._capped(pid):
            self.note(pid, "caption", "capped: the observer's meter is at its cap")
            return False
        state = self._orch(pid).state
        steps = build_steps(state)
        pending = self.pending_steps(pid, steps)
        if not pending:
            store.set_captioned_through(pid, state.last_seq)
            return False
        batch = pending[:BATCH_STEPS]
        ctx = self.caption_context(pid, batch)
        tap = self._runner_for(pid)
        try:
            result = await self.agents.caption(tap, ctx)
        except Exception as exc:  # noqa: BLE001
            if tap.cost:
                self._charge(pid, "caption", tap.cost)
            store.log_error(pid, "caption", repr(exc))
            self._skipped.setdefault(pid, set()).update(s.step_id for s in batch)
            return len(pending) > len(batch) and not self._capped(pid)
        self._charge(pid, "caption", tap.cost)
        trouble = {s.step_id for s in batch if s.trouble is not None or s.is_split}
        captions = [(c.step_id, "key" if c.step_id in trouble else c.importance, c.caption) for c in result.steps]
        store.put_captions(pid, captions, model=self._model("caption"))
        missing = {s.step_id for s in batch} - {c[0] for c in captions}
        self._skipped.setdefault(pid, set()).update(missing)
        through = max(s.seq_to for s in batch)
        if result.cards:
            store.put_cards(pid, [(c.lane_key, c.line) for c in result.cards], through)
        for summ in result.summaries:
            store.put_summary(pid, summ.call_id, asked=summ.asked, did=summ.did, decided=summ.decided,
                              produced=summ.produced)
        store.set_captioned_through(pid, max(store.captioned_through(pid), through))
        if captions:
            self.publish(pid, "captions", captions=[{"step_id": s, "importance": i, "caption": c}
                                                    for s, i, c in captions],
                         captioned_through_seq=store.captioned_through(pid))
        if result.cards:
            self.publish(pid, "cards", cards=[c.model_dump() for c in result.cards])
        for summ in result.summaries:
            self.publish(pid, "summary", call_id=summ.call_id, summary=summ.model_dump())
        return len(pending) > len(batch) and not self._capped(pid)

    # ------------------------------------------------------------ reads (the API)
    def flow(self, pid: str, level: str | None = None) -> dict[str, Any]:
        """The Flow at a level; any read with uncaptioned finished steps starts a caption job (the backfill)."""
        state = self._orch(pid).state
        store = self.store(pid)
        if self.pending_steps(pid):  # backfill, or anything a dropped trigger left behind
            self.kick(pid)
        f = flow(state, level, captions=store.captions(pid), cards=unit_lane_cards(state, store.cards(pid)),
                 meter=store.meter(pid), captioned_through_seq=store.captioned_through(pid))
        return f.model_dump(mode="json")

    def summary(self, pid: str, call_id: str) -> dict[str, Any]:
        got = self.store(pid).summary(pid, call_id)
        if got is None:
            return {"pending": True}
        got.pop("links", None)
        return got

    def thread(self, pid: str, place: str) -> list[dict[str, Any]]:
        return [m.model_dump(mode="json") for m in self.store(pid).messages(pid, place)]

    def raise_cap(self, pid: str, add_usd: float) -> Meter:
        m = self.store(pid).raise_cap(pid, add_usd)
        self.publish(pid, "meter", meter=m.model_dump())
        if not m.capped:
            self.kick(pid)  # captioning picks up where the cap stopped it
        return m

    # ------------------------------------------------------------ ask
    def ask_context(self, pid: str, place: str, question: str, selected_step_id: str | None,
                    history: list[ThreadMessage]) -> AskContext:
        state = self._orch(pid).state
        store = self.store(pid)
        tools = self.tools(pid)
        ctx = AskContext(project_id=pid, goal=state.project.goal, place=place, question=question, history=history,
                         as_of_seq=state.last_seq, selected_step_id=selected_step_id,
                         max_cost_usd=min(agents.ASK_MAX_USD, store.remaining(pid)))
        if place.startswith("call:"):
            call_id = place.removeprefix("call:")
            got = tools.get_call(call_id, "summary")
            ctx.call = {k: v for k, v in got.items() if k != "summary"}
            ctx.call_summary = got.get("summary")
            ctx.call_events = tools.get_call(call_id, "events")["events"]
            ctx.call_transcript = _transcript_text(tools.get_call(call_id, "transcript", 0)["items"], 12000)
        else:
            f = flow(state, None, captions=store.captions(pid), cards=store.cards(pid))
            for s in f.steps:
                s.event_seqs = []
            ctx.flow = f
            if selected_step_id:
                ctx.selected_step = next((s for s in build_steps(state) if s.step_id == selected_step_id), None)
        return ctx

    def check_evidence(self, pid: str, evidence: list[Any]) -> list[dict[str, Any]]:
        """Only refs that exist in this run: steps, event seqs, calls and workspace files (read rules apply)."""
        state = self._orch(pid).state
        steps = {s.step_id for s in build_steps(state)}
        seqs = {ev.seq for ev in state.history}
        calls = {ev.call_id for ev in state.history if isinstance(ev, e.AgentCallStarted)}
        tools = self.tools(pid)
        kept = []
        for ev in evidence:
            item = ev.model_dump() if hasattr(ev, "model_dump") else dict(ev)
            kind, ref = item.get("kind"), str(item.get("ref", "")).strip()
            ok = False
            if kind == "step":
                ok = ref in steps
            elif kind == "event":
                ok = ref.isdigit() and int(ref) in seqs
            elif kind == "call":
                ok = ref.removeprefix("call:") in calls
                ref = ref.removeprefix("call:")
            elif kind == "file":
                try:
                    tools.read_file(ref, 0, 1)
                    ok = True
                except Exception:  # noqa: BLE001  missing, outside, refused or binary
                    ok = False
            if ok:
                kept.append({**item, "ref": ref})
        return kept

    async def ask(self, pid: str, place: str, question: str, selected_step_id: str | None = None) -> dict[str, Any]:
        """Answer a question about the run; raises ObserverCapped at the cap."""
        if self.runner is None:
            raise ObserverUnavailable("The observer isn't available in this Sutra.")
        if self._capped(pid):
            raise ObserverCapped("The observer has reached its spending cap. Raise the cap to ask more.")
        store = self.store(pid)
        history = store.messages(pid, place)
        ctx = self.ask_context(pid, place, question, selected_step_id, history)
        store.add_message(pid, place, ThreadMessage(role="user", text_md=question, as_of_seq=ctx.as_of_seq))
        tap = self._runner_for(pid)
        try:
            answer = await self.agents.ask(tap, ctx)
        except Exception as exc:  # noqa: BLE001
            if tap.cost:
                self._charge(pid, "ask", tap.cost)
            store.log_error(pid, "ask", repr(exc))
            msg = ThreadMessage(role="assistant", text_md="I couldn't answer that just now (the observer's call "
                                "failed). Try again.", as_of_seq=ctx.as_of_seq, cost_usd=round(tap.cost, 4))
            return store.add_message(pid, place, msg).model_dump(mode="json")
        self._charge(pid, "ask", tap.cost)
        evidence = self.check_evidence(pid, answer.evidence)
        text = answer.answer_md
        if not evidence and "can't find" not in text.lower() and "cannot find" not in text.lower():
            text += NO_EVIDENCE
        msg = ThreadMessage(role="assistant", text_md=text, evidence=evidence,
                            as_of_seq=min(answer.as_of_seq or ctx.as_of_seq, ctx.as_of_seq), cost_usd=round(tap.cost, 4))
        return store.add_message(pid, place, msg).model_dump(mode="json")


def unit_lane_cards(state: Any, cards: dict[str, str]) -> dict[str, str]:
    """A child unit's lane one level up says what the unit did: when the captioner wrote no card for it, use the
    unit's own Work card, else its S3 card."""
    out = dict(cards)
    for uid, unit in state.units.items():
        key = f"{unit.parent_id}/unit:{uid}"
        if unit.parent_id and not out.get(key):
            line = cards.get(f"{uid}/work") or cards.get(f"{uid}/s3")
            if line:
                out[key] = line
    return out


def mask_event(ev: dict[str, Any]) -> dict[str, Any]:
    from sutra.observer.tools import _mask_any

    return _mask_any(ev)


def _lane_title(state: Any, level: str, lane: str) -> str:
    if lane.startswith("unit:"):
        uid = lane.removeprefix("unit:")
        return state.units[uid].title if uid in state.units else uid
    return {"you": "You", "s5": "S5", "s4": "S4", "s3": "S3", "s3*": "S3*", "s2": "S2", "work": "Work"}.get(lane, lane)
