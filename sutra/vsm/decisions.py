"""VSM-internal decision documents (orchestrator answer to VSM Q4: they stay in sutra/vsm).

Returned through `--json-schema` by roles whose decisions have no model in
`sutra.core.documents`. Their outcomes are recorded with existing core events.
"""

from __future__ import annotations

from pydantic import Field

from sutra.core.documents import AcceptanceCriterion, SplitProposal
from sutra.core.domain import Model


class FirstStructure(Model):
    """Root S3's design at intake: the root contract and, if the work needs it, the first split."""

    root_goal: str = Field(description="The root contract's goal, one sentence")
    root_acceptance: list[AcceptanceCriterion] = Field(min_length=1)
    split: bool = Field(description="False when one leaf unit (the root itself) can do the work")
    structure: SplitProposal | None = Field(default=None, description="Required when split is true")


class DecisionCheck(Model):
    """S2's Haiku check of a new board decision against the decisions in force (Q37b)."""

    conflicts: bool
    conflicting_ids: list[str] = Field(default_factory=list)
    description: str = ""
    proposed_fix: str = ""
    needs_contract_change: bool = False


class ConflictResolution(Model):
    """S2's resolution of a conflict between operational units (Q37c)."""

    resolution: str
    replaces_decision_ids: list[str] = Field(default_factory=list)
    needs_contract_change: bool = False


class ReworkAssignment(Model):
    unit_id: str
    reason: str = Field(description="Specific enough to act on; never mentions other units")


class ReworkPlan(Model):
    """S3's routing of a failed audit one level down (Q32)."""

    fix_here: bool = Field(description="True when the fault is in this level's integration")
    fix_here_reason: str = ""
    assignments: list[ReworkAssignment] = Field(default_factory=list)


class Ruling(Model):
    """S5 settling an escalation, or S3 deciding on S2's proposed fix."""

    decision: str
    within_policy: bool = True
