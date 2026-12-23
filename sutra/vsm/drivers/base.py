"""Shared machinery for role drivers.

A driver reacts to one event for one unit: it renders the role's prompt from `prompts/`,
calls the engine's `UnitRunner` (which records call and budget events), validates the
structured answer, and returns decision events only.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from functools import partial
from typing import Any, TypeVar

from pydantic import BaseModel, ValidationError

from sutra.core.allocation import REPLAN
from sutra.core.documents import JobSplit
from sutra.core.domain import Role
from sutra.core.events import Event
from sutra.core.protocols import AgentResult, AgentTurn
from sutra.core.views import UnitRunner, UnitView
from sutra.library.outcomes import NOTHING
from sutra.vsm import attachments, recursion
from sutra.vsm.feasibility import NOT_FEASIBLE
from sutra.vsm.prompts import load_template, shared_turn
from sutra.vsm.recursion import Job, Part
from sutra.vsm.structured import answer_of, schema_of

M = TypeVar("M", bound=BaseModel)

REPAIR_ATTEMPTS = 1


class DriverError(RuntimeError):
    """An agent call failed or never produced a usable decision. The engine records it."""


def utcnow() -> datetime:
    return datetime.now(UTC)


class BaseDriver:
    role: Role
    trigger_types: tuple[str, ...] = ()
    past_work: Callable[[str, str], str] | None = None  # sutra.library.Library.past_work, set by it

    def __init__(self, *, now: Callable[[], datetime] = utcnow, prompts_dir: str | None = None) -> None:
        self.now = now
        self.prompts_dir = prompts_dir

    def triggers(self) -> Sequence[str]:
        return self.trigger_types

    async def handle(self, event: Event, view: UnitView, runner: UnitRunner) -> list[Event]:  # pragma: no cover
        raise NotImplementedError

    # ------------------------------------------------------------ prompts and calls
    def system_prompt(self, view: UnitView, role: Role | None = None) -> str:
        t = load_template(role or self.role, self.prompts_dir)
        return t.render_system(unit_title=view.unit.title, depth=view.unit.depth, max_depth=view.settings.max_depth,
                               estimating=self.estimating(view))

    def estimating(self, view: UnitView) -> str:
        """How to estimate, with what similar finished work took on the workers' model."""
        goal = view.contract.goal if view.contract is not None else view.project.goal
        return shared_turn("estimating", self.prompts_dir, past_work=self.past_work(
            goal, view.settings.models[Role.LEAF]) if self.past_work else NOTHING)

    def turn_prompt(self, role: Role, turn: str, **values: Any) -> str:
        return load_template(role, self.prompts_dir).render_turn(turn, **values)

    def with_files(self, prompt: str, view: UnitView, attached: list | None) -> str:
        """The files sent with the message this turn answers (`attached`), then the safety-net line naming every
        project attachment (docs/attachments.md)."""
        return (prompt + attachments.block(attached or [], workspace=view.project.workspace)
                + attachments.safety_line(view))

    async def act(self, runner: UnitRunner, view: UnitView, turn: str, *, role: Role | None = None,
                  purpose: str | None = None, schema: dict | None = None, attached: list | None = None,
                  handles: Sequence[int] = (), **values: Any) -> AgentResult:
        """A tool-using turn (leaf work, answering a question). Returns the raw result. `schema`, when
        given, asks for a structured report of how the turn ended (`--json-schema`). `attached`: the files sent
        with the message this turn answers. `handles`: the routed changes it takes up (`core/changes.py`)."""
        r = role or self.role
        prompt = self.with_files(self.turn_prompt(r, turn, **values), view, attached)
        result = await runner.call(r, self.system_prompt(view, r),
                                   AgentTurn(prompt=prompt, purpose=purpose or turn, json_schema=schema,
                                             handles=list(handles)))
        if not result.ok:
            raise DriverError(f"{r.value} {turn} failed: {result.error or result.error_kind}")
        return result

    async def decide(self, runner: UnitRunner, view: UnitView, turn: str, model: type[M], *,
                     role: Role | None = None, purpose: str | None = None,
                     check: Callable[[M], list[str]] | None = None,
                     advise: Callable[[M], list[str]] | None = None, ephemeral: bool = False,
                     attached: list | None = None, job: Job | None = None, whole: bool = False,
                     part: Part | None = None, about_unit: str = "", **values: Any) -> M:
        """A decision turn through `--json-schema`. Validates the shape and, if given, `check`
        (domain rules); on problems, sends one repair turn in the same session listing them.
        `advise` lists soft problems: they ask for a repair while one is left, and never fail the
        decision (the model may keep its answer after hearing them). `ephemeral` runs a self-contained turn in a
        one-off session (no resume); its repair turn is ephemeral too, so the repair prompt restates the request.

        The role may split a big decision instead of answering (`recursion.py`). `job` says what it works through
        (default: its long inputs); `whole` never offers a split; `part` marks this decision as one part of a split.
        `about_unit`: the unit the decision is about, when it isn't the unit it runs on (a parent's call about a child)."""
        r = role or self.role
        label = purpose or turn
        prompt = (part.preface if part else "") + self.with_files(self.turn_prompt(r, turn, **values), view, attached)
        job = None if whole else job or recursion.text_job(values)
        ask = partial(self._ask, runner, r, self.system_prompt(view, r), model=model, check=check, advise=advise,
                      ephemeral=ephemeral, about_unit=about_unit)
        answer, call_id = await ask(prompt, label=label, link=(part.call_id, part.title) if part else ("", ""), job=job)
        if not isinstance(answer, JobSplit):
            return answer
        parts = await recursion.run_parts(self, runner, view, turn, model, job, answer, call_id, role=r, purpose=label,
                                          values={**values, "attached": attached, "about_unit": about_unit}, within=part)
        if job.join is not None:
            return job.join(answer, parts)
        join = shared_turn("join", self.prompts_dir, axis=answer.axis, parts=recursion.joined(answer, parts))
        return (await ask(f"{join}\nThe request:\n{prompt}" if ephemeral else join, label=f"{label} (join)",
                          link=(call_id, "")))[0]

    async def _ask(self, runner: UnitRunner, r: Role, system: str, first: str, *, model: type[M], label: str,
                   check: Callable[[M], list[str]] | None, advise: Callable[[M], list[str]] | None, ephemeral: bool,
                   link: tuple[str, str], job: Job | None = None, about_unit: str = "") -> tuple[M | JobSplit, str]:
        """One answer with its repair turn, and the id of the call that gave it. With a `job`, the answer may be a
        split of it; a split that can't be used is sent back once, for the whole answer."""
        offer, most = recursion.offer(runner, job, self.prompts_dir)
        schema, purpose, prompt = schema_of(model), label, first + offer
        problems: list[str] = []
        attempt = 0
        while attempt <= REPAIR_ATTEMPTS:
            result = await runner.call(r, system, AgentTurn(
                prompt=prompt, purpose=purpose, json_schema=recursion.offered_schema(schema) if most else schema,
                ephemeral=ephemeral, parent_call_id=link[0], part=link[1], about_unit_id=about_unit))
            if not result.ok:
                raise DriverError(f"{r.value} {purpose} failed: {result.error or result.error_kind}")
            raw = answer_of(result) or {}
            split, problems = recursion.read_split(raw, job, most) if most else (None, [])
            if split is not None and not problems:
                return split, result.call_id
            if problems:  # an unusable split doesn't use up the repair of the answer itself
                problems.append("do the whole job in this one go instead")
                most = 0
            else:
                raw = {k: v for k, v in raw.items() if k != recursion.FIELD}
                try:
                    value = model.model_validate(raw)
                except ValidationError as e:
                    problems = [f"{'.'.join(str(p) for p in err['loc']) or '$'}: {err['msg']}" for err in e.errors()]
                else:
                    problems = check(value) if check else []
                    if advise is not None and attempt < REPAIR_ATTEMPTS:
                        problems += advise(value)
                    if not problems:
                        return value, result.call_id
                attempt += 1
            fix = ("Your previous answer can't be used:\n" + "\n".join(f"- {p}" for p in problems)
                   + "\n\nAnswer the same request again, fixing these problems.")
            # an ephemeral session has no memory of the request: restate it
            prompt = f"{fix}\n\nThe request:\n{first}" if ephemeral else fix
            purpose = f"{label} {REPLAN if any(NOT_FEASIBLE in p for p in problems) else '(repair)'}"
        raise DriverError(f"{r.value} {label}: no usable decision: {'; '.join(problems)}")

    # ------------------------------------------------------------ events
    def base(self, view: UnitView, unit_id: str | None) -> dict:
        return {"ts": self.now(), "project_id": view.project.id, "unit_id": unit_id}
