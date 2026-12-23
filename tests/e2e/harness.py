"""In-process scenario driver for the Phase 2 scenarios (VSM's half of the e2e harness).

Each `Scenario` (see `scenarios.py`) runs in-process: the real Engine, VSM's real drivers and
Runtime's `FakeRunner` playing a scripted run of the intended path. Tool calls go through
`SutraToolHandlers`, so they write the same events a real session would. This proves the
machinery takes the path when the models answer as planned.

The real-CLI runs go through Engine's `live.py` (the `sutra` command in a subprocess over REST,
with the cost cap, the Approver and artifacts); the scenario's goal text, brief, budget and
`check` are shared, so the same check judges both runs.

The script helpers follow Engine's gate test (`tests/orchestrator/test_gate_e2e.py`).
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from sutra.core.documents import Policy, PolicyLayerKind
from sutra.core.domain import BudgetBundle, ProjectStatus

ROOT_CRITERIA = ("root-manifest", "root-usage")  # added by VSM to every root contract


def j(model) -> dict:
    return model.model_dump(mode="json") if hasattr(model, "model_dump") else model


def step(role: str, unit: str | None, purpose: str | None = None, *, structured=None, tools=(), repeat=False,
         delay_ms: int = 0, text: str = "done", files: dict[str, str] | None = None, **match) -> dict:
    m: dict[str, Any] = {"role": role, **match}
    if unit:
        m["unit_id"] = unit
    if purpose:
        m["purpose"] = purpose
    result: dict[str, Any] = {"ok": True, "turns": 1, "cost_usd": 0.01, "duration_ms": 1000, "text": text}
    if structured is not None:
        result["structured"] = j(structured)
    s = {"match": m, "result": result, "tool_calls": [{"tool": t, "input": i} for t, i in tools], "repeat": repeat}
    if files:
        s["files"] = files
    if delay_ms:
        s["delay_ms"] = delay_ms
    return s


def audit(unit: str, passed: bool, criteria, rework_for=(), summary: str | None = None) -> dict:
    return {"unit_id": unit, "level": "unit", "passed": passed,
            "summary": summary or ("all criteria met" if passed else "criteria not met"),
            "results": [{"criterion_id": c, "passed": passed, "evidence": "checked the files"} for c in criteria],
            "rework_for": list(rework_for)}


def identity(transformation: str, statement: str) -> dict:
    return {"tascoi": {"transformation": transformation, "actors": ["Sutra units"], "suppliers": ["The user"],
                       "customers": ["The user"], "owners": ["The user"], "interveners": ["Organisation policy"]},
            "statement": statement}


def child_policy(*rules: str) -> dict:
    return {"kind": "child_identity", "rules": list(rules) or ["Stay inside your contract"]}


def criterion(cid: str, description: str, check: str) -> dict:
    return {"id": cid, "description": description, "check": check}


def bundle(cost: float, turns: int, seconds: int) -> dict:
    return {"cost_usd": cost, "turns": turns, "seconds": seconds}


ESTIMATE = {"minimum": bundle(0.2, 5, 60), "expected": bundle(0.5, 20, 300), "high": bundle(1, 40, 600),
            "activities": [{"driver": "volume", "work": "write it"}], "basis": "breakdown"}

LIMIT = {"kind": "too_much_work", "evidence": "Two separate jobs, each a whole one"}


def weighed(unit: str = "u-root", divide: bool = True) -> dict:
    """S3 looks at a sound split once more and goes on with it."""
    return step("s3", unit, "weigh split", structured={"divide": divide, "left": "nearly all of it", "reason": "Little is shared"})


@dataclass
class Scenario:
    """A scenario's spec: what the user types, what the run must do, and a scripted run of that path."""

    key: str
    title: str
    spec: str  # the intended path, in words
    goal: str  # the goal text a user would type; chosen to steer real models onto the path
    brief_scope: str
    brief_rules: list[str]
    budget: BudgetBundle
    intake_answers: list[str]
    script: list[dict]  # FakeRunner steps for the intended path
    files: dict[str, str]  # what the scripted sessions would have written
    check: Callable[[Any], None]  # asserts the path on the project state (fake and real runs)
    max_depth: int = 3
    # Sent while the project runs: (when, text). `when(state)` is polled; the text goes in once it's true.
    follow_ups: list[tuple[Callable[[Any], bool], str]] = field(default_factory=list)
    real_timeout_s: int = 1800

    def brief(self) -> Policy:
        return Policy(kind=PolicyLayerKind.GOAL_BRIEF, scope=self.brief_scope, rules=list(self.brief_rules))


def write_files(workspace: Path, files: dict[str, str]) -> None:
    for rel, text in files.items():
        f = workspace / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text, encoding="utf-8")


def manifest(summary: str, *items: dict) -> str:
    return json.dumps({"summary": summary, "items": list(items)}, indent=2)


async def drive(orch, scenario: Scenario, *, wait: Callable[[float], Awaitable[None]], timeout_s: float,
                approve_all: bool = True, on_tick: Callable[[Any], None] | None = None,
                escalation_note: str = "Keep going: finish the work and submit it.") -> None:
    """Take a created project from intake to Ready the way a user would: answer the intake questions,
    approve the design, approve every approval that comes up (permissions, change requests), and send
    the scenario's follow-ups when their moment comes. `wait(seconds)` lets the project make progress.
    Returns early when the project fails or the engine records an error."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout_s
    pending_follow_ups = list(scenario.follow_ups)
    answered = designed = False
    while loop.time() < deadline:
        await wait(0.05)
        s = orch.state
        if s.project.status == ProjectStatus.FAILED or getattr(orch, "errors", None):
            return
        if on_tick is not None:
            on_tick(s)
        if not answered and s.intake_questions is not None:
            n = len(s.intake_questions.questions)
            await orch.answer_intake((scenario.intake_answers + ["No preference."] * n)[:n])
            answered = True
            continue
        for a in s.pending_approvals():
            if a.request.kind.value == "design":
                if not designed:
                    designed = True
                    await orch.resolve_approval(a.id, approved=True)
            elif a.request.kind.value == "escalation" and approve_all:  # first option, with the human's note
                await orch.resolve_approval(a.id, approved=True, choice=(a.request.options or [""])[0],
                                            note=escalation_note)
            elif approve_all:
                await orch.resolve_approval(a.id, approved=True)
        for item in list(pending_follow_ups):
            when, text = item
            if when(s):
                pending_follow_ups.remove(item)
                await orch.follow_up(text)
        if (s.project.status == ProjectStatus.READY and not pending_follow_ups and not s.pending_approvals()
                and not s.queued_change_requests() and not _active_change(s)):
            return
    raise TimeoutError(f"scenario {scenario.key} did not reach Ready in {timeout_s}s "
                       f"(status {orch.state.project.status})")


def _active_change(s) -> bool:
    return any(c.status.value == "running" for c in s.change_requests.values())


# ------------------------------------------------------------ path predicates shared by the checks
def calls(state, type_: str) -> list:
    return [e for e in state.history if e.type == type_]


def purposes(state, unit_id: str | None = None) -> list[tuple[str, str, str]]:
    """(role, unit, purpose) of every agent call, in order."""
    return [(e.role.value, e.unit_id, e.purpose) for e in state.history
            if e.type == "agent_call_started" and (unit_id is None or e.unit_id == unit_id)]
