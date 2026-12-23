"""Whole projects with simulated agents, for what stops a worker, splits and their checks: the real engine and drivers, the
demo runner for every ordinary turn, and a test's own answers where they matter.

An answer is a function of what the agent is told and what it did before (the log), never of how often it was asked. So a
project can be killed at any moment and started again from its log, and the agents behave as real ones would.
"""

from __future__ import annotations

import asyncio
import inspect
import re
from collections import Counter
from dataclasses import dataclass
from typing import Any

from sutra.core import events as e
from sutra.core.documents import Policy, PolicyLayerKind, Verdict
from sutra.core.domain import BudgetBundle, ProjectStatus, Role, UnitState
from sutra.core.protocols import AgentResult, RunErrorKind
from sutra.core.settings import Settings
from sutra.mcp.handlers import ToolContext, ToolError
from sutra.orchestrator import Engine, FakeClock
from sutra.orchestrator.demo import DemoRunner
from sutra.store.sqlite import StoreHub
from sutra.vsm.drivers import default_drivers

ROOT, PACK, SITE = "u-root", "u-pack", "u-site"
ANY = "*"  # an answer for every unit that has none of its own
OVER = (ProjectStatus.READY, ProjectStatus.FAILED)
WORDS = {"r1": "Every case over 1 million is listed", "r2": "It opens on a phone", "r3": "The totals are gross"}
SETTLED = "Amounts are whole cents; dates are YYYY-MM-DD"
TOO_MUCH = {"kind": "too_much_work", "evidence": "400 sources to read", "threatens": ["r1"]}
STAY = {"divide": False, "left": "two short pages", "reason": "The shared format was most of the job"}


# ---------------------------------------------------------------- what agents say
def est(cost: float = 0.2, turns: int = 10, seconds: int = 300) -> dict:
    def b(f: float) -> dict:
        return {"cost_usd": cost * f, "turns": int(turns * f), "seconds": int(seconds * f)}
    return {"minimum": b(0.5), "expected": b(1), "high": b(2), "activities": [], "basis": "breakdown"}


def child(title: str, *serves: str, cost: float = 0.2) -> dict:
    """A part with one criterion for each criterion above that it serves."""
    return {"key": title.lower(), "title": title, "goal": f"Make the {title.lower()}", "estimate": est(cost), "acceptance": [
        {"id": f"{title[0].lower()}{n}", "description": f"The {title.lower()} does its part ({s})", "serves": [s]}
        for n, s in enumerate(serves, 1)]}


def plan(*children: dict, kept: tuple = (), **more) -> dict:
    return {"reason": "two jobs", "driver": "kind of work", "limit": TOO_MUCH, "settled": SETTLED, "own_work": est(0.05, 5, 60),
            "join": "one folder", "kept": list(kept), "children": list(children)} | more


def one_worker(**found) -> dict:
    """S4 at intake: nothing stops one worker, with the contract."""
    return {"activities": [], "axes": [], "fit": {"chance": 90, "reason": "one kind of work"}, "limits": [], "remedy": "go_on",
            "alone": est(0.5, 30, 900), "draft": {"goal": "A guide", "estimate": est(0.5, 30, 900), "acceptance": [
                {"id": i, "description": text} for i, text in WORDS.items()]}} | found


def first_split() -> dict:
    """S3 at intake: Pack answers for all but what Site does."""
    return {"root_goal": "A guide", "split": True, "root_acceptance": [{"id": i, "description": t} for i, t in WORDS.items()],
            "structure": plan(child("Pack", "r1", "r3", cost=0.6), child("Site", "r2")) | {"unit_id": ROOT}}


@dataclass
class Call:
    unit: str
    purpose: str
    prompt: str
    role: Role
    about: str  # the unit it is about


class Sim(DemoRunner):
    """`World.say[(unit, purpose)]`: that turn's answer, or a function that gives it (None: as in the demo). `World.hold`
    stops a turn. A turn that would cost more than it may stops there, as the CLI does."""

    def __init__(self, hub: StoreHub, world: World) -> None:
        super().__init__(hub, delay_s=0)
        self.world = world
        self.live: list[tuple[tuple[str, str], asyncio.Event]] = []

    async def run_turn(self, spec, turn, *, resume):
        w, key = self.world, (spec.unit_id, re.sub(r" \((repair|replan)\)$", "", turn.purpose))
        stop = (key, asyncio.Event())
        self.live.append(stop)
        try:
            w.calls.append(Call(*key, turn.prompt, spec.role, turn.about_unit_id or spec.unit_id))
            if (gate := w.holds.get(key)) is not None:
                waits = [asyncio.ensure_future(x.wait()) for x in (gate, stop[1])]
                try:
                    await asyncio.wait(waits, return_when=asyncio.FIRST_COMPLETED)
                finally:
                    for x in waits:
                        x.cancel()
            if stop[1].is_set():
                return AgentResult(ok=False, session_id=spec.session_id, error="cancelled")
            cost = w.cost.get(key, self.cost_usd)
            if turn.max_cost_usd is not None and cost > turn.max_cost_usd + 1e-9:
                return AgentResult(ok=False, session_id=spec.session_id, error_kind=RunErrorKind.BUDGET, turns=1,
                                   cost_usd=turn.max_cost_usd, error="stopped at its cost ceiling")
            works = w.workers.get(spec.unit_id, w.workers.get(ANY)) if spec.role == Role.LEAF and key[1] != "improve" else None
            answer = w.say.get(key, w.say.get((ANY, key[1]), works))
            if callable(answer):
                answer = answer(Turn(w, self, spec, turn))
                answer = await answer if inspect.isawaitable(answer) else answer
            if answer is None:
                result = await super().run_turn(spec, turn, resume=resume)
                return result.model_copy(update={"cost_usd": cost})
            return AgentResult(ok=True, session_id=spec.session_id, structured=answer, cost_usd=cost, turns=1, duration_ms=1)
        finally:
            self.live.remove(stop)

    async def cancel(self, project_id, unit_id=None):
        for (unit, _), stop in self.live:
            if unit_id in (None, unit):
                stop.set()


class Turn:
    """What a function that plays an agent gets: what it is told, what it did before, and its tools."""

    def __init__(self, world: World, sim: Sim, spec, turn) -> None:
        self.world, self.sim, self.spec, self.prompt, self.unit = world, sim, spec, turn.prompt, spec.unit_id

    async def did(self, *types) -> list:
        """This unit's own events of these types, from the log."""
        return [x for x in await self.sim.store.read("p") if x.unit_id == self.unit and isinstance(x, types)]

    async def use(self, tool: str, **args) -> dict:
        try:
            return await self.sim.tools.call(ToolContext(project_id="p", unit_id=self.unit, role=self.spec.role), tool, args)
        except ToolError as refused:  # what the agent reads
            self.world.refused.append((self.unit, tool, str(refused)))
            return {}


MORE = {"status": "needs_more_turns", "note": "It is reported"}
PROPOSED = {"status": "split_proposed", "note": ""}


def limited(proposal: dict | None = None, limit: dict = TOO_MUCH, times: int = 1):
    """A worker that something stops: it reports it, does what it is told, and otherwise does the job."""
    async def work(t: Turn):
        reported, decided = await t.did(e.LimitReported), await t.did(e.LimitDecided)
        if len(reported) < times and len(reported) == len(decided):
            await t.use("report_limit", limit=limit, done="chapter one", left="nine chapters", tried="shorter notes")
            return MORE
        if proposal and "Call propose_split for this limit" in t.prompt:  # told again, it does it again
            await t.use("propose_split", **proposal)
            return PROPOSED
        return None
    return work


def passed(*, but: dict[str, str] | None = None, **more):
    """An auditor: every criterion of the contract passes, except those in `but` (id: what it saw)."""
    async def audit(t: Turn):
        [*_, contract] = [x.contract for x in await t.did(e.ContractSigned)]
        bad = but or {}
        return {"unit_id": t.unit, "level": "unit", "passed": not bad, "summary": "looked at the files", "rework_for": [], "results": [
            {"criterion_id": c.id, "passed": c.id not in bad, "evidence": bad.get(c.id, "ran it"), "how": "ran"}
            for c in contract.acceptance]} | more
    return audit


async def until(pred, timeout: float = 10.0) -> None:
    loop = asyncio.get_running_loop()
    end = loop.time() + timeout
    while not pred():
        assert loop.time() < end, "timed out"
        await asyncio.sleep(0.001)


# ---------------------------------------------------------------- the project
class World:
    """One project on disk, and the agents, who outlive every engine that runs it."""

    def __init__(self, path, *, budget: float = 5, turns: int = 400, **settings) -> None:
        self.path, self.settings = path / "p", Settings(**settings)
        self.budget = BudgetBundle(cost_usd=budget, turns=turns, seconds=7200)
        self.calls: list[Call] = []
        self.refused: list[tuple[str, str, str]] = []  # tool calls
        self.holds: dict[tuple[str, str], asyncio.Event] = {}
        self.cost: dict[tuple[str, str], float] = {}
        self.workers: dict[str, Any] = {}
        self.say: dict[tuple[str, str], Any] = {
            (ROOT, "intake questions"): {"questions": []}, (ROOT, "activities"): one_worker(), (ROOT, "first structure"): first_split()}
        self.engine: Engine | None = None
        self.writes_left: int | None = None  # the process dies at the write after these
        self.dead = asyncio.Event()

    @property
    def s(self):
        return self.orch.state

    def of(self, cls, unit: str | None = None) -> list:
        return [x for x in self.s.history if isinstance(x, cls) and unit in (None, x.unit_id)]

    def turns(self, unit: str, purpose: str | None = None) -> list[Call]:
        return [c for c in self.calls if c.unit == unit and purpose in (None, c.purpose)]

    def paid(self, purpose: str) -> int:
        """Turns of this kind that ended well."""
        started = {x.call_id for x in self.of(e.AgentCallStarted) if re.sub(r" \(.*\)$", "", x.purpose) == purpose}
        return sum(x.ok and x.call_id in started for x in self.of(e.AgentCallFinished))

    def hold(self, unit: str, purpose: str) -> asyncio.Event:
        self.holds[unit, purpose] = asyncio.Event()
        return self.holds[unit, purpose]

    def go(self, unit: str, purpose: str) -> None:
        self.holds.pop((unit, purpose)).set()

    async def held(self, unit: str, purpose: str) -> None:
        """That turn is stopped, and everything else has done what it can meanwhile."""
        await until(lambda: any(key == (unit, purpose) for key, _ in self.engine.runner.live))
        while True:
            await self.orch.settled()
            if (sum(not j.resting for j in self.orch._jobs.values()) == 1
                    and self.s.last_seq == await self.orch.store.last_seq("p") and not self.orch._processing):
                return
            await asyncio.sleep(0.001)

    def splits_at_once(self) -> None:
        """The first structure has two units, instead of one worker."""
        self.say[ROOT, "activities"] = one_worker(limits=[TOO_MUCH], remedy="split", draft=None)

    # ------------------------------------------------------------ running it
    def _open(self) -> None:
        hub = StoreHub()
        self.engine = Engine(settings=self.settings, runner=Sim(hub, self), drivers=default_drivers(), hub=hub, clock=FakeClock())

    def _watch(self, store) -> None:
        """Every write goes through here, so that a killed process writes nothing more."""
        append, marks = store._append_many, {n: getattr(store, n) for n in ("record_dispatch", "finish_job")}

        async def write(events, handled=None):
            if self.writes_left is not None:
                if self.writes_left <= 0:
                    self.dead.set()
                    raise ConnectionError("killed")
                self.writes_left -= 1
            return await append(events, handled)

        def mark(name):
            async def call(*a, **kw):
                if self.dead.is_set():
                    raise ConnectionError("killed")
                return await marks[name](*a, **kw)
            return call
        store._append_many = write
        for name in marks:
            setattr(store, name, mark(name))

    async def start(self, *, approve: bool = True) -> None:
        await self.create()
        await until(lambda: self.s.design is not None and self.s.pending_approvals() or self.orch.errors)
        if approve:
            await self.orch.decide_design(True)

    async def create(self) -> None:
        self._open()
        self.orch = await self.engine.create_project(
            name="p", goal="A guide", workspace=str(self.path), budget=self.budget, project_id="p",
            goal_brief=Policy(kind=PolicyLayerKind.GOAL_BRIEF, scope="x"))
        self._watch(self.orch.store)

    async def run_on(self) -> bool:
        """Until the project is over (True) or its process dies. The user only approves the design."""
        while True:
            await until(lambda: self.dead.is_set() or self.s.project.status in OVER or self.s.pending_approvals())
            if self.dead.is_set():
                return False
            if self.s.project.status in OVER:
                await self.orch.settled()
                await asyncio.sleep(0.02)  # what follows the end is written too
                return not self.dead.is_set()
            [ask] = self.s.pending_approvals()
            assert ask.request.kind == e.ApprovalKind.DESIGN, ask.request.title
            try:
                await self.orch.decide_design(True)
                await until(lambda: self.dead.is_set() or not ask.pending)
            except ConnectionError:
                return False

    async def kill(self) -> None:
        """The process is gone: nothing more is written, not even that its calls were cut off."""
        self.writes_left = 0
        self.dead.set()
        await self.engine.close()

    async def restart(self) -> None:
        await self.kill()  # its engine stops, also when it died at a write
        self.holds.clear()
        self.writes_left, self.dead = None, asyncio.Event()
        self._open()
        self.orch = await self.engine.open_project(str(self.path), "p")
        self._watch(self.orch.store)

    async def quiet(self) -> None:
        await self.orch.idle(timeout=50)  # only a limit: it is over in a few seconds

    async def answer(self, choice: str, note: str = "") -> None:
        """The user answers the one open question."""
        [ask] = self.s.pending_approvals()
        assert choice in ask.request.options, ask.request.options
        await self.orch.resolve_approval(ask.id, approved=not choice.startswith("stop"), choice=choice, note=note)

    async def ready(self) -> None:
        await self.quiet()
        assert self.s.project.status == ProjectStatus.READY, self.where()
        assert all(u.state == UnitState.FINAL for u in self.s.units.values() if not self.s.is_cancelled(u.id)), self.where()
        self.sound()

    def where(self) -> str:
        s = self.s
        return (f"{s.project.status}; units {({u.id: u.state.value for u in s.units.values()})}; asked "
                f"{[a.request.title for a in s.pending_approvals()]}; errors {self.orch.errors}; last turns "
                f"{[(c.unit, c.purpose) for c in self.calls[-6:]]}")

    # ------------------------------------------------------------ what must hold in every project
    def sound(self) -> None:
        """Nothing is decided twice, nothing is made twice, no budget is passed, and nobody waits for nothing."""
        s = self.s
        assert self.orch.errors == []
        reported = [x.report_id for x in self.of(e.LimitReported)]
        assert Counter(reported) == Counter(x.report_id for x in self.of(e.LimitDecided)), "one decision for each report"
        for uid in s.units:
            assert len(self.of(e.SplitProposed, uid)) == len(self.of(e.SplitDecided, uid)), "one decision for each proposal"
            allowed = [x for x in self.of(e.SplitDecided, uid) if x.verdict.verdict != Verdict.REJECT]
            assert len(allowed) <= 1 and len(self.of(e.UnitKindChanged, uid)) <= 1
        made = [(x.parent_id, x.title) for x in self.of(e.UnitCreated)]
        assert len(made) == len(set(made)), "each unit is made once"
        assert not s.calls_in_flight and not s.limit_reports
        self.within_budget()

    def within_budget(self) -> None:
        total = self.s.budgets[ROOT].allocated
        for dim in ("cost_usd", "turns"):
            assert sum(getattr(x.amount, dim) for x in self.of(e.BudgetConsumed)) <= getattr(total, dim) + 1e-6, dim

    def ends_or_asks(self) -> None:
        """When nothing runs, the project is over or the user has something to answer."""
        assert self.s.project.status in OVER or self.s.pending_approvals() or self.s.held, self.where()
        assert self.orch.errors == []
        self.within_budget()
