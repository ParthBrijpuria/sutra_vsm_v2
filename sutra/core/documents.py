"""Documents exchanged between roles: identity, contracts, splits, audits, interfaces,
policy layers, follow-ups and the deliverable manifest.

Each LLM decision is produced through `--json-schema` (docs/cli-facts.md) using the
JSON schema of one of these models, so agents return these shapes directly.
"""

from __future__ import annotations

from enum import StrEnum

from pydantic import Field

from sutra.core.domain import BudgetBundle, Model, UnitId


# ---------------------------------------------------------------- identity (Q26)
class Tascoi(Model):
    transformation: str = Field(description="What is transformed into what")
    actors: list[str]
    suppliers: list[str]
    customers: list[str]
    owners: list[str]
    interveners: list[str]


class UserUnit(Model):
    """One unit as the user named it (intake redesign, decisions 7 and 9)."""

    title: str = Field(description="The unit's name as the user gave it (or a short name for the part they described)")
    goal: str = Field(default="", description="One line: what this unit does, if the user said")


class UserStructure(Model):
    """How the user said the work must be divided, extracted from the goal, the intake answers, the notes and the
    edit notes. Binding on S3 (decision 7). Empty (stated=false) when the user said nothing about it."""

    stated: bool = Field(default=False, description="True only if the user said how to divide the work")
    split: bool = Field(default=True, description="False when the user wants one unit to do it all itself")
    count: int = Field(default=0, description="How many units the user asked for at the top level, 0 if not said")
    units: list[UserUnit] = Field(default_factory=list, description="The top-level units the user named, in order")
    sub_splits: dict[str, list[UserUnit]] = Field(
        default_factory=dict, description="Deeper levels: a top-level unit's title -> the units it must split into")
    quote: str = Field(default="", description="The user's own words about the structure")


class IdentityStatement(Model):
    tascoi: Tascoi
    statement: str = Field(description="One paragraph: transforms X into Y for Z within limits W")
    summary: str = Field(default="", description="One short sentence (at most 20 words) a person reads first")
    user_structure: UserStructure | None = Field(
        default=None, description="How the user said to divide the work, if they did (binding on S3)")


class IntakeQuestion(Model):
    question: str = Field(description="One short sentence, at most 25 words")
    why: str = Field(description="One sentence: why the answer changes the design")
    options: list[str] = Field(default_factory=list, max_length=4,
                               description="0-4 short choices, at most 8 words each")
    default: str = Field(default="", description="What Sutra assumes if the user skips: one of the options, or a "
                         "short assumption")


class IntakeQuestions(Model):
    """Root S5's clarifying questions (0-5, Q55)."""

    questions: list[IntakeQuestion] = Field(max_length=5)


# ---------------------------------------------------------------- S4 analysis
class ComplexityDriver(StrEnum):
    TECHNOLOGY = "technology"
    GEOGRAPHY = "geography"
    MARKET = "market"
    TIME = "time"


class Activity(Model):
    name: str
    description: str


class S4Analysis(Model):
    """Activities and complexity drivers (VIPLAN step 2) or impact of a change request."""

    activities: list[Activity]
    drivers: list[ComplexityDriver]
    notes: str = ""
    affected_unit_ids: list[UnitId] = Field(
        default_factory=list, description="For change requests: units whose work the change touches"
    )


# ---------------------------------------------------------------- policy (Q11)
class PolicyLayerKind(StrEnum):
    ORGANISATION = "organisation"
    GOAL_BRIEF = "goal_brief"
    CHILD_IDENTITY = "child_identity"


class Policy(Model):
    """A policy layer. A child's policy may only narrow its parent's (see `narrows`)."""

    kind: PolicyLayerKind
    rules: list[str] = Field(default_factory=list, description="Free-text rules to follow")
    forbidden: list[str] = Field(default_factory=list, description="Things that must not be done")
    allowed_connectors: list[str] = Field(
        default_factory=list, description="MCP server names leaf units may use (docs/cli-facts.md)"
    )
    outbound_requires_approval: bool = True
    scope: str = ""

    def narrows(self, parent: Policy) -> bool:
        """True if this policy grants nothing the parent doesn't.

        Structural check only: connectors must be a subset, every parent prohibition must
        be kept, and outbound approval can't be switched off if the parent requires it.
        Semantic narrowing of free-text rules is checked by S5 when it writes the child identity.
        """
        if not set(self.allowed_connectors) <= set(parent.allowed_connectors):
            return False
        if not set(parent.forbidden) <= set(self.forbidden):
            return False
        if parent.outbound_requires_approval and not self.outbound_requires_approval:
            return False
        return True


# ---------------------------------------------------------------- contracts (Q7, Q8)
class AcceptanceCriterion(Model):
    id: str
    title: str = Field(default="", description="What a person reads first: at most 12 words")
    description: str
    check: str = Field(
        default="",
        description="How S3* can check it with tools (a command, a file to inspect, a source to fetch). "
        "Empty means an LLM judgement.",
    )


class InterfaceSpec(Model):
    """An artifact one operational unit provides through S2 (Q37a). Consumers never see the provider."""

    id: str
    name: str
    description: str
    path: str = Field(
        description="Where it will be published, relative to the workspace: <parent unit folder>/_interfaces/<id>/<file>. "
        "Never inside the provider's folder (ADR 0002)."
    )
    shape: dict = Field(default_factory=dict, description="Optional JSON schema the artifact must satisfy")
    provider: str = Field(description="Unit id (or a ProposedChild key inside a proposal)")
    consumers: list[str] = Field(default_factory=list, description="Unit ids (or ProposedChild keys inside a proposal)")


class Contract(Model):
    """Agreement between a parent's S3 and a child unit (Q8, Q41)."""

    id: str
    unit_id: UnitId
    goal: str
    acceptance: list[AcceptanceCriterion]
    budget: BudgetBundle
    provides: list[str] = Field(default_factory=list, description="InterfaceSpec ids this unit must publish")
    consumes: list[str] = Field(default_factory=list, description="InterfaceSpec ids delivered to this unit")
    inputs: list[str] = Field(default_factory=list, description="Files the user attached that this unit works from "
                              "(workspace paths under inputs/), as its parent's S3 assigned them")
    notes: str = ""


# ---------------------------------------------------------------- splits (Q8, Q25)
class ProposedChild(Model):
    key: str = Field(default="", description="Proposal-local id (required whenever the proposal declares interfaces), e.g. 'backend'. In a proposal, InterfaceSpec.provider/consumers "
                     "hold these keys; the engine rewrites them to unit ids when the split is applied.")
    title: str
    goal: str
    acceptance: list[AcceptanceCriterion]
    budget: BudgetBundle
    provides: list[str] = Field(default_factory=list)
    consumes: list[str] = Field(default_factory=list)
    inputs: list[str] = Field(default_factory=list, description="Workspace paths (under inputs/) of the attached files "
                              "this child needs; copied into its contract")


class SplitProposal(Model):
    """A unit's request to unfold into child units, judged by its parent's S3.

    The root's first structure (Q26) is also expressed as a SplitProposal made by root S3.
    """

    unit_id: UnitId
    reason: str
    driver: ComplexityDriver
    children: list[ProposedChild] = Field(min_length=2)
    interfaces: list[InterfaceSpec] = Field(default_factory=list)
    keep_completed_work: str = Field(default="", description="For mid-work splits: what is already done")


class RubricFactor(StrEnum):
    COMPLEXITY = "complexity"
    INDEPENDENCE = "independence"
    ENVIRONMENT_DIFFERENCE = "environment_difference"
    DECISION_FREQUENCY = "decision_frequency"
    SPECIALISATION = "specialisation"
    PARALLELISM = "parallelism"
    COORDINATION_OVERHEAD = "coordination_overhead"
    BUDGET_FIT = "budget_fit"


class Verdict(StrEnum):
    APPROVE = "approve"
    REJECT = "reject"
    COUNTER = "counter"


class FactorScore(Model):
    factor: RubricFactor
    score: int = Field(ge=1, le=5, description="5 strongly favours splitting")
    note: str


class RubricVerdict(Model):
    """S3's judgement of a split proposal (Q25). Logged in full for future learning."""

    scores: list[FactorScore]
    verdict: Verdict
    reason: str
    counter: SplitProposal | None = Field(default=None, description="Required when verdict is counter")


# ---------------------------------------------------------------- coordination (Q37)
class BoardDecision(Model):
    id: str
    text: str
    tag: str = Field(default="decision", description="'decision' posts get the automatic conflict check")
    posted_by: UnitId = Field(description="Kept for S2 and the UI; never shown to sibling units")


class Conflict(Model):
    id: str
    description: str
    unit_ids: list[UnitId]
    proposed_fix: str = ""
    needs_contract_change: bool = False


# ---------------------------------------------------------------- audit (Q7, Q28, Q32)
class CriterionResult(Model):
    criterion_id: str
    passed: bool
    evidence: str


class AuditResult(Model):
    unit_id: UnitId
    level: str = Field(description="'unit' (own S3*) or 'parent' (parent's S3*) or 'root'")
    passed: bool
    results: list[CriterionResult]
    summary: str
    headline: str = Field(default="", description="Set by Sutra: '✓ 6/6' or '✗ failed: <criterion title>'")
    rework_for: list[UnitId] = Field(
        default_factory=list, description="On failure at a parent level: which direct children own the problem"
    )


# ---------------------------------------------------------------- follow-ups (Q57, Q58, Q62)
class FollowUpKind(StrEnum):
    QUESTION = "question"
    CHANGE_REQUEST = "change_request"


class FollowUpClassification(Model):
    kind: FollowUpKind
    reason: str
    identity_change: bool = Field(default=False, description="True if the change alters what the product is")


class ChangeRoute(Model):
    """One routing step of a change request (Q64): to an existing child or a new one."""

    at_unit_id: UnitId
    to_existing_child: UnitId | None = None
    new_child: ProposedChild | None = None
    reason: str


# ---------------------------------------------------------------- deliverables (Q45, Q50-52)
class DeliverableType(StrEnum):
    WEB_APP = "web_app"
    STATIC_SITE = "static_site"
    SCRIPT = "script"
    DOCUMENT = "document"
    DATA = "data"
    OTHER = "other"


class DeliverableItem(Model):
    name: str
    type: DeliverableType
    entry_point: str = Field(description="Path relative to the root unit's folder, starting with output/ (after publish, the same path resolves relative to the workspace)")
    run_command: str = ""
    setup_steps: list[str] = Field(default_factory=list)
    serve_command: str = Field(default="", description="For web apps: how to start it locally")
    description: str = ""


class DeliverableManifest(Model):
    """Written by the root to output/deliverable.json and audited by root S3*."""

    items: list[DeliverableItem]
    summary: str


# ---------------------------------------------------------------- failure (Q63)
class SuggestedFix(Model):
    title: str
    change_request: str = Field(description="The change request text the user can send as-is")


class FailureAnalysis(Model):
    failed_unit_ids: list[UnitId]
    cause: str = Field(description="One short sentence (about 20 words at most) a person reads first")
    details: str = Field(default="", description="Optional: a few Markdown bullets with what the log shows")
    completed_unit_ids: list[UnitId]
    suggestions: list[SuggestedFix]


# ---------------------------------------------------------------- design approval (docs/intake-redesign.md)
class UnitEdit(Model):
    title: str
    goal: str = Field(default="", description="The unit's one-line goal")


class StructureEdit(Model):
    """The user's edited structure at the design approval (decision 8)."""

    split: bool = Field(description="False: the root does the work itself")
    units: list[UnitEdit] = Field(default_factory=list, description="The child units when split is true")


class QuickFixKind(StrEnum):
    RAISE_BUDGET = "raise_budget"
    USE_UNITS = "use_units"
    SUTRA_DECIDES = "sutra_decides"


class QuickFix(Model):
    kind: QuickFixKind
    label: str = Field(description="Short, e.g. 'Raise the budget to $8'")
    budget: BudgetBundle | None = Field(default=None, description="raise_budget: the new project total")
    units: int | None = Field(default=None, description="use_units: how many units")


class DesignWarning(Model):
    """A user structure that can't be done as stated (decision 11), with its quick fixes."""

    code: str = Field(description="too_few_units | too_deep | budget_per_unit | scaled")
    text: str
    fixes: list[QuickFix] = Field(default_factory=list)


# ---------------------------------------------------------------- attachments (docs/attachments.md)
class AttachmentKind(StrEnum):
    IMAGE = "image"
    PDF = "pdf"
    TEXT = "text"
    OFFICE = "office"


class AttachedFile(Model):
    """A file the user attached to a message, copied into the workspace's inputs/ (read-only to units)."""

    path: str = Field(description="Relative to the workspace, e.g. inputs/2026-12-18-101500/mockup.png")
    name: str
    kind: AttachmentKind
    converted: list[str] = Field(default_factory=list, description="Office files: the readable conversions' paths")
    annotated_of: str | None = Field(default=None, description="An annotated image: the original's path")
    note: str = Field(default="", description="A conversion problem; the original is still attached")


class MessageAttachments(Model):
    message_ref: str = Field(description="goal | intake | follow-up:<id> | approval:<id>")
    files: list[AttachedFile]
