"""Interfaces between Sutra's areas. Each area implements one and depends only on the others' protocols.

- Engine thread implements `EventStore` and drives `RoleDriver`s.
- Runtime thread implements `AgentRunner` (Claude Code + fake) and `WorkspaceManager`.
- VSM thread implements the `RoleDriver`s.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Sequence
from enum import StrEnum
from typing import Any, Protocol, runtime_checkable

from pydantic import Field

from sutra.core.domain import Model, Role
from sutra.core.events import Event


# ---------------------------------------------------------------- agent runner (ADR 0001)
class AgentSessionSpec(Model):
    """Everything needed to start or resume one (unit, role) CLI session."""

    project_id: str
    unit_id: str
    role: Role
    session_id: str = Field(description="UUID chosen by Sutra; reused for every turn of this session")
    cwd: str = Field(description="Working directory; must stay the same for every resume")
    model: str
    system_prompt: str = Field(description="Fixed for the life of the session (system prompt snapshot)")
    builtin_tools: list[str] = Field(
        default_factory=list,
        description='["default"] = the CLI\'s full built-in set; [] = none (--tools ""); otherwise exactly these',
    )
    allowed_tools: list[str] = Field(default_factory=list, description="Pre-approved tools (no prompt)")
    disallowed_tools: list[str] = Field(default_factory=list, description="e.g. connectors not on the allowlist")
    sutra_tools: list[str] = Field(default_factory=list, description="Sutra MCP tool names exposed to this role")
    permission_prompts: bool = Field(default=True, description="Route prompts to Sutra's permission bridge")
    sandbox_root: str | None = Field(default=None, description="Workspace path enforced by the PreToolUse hook")
    effort: str | None = None


class AgentTurn(Model):
    prompt: str
    purpose: str = Field(default="", description="Short label, e.g. 'identity', 'judge split'; recorded on AgentCallStarted")
    json_schema: dict | None = Field(default=None, description="If set, the result is in `structured`")
    max_cost_usd: float | None = None
    ephemeral: bool = Field(
        default=False,
        description="Run in a one-off session (no resume, not recorded as the (unit, role) session). For self-contained "
        "turns such as child identity, where resuming a long session only adds cache cost.",
    )
    parent_call_id: str = Field(default="", description="Recorded on AgentCallStarted: the call this one is a part of")
    part: str = Field(default="", description="Recorded on AgentCallStarted: the part's title")
    handles: list[int] = Field(default_factory=list, description="Recorded on AgentCallStarted: the routed changes it takes up")
    about_unit_id: str = Field(default="", description="Recorded on AgentCallStarted: the unit the call is about, "
                               "when the call runs on another unit (a parent's S5 writing a child's identity)")


class RunErrorKind(StrEnum):
    RATE_LIMIT = "rate_limit"
    AUTH = "auth"
    API = "api"
    CRASH = "crash"
    BUDGET = "budget"


class AgentResult(Model):
    ok: bool
    text: str = ""
    structured: dict | None = None
    session_id: str
    cost_usd: float = 0.0
    session_total_usd: float | None = Field(
        default=None, description="The CLI session's running total after this call: what the next resume counts on from")
    turns: int = 0
    context_tokens: int | None = Field(default=None, description="The most this call held in its context at once")
    context_window: int | None = Field(default=None, description="How much its model can hold")
    duration_ms: int = 0
    permission_denials: list[dict[str, Any]] = Field(default_factory=list)
    error_kind: RunErrorKind | None = None
    error: str = ""
    retry_after_seconds: int | None = None
    call_id: str = Field(default="", description="Set by the engine: this call's id in the event log")


@runtime_checkable
class AgentRunner(Protocol):
    async def run_turn(self, spec: AgentSessionSpec, turn: AgentTurn, *, resume: bool) -> AgentResult:
        """Run one turn. `resume=False` creates the session with spec.session_id."""
        ...

    async def cancel(self, project_id: str, unit_id: str | None = None) -> None:
        """Kill running CLI processes for a project or one unit."""
        ...

    async def discover_connectors(self) -> list[str]:
        """MCP server names available to the user's CLI (from the init message; costs nothing)."""
        ...


# ---------------------------------------------------------------- event store (Q19, Q39)
@runtime_checkable
class EventStore(Protocol):
    async def append(self, event: Event) -> Event:
        """Assign seq, persist and publish. Returns the stored event."""
        ...

    async def read(self, project_id: str, *, after_seq: int = 0) -> list[Event]: ...

    def subscribe(self, project_id: str | None = None) -> AsyncIterator[Event]:
        """Live stream of newly appended events (all projects when project_id is None)."""
        ...


# ---------------------------------------------------------------- role drivers (Q38)
class Command(Model):
    """What a role driver asks the engine to do. The engine turns commands into events."""

    kind: str = Field(description="e.g. 'append_event', 'schedule_role', 'request_approval'")
    payload: dict = Field(default_factory=dict)


@runtime_checkable
class RoleDriver(Protocol):
    role: Role

    def triggers(self) -> Sequence[str]:
        """Event types that wake this role (event-driven, no timers)."""
        ...

    async def handle(self, event: Event, view: Any, runner: Any) -> list[Event]:
        """React to an event for one unit.

        `view` is a `sutra.core.views.UnitView` and `runner` a `sutra.core.views.UnitRunner`
        (typed as Any here only to avoid an import cycle). Returns the new decision events to
        append; call and budget events are recorded by the engine's UnitRunner, not by drivers."""
        ...


# ---------------------------------------------------------------- workspace (Q35, Q60)
@runtime_checkable
class WorkspaceManager(Protocol):
    def unit_path(self, unit_id: str, ancestry: Sequence[str]) -> str: ...

    async def ensure_layout(self) -> None: ...

    async def snapshot(self, label: str) -> str:
        """Commit the workspace (excluding .sutra/) and return the commit id."""
        ...

    async def diff(self, from_commit: str, to_commit: str) -> str: ...

    async def rollback(self, to_commit: str) -> None: ...
