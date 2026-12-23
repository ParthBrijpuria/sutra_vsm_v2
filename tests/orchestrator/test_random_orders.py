"""Stops, changes, conflicts, work nobody can check and restarts, in random orders (fixed seeds), on two levels of units.
Real drivers, scripted models. Two promises must hold whatever the order: when nothing runs, the project is over or the
user has a question to answer; and Ready never hides unfinished or unchecked work."""

from __future__ import annotations

import asyncio
import random
import re

import pytest

from sutra.core import events as e
from sutra.core.documents import Conflict
from sutra.core.domain import ProjectStatus, Role
from sutra.core.protocols import AgentResult
from sutra.mcp.handlers import ToolContext, ToolError
from sutra.orchestrator.demo import DemoRunner

from .test_steering import ONE, TWO, Run, Steered, until

OVER = (ProjectStatus.READY, ProjectStatus.FAILED)


class Shaky(Steered):
    """Turns take a random moment and end when their unit is stopped; the first unit splits; some checks can't be made."""

    rng: random.Random

    async def run_turn(self, spec, turn, *, resume):
        me, contract = (spec.unit_id, asyncio.Event()), self.run.s.contracts.get(spec.unit_id)
        criteria = [c.id for c in contract.acceptance] if contract else []
        self.live.append(me)
        try:
            await asyncio.wait_for(me[1].wait(), self.rng.choice([0.001, 0.004, 0.012]))
        except TimeoutError:
            pass
        finally:
            self.live.remove(me)
        if me[1].is_set():
            return AgentResult(ok=False, session_id=spec.session_id, error="cancelled")
        if (spec.unit_id, turn.purpose) == (ONE, "start work"):
            kid = {"goal": "g", "acceptance": [{"id": "a1", "description": "d"}]}
            try:
                await self.tools.call(ToolContext(project_id="p", unit_id=ONE, role=Role.LEAF), "propose_split", {
                    "limit": {"kind": "too_much_work", "evidence": "two jobs"}, "reason": "two jobs", "driver": "kind",
                    "children": [{**kid, "title": "Left"}, {**kid, "title": "Right"}]})
            except ToolError:  # a restart ran its first turn again after its work had passed: it ends the turn, as told
                return AgentResult(ok=True, session_id=spec.session_id, structured={"status": "submitted", "note": ""})
            return AgentResult(ok=True, session_id=spec.session_id, structured={"status": "split_proposed", "note": ""})
        result = await DemoRunner.run_turn(self, spec, turn, resume=resume)
        match turn.purpose.removesuffix(" (repair)"):
            case "route change":
                self.n += 1
                step = {"at_unit_id": spec.unit_id, "reason": "do it", "to_existing_child": self.rng.choice(
                    [u.id for u in self.run.s.units.values() if u.parent_id == spec.unit_id])}
                if turn.purpose.endswith("(repair)") or self.rng.random() < 0.1:  # its first choice was refused
                    step |= {"to_existing_child": None, "new_child": {"title": f"New {self.n}", "goal": "g", "acceptance": [
                        {"id": "a1", "description": "d"}]}}
                result.structured = {"routes": [step]}
            case "integrate" if spec.unit_id == ONE:
                notes = self.run.path / self.run.s.interfaces["i-notes"].spec.path
                notes.parent.mkdir(parents=True, exist_ok=True)
                notes.write_text("{}")
            case "judge split":
                result.structured = {"verdict": "approve", "reason": "fine"}
            case "contract review":
                result.structured = {"decision": "guide", "criterion_id": "a1", "guidance": "try again", "reason": "r"}
            case "criteria amendment":
                result.structured = {"decision": "escalate", "guidance": "?", "reason": "r"}
            case "audit":  # of the contract as it was when the turn began; a repair names the criteria
                named = re.search(r"result for each criterion: \[(.*?)\]", turn.prompt)
                result.structured["results"] = [{"criterion_id": i, "passed": True, "evidence": "looked", "how": self.rng.choice(
                    ["ran"] * 6 + ["not_possible"])} for i in (re.findall(r"[\w-]+", named[1]) if named else criteria)]
        return result

    async def cancel(self, project_id, unit_id=None):
        for unit, stop in self.live:
            if unit_id in (None, unit):
                stop.set()


class Chaos(Run):
    def __init__(self, tmp_path, seed: int) -> None:
        super().__init__(tmp_path)
        self.rng, self.n, self.did = random.Random(seed), 0, []

    async def open(self) -> None:
        await super().open()
        self.runner.__class__ = Shaky
        self.runner.rng, self.runner.live, self.runner.run, self.runner.n = self.rng, [], self, self.n * 100

    async def restart(self) -> None:
        await self.engine.close()
        await self.open()
        self.orch = await self.engine.open_project(str(self.path), "p")

    async def act(self) -> None:
        what = self.rng.choice(["stop", "change", "change", "conflict", "restart", "answer"])
        below = [u for u in self.s.units.values() if u.parent_id]
        unit = self.rng.choice(below) if below else None
        self.did.append((what, unit and unit.id))
        if what == "restart":
            await self.restart()
        elif what == "answer":
            await self.answer()
        elif self.s.project.status in OVER or unit is None:
            pass
        elif what == "stop":
            await self.orch.control("cancel", unit.id)
        elif what == "conflict":
            self.n += 1
            await self.orch.append(e.ConflictRaised(
                ts=self.orch.now(), project_id="p", unit_id=unit.parent_id, detected_by="agent",
                conflict=Conflict(id=f"x{self.n}", description="two names", unit_ids=[unit.id])))
        else:
            self.n += 1
            await self.orch.follow_up(f"Change {self.n}")

    async def answer(self) -> None:
        if asks := self.s.pending_approvals():
            ask = self.rng.choice(asks)
            choice = self.rng.choice(ask.request.options)
            self.did.append(("answer", ask.id, choice))
            await self.orch.resolve_approval(ask.id, approved=not choice.startswith(("stop", "deny")), choice=choice,
                                             note=self.rng.choice(["", "do it"]))
        elif self.s.held:
            await self.orch.release_unit(self.rng.choice(sorted(self.s.held)), "note", "do it")

    def check(self) -> None:
        s = self.s
        assert self.orch.errors == [], self.did
        assert s.project.status in OVER or s.pending_approvals() or s.held, f"nothing runs and nothing is asked: {self.did}"
        if s.project.status != ProjectStatus.READY:
            return
        stopped = {x.unit_id for x in s.history if isinstance(x, e.ProjectCancelled)}
        for u in s.units:
            if stopped & {u, *s.ancestors(u)}:
                continue
            last = [x.result for x in s.history if isinstance(x, e.AuditCompleted) and x.result.unit_id == u][-1]
            assert last.passed and all(r.status in ("passed", "accepted") for r in last.results), (u, self.did)


@pytest.mark.parametrize("seed", range(12))
async def test_no_order_of_events_ends_in_silence_or_in_a_false_ready(tmp_path, seed):
    run = Chaos(tmp_path, seed)
    try:
        await run.start()
        await until(lambda: ONE in run.s.units and TWO in run.s.units)
        for _ in range(7):
            await asyncio.sleep(run.rng.choice([0, 0.02, 0.06, 0.15]))
            await run.act()
        for _ in range(30):
            await run.orch.idle(20)
            run.check()
            if run.s.project.status in OVER:
                return
            await run.answer()
        await run.orch.idle(20)
        run.check()
    finally:
        await run.engine.close()
