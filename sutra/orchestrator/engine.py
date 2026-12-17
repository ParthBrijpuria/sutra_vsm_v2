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
import logging
import uuid
from collections import Counter, deque
from collections.abc import Callable, Iterable, Sequence
from datetime import timedelta
from pathlib import Path
from typing import Any

from sutra.core import events as e
from sutra.core.documents import (
    AttachedFile, FollowUpClassification, FollowUpKind, Policy, PolicyLayerKind, StructureEdit, Verdict,
)
from sutra.core.domain import BudgetBundle, ProjectStatus, UnitKind, UnitState
from sutra.core.protocols import AgentRunner, RoleDriver, WorkspaceManager
from sutra.core.settings import BUDGET_PRESETS, Settings
from sutra.orchestrator import design, guards, ledger, signals, splits
from sutra.orchestrator.clock import Clock, SystemClock
from sutra.orchestrator.context import unit_view
from sutra.orchestrator.metered import EngineUnitRunner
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
# Runaway guard: this many events within RUNAWAY_SECONDS with no agent call in between means a driver loop
# (e.g. an escalation answered and re-raised forever); the root gets a signal, which holds all work.
RUNAWAY_EVENTS = 50
RUNAWAY_SECONDS = 10.0
# Events whose jobs run whatever the unit's state: follow-ups are answered at any time (Q62),
# and the failure analysis must run after a stop.
ANY_TIME_EVENTS = frozenset({"follow_up_received", "follow_up_classified", "project_status_changed"})


class EngineError(Exception):
    """A request the engine refuses (unknown id, wrong state). The API maps it to 4xx."""


class Limiter:
    """Global cap on concurrent CLI calls (Q18); the limit can change while running."""

    def __init__(self, limit: int) -> None:
        self.limit = limit
        self.running = 0
        self.peak = 0
        self._cond = asyncio.Condition()

    async def __aenter__(self) -> None:
        async with self._cond:
            await self._cond.wait_for(lambda: self.running < self.limit)
            self.running += 1
            self.peak = max(self.peak, self.running)

    async def __aexit__(self, *exc: object) -> None:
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
            ledger.root_allocation(project_id, ROOT_UNIT_ID, budget, self.settings.reserve_fraction, now),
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
        self._fail_lock = asyncio.Lock()
        self._jobs: dict[asyncio.Task, Job] = {}
        self._locks: dict[tuple[str, str], asyncio.Lock] = {}
        self._unit_calls: dict[str, asyncio.Lock] = {}  # one agent call at a time per unit (see unit_call_slot)
        # CLI sessions this process has started (or found already in use). With `state.sessions`
        # (from replay) it decides start or resume; it is updated the moment a call returns, before
        # the session lock is released, so the next turn never reads a stale projection.
        self.started_sessions: set[tuple[str, str]] = set()
        self._processing = False
        self._side_tasks: set[asyncio.Task] = set()
        self._workspace: WorkspaceManager | None = None
        self._paired_signals: set[str] = set()  # signals appended together with their approval
        self._burst: deque[tuple[float, str, str | None]] = deque()  # events since the last agent call
        self._last_signal: dict[tuple[str | None, e.AlgedonicTrigger], str] = {}  # (unit, trigger) -> signal id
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
            closing += self._next_change_request()
        for ev in await self.append(*closing):  # apply now, so re-run jobs see the closed calls
            self.state.apply(ev)
            await self._process(ev)
        by_seq = {ev.seq: ev for ev in events}
        keys = driver_keys(self.engine.drivers)
        for seq, key, unit_id in await self.store.pending_jobs(self.project_id):
            driver = keys.get(key)
            if driver is not None and seq in by_seq and unit_id in self.state.units:
                self._spawn(Job(driver, by_seq[seq], unit_id))
        cursor = await self.store.dispatch_cursor(self.project_id)
        for ev in events:
            if ev.seq > cursor:
                await self._process(ev)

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
        return (unit_id, role) in self.started_sessions or (unit_id, role) in self.state.sessions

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

    async def append(self, *events: e.EventBase) -> list[e.EventBase]:
        if not events:
            return []
        return await self.store.append_many([*events, *self._runaway(events)])

    def _runaway(self, events: Sequence[e.EventBase]) -> list[e.EventBase]:
        """A root signal when more than RUNAWAY_EVENTS events were appended within RUNAWAY_SECONDS with no
        agent call between them: a driver loop must not fill the log. Counts only what this process
        appends (never replayed history)."""
        now = self.engine.clock.monotonic()
        for ev in events:
            if isinstance(ev, e.AgentCallStarted):
                self._burst.clear()
            else:
                self._burst.append((now, ev.type, ev.unit_id))
        while self._burst and now - self._burst[0][0] > RUNAWAY_SECONDS:
            self._burst.popleft()
        if len(self._burst) <= RUNAWAY_EVENTS:
            return []
        n, burst = len(self._burst), list(self._burst)
        self._burst.clear()
        top = ", ".join(f"{t} x{c}" for t, c in Counter(t for _, t, _ in burst).most_common(4))
        units = ", ".join(sorted({u for _, _, u in burst if u}))[:200] or "the project"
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
            busy_jobs = [t for t, j in self._jobs.items() if not j.parked]
            behind = self.state.last_seq < await self.store.last_seq(self.project_id)
            if not busy_jobs and not behind and not self._processing and not self._side_tasks:
                await asyncio.sleep(0)
                if (not [t for t, j in self._jobs.items() if not j.parked] and not self._processing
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
        reactions, veto = await self._react(ev)
        if reactions:
            await self.append(*reactions)
        jobs = [] if veto else self._jobs_for(ev)
        await self.store.record_dispatch(self.project_id, ev.seq, [(self._key_of(j.driver), j.unit_id) for j in jobs])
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
        report = False  # a real failure: recorded as DriverFailed once the job is marked failed
        any_time = job.event.type in ANY_TIME_EVENTS
        try:
            job.parked = True  # waiting for the session lock counts as parked
            async with lock:
                job.parked = False
                if not await self.wait_gate(job.unit_id, any_time=any_time, job=job):
                    return
                view = unit_view(self.state, job.unit_id, self.settings)
                runner = EngineUnitRunner(self, job.unit_id, any_time=any_time, job=job)
                produced = await job.driver.handle(job.event, view, runner)
                await self.submit(produced or [])
        except asyncio.CancelledError:
            error = "cancelled"
            raise
        except Exception as exc:
            error = f"{type(exc).__name__}: {exc}"
            if self.state.is_cancelled(job.unit_id):  # its calls were refused or stopped: not a fault
                log.info("driver %s stopped on %s: %s", job.driver.role, job.event.type, error)
            else:
                log.exception("driver %s failed on %s", job.driver.role, job.event.type)
                self.errors.append(f"{job.driver.role}@{job.unit_id} on {job.event.type}: {error}")
                report = True
        finally:
            if not self.closed:
                try:
                    await self.store.finish_job(self.project_id, job.event.seq, self._key_of(job.driver),
                                                job.unit_id, error=error)
                    if report:  # visible to the user, who can retry it (POST .../units/{uid}/retry)
                        await self.append(e.DriverFailed(ts=self.now(), project_id=self.project_id,
                                                         unit_id=job.unit_id, role=job.driver.role,
                                                         trigger_seq=job.event.seq, error=error[:2000]))
                except Exception:  # store closed during shutdown
                    pass

    async def submit(self, events: Sequence[e.EventBase]) -> list[e.EventBase]:
        """Guard events proposed by a driver (or tool handler) and append what passes."""
        if not events:
            return []
        now = self.now()  # the engine's clock stamps every event it appends
        result = guards.check(self.state, [ev.model_copy(update={"ts": now}) for ev in events], self.settings)
        for ev, why in result.refused:
            log.warning("refused %s for %s: %s", ev.type, ev.unit_id, why)
            self.errors.append(f"refused {ev.type} for {ev.unit_id}: {why}")
        stored = await self.append(*result.accepted)
        if result.signals:
            await self.raise_signals(result.signals, seq_hint=self.state.last_seq)
        return stored

    # ------------------------------------------------------------ gate
    def blocked_reason(self, unit_id: str, *, any_time: bool = False) -> str | None:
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
        for ap in s.pending_signal_approvals(unit_id):
            sig = s.signals.get(ap.id.removeprefix("ap-"))
            if (sig is not None and sig.trigger == e.AlgedonicTrigger.LOW_BUDGET and sig.unit_id in s.units
                    and ledger.exhausted(s, sig.unit_id, self.now()) is None):
                continue  # low but not empty: keep working while the human decides
            return "waiting for a signal decision"
        return None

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

    async def wait_gate(self, unit_id: str, *, any_time: bool = False, job: Job | None = None) -> bool:
        """Wait while the unit can't work. False if it was cancelled (or the project closed)."""
        async with self._cond:
            while True:
                why = self.blocked_reason(unit_id, any_time=any_time)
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
        s, now, out = self.state, self.now(), []
        specs = signals.detect(s, ev, self.settings)
        veto = any(sp.veto_dispatch for sp in specs)
        out += self._signal_events(specs, seq_hint=ev.seq)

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
                    out.append(self._root_contract(s.design.contract))
                    if edit is None and s.design.structure is not None:  # None: the root stays a leaf unit
                        out += self._guarded(splits.split_events(s, s.design.structure, now))
            case e.StructureWritten(structure=proposal, contract=contract) if (
                    s.project.status == ProjectStatus.RUNNING and s.design is not None
                    and s.project.root_unit_id not in s.contracts
                    and not any(u.parent_id == s.project.root_unit_id for u in s.units.values())):
                root = s.project.root_unit_id
                out.append(self._root_contract(contract or s.design.contract))
                out += self._guarded(splits.split_events(s, proposal.model_copy(update={"unit_id": root}), now))
            case e.SplitDecided(unit_id=uid, verdict=verdict) if uid in s.units:
                proposal = None
                if verdict.verdict == Verdict.APPROVE:
                    proposal = next((x.proposal for x in reversed(s.history[:-1])
                                     if x.type == "split_proposed" and x.unit_id == uid), None)
                elif verdict.verdict == Verdict.COUNTER and verdict.counter is not None:
                    proposal = verdict.counter.model_copy(update={"unit_id": uid})
                if proposal is not None:
                    out += self._guarded(splits.split_events(s, proposal, now))
            case e.ChangeRouted(route=route) if route.new_child is not None and route.at_unit_id in s.units:
                created, _ = splits.child_events(s, route.at_unit_id, [route.new_child], now, set(s.units))
                if s.units[route.at_unit_id].kind != UnitKind.VIABLE:
                    created.insert(0, e.UnitKindChanged(ts=now, project_id=self.project_id,
                                                        unit_id=route.at_unit_id, kind=UnitKind.VIABLE))
                out += self._guarded(created)
            case e.ApprovalResolved():
                out += await self._on_approval_resolved(ev)
            case e.ReworkRouted(to_unit_id=to, reason=reason) if to in s.units:
                if (draw := ledger.rework_draw(s, to, self.settings.reserve_fraction, now, "rework")) is not None:
                    out.append(draw)
            case e.UnitStateChanged(unit_id=uid, state=state) if uid in s.units:
                if state == UnitState.ACCEPTED and (ret := ledger.return_leftover(s, uid, now)) is not None:
                    out.append(ret)
                if (state == UnitState.FINAL and uid == s.project.root_unit_id
                        and s.project.status != ProjectStatus.READY):
                    cr = s.running_change_request()
                    if cr is not None:
                        out += await self._snapshot(f"change request {cr.id} end")
                        out.append(e.ChangeRequestCompleted(ts=now, project_id=self.project_id,
                                                            change_request_id=cr.id))
                    else:
                        out += await self._snapshot("final")
                    out.append(self._status(ProjectStatus.READY))
            case e.ProjectStatusChanged(status=ProjectStatus.READY | ProjectStatus.FAILED):
                out += self._next_change_request()
            case e.FollowUpClassified(follow_up_id=fid, classification=FollowUpClassification(kind=kind)):
                if kind == FollowUpKind.CHANGE_REQUEST and not any(
                        c.follow_up_id == fid for c in s.change_requests.values()):
                    f = s.follow_ups[fid]
                    cid = f"cr-{fid}"
                    out.append(e.ChangeRequestQueued(ts=now, project_id=self.project_id, change_request_id=cid,
                                                     follow_up_id=fid, text=f.text,
                                                     position=len(s.change_requests) + 1))
            case e.ChangeRequestQueued() | e.ChangeRequestWithdrawn():
                if s.project.status in (ProjectStatus.READY, ProjectStatus.FAILED):
                    out += self._next_change_request()
            case e.ProjectCancelled(unit_id=uid):
                self._side(self.engine.runner.cancel(self.project_id, uid))
                await self.notify()
            case e.ProjectResumed() | e.RateLimitResumed():
                await self.notify()
        return out, veto

    def _root_contract(self, contract) -> e.ContractSigned:
        """The root contract, with the root's budget as it stands (a quick fix may have raised it)."""
        s, root = self.state, self.state.project.root_unit_id
        update = {"unit_id": root}
        if root in s.budgets:
            update["budget"] = s.budgets[root].allocated
        return e.ContractSigned(ts=self.now(), project_id=self.project_id, unit_id=root,
                                contract=contract.model_copy(update=update))

    def _guarded(self, events: list[e.EventBase]) -> list[e.EventBase]:
        """Engine-built organisation changes pass the same guards as drivers' (limits become signals)."""
        result = guards.check(self.state, events, self.settings)
        for ev, why in result.refused:
            self.errors.append(f"refused {ev.type} for {ev.unit_id}: {why}")
        return result.accepted + self._signal_events(result.signals, seq_hint=self.state.last_seq)

    async def _on_approval_resolved(self, ev: e.ApprovalResolved) -> list[e.EventBase]:
        s, now, out = self.state, self.now(), []
        view = s.approvals.get(ev.approval_id)
        if view is None:
            return out
        req = view.request
        if req.kind == e.ApprovalKind.SIGNAL:
            choice = ev.choice or (signals.GRANT if ev.approved and signals.GRANT in req.options else "")
            if (choice == signals.CONTINUE and signals.GRANT in req.options and req.unit_id in s.units
                    and s.units[req.unit_id].parent_id is None and ledger.exhausted(s, req.unit_id, now) is not None):
                choice = signals.GRANT  # "continue" on a root that has run out of turns or time means carry on
            if choice == signals.GRANT and req.unit_id in s.units:
                if s.units[req.unit_id].parent_id is None:  # the root: more turns and time, never money (Q-E12)
                    out.append(e.BudgetToppedUp(ts=now, project_id=self.project_id, unit_id=req.unit_id,
                                                amount=signals.root_top_up(s), change_request_id=None,
                                                reason=signals.ROOT_TOP_UP_REASON))
                elif (draw := ledger.grant_from_reserve(s, req.unit_id, now, signals.GRANT_REASON)) is not None:
                    out.append(draw)
            elif choice == signals.STOP or (not ev.approved and signals.STOP in req.options and not ev.choice):
                out.append(e.ProjectCancelled(ts=now, project_id=self.project_id))
                out.append(self._status(ProjectStatus.FAILED, reason=f"Stopped by the user: {req.title}"))
        elif req.kind == e.ApprovalKind.CHANGE_REQUEST:
            cr = next((c for c in s.change_requests.values() if change_request_approval_id(c.id) == ev.approval_id),
                      None)
            if cr is not None and ev.approved and cr.status == ChangeRequestStatus.QUEUED:
                f = s.follow_ups.get(cr.follow_up_id)
                top_up = (f.budget if f is not None else None) or BUDGET_PRESETS["small"]
                out.append(e.BudgetToppedUp(ts=now, project_id=self.project_id, unit_id=s.project.root_unit_id,
                                            amount=top_up, change_request_id=cr.id))
                out += await self._snapshot(f"change request {cr.id} start")
                out.append(e.ChangeRequestStarted(ts=now, project_id=self.project_id, change_request_id=cr.id))
                out.append(self._status(ProjectStatus.RUNNING))
            elif cr is not None and not ev.approved:
                out += self._next_change_request(skip=cr.id)
        await self.notify()
        return out

    def _next_change_request(self, skip: str | None = None) -> list[e.EventBase]:
        """Ask to approve the head of the queue, once the project is Ready and nothing else is pending (Q62)."""
        s = self.state
        if s.running_change_request() is not None:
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
    def _signal_open(self, unit_id: str | None, trigger: e.AlgedonicTrigger) -> bool:
        """One signal per (unit, trigger) at a time: one is pending, or appended and not applied yet."""
        if self.state.signal_pending(unit_id, trigger):
            return True
        sid = self._last_signal.get((unit_id, trigger))
        return sid is not None and signal_approval_id(sid) not in self.state.approvals

    def _signal_events(self, specs: list[signals.SignalSpec], *, seq_hint: int, suffix: str = "") -> list[e.EventBase]:
        out: list[e.EventBase] = []
        for i, sp in enumerate(specs):
            sid = f"sig-{seq_hint}-{i}{suffix}"
            if sid in self.state.signals or self._signal_open(sp.unit_id, sp.trigger):
                continue
            self._paired_signals.add(sid)
            self._last_signal[(sp.unit_id, sp.trigger)] = sid
            out.append(e.AlgedonicSignalRaised(ts=self.now(), project_id=self.project_id, unit_id=sp.unit_id,
                                               signal_id=sid, trigger=sp.trigger, detail=sp.detail))
            out.append(self._signal_approval(sid, sp.unit_id, sp.trigger, sp.detail, sp.title, sp.options))
        return out

    def _signal_approval(self, sid: str, unit_id: str | None, trigger: e.AlgedonicTrigger, detail: str, title: str,
                         options: list[str]) -> e.ApprovalRequested:
        return e.ApprovalRequested(ts=self.now(), project_id=self.project_id, unit_id=unit_id,
                                   approval_id=signal_approval_id(sid), kind=e.ApprovalKind.SIGNAL, title=title,
                                   detail=detail, options=options)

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
                            budget: BudgetBundle | None = None, sutra_decides: bool = False,
                            attach: Attach | None = None) -> None:
        """The user's decision on the design (docs/intake-redesign.md). Approving may carry an edited structure
        (root S3 writes its contracts, then work starts) or a new project total (a quick fix)."""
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
            if structure is None and top_up is not None and s.design.structure is not None:
                structure = design.structure_edit_of(s.design)  # children's budgets change: S3 rewrites them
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
        out.append(e.DesignDecided(ts=now, project_id=self.project_id, unit_id=s.project.root_unit_id,
                                   approved=approved, edit_notes=edit_notes, structure=structure, budget=budget,
                                   sutra_decides=sutra_decides))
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
        if action == "pause":
            await self.append(e.ProjectPaused(ts=now, project_id=self.project_id, unit_id=unit_id))
        elif action == "resume":
            await self.append(e.ProjectResumed(ts=now, project_id=self.project_id, unit_id=unit_id))
        elif action == "cancel":
            out: list[e.EventBase] = [e.ProjectCancelled(ts=now, project_id=self.project_id, unit_id=unit_id)]
            if unit_id is None and s.project.status in (ProjectStatus.RUNNING, ProjectStatus.INTAKE):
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

    async def fail_out_of_budget(self, unit_id: str, why: str) -> None:
        """A unit has nothing left after its low-budget signal was decided: the project fails (Q63).
        Work stops; the failure analysis runs, and a change request with a top-up can reopen it."""
        async with self._fail_lock:
            s = self.state
            if s.project.status not in (ProjectStatus.RUNNING, ProjectStatus.INTAKE) or s.is_cancelled(unit_id):
                return
            title = s.units[unit_id].title if unit_id in s.units else unit_id
            stored = await self.append(e.ProjectCancelled(ts=self.now(), project_id=self.project_id),
                                       self._status(ProjectStatus.FAILED, reason=f"Out of budget: {title} ({why})"))
            await self.wait_applied(stored[-1].seq)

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


def _title(trigger: e.AlgedonicTrigger) -> str:
    return {
        e.AlgedonicTrigger.LOW_BUDGET: "A unit is low on budget",
        e.AlgedonicTrigger.POLICY_VIOLATION: "An action would break the policy",
        e.AlgedonicTrigger.REPEATED_AUDIT_FAILURE: "A deliverable keeps failing its audit",
        e.AlgedonicTrigger.S3_S4_DEADLOCK: "Control and intelligence are deadlocked",
        e.AlgedonicTrigger.LIMIT_EXCEEDED: "A limit would be exceeded",
    }[trigger]
