"""VSM-internal decision documents (orchestrator answer to VSM Q4: they stay in sutra/vsm).

Returned through `--json-schema` by roles whose decisions have no model in
`sutra.core.documents`. Their outcomes are recorded with existing core events.
"""

from __future__ import annotations

from enum import StrEnum

from pydantic import Field

from sutra.core.documents import AcceptanceCriterion, ProposedChild, SplitProposal
from sutra.core.domain import BudgetBundle, Model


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
    title: str = Field(default="", description="One short line a person reads first, at most 12 words")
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
    replaces_decision_ids: list[str] = Field(default_factory=list, description="Board decisions no longer in force")


class IntegrationReport(Model):
    """Root or intermediate S3 after integrating its operational units' work (Q28)."""

    summary: str
    paths: list[str] = Field(default_factory=list, description="Workspace-relative paths of the integrated result")


class RouteStep(Model):
    """One part of a change request routed one level down (Q58, Q64)."""

    at_unit_id: str
    to_existing_child: str | None = None
    new_child: ProposedChild | None = None
    reason: str = Field(description="The instruction the receiving unit gets for its part")
    extra_budget: BudgetBundle | None = Field(default=None, description="Only for an existing child")


class ChangePlan(Model):
    routes: list[RouteStep] = Field(min_length=1)


class LeafStatus(StrEnum):
    SUBMITTED = "submitted"  # called submit_deliverable this turn
    SPLIT_PROPOSED = "split_proposed"  # called propose_split this turn
    WAITING_FOR_INPUTS = "waiting_for_inputs"  # prepared what it could; needs an input that isn't published yet
    NEEDS_MORE_TURNS = "needs_more_turns"  # not finished; wants to keep working
    BLOCKED = "blocked"  # can't finish without help; the note says what stops it (a human is asked)


class LeafOutcome(Model):
    """How a leaf's turn ended. Sutra reads it so a turn that stops halfway gets a `continue` turn
    instead of leaving the unit idle with nothing submitted."""

    status: LeafStatus
    note: str = Field(default="", description="One line: what is done, what is left, or what blocks you")


class ReviewDecision(StrEnum):
    REVISE = "revise"  # rewrite or waive the unit's criterion; the joint check moves to the parent's criteria
    GUIDE = "guide"  # the criterion stands; tell the unit concretely how to meet it
    ESCALATE = "escalate"  # a human must decide


class CriterionReview(Model):
    """The parent's S3 reviewing an operational unit's contract when the unit can't meet a criterion
    (the 3-4 homeostat one level up, before a human is asked)."""

    decision: ReviewDecision
    criterion_id: str = Field(default="", description="The operational unit's criterion this is about")
    revised_criterion: AcceptanceCriterion | None = Field(
        default=None, description="For revise: the criterion rewritten so the unit can check it with its own files "
        "and tools. Leave empty to waive it.")
    parent_criterion: AcceptanceCriterion | None = Field(
        default=None, description="For revise: the joint check, added to this unit's own acceptance criteria")
    guidance: str = Field(default="", description="For guide: concrete instructions the unit receives. For "
                          "escalate: what the human must decide")
    reason: str
