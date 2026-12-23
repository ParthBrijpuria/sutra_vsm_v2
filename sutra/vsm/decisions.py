"""VSM-internal decision documents (orchestrator answer to VSM Q4: they stay in sutra/vsm).

Returned through `--json-schema` by roles whose decisions have no model in
`sutra.core.documents`. Their outcomes are recorded with existing core events.
"""

from __future__ import annotations

from enum import StrEnum

from pydantic import Field

from sutra.core.documents import (
    AcceptanceCriterion, ContractDraft, CopyStep, IdentityStatement, IntakeQuestions, ProposedChild, ResourceEstimate, S4Analysis,
    SplitProposal,
)
from sutra.core.domain import BudgetBundle, Model


class IntakeStart(IntakeQuestions):
    """Root S5's first answer: questions, or the identity at once when it has none."""

    identity: IdentityStatement | None = Field(default=None, description="Required when you ask no questions; "
                                               "leave it out otherwise")


class FitAnalysis(S4Analysis):
    """S4's analysis where one worker or a split is the question. The schema requires what decides it; an answer without
    it is still read (`division.calls_for_split`)."""

    model_config = {"json_schema_extra": {"required": ["activities", "axes", "fit", "limits", "remedy", "alone"]}}

    def plain(self) -> S4Analysis:
        return S4Analysis.model_validate(self.model_dump(include=set(S4Analysis.model_fields)))


class IntakeAnalysis(FitAnalysis):
    """S4 at intake: when one worker does the job, the contract comes in the same answer."""

    draft: ContractDraft | None = Field(default=None, description="Always, unless the remedy is split: the contract "
                                        "for the one unit that does it all")


class FirstStructure(Model):
    """Root S3's design at intake: the root contract and, if the work needs it, the first split."""

    root_goal: str = Field(description="The root contract's goal, one sentence")
    root_reader: str = Field(default="", description="Who reads or uses the whole result, and what they need from it")
    root_acceptance: list[AcceptanceCriterion] = Field(min_length=1)
    split: bool = Field(description="False when one leaf unit (the root itself) can do the work")
    structure: SplitProposal | None = Field(default=None, description="Required when split is true")
    estimate: ResourceEstimate | None = Field(default=None, description="Required when split is false: the whole job")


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
    agreed: str = Field(default="", description="Only when the units' parts don't fit together, or what was agreed "
                        "is wrong: the one thing they must all "
                        "do the same way now, exactly (the name, the format, the path). Sutra tells it to each of them. "
                        "Never mentions units")


class Ruling(Model):
    """S5 settling an escalation, or S3 deciding on S2's proposed fix."""

    decision: str
    within_policy: bool = True
    replaces_decision_ids: list[str] = Field(default_factory=list, description="Board decisions no longer in force")


class IntegrationReport(Model):
    """Root or intermediate S3 after integrating its operational units' work (Q28)."""

    summary: str
    paths: list[str] = Field(default_factory=list, description="Paths of the integrated result, e.g. output/index.html "
                             "(empty: everything in output/)")
    copies: list[CopyStep] = Field(default_factory=list, description="Only to change what Sutra copied: the whole "
                                   "copy list, in place of Sutra's. Empty keeps the files as they are")


class RouteStep(Model):
    """One part of a change request routed one level down (Q58, Q64)."""

    at_unit_id: str
    to_existing_child: str | None = None
    new_child: ProposedChild | None = None
    reason: str = Field(description="The instruction the receiving unit gets for its part")
    estimate: ResourceEstimate | None = Field(default=None, description="Only for an existing child: what its part of the "
                                              "change takes, beyond the work it had")
    acceptance: list[AcceptanceCriterion] = Field(default_factory=list, description=(
        "Only for an existing child: the criteria the change adds to its contract. Reuse an old criterion's id to "
        "rewrite that one"))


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


class Improvement(Model):
    """How a worker's improve turn ended (`drivers/improve.py`)."""

    changed: bool = Field(default=False, description="True if you changed any file")
    note: str = Field(default="", description="One line a person reads: what you found and made better, or that nothing "
                      "is left to improve")


class BudgetGrant(StrEnum):
    ALL = "grant_all"
    PART = "grant_part"
    REFUSE = "refuse"


class BudgetDecision(Model):
    """The parent's S3 on a worker's budget request."""

    decision: BudgetGrant
    amount: BudgetBundle | None = Field(default=None, description="For grant_part only: what you give, less than asked")
    reason: str = Field(description="One plain line the worker and a person read")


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
