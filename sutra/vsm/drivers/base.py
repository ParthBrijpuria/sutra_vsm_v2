"""Shared machinery for role drivers.

A driver reacts to one event for one unit: it renders the role's prompt from `prompts/`,
calls the engine's `UnitRunner` (which records call and budget events), validates the
structured answer, and returns decision events only.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from typing import Any, TypeVar

from pydantic import BaseModel, ValidationError

from sutra.core.domain import Role
from sutra.core.events import Event
from sutra.core.protocols import AgentResult, AgentTurn
from sutra.core.views import UnitRunner, UnitView
from sutra.vsm import attachments
from sutra.vsm.prompts import load_template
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
        return t.render_system(unit_title=view.unit.title, depth=view.unit.depth, max_depth=view.settings.max_depth)

    def turn_prompt(self, role: Role, turn: str, **values: Any) -> str:
        return load_template(role, self.prompts_dir).render_turn(turn, **values)

    def with_files(self, prompt: str, view: UnitView, attached: list | None) -> str:
        """The files sent with the message this turn answers (`attached`), then the safety-net line naming every
        project attachment (docs/attachments.md)."""
        return (prompt + attachments.block(attached or [], workspace=view.project.workspace)
                + attachments.safety_line(view))

    async def act(self, runner: UnitRunner, view: UnitView, turn: str, *, role: Role | None = None,
                  purpose: str | None = None, schema: dict | None = None, attached: list | None = None,
                  **values: Any) -> AgentResult:
        """A tool-using turn (leaf work, answering a question). Returns the raw result. `schema`, when
        given, asks for a structured report of how the turn ended (`--json-schema`). `attached`: the files sent
        with the message this turn answers."""
        r = role or self.role
        prompt = self.with_files(self.turn_prompt(r, turn, **values), view, attached)
        result = await runner.call(r, self.system_prompt(view, r),
                                   AgentTurn(prompt=prompt, purpose=purpose or turn, json_schema=schema))
        if not result.ok:
            raise DriverError(f"{r.value} {turn} failed: {result.error or result.error_kind}")
        return result

    async def decide(self, runner: UnitRunner, view: UnitView, turn: str, model: type[M], *,
                     role: Role | None = None, purpose: str | None = None,
                     check: Callable[[M], list[str]] | None = None,
                     advise: Callable[[M], list[str]] | None = None, ephemeral: bool = False,
                     attached: list | None = None, **values: Any) -> M:
        """A decision turn through `--json-schema`. Validates the shape and, if given, `check`
        (domain rules); on problems, sends one repair turn in the same session listing them.
        `advise` lists soft problems: they ask for a repair while one is left, and never fail the
        decision (the model may keep its answer after hearing them). `ephemeral` runs a self-contained turn in a
        one-off session (no resume); its repair turn is ephemeral too, so the repair prompt restates the request."""
        r = role or self.role
        system = self.system_prompt(view, r)
        prompt = self.with_files(self.turn_prompt(r, turn, **values), view, attached)
        schema = schema_of(model)
        label = purpose or turn
        first = prompt
        problems: list[str] = []
        for attempt in range(REPAIR_ATTEMPTS + 1):
            result = await runner.call(r, system, AgentTurn(prompt=prompt, purpose=label, json_schema=schema,
                                                            ephemeral=ephemeral))
            if not result.ok:
                raise DriverError(f"{r.value} {label} failed: {result.error or result.error_kind}")
            try:
                value = model.model_validate(answer_of(result) or {})
            except ValidationError as e:
                problems = [f"{'.'.join(str(p) for p in err['loc']) or '$'}: {err['msg']}" for err in e.errors()]
            else:
                problems = check(value) if check else []
                if advise is not None and attempt < REPAIR_ATTEMPTS:
                    problems += advise(value)
                if not problems:
                    return value
            if attempt < REPAIR_ATTEMPTS:
                fix = ("Your previous answer can't be used:\n" + "\n".join(f"- {p}" for p in problems)
                       + "\n\nAnswer the same request again, fixing these problems.")
                # an ephemeral session has no memory of the request: restate it
                prompt = f"{fix}\n\nThe request:\n{first}" if ephemeral else fix
                label = f"{purpose or turn} (repair)"
        raise DriverError(f"{r.value} {purpose or turn}: no usable decision: {'; '.join(problems)}")

    # ------------------------------------------------------------ events
    def base(self, view: UnitView, unit_id: str | None) -> dict:
        return {"ts": self.now(), "project_id": view.project.id, "unit_id": unit_id}
