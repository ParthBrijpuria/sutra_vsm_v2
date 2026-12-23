"""The read model the engine hands to role drivers, and the runner drivers call through.

Agreed between Engine (Q-E1) and VSM (questions 1-2) via the orchestrator:
- The engine builds a fresh `UnitView` from its projections for every `RoleDriver.handle` call,
  so drivers are pure functions of (event, view) plus the agent calls they make.
- The view is engine-side and contains sibling and author ids. Drivers must NEVER put another
  unit's id, title or folder into a unit's prompt (ADR 0002); S2's per-child view is the only
  thing a leaf prompt is built from.
- Drivers never build `AgentSessionSpec`s or record call/budget events. They call `UnitRunner.call`,
  which the engine implements: it fills the spec (session id, cwd, model, tools, allowlist,
  sandbox), decides start vs resume, emits AgentCallStarted/Finished + BudgetConsumed, enforces
  budgets and the concurrency cap, and handles retries and rate-limit pauses.
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from pydantic import Field

from sutra.core.documents import (
    BoardDecision,
    MessageAttachments,
    Conflict,
    Contract,
    IdentityStatement,
    InterfaceSpec,
    Policy,
    S4Analysis,
    SplitProposal,
)
from sutra.core.domain import BudgetBundle, Model, Project, Role, Unit, UnitBudget
from sutra.core.events import Event
from sutra.core.protocols import AgentResult, AgentTurn
from sutra.core.settings import Settings


class InterfaceView(Model):
    spec: InterfaceSpec
    published: bool = False
    path: str | None = None
    problems: list[str] = Field(default_factory=list)


class ChildDelivery(Model):
    """A direct child's latest submitted deliverable."""

    summary: str
    paths: list[str] = Field(default_factory=list)


class UnitView(Model):
    """The engine's read model for one unit, built from the event log."""

    project: Project
    unit: Unit
    contract: Contract | None = None
    policy: Policy = Field(description="This unit's own policy (child identity, or the root's)")
    policy_chain: list[Policy] = Field(
        description="Organisation policy, goal brief, each ancestor's child identity, then this unit's own"
    )
    identity: IdentityStatement | None = Field(default=None, description="The project's identity statement")
    intake_answers: list[str] = Field(default_factory=list)
    attachments: list[MessageAttachments] = Field(default_factory=list,
                                                  description="Every attachment in the project, in log order")
    intake_notes: str = Field(default="", description="The user's free notes at intake ('Anything else?')")
    analysis: S4Analysis | None = Field(default=None, description="Latest S4 analysis recorded on this unit")
    budget: UnitBudget
    budget_total: BudgetBundle = Field(description="Allocated total, for fractions")
    seconds_left: int | None = Field(default=None, description="Until the project's deadline; every unit shares it")
    parent_id: str | None = None
    board: list[BoardDecision] = Field(default_factory=list, description="Decisions in force on the parent's board")
    own_board: list[BoardDecision] = Field(default_factory=list, description="Decisions on this unit's own board")
    children: list[Unit] = Field(default_factory=list, description="Direct child units (empty for a leaf unit)")
    child_contracts: dict[str, Contract] = Field(default_factory=dict)
    child_deliveries: dict[str, ChildDelivery] = Field(default_factory=dict)
    provides: list[InterfaceView] = Field(default_factory=list)
    consumes: list[InterfaceView] = Field(default_factory=list)
    open_conflicts: list[Conflict] = Field(default_factory=list)
    pending_split: SplitProposal | None = None
    audit_failures_in_row: int = 0
    rework_reason: str | None = None
    settings: Settings
    recent_events: list[Event] = Field(default_factory=list, description="Last 50 events for this unit, oldest first")
    history: list[Event] = Field(
        default_factory=list,
        description="The whole project's event history (S2 rebuilds its coordinator from it; answers read it)",
    )


@runtime_checkable
class UnitRunner(Protocol):
    """What drivers call to run an agent turn for the unit being handled. Implemented by the engine."""

    async def call(self, role: Role, system_prompt: str, turn: AgentTurn) -> AgentResult:
        """Run one turn of this unit's `role` session. `system_prompt` is used only when the session
        is first created (it is fixed for the session's life, docs/cli-facts.md F2)."""
        ...
