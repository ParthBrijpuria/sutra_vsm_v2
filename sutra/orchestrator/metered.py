"""The `AgentRunner` role drivers receive: every call is gated, capped, charged and retried.

Wraps the real runner (Claude Code or fake) so drivers get, for free:
- the pause, cancel and rate-limit gate (Q29, Q54) and the wait while a signal is open (Q21);
- the budget check before each call, with the call's cost ceiling set to what is left (F4);
- the global concurrency cap on CLI processes (Q18);
- `AgentCallStarted`, `AgentCallFinished` and `BudgetConsumed` for every call (Q24);
- retries with backoff for failed calls, then the failure goes back to the driver (Q54);
- a whole-queue pause on rate limits, resuming automatically (Q54);
- out of budget: more is moved to the unit from where the project has some to spare; when the whole project
  has run out, the call waits until the human has decided (`funding`). A run never fails for lack of budget.
  Calls for events that run at any time (follow-up answers, failure analysis) skip the unit's budget
  check: they may use what is kept for the last words (`ledger.last_words`), and are refused when that is gone too;
- the hard limit: what a running call may use is `held`, so calls side by side can't jointly pass the budget.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from typing import TYPE_CHECKING

from sutra.core import events as e
from sutra.core.documents import JobSplit
from sutra.core.domain import Role
from sutra.core.protocols import AgentResult, AgentRunner, AgentSessionSpec, AgentTurn, RunErrorKind
from sutra.core.views import UnitView
from sutra.orchestrator import funding, ledger, parts
from sutra.orchestrator.context import unit_view
from sutra.runner.steps import call_scope

if TYPE_CHECKING:
    from sutra.orchestrator.engine import ProjectOrchestrator

log = logging.getLogger("sutra.orchestrator")

BACKOFF_SECONDS = (2.0, 8.0, 30.0)
DEFAULT_RATE_LIMIT_WAIT = 60


def backoff(attempt: int) -> float:
    return BACKOFF_SECONDS[min(attempt, len(BACKOFF_SECONDS)) - 1]


class MeteredRunner:
    def __init__(self, orch: ProjectOrchestrator, *, any_time: bool = False, purpose: str = "",
                 job: object | None = None, share: parts.Share | None = None) -> None:
        self.orch = orch
        self.job = job
        self.share = share  # set for a part of a split decision: the parts share the unit's slot and money
        self.any_time = any_time
        self.purpose = purpose

    @property
    def inner(self) -> AgentRunner:
        return self.orch.engine.runner

    async def run_turn(self, spec: AgentSessionSpec, turn: AgentTurn, *, resume: bool) -> AgentResult:
        o, engine = self.orch, self.orch.engine
        uid = spec.unit_id
        attempts = 0
        fixed_start = False
        one_off = turn.ephemeral  # a fresh session per attempt, never resumed or recorded; budget stays the unit's
        if one_off:
            spec, resume = one_off_spec(spec), False
        while True:
            if not await o.wait_gate(uid, any_time=self.any_time, job=self.job, role=spec.role):
                return AgentResult(ok=False, session_id=spec.session_id, error_kind=RunErrorKind.CRASH,
                                   error="cancelled by the user")
            if not one_off and (now := o.state.session_of(uid, spec.role)) != spec.session_id:
                spec, resume = spec.model_copy(update={"session_id": now}), False  # a fresh worker took over at the gate
            if not self.any_time:
                await o.let_look(uid, job=self.job)
            # One call at a time per unit, except any-time calls: a unit's calls are budget-checked against
            # what its earlier calls were charged, and an audit never starts while the unit's work is still
            # changing its files (real s6b: the S3* audit started while the leaf call that submitted was
            # still running, so neither call saw the other's turns and the unit overspent 25 of 15).
            async with o.unit_call_slot(uid, any_time=self.any_time or self.share is not None, job=self.job):
                if o.blocked_reason(uid, any_time=self.any_time, role=spec.role) is not None:
                    continue  # paused, cancelled or a signal opened while it waited for the unit: the gate again
                why = None if self.any_time else await o.ensure_budget(uid)
                if why is None:
                    left = ledger.own_remaining(o.state, uid).cost_usd
                    if self.any_time:
                        if ledger.gone(o.state):
                            return AgentResult(ok=False, session_id=spec.session_id, error_kind=RunErrorKind.BUDGET,
                                               error="the project's budget is used up")
                        left = max(left, ledger.last_words(o.state).cost_usd)
                    if self.share is not None and (left := self.share.take(left)) <= 0:
                        self.share.release()  # the parts beside it hold all that is left: wait for one to end
                        held = self.share.purse.held
                        await o.wait_until(lambda: not held or self.share.purse.free(
                            ledger.own_remaining(o.state, uid).cost_usd) > 0, uid, job=self.job)
                        continue
                    # money handed on while its giver's call runs is there twice until that call ends
                    whole = (ledger.project_left if self.any_time else ledger.for_work)(o.state, "cost_usd")
                    free = whole - sum(o.held.values())
                    enough = (ledger.last_words(o.state).cost_usd / 4 if self.any_time
                              else funding.FLOOR_COST_SHARE * funding.total(o.state, "cost_usd"))
                    if o.held and free < min(left, enough) - 1e-9:
                        if self.share is not None:
                            self.share.release()
                        running = set(o.held)
                        await o.wait_until(lambda: not running <= set(o.held), uid, job=self.job)
                        continue
                    cut, left = free < left, min(left, free)
                    ceiling = left if turn.max_cost_usd is None else min(turn.max_cost_usd, left)
                    capped = turn.model_copy(update={"max_cost_usd": ceiling})
                    call_id = f"c-{uuid.uuid4().hex[:10]}"
                    o.held[uid, call_id] = ceiling
                    try:
                        await self._record_prompt(spec, capped, call_id, resume)
                        async with engine.limiter.place(spec.role):
                            await o.append(e.AgentCallStarted(
                                ts=engine.clock.now(), project_id=o.project_id, unit_id=uid, call_id=call_id, role=spec.role,
                                session_id=spec.session_id, model=spec.model,
                                purpose=turn.purpose or self.purpose or _purpose(turn),
                                parent_call_id=turn.parent_call_id, part=turn.part, handles=turn.handles,
                                acting_unit_id=o.state.acting_unit(uid, spec.role),
                                about_unit_id=turn.about_unit_id if turn.about_unit_id not in ("", uid) else None))
                            t0 = engine.clock.monotonic()
                            try:
                                with call_scope(call_id):  # the runner names this call's live steps with it
                                    result = await self.inner.run_turn(spec, capped, resume=resume)
                            except asyncio.CancelledError:
                                if not one_off:
                                    o.started_sessions.add(spec.session_id)  # it may have been created: resume it (or start if not)
                                why = "interrupted: Sutra stopped" if o.closed else "cancelled"
                                await o.append(self._finished(spec, call_id, AgentResult(
                                    ok=False, session_id=spec.session_id, error=why), 0))
                                raise
                            except Exception as exc:  # a runner bug must not take the engine down
                                result = AgentResult(ok=False, session_id=spec.session_id, error_kind=RunErrorKind.CRASH,
                                                     error=f"{type(exc).__name__}: {exc}")
                            result = result.model_copy(update={"call_id": call_id})
                            duration = result.duration_ms or int((engine.clock.monotonic() - t0) * 1000)
                        charged = await o.append(
                            self._finished(spec, call_id, result, duration),
                            ledger.charge(o.project_id, uid, spec.role, cost_usd=result.cost_usd, turns=result.turns,
                                          duration_ms=duration, ts=engine.clock.now()),
                        )
                        if (result.ok or result.turns > 0) and not one_off:
                            o.started_sessions.add(spec.session_id)
                        await o.wait_applied(charged[-1].seq)  # the next call on this unit sees this one charged
                    finally:
                        del o.held[uid, call_id]
                        if self.share is not None:
                            self.share.release()
                        await o.notify()
            if why is not None:
                if await o.wait_for_money(uid, job=self.job):
                    continue
                await o.ask_for_budget(uid, spec.role)
                continue  # the gate waits for the human's decision

            if result.ok:
                return result
            if result.error_kind == RunErrorKind.RATE_LIMIT:
                await engine.rate_limit_pause(result.retry_after_seconds or DEFAULT_RATE_LIMIT_WAIT,
                                              result.error or "Rate limited")
                continue  # rate limits don't use up retries
            if result.error_kind == RunErrorKind.BUDGET and not self.any_time and (cut or ledger.low_budget(
                    o.state, uid, engine.settings.thresholds.low_budget_fraction) is not None) and (
                    ledger.exhausted(o.state, uid, engine.clock.now()) is not None or ceiling >= left - 1e-9):
                attempts += result.cost_usd <= 0  # (never a call that costs nothing, over and over)
                if attempts > engine.settings.call_retries:
                    return result
                if one_off:
                    spec = one_off_spec(spec)
                elif result.turns > 0:
                    resume = True
                continue  # the call used up what the unit had: go on with more, moved to it or added by the human
            if result.error_kind in (RunErrorKind.AUTH, RunErrorKind.BUDGET):
                return result
            if one_off:
                attempts += 1
                if attempts > engine.settings.call_retries:
                    return result
                await engine.clock.sleep(backoff(attempts))
                spec = one_off_spec(spec)  # never resume a one-off session: a retry starts another
                continue
            if not resume and not fixed_start and "already in use" in (result.error or "").lower():
                o.started_sessions.add(spec.session_id)  # the session exists after all: resume it, at once
                resume = fixed_start = True
                continue
            attempts += 1
            if attempts > engine.settings.call_retries:
                return result
            await engine.clock.sleep(backoff(attempts))
            if result.turns > 0:
                resume = True  # the session exists now
            elif resume and "session" in result.error.lower() and "already in use" not in result.error.lower():
                o.started_sessions.discard(spec.session_id)
                resume = False  # the session we meant to resume was never created: start it

    async def _record_prompt(self, spec: AgentSessionSpec, turn: AgentTurn, call_id: str, resume: bool) -> None:
        """What this call is sent, for the role panel (the CLI's own system_prompt.md is per session and
        overwritten). A failure to record must never stop the call."""
        try:
            await self.orch.store.record_call_prompt(
                self.orch.project_id, call_id, system_prompt=spec.system_prompt, message=turn.prompt,
                json_schema=turn.json_schema, resume=resume, session_id=spec.session_id)
        except Exception as exc:  # noqa: BLE001
            log.warning("could not record the prompt of call %s: %s", call_id, exc)

    def _finished(self, spec: AgentSessionSpec, call_id: str, result: AgentResult, duration: int) -> e.AgentCallFinished:
        o = self.orch
        return e.AgentCallFinished(
            ts=o.engine.clock.now(), project_id=o.project_id, unit_id=spec.unit_id, call_id=call_id, role=spec.role,
            ok=result.ok, cost_usd=result.cost_usd, turns=result.turns, duration_ms=duration,
            error=result.error if not result.ok else "", session_total_usd=result.session_total_usd,
            context_tokens=result.context_tokens, context_window=result.context_window)

    async def cancel(self, project_id: str, unit_id: str | None = None) -> None:
        await self.inner.cancel(project_id, unit_id)

    async def discover_connectors(self) -> list[str]:
        return await self.inner.discover_connectors()


def one_off_spec(spec: AgentSessionSpec) -> AgentSessionSpec:
    """The spec with a new random session id, for an ephemeral turn."""
    return spec.model_copy(update={"session_id": str(uuid.uuid4())})


def _purpose(turn: AgentTurn) -> str:
    first = turn.prompt.strip().splitlines()[0] if turn.prompt.strip() else ""
    return first[:80]


class EngineUnitRunner:
    """`sutra.core.views.UnitRunner`: what drivers call. Builds the session spec, decides start or
    resume, and runs the turn through `MeteredRunner` for the unit being handled."""

    def __init__(self, orch: ProjectOrchestrator, unit_id: str, *, any_time: bool = False,
                 job: object | None = None, share: parts.Share | None = None, depth: int = 0) -> None:
        self.orch = orch
        self.unit_id = unit_id
        self.metered = MeteredRunner(orch, any_time=any_time, job=job, share=share)
        self.depth = depth  # 0: the role's own decision; 1: a part of it; 2: a part of a part

    def for_part(self, share: parts.Share, job: object | None) -> EngineUnitRunner:
        return EngineUnitRunner(self.orch, self.unit_id, job=job, share=share, depth=self.depth + 1)

    def max_parts(self) -> int:
        return parts.max_parts(self)

    def parts(self, role: Role, call_id: str, purpose: str, split: JobSplit):
        return parts.run_parts(self, role, call_id, purpose, split)

    async def settled_view(self) -> UnitView:
        """The unit once its running call has ended and is charged, with all that call did through its tools."""
        async with self.orch.unit_call_slot(self.unit_id, job=self.metered.job):
            pass
        return unit_view(self.orch.state, self.unit_id, self.orch.settings, self.orch.now())

    def view(self) -> UnitView:
        """The unit as it is now: what a turn changed through its tools isn't in the view its driver started with."""
        return unit_view(self.orch.state, self.unit_id, self.orch.settings, self.orch.now())

    async def call(self, role: Role, system_prompt: str, turn: AgentTurn) -> AgentResult:
        from pathlib import Path

        from sutra.orchestrator.sessions import build_spec

        o = self.orch
        if role == Role.LEAF and o.state.awaiting_identity(self.unit_id):
            # Q11: no leaf work before the parent's S5 has written this child's identity.
            if not await o.wait_until(lambda: not o.state.awaiting_identity(self.unit_id), self.unit_id,
                                      job=self.metered.job):
                return AgentResult(ok=False, session_id="", error_kind=RunErrorKind.CRASH,
                                   error="cancelled by the user")
        connectors = await o.engine.connectors()
        spec = build_spec(o.state, self.unit_id, role, system_prompt, o.settings, connectors)
        Path(spec.cwd).mkdir(parents=True, exist_ok=True)  # a session's cwd must exist and never change
        key = (self.unit_id, str(role))
        job = self.metered.job
        if turn.ephemeral:  # its own fresh session: no lock to take, nothing to resume
            return await self.metered.run_turn(spec, turn, resume=False)
        if job is not None and getattr(job, "key", None) == key:
            return await self.metered.run_turn(spec, turn, resume=o.has_session(*key))
        # A call into another role's session (S3 asking S4): one turn at a time in that session too.
        # Taken per call, never held across calls, so drivers calling each other's roles can't deadlock
        # unless two calls cross at the same moment in opposite directions (no driver does that).
        lock = o.session_lock(*key)
        if job is not None:
            job.parked = True
        async with lock:
            if job is not None:
                job.parked = False
            return await self.metered.run_turn(spec, turn, resume=o.has_session(*key))
