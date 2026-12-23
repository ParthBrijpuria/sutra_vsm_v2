"""The event catalog. Every fact in a project is one appended event (Q19).

The event log is the source of truth: projections, the UI, the replay scrubber,
crash recovery and the run report are all built from it. Events are immutable
and append-only; `seq` is assigned by the event store, strictly increasing per project.

Each event type is a model with a literal `type`; `Event` is the discriminated union.
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Annotated, Literal, Union, get_args

from pydantic import Field, TypeAdapter

from sutra.core.documents import (
    AttachedFile,
    AuditResult,
    BoardDecision,
    ChangeRoute,
    CopyStep,
    Conflict,
    Contract,
    ContractDraft,
    ResourceEstimate,
    DeliverableManifest,
    FailureAnalysis,
    FollowUpClassification,
    IdentityStatement,
    DesignWarning,
    IntakeQuestions,
    InterfaceSpec,
    JobSplit,
    Limit,
    Policy,
    Remedy,
    RubricVerdict,
    S4Analysis,
    SplitProposal,
    SplitWeighing,
    StructureEdit,
)
from sutra.core.domain import BudgetBundle, CheckLevel, Model, ProjectStatus, Role, UnitKind, UnitState


class EventBase(Model):
    seq: int = Field(default=0, description="Assigned by the event store on append")
    ts: datetime
    project_id: str
    unit_id: str | None = None


# ---------------------------------------------------------------- project lifecycle
class ProjectCreated(EventBase):
    type: Literal["project_created"] = "project_created"
    name: str
    goal: str
    workspace: str
    budget: BudgetBundle
    goal_brief: Policy
    organisation_policy: Policy


class ProjectStatusChanged(EventBase):
    type: Literal["project_status_changed"] = "project_status_changed"
    status: ProjectStatus
    reason: str = ""


# The reason on the Failed status when the human chose "deliver what exists": a choice, so nothing to analyse
DELIVERED_UNFINISHED = "Delivered unfinished at your request"

# Said instead of a pass (ProgressReported), when what was checked is no longer the unit's work
CHANGED_MEANWHILE = ("Something changed while this work was checked, so the passed check doesn't count. It is checked "
                     "again.")

CLOSED = "closed"  # the choice on a question Sutra closed itself because it no longer matters: nobody answered it


class ProjectPaused(EventBase):
    """unit_id set: only that unit (and its subtree) is paused."""

    type: Literal["project_paused"] = "project_paused"


class ProjectResumed(EventBase):
    type: Literal["project_resumed"] = "project_resumed"


class ProjectCancelled(EventBase):
    type: Literal["project_cancelled"] = "project_cancelled"


# ---------------------------------------------------------------- intake (Q26, Q42, Q55)
class IntakeQuestionsAsked(EventBase):
    type: Literal["intake_questions_asked"] = "intake_questions_asked"
    questions: IntakeQuestions


class IntakeAnswered(EventBase):
    type: Literal["intake_answered"] = "intake_answered"
    answers: list[str] = Field(description="One per question; the engine fills a skipped one with its default")
    notes: str = Field(default="", description="The user's free notes ('Anything else?')")


class AttachmentsAdded(EventBase):
    """Files the user attached to one message, appended just before the message's own event."""

    type: Literal["attachments_added"] = "attachments_added"
    message_ref: str = Field(description="goal | intake | follow-up:<follow_up_id> | approval:<approval_id>")
    files: list[AttachedFile]


class IdentityProposed(EventBase):
    type: Literal["identity_proposed"] = "identity_proposed"
    identity: IdentityStatement


class Case(StrEnum):
    """How a plan fits what there is, for money and for turns."""

    EXPECTED = "expected"  # A: everyone gets what is expected, and the pot is full
    MINIMUM = "minimum"  # B: everyone gets the minimum and the same share of the way to expected
    NOT_FEASIBLE = "not_feasible"  # C: the minimums don't fit; the grants are what each gets if the user goes on anyway


class PlanAmounts(Model):
    """How a unit's budget is divided when it splits. Money and turns."""

    own: BudgetBundle = Field(description="Kept for the unit's own remaining work")
    pot: BudgetBundle = Field(description="Kept once for whichever of its units runs over")
    unallocated: BudgetBundle = Field(description="Free to hand on")
    cases: dict[str, Case] = Field(description="By dimension: cost_usd, turns")
    short: BudgetBundle = Field(description="Missing for everyone's expected amount and a full pot")
    short_minimum: BudgetBundle = Field(description="Missing for everyone's minimum: more than 0 only when not feasible")


class DesignUnit(Model):
    key: str = Field(description="The child's key in the structure")
    grant: BudgetBundle
    reason: str = Field(default="", description="Why the grant isn't the expected amount; empty when it is")


class DesignPlan(PlanAmounts):
    """What the design comes to with the budget as it is: what budget_planned will say when it is approved unchanged."""

    units: list[DesignUnit] = Field(default_factory=list, description="Empty when one unit does it all")


class DesignProposed(EventBase):
    """The full intake design awaiting the user's approval: S4 analysis + root S3's first structure."""

    type: Literal["design_proposed"] = "design_proposed"
    analysis: S4Analysis
    contract: Contract = Field(
        description="The root contract proposed by root S3 (incl. run report and manifest requirements). "
        "On approval the engine emits ContractSigned(u-root) with it."
    )
    structure: SplitProposal | None = Field(
        default=None,
        description="Root S3's first structure. None = the root stays a leaf unit and does the work itself. "
        "On approval the engine applies the split only when this is set.",
    )
    plan: DesignPlan | None = Field(default=None, description="None in old logs, and when nothing was estimated for a "
                                    "job one unit does alone")
    warnings: list[DesignWarning] = Field(default_factory=list,
                                          description="Feasibility warnings on the user's structure, with quick fixes")


class DesignDecided(EventBase):
    type: Literal["design_decided"] = "design_decided"
    approved: bool
    edit_notes: str = Field(default="", description="When the user chose 'edit and redesign'")
    structure: StructureEdit | None = Field(
        default=None,
        description="Set on approval when the user changed the structure. split=False: the root does the work and "
        "starts at once. split=True: root S3 writes the contracts (StructureWritten), then the split is applied.",
    )
    budget: BudgetBundle | None = Field(default=None, description="The new project total after 'raise the budget'")
    sutra_decides: bool = Field(default=False, description="A redesign where S3 is not bound by the user's structure")


class StructureWritten(EventBase):
    """Root S3's contracts for the user's edited structure (decision 10). The engine signs the root contract
    (this one, or the design's when None) and applies the split. No second approval."""

    type: Literal["structure_written"] = "structure_written"
    structure: SplitProposal
    contract: Contract | None = None


# ---------------------------------------------------------------- organisation
class UnitCreated(EventBase):
    type: Literal["unit_created"] = "unit_created"
    parent_id: str | None
    depth: int
    title: str
    path: str
    policy: Policy


class ChildIdentityWritten(EventBase):
    """The parent's S5 wrote a child's identity (Q11). unit_id is the child.

    The engine replaces the child's provisional policy with this one after re-checking
    `policy.narrows(parent policy)`, and gates the child's first leaf turn on this event."""

    type: Literal["child_identity_written"] = "child_identity_written"
    policy: Policy
    written_by: str = Field(description="The parent unit whose S5 wrote it")


class UnitKindChanged(EventBase):
    """A leaf became a viable system after an approved split (Q10)."""

    type: Literal["unit_kind_changed"] = "unit_kind_changed"
    kind: UnitKind


class ContractSigned(EventBase):
    type: Literal["contract_signed"] = "contract_signed"
    contract: Contract


class ContractReviewRequested(EventBase):
    """The parent's S3 is asked to review a child's contract (unit_id = the child)."""

    type: Literal["contract_review_requested"] = "contract_review_requested"
    parent_unit_id: str
    criterion_id: str = ""
    trigger: Literal["repeated_failure", "leaf_blocked", "continues_exhausted", "empty_note"]
    reason: str


class ContractReviewed(EventBase):
    """The parent's S3 decision on a review (unit_id = the child). `revise` is followed by ContractSigned events."""

    type: Literal["contract_reviewed"] = "contract_reviewed"
    parent_unit_id: str
    request_seq: int
    decision: Literal["revise", "guide", "escalate"]
    notes: str = ""


class UnitHeld(EventBase):
    """A unit waits on a human: it can't go on, and an empty "continue" changed nothing (unit_id = the unit).
    Raised once per hold; never again without a UnitReleased in between."""

    type: Literal["unit_held"] = "unit_held"
    reason: str = Field(description="What it is blocked on, user-facing (the unit's own words)")
    needs: Literal["note_or_stop"] = "note_or_stop"


class UnitReleased(EventBase):
    """The hold ended (unit_id = the unit): the human sent a note or stopped it, or new work reached it."""

    type: Literal["unit_released"] = "unit_released"
    by: Literal["note", "stop", "new_work"]
    note: str = Field(default="", description="The human's note when by == 'note'")


class AnalysisRecorded(EventBase):
    type: Literal["analysis_recorded"] = "analysis_recorded"
    analysis: S4Analysis
    draft: ContractDraft | None = Field(default=None, description="At intake, when one worker fits: S4's draft of "
                                        "the root contract. Root S3 signs it without a call if it passes the checks")


class SplitProposed(EventBase):
    type: Literal["split_proposed"] = "split_proposed"
    proposal: SplitProposal
    mid_work: bool = False


class SplitWeighed(EventBase):
    """A split was compared with one worker after its plan was made (unit_id = the unit that would split)."""
    type: Literal["split_weighed"] = "split_weighed"
    weighing: SplitWeighing
    limit: Limit | None = Field(default=None, description="The limit the split answers: the plan's own, or else S4's")
    decided_by: str


class LimitFacts(Model):
    """What the log says about a worker when it reports a limit. Counted by Sutra, never by the worker."""
    context_used: int = 0  # tokens, the most in one call so far
    context_window: int = 0
    turns: int = 0
    spent: BudgetBundle = Field(default_factory=BudgetBundle.zero)
    expected: BudgetBundle | None = None
    failed_checks: int = 0  # in a row
    same_failure: list[str] = Field(default_factory=list)  # criteria that failed in the last two checks both
    files: int = 0  # in the unit's output
    refused_before: int = 0  # reports of the same kind that led to go_on


class LimitReported(EventBase):
    """A worker says what stops it, not what structure it wants. It waits until its parent decides (the root: itself)."""
    type: Literal["limit_reported"] = "limit_reported"
    report_id: str
    limit: Limit
    done: str
    left: str
    tried: str = Field(default="", description="What the worker already tried against it")
    facts: LimitFacts = Field(default_factory=LimitFacts)


class LimitDecided(EventBase):
    """What is done about a reported limit (unit_id = the worker)."""
    type: Literal["limit_decided"] = "limit_decided"
    report_id: str
    remedy: Remedy
    reason: str
    guidance: str = ""  # for guide and fresh_worker: what the worker reads
    decided_by: str = Field(description="The unit whose S3 decided, or \"sutra\" when code did")


class BudgetRequested(EventBase):
    """A worker asks its parent for more budget without splitting: the job is fine for one agent, the budget too small.
    The worker waits until it is decided."""
    type: Literal["budget_requested"] = "budget_requested"
    request_id: str
    amount: BudgetBundle = Field(description="What it takes to finish beyond what the unit has: worked out by Sutra")
    reason: str
    done: str = ""  # this and the fields below: empty in old logs, and when Sutra asks for a unit
    left: str = ""
    if_refused: str = Field(default="", description="What happens to the work without it")
    estimate: ResourceEstimate | None = Field(default=None, description="The whole job as the unit sees it now")
    least: BudgetBundle | None = Field(default=None, description="Less than this doesn't help")


class BudgetRequestDecided(EventBase):
    """The parent's S3 on a budget request (unit_id: the worker that asked). `granted` is moved to the worker from its
    parent, and on up the parent links for what the parent lacks; None: refused."""
    type: Literal["budget_request_decided"] = "budget_request_decided"
    request_id: str
    granted: BudgetBundle | None = None
    reason: str
    decided_by: str = Field(description="The unit whose S3 decided; \"user\" when nobody above could pay and the user answered")


class SplitDecided(EventBase):
    type: Literal["split_decided"] = "split_decided"
    verdict: RubricVerdict
    decided_by: str = Field(description="The parent unit whose S3 judged it")


class UnitStateChanged(EventBase):
    type: Literal["unit_state_changed"] = "unit_state_changed"
    state: UnitState
    reason: str = ""


class CheckRecorded(EventBase):
    type: Literal["check_recorded"] = "check_recorded"
    level: CheckLevel
    passed: bool


# ---------------------------------------------------------------- coordination (S2)
class InterfaceRegistered(EventBase):
    type: Literal["interface_registered"] = "interface_registered"
    interface: InterfaceSpec


class InterfacePublished(EventBase):
    type: Literal["interface_published"] = "interface_published"
    interface_id: str
    path: str
    valid: bool
    problems: list[str] = Field(default_factory=list)
    digest: str = Field(default="", description="Hash of the published file, so an unchanged re-publish is seen as one")


class UnitBlocked(EventBase):
    type: Literal["unit_blocked"] = "unit_blocked"
    waiting_for: list[str] = Field(description="Interface ids not yet published")


class UnitUnblocked(EventBase):
    type: Literal["unit_unblocked"] = "unit_unblocked"


class BoardDecisionPosted(EventBase):
    type: Literal["board_decision_posted"] = "board_decision_posted"
    decision: BoardDecision
    board_of: str = Field(description="The unit whose S2 owns this board")


class S2MessagePosted(EventBase):
    type: Literal["s2_message_posted"] = "s2_message_posted"
    topic: str
    text: str
    delivered_to: list[str] = Field(default_factory=list)


class ConflictRaised(EventBase):
    type: Literal["conflict_raised"] = "conflict_raised"
    conflict: Conflict
    detected_by: Literal["agent", "auto_check"]


class ConflictResolved(EventBase):
    type: Literal["conflict_resolved"] = "conflict_resolved"
    conflict_id: str
    resolution: str
    escalated_to_s3: bool = False
    replaces: list[str] = Field(
        default_factory=list, description="Board decision ids no longer in force; projections drop them"
    )


# ---------------------------------------------------------------- work and audit
class ProgressReported(EventBase):
    type: Literal["progress_reported"] = "progress_reported"
    text: str


class DeliverableSubmitted(EventBase):
    type: Literal["deliverable_submitted"] = "deliverable_submitted"
    summary: str
    paths: list[str] = Field(default_factory=list)


class AuditCompleted(EventBase):
    type: Literal["audit_completed"] = "audit_completed"
    result: AuditResult
    fingerprint: str = Field(default="", description="Hash of what was audited: files, criteria and the units below")
    repeated: bool = Field(default=False, description="No new audit: the last failure, repeated for identical work")


class ReworkRouted(EventBase):
    """A rejection travelling one level down (Q32)."""

    type: Literal["rework_routed"] = "rework_routed"
    from_unit_id: str
    to_unit_id: str
    reason: str
    fix_here: str = Field(default="", description="What the sending unit must fix itself when it assembles again")
    agreed: str = Field(default="", description="What the sending unit decided for all its parts; it stands above what its plan settled")


class IntegrationCompleted(EventBase):
    type: Literal["integration_completed"] = "integration_completed"
    summary: str
    copies: list[CopyStep] = Field(default_factory=list, description="The copy list Sutra carried out")
    copied: dict[str, str] = Field(default_factory=dict, description="Each file Sutra put in output/, and its hash")


# ---------------------------------------------------------------- budget (Q9, Q24, Q31)
class BudgetAllocated(EventBase):
    type: Literal["budget_allocated"] = "budget_allocated"
    from_unit_id: str | None = Field(description="None for the project's top-level budget")
    amount: BudgetBundle
    reserve: BudgetBundle


class EstimateRecorded(EventBase):
    """What a unit's work needs, by whoever plans it (unit_id = the estimated unit). The latest one counts."""

    type: Literal["estimate_recorded"] = "estimate_recorded"
    estimate: ResourceEstimate
    own_work: bool = Field(default=False, description="The unit has split: this is what it still has to do itself from then on")
    by_unit_id: str
    by_role: Role
    reason: str
    revises: int | None = Field(default=None, description="seq of the unit's estimate this one replaces")


class PlannedUnit(Model):
    unit_id: str
    estimate: ResourceEstimate | None = Field(default=None, description="None: it had none, so it got an even share")
    grant: BudgetBundle
    reason: str = Field(default="", description="Why the grant isn't the expected amount; empty when it is")


class BudgetPlanned(PlanAmounts, EventBase):
    """Who gets what when a unit splits or gets another unit (unit_id = the unit that splits). Its `BudgetAllocated`
    events follow. Amounts are money and turns."""

    type: Literal["budget_planned"] = "budget_planned"
    units: list[PlannedUnit] = Field(description="The new units")


class ShortageAccepted(EventBase):
    """Somebody chose to go on with a plan that isn't feasible (unit_id = the unit that splits, or does the job alone).
    Its own decision, not an approval of the plan; the budget's hard limit still holds."""

    type: Literal["shortage_accepted"] = "shortage_accepted"
    by: Literal["user"] = "user"
    plan_seq: int = Field(description="seq of the event with the plan: design_proposed, structure_written, split_decided "
                          "or change_routed")
    cases: dict[str, Case]
    short: BudgetBundle = Field(description="As in budget_planned")
    short_minimum: BudgetBundle = Field(description="As in budget_planned")


def last_estimate(history, unit_id: str) -> int | None:
    """The seq of the unit's estimate in force."""
    return next((e.seq for e in reversed(history) if isinstance(e, EstimateRecorded) and e.unit_id == unit_id), None)


class BudgetConsumed(EventBase):
    type: Literal["budget_consumed"] = "budget_consumed"
    role: Role
    amount: BudgetBundle


class BudgetReturned(EventBase):
    type: Literal["budget_returned"] = "budget_returned"
    to_unit_id: str
    amount: BudgetBundle


class ReserveDrawn(EventBase):
    type: Literal["reserve_drawn"] = "reserve_drawn"
    from_unit_id: str
    amount: BudgetBundle
    reason: str


class BudgetToppedUp(EventBase):
    """Budget added to the root: a change request's own budget (Q59), or the human granting the root more turns or
    seconds when it runs low on them but not on cost (Q-E12; change_request_id is then None)."""

    type: Literal["budget_topped_up"] = "budget_topped_up"
    amount: BudgetBundle
    change_request_id: str | None = None
    reason: str = Field(default="", description="Why, when not a change request (e.g. 'root low on turns: granted')")


# ---------------------------------------------------------------- signals and approvals
class AlgedonicTrigger(StrEnum):
    LOW_BUDGET = "low_budget"
    POLICY_VIOLATION = "policy_violation"
    REPEATED_AUDIT_FAILURE = "repeated_audit_failure"
    S3_S4_DEADLOCK = "s3_s4_deadlock"
    LIMIT_EXCEEDED = "limit_exceeded"  # depth cap or root budget


class AlgedonicSignalRaised(EventBase):
    type: Literal["algedonic_signal_raised"] = "algedonic_signal_raised"
    signal_id: str
    trigger: AlgedonicTrigger
    detail: str


class ApprovalKind(StrEnum):
    DESIGN = "design"
    PERMISSION = "permission"
    ESCALATION = "escalation"
    SIGNAL = "signal"
    CHANGE_REQUEST = "change_request"


class ApprovalScope(StrEnum):
    """For permissions (Q33)."""

    ONCE = "once"
    UNIT = "unit"
    RUN = "run"


class ApprovalRequested(EventBase):
    type: Literal["approval_requested"] = "approval_requested"
    approval_id: str
    kind: ApprovalKind
    title: str
    detail: str
    tool_name: str | None = None
    tool_input: dict | None = None
    options: list[str] = Field(default_factory=list)
    change_request_id: str | None = Field(default=None, description="Set for kind=change_request")
    signal_id: str | None = Field(default=None, description="Set for kind=signal")


class ApprovalResolved(EventBase):
    type: Literal["approval_resolved"] = "approval_resolved"
    approval_id: str
    approved: bool
    scope: ApprovalScope | None = None
    choice: str = ""
    note: str = ""


class PolicyViolationBlocked(EventBase):
    """The sandbox hook blocked an action outside the workspace (Q22)."""

    type: Literal["policy_violation_blocked"] = "policy_violation_blocked"
    tool_name: str
    detail: str


# ---------------------------------------------------------------- agent calls (runner)
class AgentCallStarted(EventBase):
    type: Literal["agent_call_started"] = "agent_call_started"
    call_id: str
    role: Role
    session_id: str
    model: str
    purpose: str
    parent_call_id: str = Field(default="", description="The call whose job this call does a part of, or joins")
    part: str = Field(default="", description="The part's title; empty on the call that joins the parts")
    handles: list[int] = Field(default_factory=list, description="The routed changes and limit decisions (their seq) this turn takes up")
    acting_unit_id: str | None = Field(
        default=None, description="The unit whose function ran the call: a worker "
        "has no S2-S5 of its own, so an S2, S3, S3*, S4 or S5 call on a worker is its parent's. None (logs from before "
        "the field): the same as unit_id")
    about_unit_id: str | None = Field(
        default=None, description="The unit the call is about when that isn't unit_id: a parent's call about one of "
        "its units (a child identity, a contract review, a split judgement). None: unit_id")


class RoleSplit(EventBase):
    """A role found one decision too much for one go and split it. Its parts are the calls with this parent_call_id."""

    type: Literal["role_split"] = "role_split"
    call_id: str = Field(description="The call that answered with the split")
    role: Role
    purpose: str
    split: JobSplit


class AgentCallFinished(EventBase):
    type: Literal["agent_call_finished"] = "agent_call_finished"
    call_id: str
    role: Role
    ok: bool
    cost_usd: float
    turns: int
    duration_ms: int
    error: str = ""
    session_total_usd: float | None = Field(
        default=None, description="The CLI session's running total after this call (None: not known, or before v0.2)")
    context_tokens: int | None = Field(default=None, description="The most this call held in its context at once")
    context_window: int | None = Field(default=None, description="How much its model can hold")


class DriverFailed(EventBase):
    """A role driver raised while handling an event, after the engine's retries. Nothing is running for
    this (unit, role) until the user retries via POST /api/projects/{id}/units/{uid}/retry."""

    type: Literal["driver_failed"] = "driver_failed"
    role: Role
    trigger_seq: int = Field(description="Seq of the event the driver was handling")
    error: str
    retryable: bool = True


class DriverRetried(EventBase):
    type: Literal["driver_retried"] = "driver_retried"
    role: Role
    failure_seq: int = Field(description="Seq of the DriverFailed being retried")


class RateLimitPaused(EventBase):
    type: Literal["rate_limit_paused"] = "rate_limit_paused"
    resume_at: datetime | None
    detail: str


class RateLimitResumed(EventBase):
    type: Literal["rate_limit_resumed"] = "rate_limit_resumed"


# ---------------------------------------------------------------- follow-ups (Q57-Q64)
class FollowUpReceived(EventBase):
    type: Literal["follow_up_received"] = "follow_up_received"
    follow_up_id: str
    text: str
    budget: BudgetBundle | None = None  # the top-up sent with it (Q59); used if it becomes an approved change request


class FollowUpClassified(EventBase):
    type: Literal["follow_up_classified"] = "follow_up_classified"
    follow_up_id: str
    classification: FollowUpClassification
    overridden_by_user: bool = False


class QuestionAnswered(EventBase):
    type: Literal["question_answered"] = "question_answered"
    follow_up_id: str
    answer: str


class ChangeRequestQueued(EventBase):
    type: Literal["change_request_queued"] = "change_request_queued"
    change_request_id: str
    follow_up_id: str
    text: str
    position: int


class ChangeRequestEdited(EventBase):
    type: Literal["change_request_edited"] = "change_request_edited"
    change_request_id: str
    text: str


class ChangeRequestWithdrawn(EventBase):
    type: Literal["change_request_withdrawn"] = "change_request_withdrawn"
    change_request_id: str


class ChangeRequestStarted(EventBase):
    type: Literal["change_request_started"] = "change_request_started"
    change_request_id: str


class ChangeRouted(EventBase):
    type: Literal["change_routed"] = "change_routed"
    change_request_id: str
    route: ChangeRoute


class ChangeRequestCompleted(EventBase):
    type: Literal["change_request_completed"] = "change_request_completed"
    change_request_id: str


# ---------------------------------------------------------------- workspace and outputs
class WorkspaceSnapshotted(EventBase):
    type: Literal["workspace_snapshotted"] = "workspace_snapshotted"
    commit: str
    label: str


class WorkspaceRolledBack(EventBase):
    type: Literal["workspace_rolled_back"] = "workspace_rolled_back"
    to_commit: str


class DeliverableManifestWritten(EventBase):
    type: Literal["deliverable_manifest_written"] = "deliverable_manifest_written"
    manifest: DeliverableManifest


class DeliverableRunStarted(EventBase):
    """The user clicked Run on a deliverable (Q52). Output lines stream as `run_output` frames, not events."""

    type: Literal["deliverable_run_started"] = "deliverable_run_started"
    run_id: str
    index: int
    command: str


class DeliverableRunFinished(EventBase):
    type: Literal["deliverable_run_finished"] = "deliverable_run_finished"
    run_id: str
    exit_code: int | None = Field(description="None if the user stopped it")
    log_path: str = Field(description="Full output, relative to the workspace (under .sutra/runs/)")


class FailureAnalysed(EventBase):
    type: Literal["failure_analysed"] = "failure_analysed"
    analysis: FailureAnalysis


class RunReportWritten(EventBase):
    type: Literal["run_report_written"] = "run_report_written"
    path: str
    unfinished: str = Field(default="", description="A run that ended early: the folder with what exists so far")


Event = Annotated[
    Union[
        ProjectCreated, ProjectStatusChanged, ProjectPaused, ProjectResumed, ProjectCancelled,
        IntakeQuestionsAsked, IntakeAnswered, AttachmentsAdded, IdentityProposed, DesignProposed, DesignDecided, StructureWritten,
        UnitCreated, ChildIdentityWritten, UnitKindChanged, ContractSigned, ContractReviewRequested, ContractReviewed, UnitHeld, UnitReleased, AnalysisRecorded, SplitProposed, SplitWeighed, SplitDecided,
        LimitReported, LimitDecided,
        BudgetRequested, BudgetRequestDecided,
        UnitStateChanged, CheckRecorded,
        InterfaceRegistered, InterfacePublished, UnitBlocked, UnitUnblocked, BoardDecisionPosted,
        S2MessagePosted, ConflictRaised, ConflictResolved,
        ProgressReported, DeliverableSubmitted, AuditCompleted, ReworkRouted, IntegrationCompleted,
        EstimateRecorded, BudgetPlanned, ShortageAccepted, BudgetAllocated, BudgetConsumed, BudgetReturned, ReserveDrawn, BudgetToppedUp,
        AlgedonicSignalRaised, ApprovalRequested, ApprovalResolved, PolicyViolationBlocked,
        AgentCallStarted, RoleSplit, AgentCallFinished, DriverFailed, DriverRetried, RateLimitPaused, RateLimitResumed,
        FollowUpReceived, FollowUpClassified, QuestionAnswered, ChangeRequestQueued,
        ChangeRequestEdited, ChangeRequestWithdrawn,
        ChangeRequestStarted, ChangeRouted, ChangeRequestCompleted,
        WorkspaceSnapshotted, WorkspaceRolledBack, DeliverableManifestWritten, DeliverableRunStarted,
        DeliverableRunFinished, FailureAnalysed,
        RunReportWritten,
    ],
    Field(discriminator="type"),
]

EventAdapter: TypeAdapter[Event] = TypeAdapter(Event)


def parse_event(data: dict | str | bytes) -> Event:
    """Parse one event from a dict or a JSON string."""
    if isinstance(data, (str, bytes)):
        return EventAdapter.validate_json(data)
    return EventAdapter.validate_python(data)


def dump_event(event: Event) -> str:
    return event.model_dump_json()


EVENT_CLASSES: tuple[type[EventBase], ...] = get_args(get_args(Event)[0])
EVENT_TYPES: list[str] = sorted(cls.model_fields["type"].default for cls in EVENT_CLASSES)
