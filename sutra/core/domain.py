"""Core domain types: projects, units, roles, states and budgets.

Vocabulary follows GLOSSARY.md. These models are the single source of truth
shared by every area of Sutra; only the orchestrator thread edits this package.
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field

UnitId = Annotated[str, Field(min_length=1, description="Stable unit id, e.g. 'u-root' or 'u-3f2a'")]
ProjectId = Annotated[str, Field(min_length=1)]


class Model(BaseModel):
    """Base for every Sutra contract: strict, immutable-by-convention, JSON friendly."""

    model_config = ConfigDict(extra="forbid", frozen=False, use_enum_values=False)


class Role(StrEnum):
    """The VSM roles that run as agent sessions. Each (unit, role) pair is one CLI session."""

    LEAF = "leaf"  # does the work; only leaf units have this role active
    S2 = "s2"  # the LLM part of coordination (conflict resolution); the rest of S2 is code
    S3 = "s3"
    S3_STAR = "s3*"
    S4 = "s4"
    S5 = "s5"


class UnitState(StrEnum):
    """A unit's work state (Q30). Done means FINAL."""

    WORKING = "working"
    DELIVERED = "delivered"  # own S3* passed
    ACCEPTED = "accepted"  # parent's S3* passed
    FINAL = "final"  # root accepted; project reached Ready


class UnitKind(StrEnum):
    LEAF = "leaf"  # does the work itself
    VIABLE = "viable"  # has split; its meta-system manages child units


class ProjectStatus(StrEnum):
    """A project's status (Q56, Q61). There is no closed state in v1."""

    INTAKE = "intake"
    RUNNING = "running"
    READY = "ready"  # root Final; open for follow-ups
    FAILED = "failed"


class CheckLevel(StrEnum):
    """Who has approved a unit's deliverable, shown as ticks in the UI (Q30)."""

    UNIT = "unit"
    PARENT = "parent"
    ROOT = "root"


class BudgetBundle(Model):
    """A budget: estimated cost, agent turns and wall-clock time (Q24)."""

    cost_usd: float = Field(ge=0)
    turns: int = Field(ge=0)
    seconds: int = Field(ge=0, description="Wall-clock allowance in seconds")

    def __add__(self, other: BudgetBundle) -> BudgetBundle:
        return BudgetBundle(
            cost_usd=self.cost_usd + other.cost_usd,
            turns=self.turns + other.turns,
            seconds=self.seconds + other.seconds,
        )

    def __sub__(self, other: BudgetBundle) -> BudgetBundle:
        return BudgetBundle(
            cost_usd=max(0.0, self.cost_usd - other.cost_usd),
            turns=max(0, self.turns - other.turns),
            seconds=max(0, self.seconds - other.seconds),
        )

    def money(self) -> BudgetBundle:
        """Without its seconds: handing time on, or back, takes nothing from anybody."""
        return self.model_copy(update={"seconds": 0})

    def scaled(self, fraction: float) -> BudgetBundle:
        return BudgetBundle(
            cost_usd=self.cost_usd * fraction,
            turns=int(self.turns * fraction),
            seconds=int(self.seconds * fraction),
        )

    def fits_within(self, other: BudgetBundle) -> bool:
        return (
            self.cost_usd <= other.cost_usd + 1e-9
            and self.turns <= other.turns
            and self.seconds <= other.seconds
        )

    def lowest_fraction_of(self, total: BudgetBundle) -> float:
        """Smallest remaining share across the three dimensions (drives the low-budget signal)."""
        parts = []
        if total.cost_usd > 0:
            parts.append(self.cost_usd / total.cost_usd)
        if total.turns > 0:
            parts.append(self.turns / total.turns)
        if total.seconds > 0:
            parts.append(self.seconds / total.seconds)
        return min(parts) if parts else 1.0

    @staticmethod
    def zero() -> BudgetBundle:
        return BudgetBundle(cost_usd=0, turns=0, seconds=0)


class UnitBudget(Model):
    """A unit's budget accounting (Q9, Q31), folded in `core/accounts.py`.

    Money and turns are used up. Time is a deadline everyone shares: handing it on doesn't reduce the giver's, and a
    unit's own seconds are an estimate, never a cut-off."""

    allocated: BudgetBundle  # carved from the parent
    reserve: BudgetBundle  # the pot for whichever of its units runs over (old projects: 15%, held back for rework)
    delegated: BudgetBundle  # carved out to children
    spent: BudgetBundle  # consumed by this unit's own agent calls
    absorbed: BudgetBundle = Field(default_factory=BudgetBundle.zero)  # taken from it for what others overspent
    own: BudgetBundle = Field(default_factory=BudgetBundle.zero)  # kept for its own work since it split; spending uses it up

    def left(self, dim: str) -> float:
        """Money ("cost_usd") or turns left for its own work; negative when it overspent."""
        return (getattr(self.allocated, dim) - getattr(self.delegated, dim) - getattr(self.spent, dim)
                - getattr(self.absorbed, dim))

    @property
    def remaining(self) -> BudgetBundle:
        """What the unit may still use for its own work, all it keeps included."""
        return BudgetBundle(cost_usd=max(0.0, self.left("cost_usd")), turns=max(0, self.left("turns")),
                            seconds=max(0, self.allocated.seconds - self.spent.seconds))

    @property
    def available(self) -> BudgetBundle:
        """What the unit may still hand on: `remaining` without the reserve and its own work's part."""
        return self.remaining - self.reserve - self.own

    @property
    def overrun(self) -> BudgetBundle:
        """What was used beyond its budget. The units above absorb it until a top-up covers it."""
        return BudgetBundle(cost_usd=max(0.0, -self.left("cost_usd")), turns=max(0, -self.left("turns")), seconds=0)


class Unit(Model):
    """A node of the organisation tree: a worker (LEAF) until its own split is approved, then VIABLE."""

    id: UnitId
    project_id: ProjectId
    parent_id: UnitId | None
    depth: int = Field(ge=0, description="0 for the root")
    kind: UnitKind = UnitKind.LEAF
    state: UnitState = UnitState.WORKING
    title: str = Field(description="Short label shown on the graph node")
    contract_id: str | None = None
    checks: dict[CheckLevel, bool] = Field(default_factory=dict)
    paused: bool = False
    created_at: datetime
    path: str = Field(description="Workspace folder of this unit, relative to the workspace root")


class Project(Model):
    """One goal, one workspace, one organisation; open for follow-ups (Q48, Q56)."""

    id: ProjectId
    name: str
    goal: str
    workspace: str = Field(description="Absolute path of the project's workspace folder")
    status: ProjectStatus = ProjectStatus.INTAKE
    root_unit_id: UnitId | None = None
    created_at: datetime
    paused: bool = False
