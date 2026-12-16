/* Generated from sutra.core by scripts/gen_ui_types.py. Do not edit. */

export type Event =
  | ProjectCreated
  | ProjectStatusChanged
  | ProjectPaused
  | ProjectResumed
  | ProjectCancelled
  | IntakeQuestionsAsked
  | IntakeAnswered
  | IdentityProposed
  | DesignProposed
  | DesignDecided
  | UnitCreated
  | ChildIdentityWritten
  | UnitKindChanged
  | ContractSigned
  | ContractReviewRequested
  | ContractReviewed
  | UnitHeld
  | UnitReleased
  | AnalysisRecorded
  | SplitProposed
  | SplitDecided
  | UnitStateChanged
  | CheckRecorded
  | InterfaceRegistered
  | InterfacePublished
  | UnitBlocked
  | UnitUnblocked
  | BoardDecisionPosted
  | S2MessagePosted
  | ConflictRaised
  | ConflictResolved
  | ProgressReported
  | DeliverableSubmitted
  | AuditCompleted
  | ReworkRouted
  | IntegrationCompleted
  | BudgetAllocated
  | BudgetConsumed
  | BudgetReturned
  | ReserveDrawn
  | BudgetToppedUp
  | AlgedonicSignalRaised
  | ApprovalRequested
  | ApprovalResolved
  | PolicyViolationBlocked
  | AgentCallStarted
  | AgentCallFinished
  | DriverFailed
  | DriverRetried
  | RateLimitPaused
  | RateLimitResumed
  | FollowUpReceived
  | FollowUpClassified
  | QuestionAnswered
  | ChangeRequestQueued
  | ChangeRequestEdited
  | ChangeRequestWithdrawn
  | ChangeRequestStarted
  | ChangeRouted
  | ChangeRequestCompleted
  | WorkspaceSnapshotted
  | WorkspaceRolledBack
  | DeliverableManifestWritten
  | DeliverableRunStarted
  | DeliverableRunFinished
  | FailureAnalysed
  | RunReportWritten;
/**
 * Assigned by the event store on append
 */
export type Seq = number;
export type Ts = string;
export type ProjectId = string;
export type UnitId = string | null;
export type Type = "project_created";
export type Name = string;
export type Goal = string;
export type Workspace = string;
export type CostUsd = number;
export type Turns = number;
/**
 * Wall-clock allowance in seconds
 */
export type Seconds = number;
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "PolicyLayerKind".
 */
export type PolicyLayerKind = "organisation" | "goal_brief" | "child_identity";
/**
 * Free-text rules to follow
 */
export type Rules = string[];
/**
 * Things that must not be done
 */
export type Forbidden = string[];
/**
 * MCP server names leaf units may use (docs/cli-facts.md)
 */
export type AllowedConnectors = string[];
export type OutboundRequiresApproval = boolean;
export type Scope = string;
/**
 * Assigned by the event store on append
 */
export type Seq1 = number;
export type Ts1 = string;
export type ProjectId1 = string;
export type UnitId1 = string | null;
export type Type1 = "project_status_changed";
/**
 * A project's status (Q56, Q61). There is no closed state in v1.
 *
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "ProjectStatus".
 */
export type ProjectStatus = "intake" | "running" | "ready" | "failed";
export type Reason = string;
/**
 * Assigned by the event store on append
 */
export type Seq2 = number;
export type Ts2 = string;
export type ProjectId2 = string;
export type UnitId2 = string | null;
export type Type2 = "project_paused";
/**
 * Assigned by the event store on append
 */
export type Seq3 = number;
export type Ts3 = string;
export type ProjectId3 = string;
export type UnitId3 = string | null;
export type Type3 = "project_resumed";
/**
 * Assigned by the event store on append
 */
export type Seq4 = number;
export type Ts4 = string;
export type ProjectId4 = string;
export type UnitId4 = string | null;
export type Type4 = "project_cancelled";
/**
 * Assigned by the event store on append
 */
export type Seq5 = number;
export type Ts5 = string;
export type ProjectId5 = string;
export type UnitId5 = string | null;
export type Type5 = "intake_questions_asked";
/**
 * @maxItems 5
 */
export type Questions =
  | []
  | [IntakeQuestion]
  | [IntakeQuestion, IntakeQuestion]
  | [IntakeQuestion, IntakeQuestion, IntakeQuestion]
  | [IntakeQuestion, IntakeQuestion, IntakeQuestion, IntakeQuestion]
  | [IntakeQuestion, IntakeQuestion, IntakeQuestion, IntakeQuestion, IntakeQuestion];
export type Question = string;
/**
 * Why the answer changes the design
 */
export type Why = string;
/**
 * Assigned by the event store on append
 */
export type Seq6 = number;
export type Ts6 = string;
export type ProjectId6 = string;
export type UnitId6 = string | null;
export type Type6 = "intake_answered";
export type Answers = string[];
/**
 * Assigned by the event store on append
 */
export type Seq7 = number;
export type Ts7 = string;
export type ProjectId7 = string;
export type UnitId7 = string | null;
export type Type7 = "identity_proposed";
/**
 * What is transformed into what
 */
export type Transformation = string;
export type Actors = string[];
export type Suppliers = string[];
export type Customers = string[];
export type Owners = string[];
export type Interveners = string[];
/**
 * One paragraph: transforms X into Y for Z within limits W
 */
export type Statement = string;
/**
 * Assigned by the event store on append
 */
export type Seq8 = number;
export type Ts8 = string;
export type ProjectId8 = string;
export type UnitId8 = string | null;
export type Type8 = "design_proposed";
export type Name1 = string;
export type Description = string;
export type Activities = Activity[];
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "ComplexityDriver".
 */
export type ComplexityDriver = "technology" | "geography" | "market" | "time";
export type Drivers = ComplexityDriver[];
export type Notes = string;
/**
 * For change requests: units whose work the change touches
 *
 * Items: Stable unit id, e.g. 'u-root' or 'u-3f2a'
 */
export type AffectedUnitIds = string[];
export type Id = string;
/**
 * Stable unit id, e.g. 'u-root' or 'u-3f2a'
 */
export type UnitId9 = string;
export type Goal1 = string;
export type Id1 = string;
export type Description1 = string;
/**
 * How S3* can check it with tools (a command, a file to inspect, a source to fetch). Empty means an LLM judgement.
 */
export type Check = string;
export type Acceptance = AcceptanceCriterion[];
/**
 * InterfaceSpec ids this unit must publish
 */
export type Provides = string[];
/**
 * InterfaceSpec ids delivered to this unit
 */
export type Consumes = string[];
export type Notes1 = string;
/**
 * Stable unit id, e.g. 'u-root' or 'u-3f2a'
 */
export type UnitId10 = string;
export type Reason1 = string;
/**
 * @minItems 2
 */
export type Children = [ProposedChild, ProposedChild, ...ProposedChild[]];
/**
 * Proposal-local id (required whenever the proposal declares interfaces), e.g. 'backend'. In a proposal, InterfaceSpec.provider/consumers hold these keys; the engine rewrites them to unit ids when the split is applied.
 */
export type Key = string;
export type Title = string;
export type Goal2 = string;
export type Acceptance1 = AcceptanceCriterion[];
export type Provides1 = string[];
export type Consumes1 = string[];
export type Id2 = string;
export type Name2 = string;
export type Description2 = string;
/**
 * Where it will be published, relative to the workspace: <parent unit folder>/_interfaces/<id>/<file>. Never inside the provider's folder (ADR 0002).
 */
export type Path = string;
/**
 * Unit id (or a ProposedChild key inside a proposal)
 */
export type Provider = string;
/**
 * Unit ids (or ProposedChild keys inside a proposal)
 */
export type Consumers = string[];
export type Interfaces = InterfaceSpec[];
/**
 * For mid-work splits: what is already done
 */
export type KeepCompletedWork = string;
/**
 * Assigned by the event store on append
 */
export type Seq9 = number;
export type Ts9 = string;
export type ProjectId9 = string;
export type UnitId11 = string | null;
export type Type9 = "design_decided";
export type Approved = boolean;
/**
 * When the user chose 'edit and redesign'
 */
export type EditNotes = string;
/**
 * Assigned by the event store on append
 */
export type Seq10 = number;
export type Ts10 = string;
export type ProjectId10 = string;
export type UnitId12 = string | null;
export type Type10 = "unit_created";
export type ParentId = string | null;
export type Depth = number;
export type Title1 = string;
export type Path1 = string;
/**
 * Assigned by the event store on append
 */
export type Seq11 = number;
export type Ts11 = string;
export type ProjectId11 = string;
export type UnitId13 = string | null;
export type Type11 = "child_identity_written";
/**
 * The parent unit whose S5 wrote it
 */
export type WrittenBy = string;
/**
 * Assigned by the event store on append
 */
export type Seq12 = number;
export type Ts12 = string;
export type ProjectId12 = string;
export type UnitId14 = string | null;
export type Type12 = "unit_kind_changed";
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "UnitKind".
 */
export type UnitKind = "leaf" | "viable";
/**
 * Assigned by the event store on append
 */
export type Seq13 = number;
export type Ts13 = string;
export type ProjectId13 = string;
export type UnitId15 = string | null;
export type Type13 = "contract_signed";
/**
 * Assigned by the event store on append
 */
export type Seq14 = number;
export type Ts14 = string;
export type ProjectId14 = string;
export type UnitId16 = string | null;
export type Type14 = "contract_review_requested";
export type ParentUnitId = string;
export type CriterionId = string;
export type Trigger = "repeated_failure" | "leaf_blocked" | "continues_exhausted" | "empty_note";
export type Reason2 = string;
/**
 * Assigned by the event store on append
 */
export type Seq15 = number;
export type Ts15 = string;
export type ProjectId15 = string;
export type UnitId17 = string | null;
export type Type15 = "contract_reviewed";
export type ParentUnitId1 = string;
export type RequestSeq = number;
export type Decision = "revise" | "guide" | "escalate";
export type Notes2 = string;
/**
 * Assigned by the event store on append
 */
export type Seq16 = number;
export type Ts16 = string;
export type ProjectId16 = string;
export type UnitId18 = string | null;
export type Type16 = "unit_held";
/**
 * What it is blocked on, user-facing (the unit's own words)
 */
export type Reason3 = string;
export type Needs = "note_or_stop";
/**
 * Assigned by the event store on append
 */
export type Seq17 = number;
export type Ts17 = string;
export type ProjectId17 = string;
export type UnitId19 = string | null;
export type Type17 = "unit_released";
export type By = "note" | "stop" | "new_work";
/**
 * The human's note when by == 'note'
 */
export type Note = string;
/**
 * Assigned by the event store on append
 */
export type Seq18 = number;
export type Ts18 = string;
export type ProjectId18 = string;
export type UnitId20 = string | null;
export type Type18 = "analysis_recorded";
/**
 * Assigned by the event store on append
 */
export type Seq19 = number;
export type Ts19 = string;
export type ProjectId19 = string;
export type UnitId21 = string | null;
export type Type19 = "split_proposed";
export type MidWork = boolean;
/**
 * Assigned by the event store on append
 */
export type Seq20 = number;
export type Ts20 = string;
export type ProjectId20 = string;
export type UnitId22 = string | null;
export type Type20 = "split_decided";
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "RubricFactor".
 */
export type RubricFactor =
  | "complexity"
  | "independence"
  | "environment_difference"
  | "decision_frequency"
  | "specialisation"
  | "parallelism"
  | "coordination_overhead"
  | "budget_fit";
/**
 * 5 strongly favours splitting
 */
export type Score = number;
export type Note1 = string;
export type Scores = FactorScore[];
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "Verdict".
 */
export type Verdict = "approve" | "reject" | "counter";
export type Reason4 = string;
/**
 * The parent unit whose S3 judged it
 */
export type DecidedBy = string;
/**
 * Assigned by the event store on append
 */
export type Seq21 = number;
export type Ts21 = string;
export type ProjectId21 = string;
export type UnitId23 = string | null;
export type Type21 = "unit_state_changed";
/**
 * A unit's work state (Q30). Done means FINAL.
 *
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "UnitState".
 */
export type UnitState = "working" | "delivered" | "accepted" | "final";
export type Reason5 = string;
/**
 * Assigned by the event store on append
 */
export type Seq22 = number;
export type Ts22 = string;
export type ProjectId22 = string;
export type UnitId24 = string | null;
export type Type22 = "check_recorded";
/**
 * Who has approved a unit's deliverable, shown as ticks in the UI (Q30).
 *
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "CheckLevel".
 */
export type CheckLevel = "unit" | "parent" | "root";
export type Passed = boolean;
/**
 * Assigned by the event store on append
 */
export type Seq23 = number;
export type Ts23 = string;
export type ProjectId23 = string;
export type UnitId25 = string | null;
export type Type23 = "interface_registered";
/**
 * Assigned by the event store on append
 */
export type Seq24 = number;
export type Ts24 = string;
export type ProjectId24 = string;
export type UnitId26 = string | null;
export type Type24 = "interface_published";
export type InterfaceId = string;
export type Path2 = string;
export type Valid = boolean;
export type Problems = string[];
/**
 * Assigned by the event store on append
 */
export type Seq25 = number;
export type Ts25 = string;
export type ProjectId25 = string;
export type UnitId27 = string | null;
export type Type25 = "unit_blocked";
/**
 * Interface ids not yet published
 */
export type WaitingFor = string[];
/**
 * Assigned by the event store on append
 */
export type Seq26 = number;
export type Ts26 = string;
export type ProjectId26 = string;
export type UnitId28 = string | null;
export type Type26 = "unit_unblocked";
/**
 * Assigned by the event store on append
 */
export type Seq27 = number;
export type Ts27 = string;
export type ProjectId27 = string;
export type UnitId29 = string | null;
export type Type27 = "board_decision_posted";
export type Id3 = string;
export type Text = string;
/**
 * 'decision' posts get the automatic conflict check
 */
export type Tag = string;
/**
 * Kept for S2 and the UI; never shown to sibling units
 */
export type PostedBy = string;
/**
 * The unit whose S2 owns this board
 */
export type BoardOf = string;
/**
 * Assigned by the event store on append
 */
export type Seq28 = number;
export type Ts28 = string;
export type ProjectId28 = string;
export type UnitId30 = string | null;
export type Type28 = "s2_message_posted";
export type Topic = string;
export type Text1 = string;
export type DeliveredTo = string[];
/**
 * Assigned by the event store on append
 */
export type Seq29 = number;
export type Ts29 = string;
export type ProjectId29 = string;
export type UnitId31 = string | null;
export type Type29 = "conflict_raised";
export type Id4 = string;
export type Description3 = string;
/**
 * Items: Stable unit id, e.g. 'u-root' or 'u-3f2a'
 */
export type UnitIds = string[];
export type ProposedFix = string;
export type NeedsContractChange = boolean;
export type DetectedBy = "agent" | "auto_check";
/**
 * Assigned by the event store on append
 */
export type Seq30 = number;
export type Ts30 = string;
export type ProjectId30 = string;
export type UnitId32 = string | null;
export type Type30 = "conflict_resolved";
export type ConflictId = string;
export type Resolution = string;
export type EscalatedToS3 = boolean;
/**
 * Board decision ids no longer in force; projections drop them
 */
export type Replaces = string[];
/**
 * Assigned by the event store on append
 */
export type Seq31 = number;
export type Ts31 = string;
export type ProjectId31 = string;
export type UnitId33 = string | null;
export type Type31 = "progress_reported";
export type Text2 = string;
/**
 * Assigned by the event store on append
 */
export type Seq32 = number;
export type Ts32 = string;
export type ProjectId32 = string;
export type UnitId34 = string | null;
export type Type32 = "deliverable_submitted";
export type Summary = string;
export type Paths = string[];
/**
 * Assigned by the event store on append
 */
export type Seq33 = number;
export type Ts33 = string;
export type ProjectId33 = string;
export type UnitId35 = string | null;
export type Type33 = "audit_completed";
/**
 * Stable unit id, e.g. 'u-root' or 'u-3f2a'
 */
export type UnitId36 = string;
/**
 * 'unit' (own S3*) or 'parent' (parent's S3*) or 'root'
 */
export type Level = string;
export type Passed1 = boolean;
export type CriterionId1 = string;
export type Passed2 = boolean;
export type Evidence = string;
export type Results = CriterionResult[];
export type Summary1 = string;
/**
 * On failure at a parent level: which direct children own the problem
 *
 * Items: Stable unit id, e.g. 'u-root' or 'u-3f2a'
 */
export type ReworkFor = string[];
/**
 * Assigned by the event store on append
 */
export type Seq34 = number;
export type Ts34 = string;
export type ProjectId34 = string;
export type UnitId37 = string | null;
export type Type34 = "rework_routed";
export type FromUnitId = string;
export type ToUnitId = string;
export type Reason6 = string;
/**
 * Assigned by the event store on append
 */
export type Seq35 = number;
export type Ts35 = string;
export type ProjectId35 = string;
export type UnitId38 = string | null;
export type Type35 = "integration_completed";
export type Summary2 = string;
/**
 * Assigned by the event store on append
 */
export type Seq36 = number;
export type Ts36 = string;
export type ProjectId36 = string;
export type UnitId39 = string | null;
export type Type36 = "budget_allocated";
/**
 * None for the project's top-level budget
 */
export type FromUnitId1 = string | null;
/**
 * Assigned by the event store on append
 */
export type Seq37 = number;
export type Ts37 = string;
export type ProjectId37 = string;
export type UnitId40 = string | null;
export type Type37 = "budget_consumed";
/**
 * The VSM roles that run as agent sessions. Each (unit, role) pair is one CLI session.
 *
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "Role".
 */
export type Role = "leaf" | "s2" | "s3" | "s3*" | "s4" | "s5";
/**
 * Assigned by the event store on append
 */
export type Seq38 = number;
export type Ts38 = string;
export type ProjectId38 = string;
export type UnitId41 = string | null;
export type Type38 = "budget_returned";
export type ToUnitId1 = string;
/**
 * Assigned by the event store on append
 */
export type Seq39 = number;
export type Ts39 = string;
export type ProjectId39 = string;
export type UnitId42 = string | null;
export type Type39 = "reserve_drawn";
export type FromUnitId2 = string;
export type Reason7 = string;
/**
 * Assigned by the event store on append
 */
export type Seq40 = number;
export type Ts40 = string;
export type ProjectId40 = string;
export type UnitId43 = string | null;
export type Type40 = "budget_topped_up";
export type ChangeRequestId = string | null;
/**
 * Why, when not a change request (e.g. 'root low on turns: granted')
 */
export type Reason8 = string;
/**
 * Assigned by the event store on append
 */
export type Seq41 = number;
export type Ts41 = string;
export type ProjectId41 = string;
export type UnitId44 = string | null;
export type Type41 = "algedonic_signal_raised";
export type SignalId = string;
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "AlgedonicTrigger".
 */
export type AlgedonicTrigger =
  "low_budget" | "policy_violation" | "repeated_audit_failure" | "s3_s4_deadlock" | "limit_exceeded";
export type Detail = string;
/**
 * Assigned by the event store on append
 */
export type Seq42 = number;
export type Ts42 = string;
export type ProjectId42 = string;
export type UnitId45 = string | null;
export type Type42 = "approval_requested";
export type ApprovalId = string;
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "ApprovalKind".
 */
export type ApprovalKind = "design" | "permission" | "escalation" | "signal" | "change_request";
export type Title2 = string;
export type Detail1 = string;
export type ToolName = string | null;
export type ToolInput = {
  [k: string]: unknown;
} | null;
export type Options = string[];
/**
 * Set for kind=change_request
 */
export type ChangeRequestId1 = string | null;
/**
 * Set for kind=signal
 */
export type SignalId1 = string | null;
/**
 * Assigned by the event store on append
 */
export type Seq43 = number;
export type Ts43 = string;
export type ProjectId43 = string;
export type UnitId46 = string | null;
export type Type43 = "approval_resolved";
export type ApprovalId1 = string;
export type Approved1 = boolean;
/**
 * For permissions (Q33).
 *
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "ApprovalScope".
 */
export type ApprovalScope = "once" | "unit" | "run";
export type Choice = string;
export type Note2 = string;
/**
 * Assigned by the event store on append
 */
export type Seq44 = number;
export type Ts44 = string;
export type ProjectId44 = string;
export type UnitId47 = string | null;
export type Type44 = "policy_violation_blocked";
export type ToolName1 = string;
export type Detail2 = string;
/**
 * Assigned by the event store on append
 */
export type Seq45 = number;
export type Ts45 = string;
export type ProjectId45 = string;
export type UnitId48 = string | null;
export type Type45 = "agent_call_started";
export type CallId = string;
export type SessionId = string;
export type Model = string;
export type Purpose = string;
/**
 * Assigned by the event store on append
 */
export type Seq46 = number;
export type Ts46 = string;
export type ProjectId46 = string;
export type UnitId49 = string | null;
export type Type46 = "agent_call_finished";
export type CallId1 = string;
export type Ok = boolean;
export type CostUsd1 = number;
export type Turns1 = number;
export type DurationMs = number;
export type Error = string;
/**
 * Assigned by the event store on append
 */
export type Seq47 = number;
export type Ts47 = string;
export type ProjectId47 = string;
export type UnitId50 = string | null;
export type Type47 = "driver_failed";
/**
 * Seq of the event the driver was handling
 */
export type TriggerSeq = number;
export type Error1 = string;
export type Retryable = boolean;
/**
 * Assigned by the event store on append
 */
export type Seq48 = number;
export type Ts48 = string;
export type ProjectId48 = string;
export type UnitId51 = string | null;
export type Type48 = "driver_retried";
/**
 * Seq of the DriverFailed being retried
 */
export type FailureSeq = number;
/**
 * Assigned by the event store on append
 */
export type Seq49 = number;
export type Ts49 = string;
export type ProjectId49 = string;
export type UnitId52 = string | null;
export type Type49 = "rate_limit_paused";
export type ResumeAt = string | null;
export type Detail3 = string;
/**
 * Assigned by the event store on append
 */
export type Seq50 = number;
export type Ts50 = string;
export type ProjectId50 = string;
export type UnitId53 = string | null;
export type Type50 = "rate_limit_resumed";
/**
 * Assigned by the event store on append
 */
export type Seq51 = number;
export type Ts51 = string;
export type ProjectId51 = string;
export type UnitId54 = string | null;
export type Type51 = "follow_up_received";
export type FollowUpId = string;
export type Text3 = string;
/**
 * Assigned by the event store on append
 */
export type Seq52 = number;
export type Ts52 = string;
export type ProjectId52 = string;
export type UnitId55 = string | null;
export type Type52 = "follow_up_classified";
export type FollowUpId1 = string;
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "FollowUpKind".
 */
export type FollowUpKind = "question" | "change_request";
export type Reason9 = string;
/**
 * True if the change alters what the product is
 */
export type IdentityChange = boolean;
export type OverriddenByUser = boolean;
/**
 * Assigned by the event store on append
 */
export type Seq53 = number;
export type Ts53 = string;
export type ProjectId53 = string;
export type UnitId56 = string | null;
export type Type53 = "question_answered";
export type FollowUpId2 = string;
export type Answer = string;
/**
 * Assigned by the event store on append
 */
export type Seq54 = number;
export type Ts54 = string;
export type ProjectId54 = string;
export type UnitId57 = string | null;
export type Type54 = "change_request_queued";
export type ChangeRequestId2 = string;
export type FollowUpId3 = string;
export type Text4 = string;
export type Position = number;
/**
 * Assigned by the event store on append
 */
export type Seq55 = number;
export type Ts55 = string;
export type ProjectId55 = string;
export type UnitId58 = string | null;
export type Type55 = "change_request_edited";
export type ChangeRequestId3 = string;
export type Text5 = string;
/**
 * Assigned by the event store on append
 */
export type Seq56 = number;
export type Ts56 = string;
export type ProjectId56 = string;
export type UnitId59 = string | null;
export type Type56 = "change_request_withdrawn";
export type ChangeRequestId4 = string;
/**
 * Assigned by the event store on append
 */
export type Seq57 = number;
export type Ts57 = string;
export type ProjectId57 = string;
export type UnitId60 = string | null;
export type Type57 = "change_request_started";
export type ChangeRequestId5 = string;
/**
 * Assigned by the event store on append
 */
export type Seq58 = number;
export type Ts58 = string;
export type ProjectId58 = string;
export type UnitId61 = string | null;
export type Type58 = "change_routed";
export type ChangeRequestId6 = string;
/**
 * Stable unit id, e.g. 'u-root' or 'u-3f2a'
 */
export type AtUnitId = string;
export type ToExistingChild = string | null;
export type Reason10 = string;
/**
 * Assigned by the event store on append
 */
export type Seq59 = number;
export type Ts59 = string;
export type ProjectId59 = string;
export type UnitId62 = string | null;
export type Type59 = "change_request_completed";
export type ChangeRequestId7 = string;
/**
 * Assigned by the event store on append
 */
export type Seq60 = number;
export type Ts60 = string;
export type ProjectId60 = string;
export type UnitId63 = string | null;
export type Type60 = "workspace_snapshotted";
export type Commit = string;
export type Label = string;
/**
 * Assigned by the event store on append
 */
export type Seq61 = number;
export type Ts61 = string;
export type ProjectId61 = string;
export type UnitId64 = string | null;
export type Type61 = "workspace_rolled_back";
export type ToCommit = string;
/**
 * Assigned by the event store on append
 */
export type Seq62 = number;
export type Ts62 = string;
export type ProjectId62 = string;
export type UnitId65 = string | null;
export type Type62 = "deliverable_manifest_written";
export type Name3 = string;
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "DeliverableType".
 */
export type DeliverableType = "web_app" | "static_site" | "script" | "document" | "data" | "other";
/**
 * Path relative to the root unit's folder, starting with output/ (after publish, the same path resolves relative to the workspace)
 */
export type EntryPoint = string;
export type RunCommand = string;
export type SetupSteps = string[];
/**
 * For web apps: how to start it locally
 */
export type ServeCommand = string;
export type Description4 = string;
export type Items = DeliverableItem[];
export type Summary3 = string;
/**
 * Assigned by the event store on append
 */
export type Seq63 = number;
export type Ts63 = string;
export type ProjectId63 = string;
export type UnitId66 = string | null;
export type Type63 = "deliverable_run_started";
export type RunId = string;
export type Index = number;
export type Command = string;
/**
 * Assigned by the event store on append
 */
export type Seq64 = number;
export type Ts64 = string;
export type ProjectId64 = string;
export type UnitId67 = string | null;
export type Type64 = "deliverable_run_finished";
export type RunId1 = string;
/**
 * None if the user stopped it
 */
export type ExitCode = number | null;
/**
 * Full output, relative to the workspace (under .sutra/runs/)
 */
export type LogPath = string;
/**
 * Assigned by the event store on append
 */
export type Seq65 = number;
export type Ts65 = string;
export type ProjectId65 = string;
export type UnitId68 = string | null;
export type Type65 = "failure_analysed";
/**
 * Items: Stable unit id, e.g. 'u-root' or 'u-3f2a'
 */
export type FailedUnitIds = string[];
export type Cause = string;
/**
 * Items: Stable unit id, e.g. 'u-root' or 'u-3f2a'
 */
export type CompletedUnitIds = string[];
export type Title3 = string;
/**
 * The change request text the user can send as-is
 */
export type ChangeRequest = string;
export type Suggestions = SuggestedFix[];
/**
 * Assigned by the event store on append
 */
export type Seq66 = number;
export type Ts66 = string;
export type ProjectId66 = string;
export type UnitId69 = string | null;
export type Type66 = "run_report_written";
export type Path3 = string;
export type Kind = "event" | "backlog_done" | "ping" | "run_output";
export type Event1 =
  | (
      | ProjectCreated
      | ProjectStatusChanged
      | ProjectPaused
      | ProjectResumed
      | ProjectCancelled
      | IntakeQuestionsAsked
      | IntakeAnswered
      | IdentityProposed
      | DesignProposed
      | DesignDecided
      | UnitCreated
      | ChildIdentityWritten
      | UnitKindChanged
      | ContractSigned
      | ContractReviewRequested
      | ContractReviewed
      | UnitHeld
      | UnitReleased
      | AnalysisRecorded
      | SplitProposed
      | SplitDecided
      | UnitStateChanged
      | CheckRecorded
      | InterfaceRegistered
      | InterfacePublished
      | UnitBlocked
      | UnitUnblocked
      | BoardDecisionPosted
      | S2MessagePosted
      | ConflictRaised
      | ConflictResolved
      | ProgressReported
      | DeliverableSubmitted
      | AuditCompleted
      | ReworkRouted
      | IntegrationCompleted
      | BudgetAllocated
      | BudgetConsumed
      | BudgetReturned
      | ReserveDrawn
      | BudgetToppedUp
      | AlgedonicSignalRaised
      | ApprovalRequested
      | ApprovalResolved
      | PolicyViolationBlocked
      | AgentCallStarted
      | AgentCallFinished
      | DriverFailed
      | DriverRetried
      | RateLimitPaused
      | RateLimitResumed
      | FollowUpReceived
      | FollowUpClassified
      | QuestionAnswered
      | ChangeRequestQueued
      | ChangeRequestEdited
      | ChangeRequestWithdrawn
      | ChangeRequestStarted
      | ChangeRouted
      | ChangeRequestCompleted
      | WorkspaceSnapshotted
      | WorkspaceRolledBack
      | DeliverableManifestWritten
      | DeliverableRunStarted
      | DeliverableRunFinished
      | FailureAnalysed
      | RunReportWritten
    )
  | null;
export type RunId2 = string;
export type Stream = "stdout" | "stderr";
export type Text6 = string;
export type Id5 = string;
export type Name4 = string;
export type Goal3 = string;
export type Workspace1 = string;
export type NeedsApproval = number;
export type CreatedAt = string;
export type LastEventSeq = number;
export type Name5 = string;
export type Goal4 = string;
/**
 * Existing folder, or a new folder to create
 */
export type Workspace2 = string;
export type Answers1 = string[];
export type Approved2 = boolean;
export type EditNotes1 = string;
export type Text7 = string;
export type Text8 = string;
export type Action = "pause" | "resume" | "cancel";
export type UnitId70 = string | null;
export type Approved3 = boolean;
export type Choice1 = string;
export type Note3 = string;
export type ClaudeCliFound = boolean;
export type ClaudeCliVersion = string;
export type LoggedIn = boolean;
export type Detail4 = string;
export type MaxDepth = number;
export type MaxConcurrentCalls = number;
export type ReserveFraction = number;
export type LowBudgetFraction = number;
export type RepeatedAuditFailures = number;
/**
 * Retries per failed CLI call (Q54)
 */
export type CallRetries = number;

/**
 * Root type that pulls every UI-facing contract into one schema.
 */
export interface SutraContracts {
  event: Event;
  stream_message: StreamMessage;
  project_summary: ProjectSummary;
  new_project_request: NewProjectRequest;
  intake_answers_request: IntakeAnswersRequest;
  design_decision_request: DesignDecisionRequest;
  follow_up_request: FollowUpRequest;
  reclassify_request: ReclassifyRequest;
  edit_change_request: EditChangeRequest;
  control_request: ControlRequest;
  approval_decision_request: ApprovalDecisionRequest;
  health_status: HealthStatus;
  settings: Settings;
  deliverable_manifest: DeliverableManifest;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "ProjectCreated".
 */
export interface ProjectCreated {
  seq?: Seq;
  ts: Ts;
  project_id: ProjectId;
  unit_id?: UnitId;
  type?: Type;
  name: Name;
  goal: Goal;
  workspace: Workspace;
  budget: BudgetBundle;
  goal_brief: Policy;
  organisation_policy: Policy;
}
/**
 * A budget: estimated cost, agent turns and wall-clock time (Q24).
 *
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "BudgetBundle".
 */
export interface BudgetBundle {
  cost_usd: CostUsd;
  turns: Turns;
  seconds: Seconds;
}
/**
 * A policy layer. A child's policy may only narrow its parent's (see `narrows`).
 *
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "Policy".
 */
export interface Policy {
  kind: PolicyLayerKind;
  rules?: Rules;
  forbidden?: Forbidden;
  allowed_connectors?: AllowedConnectors;
  outbound_requires_approval?: OutboundRequiresApproval;
  scope?: Scope;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "ProjectStatusChanged".
 */
export interface ProjectStatusChanged {
  seq?: Seq1;
  ts: Ts1;
  project_id: ProjectId1;
  unit_id?: UnitId1;
  type?: Type1;
  status: ProjectStatus;
  reason?: Reason;
}
/**
 * unit_id set: only that unit (and its subtree) is paused.
 *
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "ProjectPaused".
 */
export interface ProjectPaused {
  seq?: Seq2;
  ts: Ts2;
  project_id: ProjectId2;
  unit_id?: UnitId2;
  type?: Type2;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "ProjectResumed".
 */
export interface ProjectResumed {
  seq?: Seq3;
  ts: Ts3;
  project_id: ProjectId3;
  unit_id?: UnitId3;
  type?: Type3;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "ProjectCancelled".
 */
export interface ProjectCancelled {
  seq?: Seq4;
  ts: Ts4;
  project_id: ProjectId4;
  unit_id?: UnitId4;
  type?: Type4;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "IntakeQuestionsAsked".
 */
export interface IntakeQuestionsAsked {
  seq?: Seq5;
  ts: Ts5;
  project_id: ProjectId5;
  unit_id?: UnitId5;
  type?: Type5;
  questions: IntakeQuestions;
}
/**
 * Root S5's clarifying questions (0-5, Q55).
 *
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "IntakeQuestions".
 */
export interface IntakeQuestions {
  questions: Questions;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "IntakeQuestion".
 */
export interface IntakeQuestion {
  question: Question;
  why: Why;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "IntakeAnswered".
 */
export interface IntakeAnswered {
  seq?: Seq6;
  ts: Ts6;
  project_id: ProjectId6;
  unit_id?: UnitId6;
  type?: Type6;
  answers: Answers;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "IdentityProposed".
 */
export interface IdentityProposed {
  seq?: Seq7;
  ts: Ts7;
  project_id: ProjectId7;
  unit_id?: UnitId7;
  type?: Type7;
  identity: IdentityStatement;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "IdentityStatement".
 */
export interface IdentityStatement {
  tascoi: Tascoi;
  statement: Statement;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "Tascoi".
 */
export interface Tascoi {
  transformation: Transformation;
  actors: Actors;
  suppliers: Suppliers;
  customers: Customers;
  owners: Owners;
  interveners: Interveners;
}
/**
 * The full intake design awaiting the user's approval: S4 analysis + root S3's first structure.
 *
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "DesignProposed".
 */
export interface DesignProposed {
  seq?: Seq8;
  ts: Ts8;
  project_id: ProjectId8;
  unit_id?: UnitId8;
  type?: Type8;
  analysis: S4Analysis;
  contract: Contract;
  /**
   * Root S3's first structure. None = the root stays a leaf unit and does the work itself. On approval the engine applies the split only when this is set.
   */
  structure?: SplitProposal | null;
}
/**
 * Activities and complexity drivers (VIPLAN step 2) or impact of a change request.
 *
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "S4Analysis".
 */
export interface S4Analysis {
  activities: Activities;
  drivers: Drivers;
  notes?: Notes;
  affected_unit_ids?: AffectedUnitIds;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "Activity".
 */
export interface Activity {
  name: Name1;
  description: Description;
}
/**
 * Agreement between a parent's S3 and a child unit (Q8, Q41).
 */
export interface Contract {
  id: Id;
  unit_id: UnitId9;
  goal: Goal1;
  acceptance: Acceptance;
  budget: BudgetBundle;
  provides?: Provides;
  consumes?: Consumes;
  notes?: Notes1;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "AcceptanceCriterion".
 */
export interface AcceptanceCriterion {
  id: Id1;
  description: Description1;
  check?: Check;
}
/**
 * A unit's request to unfold into child units, judged by its parent's S3.
 *
 * The root's first structure (Q26) is also expressed as a SplitProposal made by root S3.
 *
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "SplitProposal".
 */
export interface SplitProposal {
  unit_id: UnitId10;
  reason: Reason1;
  driver: ComplexityDriver;
  children: Children;
  interfaces?: Interfaces;
  keep_completed_work?: KeepCompletedWork;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "ProposedChild".
 */
export interface ProposedChild {
  key?: Key;
  title: Title;
  goal: Goal2;
  acceptance: Acceptance1;
  budget: BudgetBundle;
  provides?: Provides1;
  consumes?: Consumes1;
}
/**
 * An artifact one operational unit provides through S2 (Q37a). Consumers never see the provider.
 *
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "InterfaceSpec".
 */
export interface InterfaceSpec {
  id: Id2;
  name: Name2;
  description: Description2;
  path: Path;
  shape?: Shape;
  provider: Provider;
  consumers?: Consumers;
}
/**
 * Optional JSON schema the artifact must satisfy
 */
export interface Shape {
  [k: string]: unknown;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "DesignDecided".
 */
export interface DesignDecided {
  seq?: Seq9;
  ts: Ts9;
  project_id: ProjectId9;
  unit_id?: UnitId11;
  type?: Type9;
  approved: Approved;
  edit_notes?: EditNotes;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "UnitCreated".
 */
export interface UnitCreated {
  seq?: Seq10;
  ts: Ts10;
  project_id: ProjectId10;
  unit_id?: UnitId12;
  type?: Type10;
  parent_id: ParentId;
  depth: Depth;
  title: Title1;
  path: Path1;
  policy: Policy;
}
/**
 * The parent's S5 wrote a child's identity (Q11). unit_id is the child.
 *
 * The engine replaces the child's provisional policy with this one after re-checking
 * `policy.narrows(parent policy)`, and gates the child's first leaf turn on this event.
 *
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "ChildIdentityWritten".
 */
export interface ChildIdentityWritten {
  seq?: Seq11;
  ts: Ts11;
  project_id: ProjectId11;
  unit_id?: UnitId13;
  type?: Type11;
  policy: Policy;
  written_by: WrittenBy;
}
/**
 * A leaf became a viable system after an approved split (Q10).
 *
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "UnitKindChanged".
 */
export interface UnitKindChanged {
  seq?: Seq12;
  ts: Ts12;
  project_id: ProjectId12;
  unit_id?: UnitId14;
  type?: Type12;
  kind: UnitKind;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "ContractSigned".
 */
export interface ContractSigned {
  seq?: Seq13;
  ts: Ts13;
  project_id: ProjectId13;
  unit_id?: UnitId15;
  type?: Type13;
  contract: Contract1;
}
/**
 * Agreement between a parent's S3 and a child unit (Q8, Q41).
 *
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "Contract".
 */
export interface Contract1 {
  id: Id;
  unit_id: UnitId9;
  goal: Goal1;
  acceptance: Acceptance;
  budget: BudgetBundle;
  provides?: Provides;
  consumes?: Consumes;
  notes?: Notes1;
}
/**
 * The parent's S3 is asked to review a child's contract (unit_id = the child).
 *
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "ContractReviewRequested".
 */
export interface ContractReviewRequested {
  seq?: Seq14;
  ts: Ts14;
  project_id: ProjectId14;
  unit_id?: UnitId16;
  type?: Type14;
  parent_unit_id: ParentUnitId;
  criterion_id?: CriterionId;
  trigger: Trigger;
  reason: Reason2;
}
/**
 * The parent's S3 decision on a review (unit_id = the child). `revise` is followed by ContractSigned events.
 *
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "ContractReviewed".
 */
export interface ContractReviewed {
  seq?: Seq15;
  ts: Ts15;
  project_id: ProjectId15;
  unit_id?: UnitId17;
  type?: Type15;
  parent_unit_id: ParentUnitId1;
  request_seq: RequestSeq;
  decision: Decision;
  notes?: Notes2;
}
/**
 * A unit waits on a human: it can't go on, and an empty "continue" changed nothing (unit_id = the unit).
 * Raised once per hold; never again without a UnitReleased in between.
 *
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "UnitHeld".
 */
export interface UnitHeld {
  seq?: Seq16;
  ts: Ts16;
  project_id: ProjectId16;
  unit_id?: UnitId18;
  type?: Type16;
  reason: Reason3;
  needs?: Needs;
}
/**
 * The hold ended (unit_id = the unit): the human sent a note or stopped it, or new work reached it.
 *
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "UnitReleased".
 */
export interface UnitReleased {
  seq?: Seq17;
  ts: Ts17;
  project_id: ProjectId17;
  unit_id?: UnitId19;
  type?: Type17;
  by: By;
  note?: Note;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "AnalysisRecorded".
 */
export interface AnalysisRecorded {
  seq?: Seq18;
  ts: Ts18;
  project_id: ProjectId18;
  unit_id?: UnitId20;
  type?: Type18;
  analysis: S4Analysis;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "SplitProposed".
 */
export interface SplitProposed {
  seq?: Seq19;
  ts: Ts19;
  project_id: ProjectId19;
  unit_id?: UnitId21;
  type?: Type19;
  proposal: SplitProposal;
  mid_work?: MidWork;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "SplitDecided".
 */
export interface SplitDecided {
  seq?: Seq20;
  ts: Ts20;
  project_id: ProjectId20;
  unit_id?: UnitId22;
  type?: Type20;
  verdict: RubricVerdict;
  decided_by: DecidedBy;
}
/**
 * S3's judgement of a split proposal (Q25). Logged in full for future learning.
 *
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "RubricVerdict".
 */
export interface RubricVerdict {
  scores: Scores;
  verdict: Verdict;
  reason: Reason4;
  /**
   * Required when verdict is counter
   */
  counter?: SplitProposal | null;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "FactorScore".
 */
export interface FactorScore {
  factor: RubricFactor;
  score: Score;
  note: Note1;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "UnitStateChanged".
 */
export interface UnitStateChanged {
  seq?: Seq21;
  ts: Ts21;
  project_id: ProjectId21;
  unit_id?: UnitId23;
  type?: Type21;
  state: UnitState;
  reason?: Reason5;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "CheckRecorded".
 */
export interface CheckRecorded {
  seq?: Seq22;
  ts: Ts22;
  project_id: ProjectId22;
  unit_id?: UnitId24;
  type?: Type22;
  level: CheckLevel;
  passed: Passed;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "InterfaceRegistered".
 */
export interface InterfaceRegistered {
  seq?: Seq23;
  ts: Ts23;
  project_id: ProjectId23;
  unit_id?: UnitId25;
  type?: Type23;
  interface: InterfaceSpec;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "InterfacePublished".
 */
export interface InterfacePublished {
  seq?: Seq24;
  ts: Ts24;
  project_id: ProjectId24;
  unit_id?: UnitId26;
  type?: Type24;
  interface_id: InterfaceId;
  path: Path2;
  valid: Valid;
  problems?: Problems;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "UnitBlocked".
 */
export interface UnitBlocked {
  seq?: Seq25;
  ts: Ts25;
  project_id: ProjectId25;
  unit_id?: UnitId27;
  type?: Type25;
  waiting_for: WaitingFor;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "UnitUnblocked".
 */
export interface UnitUnblocked {
  seq?: Seq26;
  ts: Ts26;
  project_id: ProjectId26;
  unit_id?: UnitId28;
  type?: Type26;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "BoardDecisionPosted".
 */
export interface BoardDecisionPosted {
  seq?: Seq27;
  ts: Ts27;
  project_id: ProjectId27;
  unit_id?: UnitId29;
  type?: Type27;
  decision: BoardDecision;
  board_of: BoardOf;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "BoardDecision".
 */
export interface BoardDecision {
  id: Id3;
  text: Text;
  tag?: Tag;
  posted_by: PostedBy;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "S2MessagePosted".
 */
export interface S2MessagePosted {
  seq?: Seq28;
  ts: Ts28;
  project_id: ProjectId28;
  unit_id?: UnitId30;
  type?: Type28;
  topic: Topic;
  text: Text1;
  delivered_to?: DeliveredTo;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "ConflictRaised".
 */
export interface ConflictRaised {
  seq?: Seq29;
  ts: Ts29;
  project_id: ProjectId29;
  unit_id?: UnitId31;
  type?: Type29;
  conflict: Conflict;
  detected_by: DetectedBy;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "Conflict".
 */
export interface Conflict {
  id: Id4;
  description: Description3;
  unit_ids: UnitIds;
  proposed_fix?: ProposedFix;
  needs_contract_change?: NeedsContractChange;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "ConflictResolved".
 */
export interface ConflictResolved {
  seq?: Seq30;
  ts: Ts30;
  project_id: ProjectId30;
  unit_id?: UnitId32;
  type?: Type30;
  conflict_id: ConflictId;
  resolution: Resolution;
  escalated_to_s3?: EscalatedToS3;
  replaces?: Replaces;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "ProgressReported".
 */
export interface ProgressReported {
  seq?: Seq31;
  ts: Ts31;
  project_id: ProjectId31;
  unit_id?: UnitId33;
  type?: Type31;
  text: Text2;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "DeliverableSubmitted".
 */
export interface DeliverableSubmitted {
  seq?: Seq32;
  ts: Ts32;
  project_id: ProjectId32;
  unit_id?: UnitId34;
  type?: Type32;
  summary: Summary;
  paths?: Paths;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "AuditCompleted".
 */
export interface AuditCompleted {
  seq?: Seq33;
  ts: Ts33;
  project_id: ProjectId33;
  unit_id?: UnitId35;
  type?: Type33;
  result: AuditResult;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "AuditResult".
 */
export interface AuditResult {
  unit_id: UnitId36;
  level: Level;
  passed: Passed1;
  results: Results;
  summary: Summary1;
  rework_for?: ReworkFor;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "CriterionResult".
 */
export interface CriterionResult {
  criterion_id: CriterionId1;
  passed: Passed2;
  evidence: Evidence;
}
/**
 * A rejection travelling one level down (Q32).
 *
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "ReworkRouted".
 */
export interface ReworkRouted {
  seq?: Seq34;
  ts: Ts34;
  project_id: ProjectId34;
  unit_id?: UnitId37;
  type?: Type34;
  from_unit_id: FromUnitId;
  to_unit_id: ToUnitId;
  reason: Reason6;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "IntegrationCompleted".
 */
export interface IntegrationCompleted {
  seq?: Seq35;
  ts: Ts35;
  project_id: ProjectId35;
  unit_id?: UnitId38;
  type?: Type35;
  summary: Summary2;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "BudgetAllocated".
 */
export interface BudgetAllocated {
  seq?: Seq36;
  ts: Ts36;
  project_id: ProjectId36;
  unit_id?: UnitId39;
  type?: Type36;
  from_unit_id: FromUnitId1;
  amount: BudgetBundle;
  reserve: BudgetBundle;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "BudgetConsumed".
 */
export interface BudgetConsumed {
  seq?: Seq37;
  ts: Ts37;
  project_id: ProjectId37;
  unit_id?: UnitId40;
  type?: Type37;
  role: Role;
  amount: BudgetBundle;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "BudgetReturned".
 */
export interface BudgetReturned {
  seq?: Seq38;
  ts: Ts38;
  project_id: ProjectId38;
  unit_id?: UnitId41;
  type?: Type38;
  to_unit_id: ToUnitId1;
  amount: BudgetBundle;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "ReserveDrawn".
 */
export interface ReserveDrawn {
  seq?: Seq39;
  ts: Ts39;
  project_id: ProjectId39;
  unit_id?: UnitId42;
  type?: Type39;
  from_unit_id: FromUnitId2;
  amount: BudgetBundle;
  reason: Reason7;
}
/**
 * Budget added to the root: a change request's own budget (Q59), or the human granting the root more turns or
 * seconds when it runs low on them but not on cost (Q-E12; change_request_id is then None).
 *
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "BudgetToppedUp".
 */
export interface BudgetToppedUp {
  seq?: Seq40;
  ts: Ts40;
  project_id: ProjectId40;
  unit_id?: UnitId43;
  type?: Type40;
  amount: BudgetBundle;
  change_request_id?: ChangeRequestId;
  reason?: Reason8;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "AlgedonicSignalRaised".
 */
export interface AlgedonicSignalRaised {
  seq?: Seq41;
  ts: Ts41;
  project_id: ProjectId41;
  unit_id?: UnitId44;
  type?: Type41;
  signal_id: SignalId;
  trigger: AlgedonicTrigger;
  detail: Detail;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "ApprovalRequested".
 */
export interface ApprovalRequested {
  seq?: Seq42;
  ts: Ts42;
  project_id: ProjectId42;
  unit_id?: UnitId45;
  type?: Type42;
  approval_id: ApprovalId;
  kind: ApprovalKind;
  title: Title2;
  detail: Detail1;
  tool_name?: ToolName;
  tool_input?: ToolInput;
  options?: Options;
  change_request_id?: ChangeRequestId1;
  signal_id?: SignalId1;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "ApprovalResolved".
 */
export interface ApprovalResolved {
  seq?: Seq43;
  ts: Ts43;
  project_id: ProjectId43;
  unit_id?: UnitId46;
  type?: Type43;
  approval_id: ApprovalId1;
  approved: Approved1;
  scope?: ApprovalScope | null;
  choice?: Choice;
  note?: Note2;
}
/**
 * The sandbox hook blocked an action outside the workspace (Q22).
 *
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "PolicyViolationBlocked".
 */
export interface PolicyViolationBlocked {
  seq?: Seq44;
  ts: Ts44;
  project_id: ProjectId44;
  unit_id?: UnitId47;
  type?: Type44;
  tool_name: ToolName1;
  detail: Detail2;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "AgentCallStarted".
 */
export interface AgentCallStarted {
  seq?: Seq45;
  ts: Ts45;
  project_id: ProjectId45;
  unit_id?: UnitId48;
  type?: Type45;
  call_id: CallId;
  role: Role;
  session_id: SessionId;
  model: Model;
  purpose: Purpose;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "AgentCallFinished".
 */
export interface AgentCallFinished {
  seq?: Seq46;
  ts: Ts46;
  project_id: ProjectId46;
  unit_id?: UnitId49;
  type?: Type46;
  call_id: CallId1;
  role: Role;
  ok: Ok;
  cost_usd: CostUsd1;
  turns: Turns1;
  duration_ms: DurationMs;
  error?: Error;
}
/**
 * A role driver raised while handling an event, after the engine's retries. Nothing is running for
 * this (unit, role) until the user retries via POST /api/projects/{id}/units/{uid}/retry.
 *
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "DriverFailed".
 */
export interface DriverFailed {
  seq?: Seq47;
  ts: Ts47;
  project_id: ProjectId47;
  unit_id?: UnitId50;
  type?: Type47;
  role: Role;
  trigger_seq: TriggerSeq;
  error: Error1;
  retryable?: Retryable;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "DriverRetried".
 */
export interface DriverRetried {
  seq?: Seq48;
  ts: Ts48;
  project_id: ProjectId48;
  unit_id?: UnitId51;
  type?: Type48;
  role: Role;
  failure_seq: FailureSeq;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "RateLimitPaused".
 */
export interface RateLimitPaused {
  seq?: Seq49;
  ts: Ts49;
  project_id: ProjectId49;
  unit_id?: UnitId52;
  type?: Type49;
  resume_at: ResumeAt;
  detail: Detail3;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "RateLimitResumed".
 */
export interface RateLimitResumed {
  seq?: Seq50;
  ts: Ts50;
  project_id: ProjectId50;
  unit_id?: UnitId53;
  type?: Type50;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "FollowUpReceived".
 */
export interface FollowUpReceived {
  seq?: Seq51;
  ts: Ts51;
  project_id: ProjectId51;
  unit_id?: UnitId54;
  type?: Type51;
  follow_up_id: FollowUpId;
  text: Text3;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "FollowUpClassified".
 */
export interface FollowUpClassified {
  seq?: Seq52;
  ts: Ts52;
  project_id: ProjectId52;
  unit_id?: UnitId55;
  type?: Type52;
  follow_up_id: FollowUpId1;
  classification: FollowUpClassification;
  overridden_by_user?: OverriddenByUser;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "FollowUpClassification".
 */
export interface FollowUpClassification {
  kind: FollowUpKind;
  reason: Reason9;
  identity_change?: IdentityChange;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "QuestionAnswered".
 */
export interface QuestionAnswered {
  seq?: Seq53;
  ts: Ts53;
  project_id: ProjectId53;
  unit_id?: UnitId56;
  type?: Type53;
  follow_up_id: FollowUpId2;
  answer: Answer;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "ChangeRequestQueued".
 */
export interface ChangeRequestQueued {
  seq?: Seq54;
  ts: Ts54;
  project_id: ProjectId54;
  unit_id?: UnitId57;
  type?: Type54;
  change_request_id: ChangeRequestId2;
  follow_up_id: FollowUpId3;
  text: Text4;
  position: Position;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "ChangeRequestEdited".
 */
export interface ChangeRequestEdited {
  seq?: Seq55;
  ts: Ts55;
  project_id: ProjectId55;
  unit_id?: UnitId58;
  type?: Type55;
  change_request_id: ChangeRequestId3;
  text: Text5;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "ChangeRequestWithdrawn".
 */
export interface ChangeRequestWithdrawn {
  seq?: Seq56;
  ts: Ts56;
  project_id: ProjectId56;
  unit_id?: UnitId59;
  type?: Type56;
  change_request_id: ChangeRequestId4;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "ChangeRequestStarted".
 */
export interface ChangeRequestStarted {
  seq?: Seq57;
  ts: Ts57;
  project_id: ProjectId57;
  unit_id?: UnitId60;
  type?: Type57;
  change_request_id: ChangeRequestId5;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "ChangeRouted".
 */
export interface ChangeRouted {
  seq?: Seq58;
  ts: Ts58;
  project_id: ProjectId58;
  unit_id?: UnitId61;
  type?: Type58;
  change_request_id: ChangeRequestId6;
  route: ChangeRoute;
}
/**
 * One routing step of a change request (Q64): to an existing child or a new one.
 *
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "ChangeRoute".
 */
export interface ChangeRoute {
  at_unit_id: AtUnitId;
  to_existing_child?: ToExistingChild;
  new_child?: ProposedChild | null;
  reason: Reason10;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "ChangeRequestCompleted".
 */
export interface ChangeRequestCompleted {
  seq?: Seq59;
  ts: Ts59;
  project_id: ProjectId59;
  unit_id?: UnitId62;
  type?: Type59;
  change_request_id: ChangeRequestId7;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "WorkspaceSnapshotted".
 */
export interface WorkspaceSnapshotted {
  seq?: Seq60;
  ts: Ts60;
  project_id: ProjectId60;
  unit_id?: UnitId63;
  type?: Type60;
  commit: Commit;
  label: Label;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "WorkspaceRolledBack".
 */
export interface WorkspaceRolledBack {
  seq?: Seq61;
  ts: Ts61;
  project_id: ProjectId61;
  unit_id?: UnitId64;
  type?: Type61;
  to_commit: ToCommit;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "DeliverableManifestWritten".
 */
export interface DeliverableManifestWritten {
  seq?: Seq62;
  ts: Ts62;
  project_id: ProjectId62;
  unit_id?: UnitId65;
  type?: Type62;
  manifest: DeliverableManifest;
}
/**
 * Written by the root to output/deliverable.json and audited by root S3*.
 *
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "DeliverableManifest".
 */
export interface DeliverableManifest {
  items: Items;
  summary: Summary3;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "DeliverableItem".
 */
export interface DeliverableItem {
  name: Name3;
  type: DeliverableType;
  entry_point: EntryPoint;
  run_command?: RunCommand;
  setup_steps?: SetupSteps;
  serve_command?: ServeCommand;
  description?: Description4;
}
/**
 * The user clicked Run on a deliverable (Q52). Output lines stream as `run_output` frames, not events.
 *
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "DeliverableRunStarted".
 */
export interface DeliverableRunStarted {
  seq?: Seq63;
  ts: Ts63;
  project_id: ProjectId63;
  unit_id?: UnitId66;
  type?: Type63;
  run_id: RunId;
  index: Index;
  command: Command;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "DeliverableRunFinished".
 */
export interface DeliverableRunFinished {
  seq?: Seq64;
  ts: Ts64;
  project_id: ProjectId64;
  unit_id?: UnitId67;
  type?: Type64;
  run_id: RunId1;
  exit_code: ExitCode;
  log_path: LogPath;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "FailureAnalysed".
 */
export interface FailureAnalysed {
  seq?: Seq65;
  ts: Ts65;
  project_id: ProjectId65;
  unit_id?: UnitId68;
  type?: Type65;
  analysis: FailureAnalysis;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "FailureAnalysis".
 */
export interface FailureAnalysis {
  failed_unit_ids: FailedUnitIds;
  cause: Cause;
  completed_unit_ids: CompletedUnitIds;
  suggestions: Suggestions;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "SuggestedFix".
 */
export interface SuggestedFix {
  title: Title3;
  change_request: ChangeRequest;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "RunReportWritten".
 */
export interface RunReportWritten {
  seq?: Seq66;
  ts: Ts66;
  project_id: ProjectId66;
  unit_id?: UnitId69;
  type?: Type66;
  path: Path3;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "StreamMessage".
 */
export interface StreamMessage {
  kind: Kind;
  event?: Event1;
  run_output?: RunOutput | null;
}
/**
 * One chunk of a deliverable run's output (ephemeral; the full log is saved under .sutra/runs/).
 *
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "RunOutput".
 */
export interface RunOutput {
  run_id: RunId2;
  stream: Stream;
  text: Text6;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "ProjectSummary".
 */
export interface ProjectSummary {
  id: Id5;
  name: Name4;
  goal: Goal3;
  workspace: Workspace1;
  status: ProjectStatus;
  needs_approval?: NeedsApproval;
  created_at: CreatedAt;
  last_event_seq?: LastEventSeq;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "NewProjectRequest".
 */
export interface NewProjectRequest {
  name: Name5;
  goal: Goal4;
  workspace: Workspace2;
  budget: BudgetBundle;
  goal_brief: Policy;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "IntakeAnswersRequest".
 */
export interface IntakeAnswersRequest {
  answers: Answers1;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "DesignDecisionRequest".
 */
export interface DesignDecisionRequest {
  approved: Approved2;
  edit_notes?: EditNotes1;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "FollowUpRequest".
 */
export interface FollowUpRequest {
  text: Text7;
  /**
   * Change requests: the top-up (Q59)
   */
  budget?: BudgetBundle | null;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "ReclassifyRequest".
 */
export interface ReclassifyRequest {
  kind: FollowUpKind;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "EditChangeRequest".
 */
export interface EditChangeRequest {
  text: Text8;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "ControlRequest".
 */
export interface ControlRequest {
  action: Action;
  unit_id?: UnitId70;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "ApprovalDecisionRequest".
 */
export interface ApprovalDecisionRequest {
  approved: Approved3;
  scope?: ApprovalScope | null;
  choice?: Choice1;
  note?: Note3;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "HealthStatus".
 */
export interface HealthStatus {
  claude_cli_found: ClaudeCliFound;
  claude_cli_version?: ClaudeCliVersion;
  logged_in: LoggedIn;
  detail?: Detail4;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "Settings".
 */
export interface Settings {
  models?: Models;
  max_depth?: MaxDepth;
  max_concurrent_calls?: MaxConcurrentCalls;
  reserve_fraction?: ReserveFraction;
  thresholds?: AlgedonicThresholds;
  organisation_policy?: Policy;
  question_budget?: BudgetBundle1;
  call_retries?: CallRetries;
}
export interface Models {
  [k: string]: string;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "AlgedonicThresholds".
 */
export interface AlgedonicThresholds {
  low_budget_fraction?: LowBudgetFraction;
  repeated_audit_failures?: RepeatedAuditFailures;
}
/**
 * A budget: estimated cost, agent turns and wall-clock time (Q24).
 */
export interface BudgetBundle1 {
  cost_usd: CostUsd;
  turns: Turns;
  seconds: Seconds;
}
