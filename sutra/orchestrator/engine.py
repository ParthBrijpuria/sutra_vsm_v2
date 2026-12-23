"""The event-driven orchestrator (Q38): no timers, only reactions to appended events.

For every event, in seq order, a project's orchestrator:
1. applies it to the projection;
2. runs the engine's own mechanical reactions (signals, approvals, ledger moves, project
   status, the change-request queue, workspace snapshots);
3. wakes every role driver whose `triggers()` include the event type, as a job for one unit.

Jobs for the same (unit, role) run one at a time, since a CLI session takes one turn at a
time. Each job waits at a gate while its unit is paused, cancelled, rate-limited or waiting
for a signal decision. Drivers return events; the engine guards them (depth cap, budget,
policy narrowing) and appends what passes. Every agent call goes through `MeteredRunner`.

Crash recovery (Q39): the projection is rebuilt by replay, calls left open are closed,
events after the dispatch cursor are reacted to again, and unfinished jobs re-run (drivers
resume their sessions).
"""

from __future__ import annotations

import asyncio
import contextlib
import copy
import logging
import uuid
from collections import Counter, deque
from collections.abc import AsyncIterator, Callable, Collection, Iterable, Sequence
from datetime import timedelta
from pathlib import Path
from typing import Any

from sutra.core import allocation
from sutra.core import events as e
from sutra.core.accounts import MOVES
from sutra.core.changes import DONE_STATES, Changes
from sutra.core.documents import (
    AttachedFile, ChangeRoute, FailureAnalysis, FollowUpClassification, FollowUpKind, Policy, PolicyLayerKind,
    Remedy, RubricVerdict, StructureEdit, SuggestedFix, Verdict,
)
from sutra.core.domain import BudgetBundle, ProjectStatus, Role, UnitKind, UnitState
from sutra.core.limits import STOPPED
from sutra.core.protocols import AgentRunner, RoleDriver, WorkspaceManager
from sutra.core.settings import BUDGET_PRESETS, Settings
from sutra.orchestrator import design, funding, guards, ledger, signals, splits
from sutra.orchestrator.clock import Clock, SystemClock
from sutra.orchestrator.context import unit_view
from sutra.orchestrator.metered import EngineUnitRunner
from sutra.orchestrator.parts import Purse
from sutra.store.projection import (
    ChangeRequestStatus,
    ProjectState,
    change_request_approval_id,
    signal_approval_id,
)
from sutra.store.sqlite import SqliteEventStore, StoreHub, Subscription

log = logging.getLogger("sutra.orchestrator")

ROOT_UNIT_ID = "u-root"
Attach = Callable[[Path], list[AttachedFile]]  # copies a message's uploads into the workspace (attachments.py)
ROOT_PATH = "units/root"
# Runaway guard: events written this many times within RUNAWAY_SECONDS with no agent call in between means a driver loop
# (e.g. an escalation answered and re-raised forever); the root gets a signal, which holds all work.
RUNAWAY_EVENTS = 50
RUNAWAY_SECONDS = 10.0
# Events whose jobs run whatever the unit's state: follow-ups are answered at any time (Q62),
# and the failure analysis must run after a stop.
ANY_TIME_EVENTS = frozenset({"follow_up_received", "follow_up_classified", "project_status_changed"})


# What the user reads when no paid call can be made any more.
NO_BUDGET_ANSWER = ("The project's budget is used up, so Sutra can't answer this. To go on, send it as a change request "
                    "with a budget.")
NO_BUDGET_CAUSE = "The project stopped with its budget used up, so there was none left to analyse why."

PLAN = "plan-"  # starts the id of a budget request made for a plan that waits; then the seq of the event that decided it


class EngineError(Exception):
    """A request the engine refuses (unknown id, wrong state). The API maps it to 4xx."""


class Limiter:
    """Global cap on concurrent CLI calls (Q18); the limit can change while running. Long turns (a worker's, an
    audit) fill `limit`; a short management turn may use `MANAGING` places more, so planning a new project, answering
    the user or routing a failure never waits for somebody's half-hour of work."""

    MANAGING = 2

    def __init__(self, limit: int) -> None:
        self.limit = limit
        self.running = 0
        self.peak = 0
        self._cond = asyncio.Condition()

    @contextlib.asynccontextmanager
    async def place(self, role: Role) -> AsyncIterator[None]:
        extra = 0 if role in (Role.LEAF, Role.S3_STAR) else self.MANAGING
        async with self._cond:
            await self._cond.wait_for(lambda: self.running < self.limit + extra)
            self.running += 1
            self.peak = max(self.peak, self.running)
        try:
            yield
        finally:
            async with self._cond:
                self.running -= 1
                self._cond.notify_all()

    async def set_limit(self, limit: int) -> None:
        async with self._cond:
            self.limit = limit
            self._cond.notify_all()


def root_policy(org: Policy, brief: Policy) -> Policy:
    """The root unit's policy: the goal brief inside the organisation policy (only narrows both)."""
    connectors = [c for c in org.allowed_connectors if not brief.allowed_connectors or c in brief.allowed_connectors]
    forbidden = list(dict.fromkeys([*org.forbidden, *brief.forbidden]))
    return Policy(kind=PolicyLayerKind.CHILD_IDENTITY, rules=list(dict.fromkeys([*org.rules, *brief.rules])),
                  forbidden=forbidden, allowed_connectors=connectors,
                  outbound_requires_approval=org.outbound_requires_approval or brief.outbound_requires_approval,
                  scope=brief.scope)


class Engine:
    """Owns every open project, the shared runner, the concurrency cap and the rate-limit pause."""

    def __init__(
        self,
        *,
        settings: Settings | None = None,
        runner: AgentRunner,
        drivers: Iterable[RoleDriver] = (),
        clock: Clock | None = None,
        workspace_factory: Callable[[str, str], WorkspaceManager | None] | None = None,
        hub: StoreHub | None = None,
    ) -> None:
        self.settings = settings or Settings()
        self.runner = runner
        self.drivers: list[RoleDriver] = list(drivers)
        self.clock: Clock = clock or SystemClock()
        self.workspace_factory = workspace_factory
        self.limiter = Limiter(self.settings.max_concurrent_calls)
        self.hub = hub or StoreHub()
        self.projects: dict[str, ProjectOrchestrator] = {}
        self.rate_limited = False
        self._rate_limit_done: asyncio.Event | None = None
        self._connectors: list[str] | None = None

    async def connectors(self) -> list[str]:
        """Connectors the user's CLI can see, discovered once (free, from the init message; F1)."""
        if self._connectors is None:
            try:
                self._connectors = list(await self.runner.discover_connectors())
            except Exception as exc:
                log.warning("connector discovery failed: %s", exc)
                return []
        return self._connectors

    # ------------------------------------------------------------ projects
    async def create_project(self, *, name: str, goal: str, workspace: str, budget: BudgetBundle,
                             goal_brief: Policy, project_id: str | None = None,
                             attach: Attach | None = None) -> ProjectOrchestrator:
        project_id = project_id or f"p-{uuid.uuid4().hex[:8]}"
        if project_id in self.projects:
            raise EngineError(f"project {project_id} is already open")
        Path(workspace).mkdir(parents=True, exist_ok=True)
        store = await SqliteEventStore.open(Path(workspace) / ".sutra" / "sutra.db")
        if await store.last_seq(project_id):
            await store.close()
            raise EngineError(f"project {project_id} already exists in {workspace}")
        orch = await self._open(store, project_id)
        ws = orch.workspace()
        if ws is not None:
            await ws.ensure_layout()
        now = self.clock.now()
        org = self.settings.organisation_policy
        files = attach(Path(workspace)) if attach is not None else []
        added = [e.AttachmentsAdded(ts=now, project_id=project_id, message_ref="goal", files=files)] if files else []
        await orch.append(
            e.ProjectCreated(ts=now, project_id=project_id, name=name, goal=goal, workspace=str(workspace),
                             budget=budget, goal_brief=goal_brief, organisation_policy=org),
            *added,
            e.UnitCreated(ts=now, project_id=project_id, unit_id=ROOT_UNIT_ID, parent_id=None, depth=0,
                          title="Root", path=ROOT_PATH, policy=root_policy(org, goal_brief)),
            ledger.root_allocation(project_id, ROOT_UNIT_ID, budget, now),
        )
        await orch.wait_applied(3 + len(added))
        return orch

    async def open_project(self, workspace: str, project_id: str) -> ProjectOrchestrator:
        """Reopen a project from its workspace: replay, then resume unfinished work (Q39)."""
        if project_id in self.projects:
            return self.projects[project_id]
        store = await SqliteEventStore.open(Path(workspace) / ".sutra" / "sutra.db")
        if not await store.last_seq(project_id):
            await store.close()
            raise EngineError(f"no project {project_id} in {workspace}")
        return await self._open(store, project_id)

    async def _open(self, store: SqliteEventStore, project_id: str) -> ProjectOrchestrator:
        orch = ProjectOrchestrator(self, store, project_id)
        self.projects[project_id] = orch
        self.hub.add(project_id, store)
        await orch.start()
        return orch

    def project(self, project_id: str) -> ProjectOrchestrator:
        try:
            return self.projects[project_id]
        except KeyError:
            raise EngineError(f"unknown project {project_id}") from None

    async def close(self) -> None:
        for orch in list(self.projects.values()):
            await orch.close()
        self.projects.clear()

    async def update_settings(self, settings: Settings) -> None:
        self.settings = settings
        await self.limiter.set_limit(settings.max_concurrent_calls)

    # ------------------------------------------------------------ rate limits (Q54)
    async def rate_limit_pause(self, seconds: float, detail: str) -> None:
        """Pause every project's queue until the resume time, then resume. Concurrent callers share one pause."""
        if self._rate_limit_done is not None:
            await self._rate_limit_done.wait()
            return
        done = self._rate_limit_done = asyncio.Event()
        try:
            resume_at = self.clock.now() + timedelta(seconds=seconds)
            self.rate_limited = True
            active = [o for o in self.projects.values() if not o.closed]
            for o in active:
                await o.append(e.RateLimitPaused(ts=self.clock.now(), project_id=o.project_id,
                                                 resume_at=resume_at, detail=detail))
            await self.clock.sleep(seconds)
            self.rate_limited = False
            for o in active:
                if not o.closed:
                    await o.append(e.RateLimitResumed(ts=self.clock.now(), project_id=o.project_id))
        finally:
            self.rate_limited = False
            self._rate_limit_done = None
            done.set()
            for o in self.projects.values():
                await o.notify()


class Job:
    def __init__(self, driver: RoleDriver, event: e.EventBase, unit_id: str) -> None:
        self.driver = driver
        self.event = event
        self.unit_id = unit_id
        self.parked = False
        self.started = False  # it has its session and is handling its event
        self.taken = False  # an earlier job of the same driver and unit handles this one's event with its own
        self.parts: list[Job] = []  # the parts of a split decision running for this job

    def part(self) -> Job:
        self.parts.append(Job(self.driver, self.event, self.unit_id))
        return self.parts[-1]

    @property
    def resting(self) -> bool:
        """Waiting for something outside the job (with parts running: every one of them is)."""
        return self.parked or (bool(self.parts) and all(p.resting for p in self.parts))

    @property
    def key(self) -> tuple[str, str]:
        """Session lock: one turn at a time per (unit, role)."""
        return (self.unit_id, str(self.driver.role))


def driver_keys(drivers: Sequence[RoleDriver]) -> dict[str, RoleDriver]:
    """Stable names for drivers ('s3', 's3#2' for a second S3 driver), stored with each job."""
    out: dict[str, RoleDriver] = {}
    for d in drivers:
        base = getattr(d, "name", None) or str(d.role)
        key, n = base, 1
        while key in out:
            n += 1
            key = f"{base}#{n}"
        out[key] = d
    return out


class ProjectOrchestrator:
    def __init__(self, engine: Engine, store: SqliteEventStore, project_id: str) -> None:
        self.engine = engine
        self.store = store
        self.project_id = project_id
        self.state = ProjectState()
        self.closed = False
        self._sub: Subscription | None = None
        self._consumer: asyncio.Task | None = None
        self._cond = asyncio.Condition()
        self._fund_lock = asyncio.Lock()
        self._moving = asyncio.Lock()  # one decision about units and budgets at a time, from reading to appending
        self._moved_seq = 0  # the last appended event that changed units or budgets (`_ahead`)
        self.looking: dict[str, set[tuple[str, str]]] = {}  # unit that waits for money -> the calls running then
        self.held: dict[tuple[str, str], float] = {}  # (unit, call id) -> the money a call running now may still use
        self._jobs: dict[asyncio.Task, Job] = {}
        self._locks: dict[tuple[str, str], asyncio.Lock] = {}
        self._unit_calls: dict[str, asyncio.Lock] = {}  # one agent call at a time per unit (see unit_call_slot)
        self.purses: dict[str, Purse] = {}  # what the parts of a split decision may still spend, per unit
        # CLI sessions this process has started (or found already in use). With `state.sessions`
        # (from replay) it decides start or resume; it is updated the moment a call returns, before
        # the session lock is released, so the next turn never reads a stale projection.
        self.started_sessions: set[str] = set()
        self._processing = False
        self._side_tasks: set[asyncio.Task] = set()
        self._workspace: WorkspaceManager | None = None
        self._paired_signals: set[str] = set()  # signals appended together with their approval
        self._burst: deque[tuple[float, Sequence[e.EventBase]]] = deque()  # what was appended since the last agent call
        self._starting: set[str] = set()  # change requests started here, maybe not applied yet
        self._last_signal: dict[tuple, str] = {}  # (unit, trigger, title or None) -> signal id
        self.errors: list[str] = []

    @property
    def settings(self) -> Settings:
        return self.engine.settings

    def now(self):
        return self.engine.clock.now()

    # ------------------------------------------------------------ lifecycle
    async def start(self) -> None:
        self._sub = self.store.subscribe(self.project_id)  # before reading: no gap
        events = await self.store.read(self.project_id)
        self.state = ProjectState.from_events(events)
        if events:
            await self._recover(events)
        self._consumer = asyncio.create_task(self._consume(), name=f"orchestrator {self.project_id}")

    async def _recover(self, events: list[e.EventBase]) -> None:
        now = self.now()
        closing: list[e.EventBase] = [
            e.AgentCallFinished(ts=now, project_id=self.project_id, unit_id=c.unit_id, call_id=c.call_id, role=c.role,
                                ok=False, cost_usd=0.0, turns=0, duration_ms=0, error="interrupted: Sutra restarted")
            for c in self.state.calls_in_flight.values()
        ]
        if self.state.rate_limited:
            closing.append(e.RateLimitResumed(ts=now, project_id=self.project_id))
        if self.state.project.status in (ProjectStatus.READY, ProjectStatus.FAILED):
            # a queued change request whose approval was never asked (real p-d444fced: a change request left
            # running by a failure blocked the queue) is asked now
            closing += self._close_questions()  # left open by v0.1
        closing += self._close_questions(why="Sutra restarted, so the call that asked is over. It asks again if it still "
                                             "needs to.", kinds=[e.ApprovalKind.PERMISSION])
        closing += self._next_change_request()
        closing += self._refuse_lost_splits()
        closing += self._stop_again()
        closed = await self.append(*closing)
        for ev in closed:  # apply now, so re-run jobs see the closed calls
            self.state.apply(ev)
        by_seq = {ev.seq: ev for ev in events}
        keys = driver_keys(self.engine.drivers)
        for seq, key, unit_id in await self.store.pending_jobs(self.project_id):
            driver = keys.get(key)
            if driver is not None and seq in by_seq and unit_id in self.state.units:
                self._spawn(Job(driver, by_seq[seq], unit_id))
        cursor = await self.store.dispatch_cursor(self.project_id)
        for ev in [*events, *closed]:  # in order: handling one marks all before it as handled
            if ev.seq > cursor:
                await self._process(ev)

    def _refuse_lost_splits(self) -> list[e.EventBase]:
        """In old logs a split past the depth cap became a question to the user, and no answer brought the split back: its
        unit waited forever. It gets the refusal that such a split gets now."""
        s, open_ = self.state, {}
        for ev in s.history:
            match ev:
                case e.SplitProposed():
                    open_[ev.unit_id] = False
                case e.SplitDecided():
                    open_.pop(ev.unit_id, None)
                case e.AlgedonicSignalRaised() if ev.unit_id in open_ and "below the depth cap" in ev.detail:
                    open_[ev.unit_id] = True
        return [e.SplitDecided(ts=self.now(), project_id=self.project_id, unit_id=u, decided_by=s.units[u].parent_id or u,
                               verdict=RubricVerdict(verdict=Verdict.REJECT, reason="Sutra's safety limit on depth stops "
                                                     "this split. Keep working as one unit."))
                for u, asked in open_.items() if asked and s.project.status == ProjectStatus.RUNNING]

    def _stop_again(self) -> list[e.EventBase]:
        """Before v0.2 nobody told the unit above about a stop, so in old logs it never joined. It hears of it now, once:
        two stops in a row are this one, repeated."""
        s, sent = self.state, {}
        stops: dict[str, list[int]] = {}
        for ev in s.history:
            match ev:
                case e.ProjectCancelled(unit_id=str(uid)):
                    stops.setdefault(uid, []).append(ev.seq)
                case e.ChangeRouted(route=r):
                    stops.pop(r.to_existing_child, None)
                case e.DeliverableSubmitted():
                    sent[ev.unit_id] = ev.seq
        return [e.ProjectCancelled(ts=self.now(), project_id=self.project_id, unit_id=u)
                for u, seqs in stops.items() if s.project.status == ProjectStatus.RUNNING and u in s.cancelled_units
                and s.units[u].state not in DONE_STATES and len(seqs) == 1 and sent.get(s.units[u].parent_id, 0) < seqs[0]]

    async def close(self) -> None:
        if self.closed:
            return
        self.closed = True
        for task in [*self._jobs, *self._side_tasks]:
            task.cancel()
        if self._consumer:
            self._consumer.cancel()
        await asyncio.gather(*self._jobs, *self._side_tasks, *(t for t in [self._consumer] if t),
                             return_exceptions=True)
        if self._sub:
            self._sub.close()
        self.engine.projects.pop(self.project_id, None)
        self.engine.hub.remove(self.project_id)
        await self.store.close()

    # ------------------------------------------------------------ appending and waiting
    def has_session(self, unit_id: str, role: str) -> bool:
        return self.state.session_of(unit_id, role) in self.started_sessions or (unit_id, role) in self.state.sessions

    @contextlib.asynccontextmanager
    async def unit_call_slot(self, unit_id: str, *, any_time: bool = False, job: Job | None = None):
        """One agent call at a time per unit (any-time calls excepted: follow-up answers and the failure
        analysis run whatever else the unit is doing). Held from the budget check until the call's charge
        is applied, so each call is checked against what the unit's earlier calls really used."""
        if any_time:
            yield
            return
        lock = self._unit_calls.setdefault(unit_id, asyncio.Lock())
        if job is not None and lock.locked():
            job.parked = True  # waiting for the unit's other call to end counts as parked
        try:
            async with lock:
                if job is not None:
                    job.parked = False
                yield
        finally:
            if job is not None:
                job.parked = False

    def session_lock(self, unit_id: str, role: str) -> asyncio.Lock:
        """One turn at a time per CLI session (unit, role); shared with the job locks."""
        return self._locks.setdefault((unit_id, role), asyncio.Lock())

    async def append(self, *events: e.EventBase, handled: tuple[int, list[tuple[str, str]]] | None = None
                     ) -> list[e.EventBase]:
        """`handled`: the event these react to and the jobs it starts, stored in the same transaction."""
        if not events:
            if handled is not None:
                await self.store.record_dispatch(self.project_id, *handled)
            return []
        stored = await self.store.append_many([*events, *self._runaway(events)], handled=handled)
        self._moved_seq = max([self._moved_seq, *(ev.seq for ev in stored if isinstance(ev, (e.UnitCreated, *MOVES)))])
        return stored

    async def _ahead(self) -> ProjectState:
        """The state with the units and budgets that are in the log but not applied yet, so two decisions taken at the
        same moment never hand out the same money. Call it holding `_moving`."""
        s = self.state
        if s.last_seq >= self._moved_seq:
            return s
        return self._with(s, await self.store.read(self.project_id, after_seq=s.last_seq))

    @staticmethod
    def _with(s: ProjectState, later: Sequence[e.EventBase]) -> ProjectState:
        """The state with the units, budgets and history of `later`; the rest of it stays as it is."""
        out = copy.copy(s)
        out.accounts, out.units, out.policies = copy.deepcopy(s.accounts), dict(s.units), dict(s.policies)
        out.children = {u: list(kids) for u, kids in s.children.items()}
        out.history = [*s.history, *later]
        for ev in later:
            if isinstance(ev, e.UnitCreated):
                out._on_unit_created(ev)
            out.accounts.apply(ev)
        return out

    def _runaway(self, events: Sequence[e.EventBase]) -> list[e.EventBase]:
        """A root signal when events were appended more than RUNAWAY_EVENTS times within RUNAWAY_SECONDS with no
        agent call between them: a driver loop must not fill the log. One append counts once, however many events it
        has: a split into ten units writes over fifty. Counts only what this process appends (never replayed history)."""
        now = self.engine.clock.monotonic()
        if any(isinstance(ev, e.AgentCallStarted) for ev in events):
            self._burst.clear()
        else:
            self._burst.append((now, events))
        while self._burst and now - self._burst[0][0] > RUNAWAY_SECONDS:
            self._burst.popleft()
        if len(self._burst) <= RUNAWAY_EVENTS:
            return []
        burst = [ev for _, batch in self._burst for ev in batch]
        n = len(burst)
        self._burst.clear()
        top = ", ".join(f"{t} x{c}" for t, c in Counter(ev.type for ev in burst).most_common(4))
        units = ", ".join(sorted({ev.unit_id for ev in burst if ev.unit_id}))[:200] or "the project"
        log.warning("project %s: %d events in %.0fs with no agent call (%s); holding all work", self.project_id, n,
                    RUNAWAY_SECONDS, top)
        root = self.state.project.root_unit_id or None
        return self._signal_events([signals.SignalSpec(
            root, e.AlgedonicTrigger.LIMIT_EXCEEDED,
            f"{n} events in {RUNAWAY_SECONDS:.0f} s with no agent call, which looks like a loop ({top}; units: "
            f"{units}). All work is on hold until you decide.", "Sutra held a runaway loop")],
            seq_hint=self.state.last_seq, suffix=f"-runaway-{uuid.uuid4().hex[:6]}")

    async def notify(self) -> None:
        async with self._cond:
            self._cond.notify_all()

    async def wait_applied(self, seq: int) -> None:
        """Wait until the projection has applied `seq` (never call from the consumer itself)."""
        async with self._cond:
            await self._cond.wait_for(lambda: self.state.last_seq >= seq or self.closed)

    async def settled(self) -> None:
        """Wait until the consumer has applied and reacted to everything appended so far."""
        async with self._cond:
            await self._cond.wait_for(lambda: self.closed or (
                not self._processing and (self._sub is None or self._sub.queue.empty())))

    async def idle(self, timeout: float = 5.0) -> None:
        """Wait until every appended event is processed and every job is finished or parked (tests, shutdown)."""
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        while True:
            busy_jobs = [t for t, j in self._jobs.items() if not j.resting]
            behind = self.state.last_seq < await self.store.last_seq(self.project_id)
            if not busy_jobs and not behind and not self._processing and not self._side_tasks:
                await asyncio.sleep(0)
                if (not [t for t, j in self._jobs.items() if not j.resting] and not self._processing
                        and self.state.last_seq >= await self.store.last_seq(self.project_id)):
                    return
            if loop.time() > deadline:
                raise TimeoutError(f"project {self.project_id} not idle: jobs={len(busy_jobs)} behind={behind}")
            await asyncio.sleep(0.001)

    # ------------------------------------------------------------ the loop
    async def _consume(self) -> None:
        assert self._sub is not None
        async for ev in self._sub:
            try:
                self._processing = True
                if ev.seq <= self.state.last_seq:
                    continue
                if ev.seq != self.state.last_seq + 1:  # appended by another connection: catch up in order
                    for missed in await self.store.read(self.project_id, after_seq=self.state.last_seq):
                        if missed.seq >= ev.seq:
                            break
                        self.state.apply(missed)
                        await self._process(missed)
                self.state.apply(ev)
                await self.notify()
                await self._process(ev)
            except Exception as exc:  # keep the loop alive; record what went wrong
                log.exception("orchestrator failed on event %s", ev.seq)
                self.errors.append(f"seq {ev.seq}: {type(exc).__name__}: {exc}")
            finally:
                self._processing = False
                await self.notify()

    async def _process(self, ev: e.EventBase) -> None:
        async with self._moving:
            reactions, veto = await self._react(ev)
            jobs = [] if veto else self._jobs_for(ev)
            await self.append(*reactions, handled=(ev.seq, [(self._key_of(j.driver), j.unit_id) for j in jobs]))
        for job in jobs:
            self._spawn(job)

    def _key_of(self, driver: RoleDriver) -> str:
        return next(k for k, d in driver_keys(self.engine.drivers).items() if d is driver)

    def _jobs_for(self, ev: e.EventBase) -> list[Job]:
        jobs = []
        for driver in self.engine.drivers:
            if ev.type not in driver.triggers():
                continue
            target = getattr(driver, "target_unit", None)
            if callable(target):
                # A driver routes the event: one unit, several (e.g. every recipient of an S2 message) or none.
                chosen = target(ev, self.state)
            else:
                chosen = ev.unit_id or self.state.project.root_unit_id
            recipients = [chosen] if isinstance(chosen, str) else list(chosen or [])
            for unit_id in dict.fromkeys(recipients):  # each unit once, in the driver's order
                if unit_id in self.state.units:
                    jobs.append(Job(driver, ev, unit_id))
        return jobs

    def _spawn(self, job: Job) -> None:
        task = asyncio.create_task(self._run_job(job), name=f"{job.driver.role}@{job.unit_id}#{job.event.seq}")
        self._jobs[task] = job
        task.add_done_callback(lambda t: self._jobs.pop(t, None))

    async def _run_job(self, job: Job) -> None:
        lock = self.session_lock(*job.key)
        error = ""
        with_it: list[Job] = []  # jobs whose events this one handles as well
        report = False  # a real failure: recorded as DriverFailed once the job is marked failed
        any_time = job.event.type in ANY_TIME_EVENTS
        try:
            job.parked = True  # waiting for the session lock counts as parked
            async with lock:
                job.parked = False
                if job.taken:
                    return
                job.started = True
                handle_all = getattr(job.driver, "handle_all", None)
                if handle_all is not None:  # first let the unit's running call end (its audit, say): what comes in till then goes in too
                    async with self.unit_call_slot(job.unit_id, any_time=any_time, job=job):
                        pass
                if not await self.wait_gate(job.unit_id, any_time=any_time, job=job, role=job.driver.role):
                    return
                stored = None
                while stored is None:
                    seen = self.state.last_seq
                    view = unit_view(self.state, job.unit_id, self.settings, self.now())
                    runner = EngineUnitRunner(self, job.unit_id, any_time=any_time, job=job)
                    if handle_all is None:
                        produced = await job.driver.handle(job.event, view, runner)
                    else:  # what came in for this unit meanwhile goes into the same turn (B9)
                        with_it += self._waiting_like(job)
                        produced = await handle_all(sorted((j.event for j in [job, *with_it]), key=lambda x: x.seq), view,
                                                    runner)
                    if (stored := await self.submit(produced or [], seen=seen)) is None:
                        await self.settled()  # the stop is in the state: decide again
                if stored:
                    await self.wait_applied(stored[-1].seq)  # the next turn of this role sees what this one decided
                for other in with_it:
                    await self.store.finish_job(self.project_id, other.event.seq, self._key_of(other.driver),
                                                other.unit_id)
                with_it = []
        except asyncio.CancelledError:
            error = "cancelled"
            raise
        except Exception as exc:
            error = f"{type(exc).__name__}: {exc}"
            if any_time and (words := self._fixed_words(job.event)):
                error = ""
                await self.submit(words)
            elif self.state.is_cancelled(job.unit_id):  # its calls were refused or stopped: not a fault
                log.info("driver %s stopped on %s: %s", job.driver.role, job.event.type, error)
            else:
                log.exception("driver %s failed on %s", job.driver.role, job.event.type)
                self.errors.append(f"{job.driver.role}@{job.unit_id} on {job.event.type}: {error}")
                report = True
        finally:
            for other in with_it:
                other.taken = False  # this turn failed: they run on their own
            if not self.closed and not job.taken:
                try:
                    await self.store.finish_job(self.project_id, job.event.seq, self._key_of(job.driver),
                                                job.unit_id, error=error)
                    if report:  # visible to the user, who can retry it (POST .../units/{uid}/retry)
                        await self.append(e.DriverFailed(ts=self.now(), project_id=self.project_id,
                                                         unit_id=job.unit_id, role=job.driver.role,
                                                         trigger_seq=job.event.seq, error=error[:2000]))
                except Exception:  # store closed during shutdown
                    pass

    def _fixed_words(self, ev: e.EventBase) -> list[e.EventBase]:
        """What the user is told when the budget is gone and no paid call can say it; [] while there is some."""
        s, at = self.state, {"ts": self.now(), "project_id": self.project_id}
        if not ledger.gone(s):
            return []
        if isinstance(ev, e.ProjectStatusChanged) and ev.status == ProjectStatus.FAILED:
            done = [u.id for u in s.units.values() if u.state in DONE_STATES]
            return [e.FailureAnalysed(**at, analysis=FailureAnalysis(
                failed_unit_ids=[], cause=NO_BUDGET_CAUSE, details=ev.reason, completed_unit_ids=done,
                suggestions=[SuggestedFix(title="Add budget and go on", change_request="Finish the work that is left.")]))]
        if isinstance(ev, e.FollowUpReceived) and ev.budget is not None:  # it pays for itself
            return [e.FollowUpClassified(**at, follow_up_id=ev.follow_up_id, classification=FollowUpClassification(
                kind=FollowUpKind.CHANGE_REQUEST, reason="It came with a budget, and the project's is used up"))]
        if isinstance(ev, (e.FollowUpReceived, e.FollowUpClassified)):
            return [e.QuestionAnswered(**at, follow_up_id=ev.follow_up_id, answer=NO_BUDGET_ANSWER)]
        return []

    def _waiting_like(self, job: Job) -> list[Job]:
        """Take the other jobs of this driver and unit that haven't started."""
        found = [j for j in self._jobs.values() if j is not job and j.driver is job.driver and j.unit_id == job.unit_id
                 and not j.started and not j.taken]
        for j in found:
            j.taken = True
        return found

    async def submit(self, events: Sequence[e.EventBase], *, seen: int | None = None) -> list[e.EventBase] | None:
        """Guard events proposed by a driver (or tool handler) and append what passes. None, and nothing appended, when
        they route a change or decide on a reported limit and the user stopped a unit after event `seen`, the last one they were decided on."""
        if not events:
            return []
        now = self.now()  # the engine's clock stamps every event it appends
        async with self._moving:
            if seen is not None and any(isinstance(ev, (e.ChangeRouted, e.LimitDecided)) for ev in events) and any(
                    isinstance(x, e.ProjectCancelled) and x.unit_id for x in await self.store.read(self.project_id, after_seq=seen)):
                return None
            if done := next((ev.unit_id for ev in events if isinstance(ev, e.UnitStateChanged)
                             and ev.state == UnitState.DELIVERED), None):  # against the log as it is at this moment
                later = await self.store.read(self.project_id, after_seq=self.state.last_seq)
                if Changes([*self.state.history, *later]).outdated(done):
                    events = [e.ProgressReported(ts=now, project_id=self.project_id, unit_id=done,
                                                 text=e.CHANGED_MEANWHILE)]
            result = guards.check(await self._ahead(), [ev.model_copy(update={"ts": now}) for ev in events],
                                  self.settings)
            stored = await self.append(*result.accepted)
        for ev, why in result.refused:
            log.warning("refused %s for %s: %s", ev.type, ev.unit_id, why)
            self.errors.append(f"refused {ev.type} for {ev.unit_id}: {why}")
        if result.signals:
            await self.raise_signals(result.signals, seq_hint=self.state.last_seq)
        return stored

    # ------------------------------------------------------------ gate
    def blocked_reason(self, unit_id: str, *, any_time: bool = False, role: Role = Role.LEAF) -> str | None:
        """Why this function of the unit can't work now (its worker, by default)."""
        s = self.state
        if self.closed:
            return "closed"
        if self.engine.rate_limited:
            return "rate limit"
        if any_time:
            return None
        if s.is_cancelled(unit_id):
            return "cancelled"
        if s.is_paused(unit_id):
            return "paused"
        if unit_id in s.budget_requests:
            return "waiting for a budget decision"
        if unit_id in s.limit_reports and role == Role.LEAF:  # not its S3: with no unit above, that one decides it
            return "waiting for a decision on what stops it"
        for ap in s.pending_signal_approvals(unit_id):
            sig = s.signals.get(ap.id.removeprefix("ap-"))
            if (sig is not None and sig.trigger == e.AlgedonicTrigger.LOW_BUDGET and unit_id in s.budgets and (
                    ledger.exhausted(s, unit_id, self.now()) is None or self._fundable(unit_id))):
                continue  # this unit can go on while the human decides
            return "waiting for a signal decision"
        return None

    @property
    def calling(self) -> set[str]:
        """The units with a call running now."""
        return {uid for uid, _ in self.held}

    def _fundable(self, unit_id: str) -> bool:
        return self._could_get(unit_id, self.calling)

    def _could_get(self, unit_id: str, calling: Collection[str] = ()) -> bool:
        time = funding.seconds_left(self.state, self.now())
        return (time is None or time > 0) and funding.fund(self.state, unit_id, self.now(), calling) is not None

    async def wait_for_money(self, unit_id: str, *, job: Job | None = None) -> bool:
        """Whether only running calls keep money from the unit. Then it has waited for one to end, and looked for money
        before the next call of whoever gives (`let_look`)."""
        if not self.held or not self._could_get(unit_id):
            return False
        running = self.looking[unit_id] = set(self.held)
        try:
            if await self.wait_until(lambda: not running <= set(self.held), unit_id, job=job):
                await self.ensure_budget(unit_id)
        finally:
            self.looking.pop(unit_id, None)
            await self.notify()
        return True

    async def let_look(self, unit_id: str, *, job: Job | None = None) -> None:
        """Units that waited for a call that has ended look for money before this one starts another call."""
        await self.wait_until(lambda: all(u == unit_id or running <= set(self.held)
                                          for u, running in self.looking.items()), unit_id, job=job)

    async def wait_until(self, pred: Callable[[], bool], unit_id: str, *, job: Job | None = None) -> bool:
        """Wait (parked) until `pred()` holds. False if the unit is cancelled or the project closes first."""
        async with self._cond:
            while not pred():
                if self.closed or self.state.is_cancelled(unit_id):
                    return False
                if job:
                    job.parked = True
                await self._cond.wait()
            if job:
                job.parked = False
            return True

    async def wait_gate(self, unit_id: str, *, any_time: bool = False, job: Job | None = None,
                        role: Role = Role.LEAF) -> bool:
        """Wait while the unit can't work. False if it was cancelled (or the project closed)."""
        async with self._cond:
            while True:
                why = self.blocked_reason(unit_id, any_time=any_time, role=role)
                if why is None:
                    if job:
                        job.parked = False
                    return True
                if why in ("cancelled", "closed"):
                    return False
                if job:
                    job.parked = True
                await self._cond.wait()

    # ------------------------------------------------------------ reactions
    async def _react(self, ev: e.EventBase) -> tuple[list[e.EventBase], bool]:
        s, now, out = await self._ahead(), self.now(), []
        veto = False
        out += self._signal_events(signals.detect(s, ev, self.settings), seq_hint=ev.seq)

        match ev:
            case e.AlgedonicSignalRaised(signal_id=sid, unit_id=uid, trigger=trigger, detail=detail):
                if sid not in self._paired_signals and signal_approval_id(sid) not in s.approvals:
                    # raised by an agent (raise_signal tool) or a driver: open its approval
                    out.append(self._signal_approval(sid, uid, trigger, detail, title=_title(trigger),
                                                     options=[signals.CONTINUE, signals.STOP]))
            case e.DesignProposed(unit_id=uid):
                if not any(a.pending and a.request.kind == e.ApprovalKind.DESIGN for a in s.approvals.values()):
                    if ev.structure is not None:
                        kids = ev.structure.children
                        detail = f"{len(kids)} units: " + ", ".join(c.title for c in kids)
                    else:
                        detail = "The root unit does the work itself"
                    if ev.warnings:
                        detail += f" ({len(ev.warnings)} warning{'s' if len(ev.warnings) > 1 else ''})"
                    out.append(e.ApprovalRequested(
                        ts=now, project_id=self.project_id, unit_id=uid, approval_id=f"ap-design-{ev.seq}",
                        kind=e.ApprovalKind.DESIGN, title="Approve identity and first structure",
                        detail=detail, options=["approve", "edit", "cancel"]))
            case e.DesignDecided(approved=True, structure=edit) if s.project.status == ProjectStatus.INTAKE:
                out += await self._snapshot("intake approved")
                out.append(self._status(ProjectStatus.RUNNING))
                if s.design is not None and (edit is None or not edit.split):
                    # As designed, or "do it itself". A split edit waits for root S3's StructureWritten.
                    raised = edit is None and any(f.budget == ev.budget is not None for w in s.design.warnings for f in w.fixes
                                                  if w.code in ("not_feasible", "underfunded"))  # "Raise to $X (expected need)"
                    out += self._apply_plan(s, ev, added=next(x.amount for x in reversed(s.history) if isinstance(
                        x, e.BudgetToppedUp)) if raised else None)
            case e.StructureWritten() if (
                    s.project.status == ProjectStatus.RUNNING and s.design is not None
                    and s.project.root_unit_id not in s.contracts
                    and not any(u.parent_id == s.project.root_unit_id for u in s.units.values())):
                out += self._apply_plan(s, ev)
            case e.SplitDecided(unit_id=uid, verdict=verdict) if uid in s.units and verdict.verdict != Verdict.REJECT:
                out += self._apply_plan(s, ev)
            case e.BudgetRequested(unit_id=uid, request_id=rid, amount=amount) if uid in s.units:
                if ledger.split_top_up(s, uid, ev.least or amount, now, agreed=True) is None:  # nobody above can pay: no judgement
                    out += self._ask_user_to_pay(s, ev, amount)
                    veto = True
            case e.BudgetRequestDecided(unit_id=uid, request_id=rid, granted=granted) if uid in s.units:
                plan_ev = (next(x for x in s.history if x.seq == int(rid.removeprefix(PLAN)))
                           if rid.startswith(PLAN) else None)  # asked for a plan that waits for it, not by the unit
                if granted is not None and plan_ev is not None:  # on top of what the units above don't need
                    granted += ledger.smaller(self._planned(s, plan_ev)[1].short, ledger.can_give(s, uid))
                moves = [] if granted is None or ledger.is_zero(granted) or s.units[uid].parent_id is None else ledger.split_top_up(s, uid, granted, now, agreed=True)
                if plan_ev is not None:
                    out += [*(moves or []), *self._apply_plan(self._with(s, moves or []), plan_ev, asked=True)]
                    veto = True
                elif moves is None:
                    out += self._ask_user_to_pay(s, ev, granted)
                    veto = True  # the unit hears the user's answer instead
                else:
                    out += moves
            case e.ChangeRouted(route=route) if s.project.status == ProjectStatus.RUNNING:
                out += self._reopen(route.to_existing_child or route.at_unit_id, "A change came in")
                if route.new_child is not None and route.at_unit_id in s.units and not _together(
                        ev, await self.store.read(self.project_id, after_seq=ev.seq)):  # else the last one plans them all
                    out += self._apply_plan(s, ev)
                out += self._next_change_request()
            case e.ContractSigned(unit_id=uid) if uid == s.project.root_unit_id:
                out += self._next_change_request()  # the design is in force: what was asked during intake goes now
            case e.ApprovalResolved():
                out += await self._on_approval_resolved(ev, s)
            case e.ReworkRouted(to_unit_id=to, reason=reason) if to in s.units:
                if (draw := ledger.rework_draw(s, to, self.settings.reserve_fraction, now, "rework")) is not None:
                    out.append(draw)
            case e.AuditCompleted(repeated=False, result=result):  # what couldn't be checked before it is an old question
                out += [x for x in self._close_questions([result.unit_id], "The work was checked again since.")
                        if "criteria" in (s.approvals[x.approval_id].request.tool_input or {})]
            case e.UnitStateChanged(unit_id=uid, state=state) if uid in s.units:
                if (state in DONE_STATES and s.running_change_requests()
                        and not Changes(s.history).answered(uid)):
                    # a change came in between its check and this event: it isn't done, and nothing builds on it
                    out += self._reopen(uid, "A change came in while it was checked")
                    return out, True
                if state in DONE_STATES and any(c.unit_id == uid and _rewrites(c) for c in s.calls_in_flight.values()):
                    out += self._reopen(uid, "Its worker is in another turn")  # it began before that check ended
                    return out, True
                if state == UnitState.ACCEPTED and (ret := ledger.return_leftover(s, uid, now)) is not None:
                    out.append(ret)
                if state == UnitState.FINAL:
                    out += self._close_questions([uid], "This unit is final.", [e.ApprovalKind.SIGNAL])
                    if uid == s.project.root_unit_id:
                        out += await self._finish()
            case e.ProjectStatusChanged(status=ProjectStatus.READY | ProjectStatus.FAILED):
                out += self._close_questions()
                out += self._next_change_request()
            case e.FollowUpClassified(follow_up_id=fid, classification=FollowUpClassification(kind=kind)):
                if kind == FollowUpKind.CHANGE_REQUEST and not any(
                        c.follow_up_id == fid for c in s.change_requests.values()):
                    f = s.follow_ups[fid]
                    cid = f"cr-{fid}"
                    out.append(e.ChangeRequestQueued(ts=now, project_id=self.project_id, change_request_id=cid,
                                                     follow_up_id=fid, text=f.text,
                                                     position=len(s.change_requests) + 1))
            case e.ChangeRequestQueued():
                out += self._next_change_request()
            case e.ChangeRequestWithdrawn():
                out += self._next_change_request() or await self._finish()
            case e.UnitReleased(unit_id=uid, by="stop"):
                out += self._stop_unit(s, uid)
            case e.ProjectCancelled(unit_id=uid):
                for u in s.subtree(uid) if uid else [None]:
                    self._side(self.engine.runner.cancel(self.project_id, u))
                gone = s.subtree(uid) if uid else list(s.units)
                # nobody decides these any more, and a unit that starts again must not wait for them
                out += [self._answered(u, s.budget_requests[u].request_id, None, "The work was stopped", "sutra")
                        for u in gone if u in s.budget_requests]
                out += [e.LimitDecided(ts=now, project_id=self.project_id, unit_id=u, report_id=s.limit_reports[u].report_id,
                                       remedy=Remedy.GO_ON, reason=STOPPED, decided_by="sutra")
                        for u in gone if u in s.limit_reports]
                if uid:
                    out += self._close_questions(gone, "The user stopped this unit.", [
                        e.ApprovalKind.SIGNAL, e.ApprovalKind.ESCALATION, e.ApprovalKind.PERMISSION])
                    out += self._stop_waiting(s)
                await self.notify()
            case e.AgentCallStarted(unit_id=uid) if (_rewrites(ev) and s.project.status == ProjectStatus.RUNNING
                                                     and s.units[uid].state in DONE_STATES and not s.is_cancelled(uid)):
                out += self._reopen(uid, "It has started another turn")  # its files may change: not done until checked again
            case e.UnitBlocked():  # perhaps on a unit that was stopped just before
                out += self._stop_waiting(s)
            case e.ProjectResumed() | e.RateLimitResumed():
                out += self._next_change_request()
                await self.notify()
        return out, veto

    def _stop_waiting(self, s: ProjectState) -> list[e.EventBase]:
        """The units that wait for the output of a stopped unit stop too: their input won't come."""
        return [e.ProjectCancelled(ts=self.now(), project_id=self.project_id, unit_id=w) for w, inputs in s.blocked.items()
                if not s.is_cancelled(w) and any((i := s.interfaces.get(x)) and not i.published
                                                 and i.spec.provider in s.cancelled_units for x in inputs)]

    def _stop_unit(self, s: ProjectState, uid: str) -> list[e.EventBase]:
        """The user stopped a unit. The unit above it goes on without it (VSM's IntegrationDriver hears of it); with none
        above it nothing is left to do, so the project ends. A unit is stopped once: a second stop would join again."""
        if uid in s.cancelled_units:
            return []
        if s.units[uid].parent_id is not None:
            return [e.ProjectCancelled(ts=self.now(), project_id=self.project_id, unit_id=uid)]
        out: list[e.EventBase] = [e.ProjectCancelled(ts=self.now(), project_id=self.project_id)]
        if s.project.status in (ProjectStatus.RUNNING, ProjectStatus.INTAKE):
            out.append(self._status(ProjectStatus.FAILED, reason=f"Stopped by the user: {s.units[uid].title}"))
        return out

    def _close_questions(self, units: Collection[str] = (), why: str = "", kinds: Collection[e.ApprovalKind] = (
            e.ApprovalKind.SIGNAL, e.ApprovalKind.ESCALATION)) -> list[e.EventBase]:
        """Nobody needs to answer what is over (B4): a final unit's open signals; every open signal and escalation of
        a stopped unit and the units below it, and once the project is ready or has failed, of all."""
        why = why or f"The project is {self.state.project.status.value}."
        return [e.ApprovalResolved(ts=self.now(), project_id=self.project_id, unit_id=a.request.unit_id,
                                   approval_id=a.id, approved=False, choice=e.CLOSED, note=why)
                for a in self.state.approvals.values() if a.pending and a.request.kind in kinds
                and (not units or a.request.unit_id in units)]

    def _reopen(self, unit_id: str, reason: str) -> list[e.EventBase]:
        """The unit and every unit above it work again."""
        units = self.state.units
        return [e.UnitStateChanged(ts=self.now(), project_id=self.project_id, unit_id=u, state=UnitState.WORKING,
                                   reason=reason)
                for u in [unit_id, *self.state.ancestors(unit_id)] if units[u].state != UnitState.WORKING]

    async def _finish(self) -> list[e.EventBase]:
        """Ready, once the root is final. While the project is paused a queued change waits, and Ready waits for it."""
        s = self.state
        if (s.project.status == ProjectStatus.READY or s.root is None or s.root.state != UnitState.FINAL
                or (s.project.paused and s.queued_change_requests())):
            return []
        if any(isinstance(x, e.ChangeRequestStarted) for x in await self.store.read(self.project_id, after_seq=s.last_seq)):
            return []  # started a moment ago, not in the state yet
        done = s.running_change_requests()
        before = {x.label for x in s.snapshots}  # only a change that reopened the project has a "before"
        label = next((cr.id for cr in done if f"change request {cr.id} start" in before), None)
        out = await self._snapshot(f"change request {label} end" if label else "final")
        out += [e.ChangeRequestCompleted(ts=self.now(), project_id=self.project_id, change_request_id=cr.id)
                for cr in done]
        return [*out, self._status(ProjectStatus.READY)]

    def _planned(self, s: ProjectState, ev: e.EventBase, extra: BudgetBundle = BudgetBundle.zero()
                 ) -> tuple[list[e.EventBase], e.BudgetPlanned | None]:
        """What the plan that `ev` decided comes to when its unit gets `extra` first, and its BudgetPlanned."""
        root, now, how = s.project.root_unit_id, self.now(), {"fallback": self.settings.reserve_fraction, "extra": extra}
        out: list[e.EventBase] = []
        proposal, by = None, None
        match ev:
            case e.DesignDecided():
                contract, plan = s.design.contract, s.design.structure
                if ev.structure is not None and not ev.structure.split and plan and plan.handed_on():
                    contract = contract.model_copy(update={"notes": f"{contract.notes}\n\n{plan.handed_on()}".strip()})
                out.append(self._root_contract(contract, s))
                proposal = plan if ev.structure is None else None
            case e.StructureWritten():
                out.append(self._root_contract(ev.contract or s.design.contract, s))
                proposal = ev.structure.model_copy(update={"unit_id": root})
            case e.SplitDecided(unit_id=uid, verdict=verdict):
                if verdict.verdict == Verdict.COUNTER and verdict.counter is not None:
                    proposal, by = verdict.counter.model_copy(update={"unit_id": uid}), (ev.decided_by, Role.S3)
                elif verdict.verdict == Verdict.APPROVE:
                    proposal, by = next((x.proposal for x in reversed(s.history) if x.type == "split_proposed"
                                         and x.unit_id == uid and x.seq < ev.seq), None), (uid, Role.LEAF)
            case e.ChangeRouted(route=route):
                if s.units[route.at_unit_id].kind != UnitKind.VIABLE:
                    out.append(e.UnitKindChanged(ts=now, project_id=self.project_id, unit_id=route.at_unit_id,
                                                 kind=UnitKind.VIABLE))
                routes = [*_together(ev, reversed([x for x in s.history if x.seq and x.seq < ev.seq]))][::-1] + [route]
                out += splits.child_events(s, route.at_unit_id, [r.new_child for r in routes], now, set(s.units),
                                           by=(route.at_unit_id, Role.S3),
                                           reason="; ".join(dict.fromkeys(r.reason for r in routes)),
                                           notes=splits.first_notes(s, next(iter(s.children.get(route.at_unit_id, [])), route.at_unit_id)),
                                           **how)[0]
        if proposal is not None:
            out += splits.split_events(s, proposal, now, by, **how)
        planned = next((x for x in out if isinstance(x, e.BudgetPlanned)), None)
        if planned is None and isinstance(ev, e.DesignDecided):  # one unit does it all: nothing is handed out
            alone = allocation.plan(s.history, root, s.budgets[root].remaining, {},
                                    allocation.job_estimate(s.history, root), fallback=0)
            planned = e.BudgetPlanned(ts=now, project_id=self.project_id, unit_id=root, units=[],
                                      **alone.amounts)
        return out, planned

    def _apply_plan(self, s: ProjectState, ev: e.EventBase, *, asked: bool = False, accepted: bool = False,
                    added: BudgetBundle | None = None) -> list[e.EventBase]:
        """Carry out the plan that `ev` decided. What it lacks comes first from what the units above don't need. When
        even the minimums don't fit, the nearest unit above that keeps something is `asked` once, then the user. The
        user `added` what a card showed for all that is expected: when that no longer covers it, they are asked again."""
        events, planned = self._planned(s, ev)
        if planned is None:
            return events
        uid, moves = planned.unit_id, []
        if s.is_cancelled(uid):
            return []  # stopped while its plan was judged
        short, least = (ledger.lacking(s, uid, x) for x in (planned.short, planned.short_minimum))
        give = ledger.smaller(planned.short, ledger.can_give(s, uid))
        if not ledger.is_zero(give):
            moves = ledger.split_top_up(s, uid, give, self.now()) or []
            events, planned = self._planned(s, ev, give)
        accepted = accepted or any(isinstance(x, e.ShortageAccepted) and x.plan_seq == self._plan_seq(s, ev)
                                   for x in s.history)
        fits = e.Case.NOT_FEASIBLE not in planned.cases.values() if added is None else ledger.is_zero(planned.short.money())
        if accepted or fits:
            return self._guarded([*moves, *events], s)
        chain = s.ancestors(uid)
        if not asked and added is None and allocation.may_replan(s.history, self.settings.replan_share):
            for below, above in zip([uid, *chain], chain):
                b = s.budgets[above]
                amount = ledger.smaller(planned.short, b.remaining - b.available).money()
                if any(getattr(amount, d) > 0 for d, c in planned.cases.items() if c == e.Case.NOT_FEASIBLE):
                    return [e.BudgetRequested(
                        ts=self.now(), project_id=self.project_id, unit_id=below, request_id=f"{PLAN}{ev.seq}", amount=amount,
                        reason=f"Sutra asks, for the plan of {s.units[uid].title}: even its minimum doesn't fit what it has. "
                               "Only what you keep for your own work and for shortages can help. Give only what your own "
                               "plan still works without.")]
        return self._signal_events([signals.not_feasible(s.units[uid].title, planned, ev, short, least, added)], seq_hint=ev.seq,
                                   suffix=f"-{s.last_seq}")

    @staticmethod
    def _plan_seq(s: ProjectState, ev: e.EventBase) -> int:
        """The event that holds the plan: the design itself when `ev` approves one."""
        if not isinstance(ev, e.DesignDecided):
            return ev.seq
        return next(x.seq for x in reversed(s.history) if isinstance(x, e.DesignProposed))

    def _go_on(self, s: ProjectState, ev: e.EventBase) -> list[e.EventBase]:
        """The user's own decision to go on with a plan that isn't feasible, on record."""
        planned = self._planned(s, ev)[1]
        if planned is None or e.Case.NOT_FEASIBLE not in planned.cases.values():
            return []
        return [e.ShortageAccepted(ts=self.now(), project_id=self.project_id, unit_id=planned.unit_id,
                                   plan_seq=self._plan_seq(s, ev), cases=planned.cases, short=planned.short,
                                   short_minimum=planned.short_minimum)]

    def _root_contract(self, contract, s: ProjectState) -> e.ContractSigned:
        """The root contract, with the root's budget as it stands (a quick fix may have raised it)."""
        root = s.project.root_unit_id
        update = {"unit_id": root}
        if root in s.budgets:
            update["budget"] = s.budgets[root].allocated
        return e.ContractSigned(ts=self.now(), project_id=self.project_id, unit_id=root,
                                contract=contract.model_copy(update=update))

    def _guarded(self, events: list[e.EventBase], state: ProjectState) -> list[e.EventBase]:
        """Engine-built organisation changes pass the same guards as drivers' (limits become signals)."""
        result = guards.check(state, events, self.settings)
        for ev, why in result.refused:
            self.errors.append(f"refused {ev.type} for {ev.unit_id}: {why}")
        return result.accepted + self._signal_events(result.signals, seq_hint=self.state.last_seq)

    def _ask_user_to_pay(self, s: ProjectState, ev: e.BudgetRequested | e.BudgetRequestDecided, amount: BudgetBundle
                         ) -> list[e.EventBase]:
        """The units above can't pay a request: the user can. A plan's own request has its own question."""
        uid, rid = ev.unit_id, ev.request_id
        if rid.startswith(PLAN):
            return [self._answered(uid, rid, None, "Nobody above can pay it", "sutra")]
        return self._signal_events([signals.not_enough(s.units[uid].title, uid, rid, amount, ledger.lacking(s, uid, amount))],
                                   seq_hint=ev.seq)

    def _answered(self, uid: str, rid: str, granted: BudgetBundle | None, reason: str, by: str) -> e.BudgetRequestDecided:
        return e.BudgetRequestDecided(ts=self.now(), project_id=self.project_id, unit_id=uid, request_id=rid,
                                      granted=granted, reason=reason, decided_by=by)

    async def _on_approval_resolved(self, ev: e.ApprovalResolved, s: ProjectState) -> list[e.EventBase]:
        now, out = self.now(), []
        view = s.approvals.get(ev.approval_id)
        if view is None:
            return out
        req = view.request
        if req.kind == e.ApprovalKind.SIGNAL:
            sig = s.signals.get(req.approval_id.removeprefix("ap-"))
            if ev.choice == e.CLOSED:
                return out
            if req.tool_input and "plan_seq" in req.tool_input and ev.choice != signals.STOP and (ev.approved or ev.choice):
                plan_ev = next(x for x in s.history if x.seq == req.tool_input["plan_seq"])
                if ev.choice == funding.ADD:
                    added = self._added(req)
                    return [added, *self._apply_plan(self._with(s, [added]), plan_ev, added=added.amount)]
                if ev.choice == signals.ONE_UNIT:
                    return [e.SplitDecided(ts=now, project_id=self.project_id, unit_id=plan_ev.unit_id,
                                           decided_by=plan_ev.decided_by, verdict=RubricVerdict(
                                               verdict=Verdict.REJECT, reason="The user decided: the budget doesn't pay for "
                                               "the split, so one worker does the whole job."))]
                return [*self._go_on(s, plan_ev), *self._apply_plan(s, plan_ev, accepted=True)]
            if req.tool_input and "request_id" in req.tool_input and ev.choice != signals.STOP and (ev.approved or ev.choice):
                uid, rid = req.unit_id, req.tool_input["request_id"]
                if ev.choice != funding.ADD:
                    return [self._answered(uid, rid, None, "The user decided: go on without it, with what you have", "user")]
                amount = BudgetBundle.model_validate(req.tool_input["amount"])
                added = self._added(req)
                rest = ledger.more_than(ledger.lacking(s, uid, amount), added.amount)
                top = s.units[uid].parent_id is None  # what is added is its own at once: only the rest is still asked for
                if ledger.is_zero(rest):
                    return [added, self._answered(uid, rid, s.budget_requests[uid].amount if top and uid in s.budget_requests
                                                  else amount, "The user added budget for it", "user")]
                return [added, *self._signal_events([signals.not_enough(
                    s.units[uid].title, uid, rid, rest if top else amount, rest, added.amount)], seq_hint=ev.seq)]
            budget = sig is not None and sig.trigger == e.AlgedonicTrigger.LOW_BUDGET
            choice = ev.choice or (funding.ADD if budget and ev.approved else "")
            if choice == funding.ADD or (budget and choice == signals.GRANT
                                         and req.unit_id == s.project.root_unit_id):
                if req.tool_input:
                    added = self._added(req)
                else:  # v0.1's card showed no amount
                    low = funding.project_low(s, self.settings.thresholds.low_budget_fraction, now) or [*funding.DIMS]
                    added = e.BudgetToppedUp(ts=now, project_id=self.project_id, unit_id=s.project.root_unit_id,
                                             amount=funding.top_up(s, low, now), reason=funding.TITLE)
                out.append(added)
                after = self._with(s, [added])
                if gone := funding.gone(after, now):
                    out += self._signal_events([signals.out_of_budget(after, gone, now, added.amount)], seq_hint=ev.seq)
            elif choice == funding.DELIVER:
                out.append(e.ProjectCancelled(ts=now, project_id=self.project_id))
                out.append(self._status(ProjectStatus.FAILED, reason=e.DELIVERED_UNFINISHED))
            elif choice == signals.STOP or (not ev.approved and signals.STOP in req.options
                                            and (budget or not ev.choice)):
                out.append(e.ProjectCancelled(ts=now, project_id=self.project_id))
                out.append(self._status(ProjectStatus.FAILED, reason=(
                    "Out of budget: stopped by the user" if budget else f"Stopped by the user: {req.title}")))
        elif req.kind == e.ApprovalKind.ESCALATION and ev.choice == funding.DELIVER:
            out.append(e.ProjectCancelled(ts=now, project_id=self.project_id))
            out.append(self._status(ProjectStatus.FAILED, reason=e.DELIVERED_UNFINISHED))
        elif req.kind == e.ApprovalKind.ESCALATION and signals.STOP_UNIT in req.options and req.unit_id in s.units and (
                ev.choice == signals.STOP_UNIT or not (ev.approved or ev.choice)):
            out += self._stop_unit(s, req.unit_id)
        elif req.kind == e.ApprovalKind.CHANGE_REQUEST:
            cr = next((c for c in s.change_requests.values() if change_request_approval_id(c.id) == ev.approval_id),
                      None)
            if cr is not None and ev.approved and cr.status == ChangeRequestStatus.QUEUED:
                out += await self._snapshot(f"change request {cr.id} start")
                out += self._start_change(cr)
                out.append(self._status(ProjectStatus.RUNNING))
            elif cr is not None and not ev.approved:
                out += self._next_change_request(skip=cr.id)
        await self.notify()
        return out

    def _added(self, req: e.ApprovalRequested) -> e.BudgetToppedUp:
        """What the user's "add budget" adds: what the card showed, never more. They are asked again for the rest."""
        return e.BudgetToppedUp(ts=self.now(), project_id=self.project_id, unit_id=self.state.project.root_unit_id,
                                reason=req.title, amount=BudgetBundle.model_validate(req.tool_input["top_up"]))

    def _start_change(self, cr) -> list[e.EventBase]:
        """The budget that comes with a change, and the change itself: root S3 routes it."""
        f = self.state.follow_ups.get(cr.follow_up_id)
        at = {"ts": self.now(), "project_id": self.project_id, "change_request_id": cr.id}
        return [e.BudgetToppedUp(**at, unit_id=self.state.project.root_unit_id,
                                 amount=(f.budget if f is not None else None) or BUDGET_PRESETS["small"]),
                e.ChangeRequestStarted(**at)]

    def _next_change_request(self, skip: str | None = None) -> list[e.EventBase]:
        """The head of the queue. While the project runs it starts at once, as soon as every earlier change is routed;
        sending it was the user's go. Once the project is Ready (or failed), the user is asked first (Q62)."""
        s = self.state
        if s.project.status == ProjectStatus.RUNNING:
            queue = [c for c in s.queued_change_requests() if c.id not in self._starting]
            if (not queue or s.project.paused or s.cancelled or s.project.root_unit_id not in s.contracts
                    or not Changes(s.history).all_routed()):
                return []
            self._starting.add(queue[0].id)
            return self._start_change(queue[0])
        if s.project.status == ProjectStatus.INTAKE:
            return []
        if s.project.status == ProjectStatus.FAILED and s.project.root_unit_id not in s.contracts:
            return []  # failed at intake: there is no design for a change to fix
        if any(a.pending and a.request.kind == e.ApprovalKind.CHANGE_REQUEST for a in s.approvals.values()):
            return []
        queue = [c for c in s.queued_change_requests() if c.id != skip]
        if not queue:
            return []
        cr = queue[0]
        aid = change_request_approval_id(cr.id)
        if aid in s.approvals:
            return []
        return [e.ApprovalRequested(ts=self.now(), project_id=self.project_id, unit_id=s.project.root_unit_id,
                                    approval_id=aid, kind=e.ApprovalKind.CHANGE_REQUEST,
                                    title="Approve change request", detail=cr.text, options=["approve", "deny"])]

    def workspace(self) -> WorkspaceManager | None:
        """This project's workspace manager (Runtime's), if the engine was given a factory."""
        if self._workspace is None and self.engine.workspace_factory is not None:
            folder = self.state.project.workspace if self.state.project else str(Path(self.store.path).parents[1])
            self._workspace = self.engine.workspace_factory(folder, self.project_id)
        return self._workspace

    async def _snapshot(self, label: str) -> list[e.EventBase]:
        ws = self.workspace()
        if ws is None:
            return []
        try:
            commit = await ws.snapshot(label)
        except Exception as exc:
            log.warning("snapshot %r failed: %s", label, exc)
            self.errors.append(f"snapshot {label!r} failed: {exc}")
            return []
        return [e.WorkspaceSnapshotted(ts=self.now(), project_id=self.project_id, commit=commit, label=label)]

    def _status(self, status: ProjectStatus, reason: str = "") -> e.ProjectStatusChanged:
        return e.ProjectStatusChanged(ts=self.now(), project_id=self.project_id, status=status, reason=reason)

    # ------------------------------------------------------------ signals
    def _signal_open(self, unit_id: str | None, trigger: e.AlgedonicTrigger, title: str | None = None) -> bool:
        """One signal per (unit, trigger) at a time: one is pending, or appended and not applied yet."""
        if self.state.signal_pending(unit_id, trigger, title):
            return True
        sid = self._last_signal.get((unit_id, trigger, title))
        return sid is not None and signal_approval_id(sid) not in self.state.approvals

    def _signal_events(self, specs: list[signals.SignalSpec], *, seq_hint: int, suffix: str = "") -> list[e.EventBase]:
        out: list[e.EventBase] = []
        for i, sp in enumerate(specs):
            sid = f"sig-{seq_hint}-{i}{suffix}"
            title = sp.title if sp.trigger == e.AlgedonicTrigger.LIMIT_EXCEEDED else None  # its questions differ
            waits = sp.data is not None and not sp.data.keys().isdisjoint(("plan_seq", "request_id"))  # needs its own answer
            if sid in self.state.signals or (not waits and self._signal_open(sp.unit_id, sp.trigger, title)):
                continue
            self._paired_signals.add(sid)
            self._last_signal[(sp.unit_id, sp.trigger, title)] = sid
            out.append(e.AlgedonicSignalRaised(ts=self.now(), project_id=self.project_id, unit_id=sp.unit_id,
                                               signal_id=sid, trigger=sp.trigger, detail=sp.detail))
            out.append(self._signal_approval(sid, sp.unit_id, sp.trigger, sp.detail, sp.title, sp.options, sp.data))
        return out

    def _signal_approval(self, sid: str, unit_id: str | None, trigger: e.AlgedonicTrigger, detail: str, title: str,
                         options: list[str], data: dict | None = None) -> e.ApprovalRequested:
        return e.ApprovalRequested(ts=self.now(), project_id=self.project_id, unit_id=unit_id,
                                   approval_id=signal_approval_id(sid), kind=e.ApprovalKind.SIGNAL, title=title,
                                   detail=detail, options=options, tool_input=data)

    async def raise_signals(self, specs: list[signals.SignalSpec], *, seq_hint: int) -> None:
        # Signals raised outside the consumer get a unique suffix so ids never collide.
        events = self._signal_events(specs, seq_hint=seq_hint, suffix=f"-{uuid.uuid4().hex[:6]}")
        if events:
            await self.append(*events)

    def _side(self, coro: Any) -> None:
        task = asyncio.create_task(coro)
        self._side_tasks.add(task)
        task.add_done_callback(self._side_tasks.discard)

    # ------------------------------------------------------------ requests from the user (API)
    def _attached(self, message_ref: str, attach: Attach | None) -> list[e.EventBase]:
        """The message's attachments, copied into the workspace's inputs/ (docs/attachments.md)."""
        if attach is None:
            return []
        files = attach(Path(self.state.project.workspace))
        return [e.AttachmentsAdded(ts=self.now(), project_id=self.project_id, message_ref=message_ref,
                                   files=files)] if files else []

    async def answer_intake(self, answers: list[str], notes: str = "", attach: Attach | None = None) -> None:
        if self.state.project.status != ProjectStatus.INTAKE:
            raise EngineError("intake is over")
        await self.append(*self._attached("intake", attach), e.IntakeAnswered(ts=self.now(), project_id=self.project_id,
                                           unit_id=self.state.project.root_unit_id,
                                           answers=design.fill_defaults(self.state.intake_questions, answers),
                                           notes=notes.strip()))

    async def decide_design(self, approved: bool, edit_notes: str = "", *, structure: StructureEdit | None = None,
                            budget: BudgetBundle | None = None, go_on: bool = False, sutra_decides: bool = False,
                            attach: Attach | None = None) -> None:
        """The user's decision on the design (docs/intake-redesign.md). Approving may carry an edited structure
        (root S3 writes its contracts, then work starts) or a new project total (a quick fix); the plan is worked out
        again from its estimates. `go_on`: with a plan that isn't feasible, knowing it."""
        s = self.state
        if s.project.status != ProjectStatus.INTAKE or s.design is None:
            raise EngineError("there is no design waiting for a decision")
        if sutra_decides and not edit_notes.strip():
            edit_notes = design.SUTRA_DECIDES_NOTE
        if sutra_decides:
            approved = False
        now, out = self.now(), []
        top_up = None
        if approved:
            if structure is not None and (problems := design.structure_problems(structure)):
                raise EngineError("; ".join(problems))
            root = s.project.root_unit_id
            if budget is not None:
                top_up = budget - s.budgets[root].allocated
                if top_up == BudgetBundle.zero():
                    top_up, budget = None, None
            if structure is not None and design.same_structure(structure, s.design):
                structure = None
        else:
            structure, budget = None, None
        pending = [a for a in s.approvals.values() if a.pending and a.request.kind == e.ApprovalKind.DESIGN]
        for a in pending:
            out.append(e.ApprovalResolved(ts=now, project_id=self.project_id, unit_id=a.request.unit_id,
                                          approval_id=a.id, approved=approved,
                                          choice="approve" if approved else ("edit" if edit_notes else "cancel"),
                                          note=edit_notes))
        ref = f"approval:{pending[0].id}" if pending else "design"
        out[:0] = self._attached(ref, attach)
        if top_up is not None:
            out.append(e.BudgetToppedUp(ts=now, project_id=self.project_id, unit_id=s.project.root_unit_id,
                                        amount=top_up, reason="raised at the design approval"))
        decided = e.DesignDecided(ts=now, project_id=self.project_id, unit_id=s.project.root_unit_id,
                                  approved=approved, edit_notes=edit_notes, structure=structure, budget=budget,
                                  sutra_decides=sutra_decides)
        if approved and go_on and (structure is None or not structure.split):
            out += self._go_on(self._with(s, out), decided)
        out.append(decided)
        if not approved and not edit_notes:  # "Cancel" at intake
            out.append(e.ProjectCancelled(ts=now, project_id=self.project_id))
            out.append(self._status(ProjectStatus.FAILED, reason="Cancelled at intake"))
        await self.append(*out)

    async def follow_up(self, text: str, budget: BudgetBundle | None = None, attach: Attach | None = None) -> str:
        fid = f"f-{uuid.uuid4().hex[:8]}"
        await self.append(*self._attached(f"follow-up:{fid}", attach), e.FollowUpReceived(ts=self.now(), project_id=self.project_id, follow_up_id=fid, text=text,
                                             budget=budget))
        return fid

    async def reclassify(self, follow_up_id: str, kind: FollowUpKind) -> None:
        f = self.state.follow_ups.get(follow_up_id)
        if f is None:
            raise EngineError(f"unknown follow-up {follow_up_id}")
        await self.append(e.FollowUpClassified(
            ts=self.now(), project_id=self.project_id, follow_up_id=follow_up_id, overridden_by_user=True,
            classification=FollowUpClassification(kind=kind, reason="Changed by the user")))

    def _queued(self, change_request_id: str):
        cr = self.state.change_requests.get(change_request_id)
        if cr is None:
            raise EngineError(f"unknown change request {change_request_id}")
        if cr.status != ChangeRequestStatus.QUEUED:
            raise EngineError(f"change request {change_request_id} is {cr.status.value}; only queued ones can change")
        return cr

    async def edit_change_request(self, change_request_id: str, text: str) -> None:
        self._queued(change_request_id)
        await self.append(e.ChangeRequestEdited(ts=self.now(), project_id=self.project_id,
                                                change_request_id=change_request_id, text=text))

    async def withdraw_change_request(self, change_request_id: str) -> None:
        cr = self._queued(change_request_id)
        out: list[e.EventBase] = []
        ap = self.state.approvals.get(change_request_approval_id(cr.id))
        if ap is not None and ap.pending:
            out.append(e.ApprovalResolved(ts=self.now(), project_id=self.project_id, unit_id=ap.request.unit_id,
                                          approval_id=ap.id, approved=False, note="Withdrawn by the user"))
        out.append(e.ChangeRequestWithdrawn(ts=self.now(), project_id=self.project_id,
                                            change_request_id=change_request_id))
        await self.append(*out)

    async def control(self, action: str, unit_id: str | None = None) -> None:
        s = self.state
        if unit_id is not None and unit_id not in s.units:
            raise EngineError(f"unknown unit {unit_id}")
        now = self.now()
        if action == "cancel" and unit_id is not None:
            async with self._moving:  # never between a decision's last look at the log and its events (`submit`)
                later = await self.store.read(self.project_id, after_seq=s.last_seq)
                if not any(isinstance(x, e.ProjectCancelled) and x.unit_id == unit_id for x in later):  # a double click
                    await self.append(*self._stop_unit(s, unit_id))
        elif action == "pause":
            await self.append(e.ProjectPaused(ts=now, project_id=self.project_id, unit_id=unit_id))
        elif action == "resume":
            await self.append(e.ProjectResumed(ts=now, project_id=self.project_id, unit_id=unit_id))
        elif action == "cancel":
            out: list[e.EventBase] = [e.ProjectCancelled(ts=now, project_id=self.project_id)]
            if s.project.status in (ProjectStatus.RUNNING, ProjectStatus.INTAKE):
                out.append(self._status(ProjectStatus.FAILED, reason="Cancelled by the user"))
            await self.append(*out)
        else:
            raise EngineError(f"unknown action {action}")

    async def release_unit(self, unit_id: str, by: str, note: str = "") -> e.UnitReleased:
        """The human answers a held unit: a note ("note") or "stop". Refused unless the unit is held."""
        if unit_id not in self.state.units:
            raise EngineError(f"unknown unit {unit_id}")
        if unit_id not in self.state.held:
            raise EngineError(f"{unit_id} is not held")
        note = note.strip()
        if by == "note" and not note:
            raise ValueError("the note is empty")
        [stored] = await self.append(e.UnitReleased(ts=self.now(), project_id=self.project_id, unit_id=unit_id,
                                                   by=by, note=note if by == "note" else ""))
        await self.wait_applied(stored.seq)
        return stored

    async def retry_driver(self, unit_id: str, failure_seq: int) -> None:
        """The user retries a failed driver: append DriverRetried and run the trigger event again for
        the driver(s) of that role whose job failed on it. Refused if already retried."""
        s = self.state
        failure = next((x for x in s.history if x.seq == failure_seq), None)
        if not isinstance(failure, e.DriverFailed) or failure.unit_id != unit_id:
            raise EngineError(f"seq {failure_seq} is not a driver failure of {unit_id}")
        if any(isinstance(x, e.DriverRetried) and x.failure_seq == failure_seq for x in s.history):
            raise EngineError(f"the failure at seq {failure_seq} was already retried")
        if not failure.retryable:
            raise EngineError("this failure can't be retried")
        trigger = next((x for x in s.history if x.seq == failure.trigger_seq), None)
        keys = driver_keys(self.engine.drivers)
        role = str(failure.role)
        failed = [k for k in await self.store.failed_jobs(self.project_id, failure.trigger_seq, unit_id)
                  if k in keys and str(keys[k].role) == role]
        if trigger is None or not failed:
            raise EngineError("nothing to retry: the failed job is not on record")
        await self.append(e.DriverRetried(ts=self.now(), project_id=self.project_id, unit_id=unit_id,
                                          role=failure.role, failure_seq=failure_seq))
        for key in failed:
            await self.store.reopen_job(self.project_id, failure.trigger_seq, key, unit_id)
            self._spawn(Job(keys[key], trigger, unit_id))

    async def ensure_budget(self, unit_id: str) -> str | None:
        """Before a call: move budget to the unit if it runs low and the project has some to spare. Returns why it
        still can't start a call, or None."""
        async with self._fund_lock:  # one at a time: each looks at what the last one left
            threshold = self.settings.thresholds.low_budget_fraction
            if (ledger.exhausted(self.state, unit_id, self.now()) is None
                    and ledger.low_budget(self.state, unit_id, threshold) is None):
                return None
            await self.settled()  # budget may still be on its way
            if (ledger.exhausted(self.state, unit_id, self.now()) is not None
                    or ledger.low_budget(self.state, unit_id, threshold) is not None):
                async with self._moving:
                    stored = await self.append(*(funding.fund(await self._ahead(), unit_id, self.now(), self.calling) or []))
                if stored:
                    await self.wait_applied(stored[-1].seq)
            return ledger.exhausted(self.state, unit_id, self.now())

    async def ask_for_budget(self, unit_id: str, role: Role = Role.LEAF) -> None:
        """The unit can't go on, and the project has nothing to spare or the unit used far more than planned: ask the human, unless that question is open.
        A unit that spent without getting anywhere is looked at by its parent's S3 first."""
        if self.blocked_reason(unit_id, role=role) is not None:
            return  # asked already, or the project was just stopped
        s, root = self.state, self.state.project.root_unit_id
        if (request := funding.diagnose(s, unit_id, self.now())) is not None:
            await self.wait_applied((await self.append(request))[-1].seq)
            return
        if not self._signal_open(root, e.AlgedonicTrigger.LOW_BUDGET):
            low = funding.project_low(s, self.settings.thresholds.low_budget_fraction, self.now())
            if not low and not funding.over(s, unit_id):
                low = [*funding.DIMS]
            await self.raise_signals([signals.out_of_budget(s, low, self.now())], seq_hint=s.last_seq)
        await self.wait_applied(await self.store.last_seq(self.project_id))

    async def resolve_approval(self, approval_id: str, *, approved: bool, scope: e.ApprovalScope | None = None,
                               choice: str = "", note: str = "", attach: Attach | None = None) -> None:
        view = self.state.approvals.get(approval_id)
        if view is None:
            raise EngineError(f"unknown approval {approval_id}")
        if not view.pending:
            raise EngineError(f"approval {approval_id} is already resolved")
        if view.request.kind == e.ApprovalKind.DESIGN:
            await self.decide_design(approved, note, attach=attach)
            return
        if view.request.kind == e.ApprovalKind.PERMISSION and approved and scope is None:
            scope = e.ApprovalScope.ONCE
        await self.append(*self._attached(f"approval:{approval_id}", attach),
                          e.ApprovalResolved(ts=self.now(), project_id=self.project_id, unit_id=view.request.unit_id,
                                             approval_id=approval_id, approved=approved, scope=scope, choice=choice,
                                             note=note))


def _rewrites(call: e.AgentCallStarted) -> bool:
    """A worker's turn that may change what it delivered. Its "improve" turn is part of the check that follows it."""
    return call.role == Role.LEAF and call.purpose != "improve"


def _together(ev: e.ChangeRouted, others: Iterable[e.EventBase]) -> list[ChangeRoute]:
    """The new units decided together with `ev`: the same change at the same unit, in the same batch of events (it has
    one time). `others` come one after another, away from `ev`."""
    out = []
    for x in others:
        if x.ts != ev.ts or (isinstance(x, e.BudgetPlanned) and x.unit_id == ev.route.at_unit_id):
            break
        if (isinstance(x, e.ChangeRouted) and x.change_request_id == ev.change_request_id
                and x.route.at_unit_id == ev.route.at_unit_id and x.route.new_child is not None):
            out.append(x.route)
    return out


def _title(trigger: e.AlgedonicTrigger) -> str:
    return {
        e.AlgedonicTrigger.LOW_BUDGET: "A unit is low on budget",
        e.AlgedonicTrigger.POLICY_VIOLATION: "An action would break the policy",
        e.AlgedonicTrigger.REPEATED_AUDIT_FAILURE: "A deliverable keeps failing its audit",
        e.AlgedonicTrigger.S3_S4_DEADLOCK: "Control and intelligence are deadlocked",
        e.AlgedonicTrigger.LIMIT_EXCEEDED: "A limit would be exceeded",
    }[trigger]
