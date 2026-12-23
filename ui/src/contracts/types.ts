/* Generated from sutra.core by scripts/gen_ui_types.py. Do not edit. */

export type Event =
  | ProjectCreated
  | ProjectStatusChanged
  | ProjectPaused
  | ProjectResumed
  | ProjectCancelled
  | IntakeQuestionsAsked
  | IntakeAnswered
  | AttachmentsAdded
  | IdentityProposed
  | DesignProposed
  | DesignDecided
  | StructureWritten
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
  | SplitWeighed
  | SplitDecided
  | LimitReported
  | LimitDecided
  | BudgetRequested
  | BudgetRequestDecided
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
  | EstimateRecorded
  | BudgetPlanned
  | ShortageAccepted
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
  | RoleSplit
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
 * One short sentence, at most 25 words
 */
export type Question = string;
/**
 * One sentence: why the answer changes the design
 */
export type Why = string;
/**
 * 0-4 short choices, at most 8 words each
 *
 * @maxItems 4
 */
export type Options = string[];
/**
 * What Sutra assumes if the user skips: one of the options, or a short assumption
 */
export type Default = string;
/**
 * @maxItems 5
 */
export type Questions = IntakeQuestion[];
/**
 * Assigned by the event store on append
 */
export type Seq6 = number;
export type Ts6 = string;
export type ProjectId6 = string;
export type UnitId6 = string | null;
export type Type6 = "intake_answered";
/**
 * One per question; the engine fills a skipped one with its default
 */
export type Answers = string[];
/**
 * The user's free notes ('Anything else?')
 */
export type Notes = string;
/**
 * Assigned by the event store on append
 */
export type Seq7 = number;
export type Ts7 = string;
export type ProjectId7 = string;
export type UnitId7 = string | null;
export type Type7 = "attachments_added";
/**
 * goal | intake | follow-up:<follow_up_id> | approval:<approval_id>
 */
export type MessageRef = string;
/**
 * Relative to the workspace, e.g. inputs/2026-12-18-101500/mockup.png
 */
export type Path = string;
export type Name1 = string;
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "AttachmentKind".
 */
export type AttachmentKind = "image" | "pdf" | "text" | "office";
/**
 * Office files: the readable conversions' paths
 */
export type Converted = string[];
/**
 * An annotated image: the original's path
 */
export type AnnotatedOf = string | null;
/**
 * A conversion problem; the original is still attached
 */
export type Note = string;
export type Files = AttachedFile[];
/**
 * Assigned by the event store on append
 */
export type Seq8 = number;
export type Ts8 = string;
export type ProjectId8 = string;
export type UnitId8 = string | null;
export type Type8 = "identity_proposed";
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
 * One short sentence (at most 20 words) a person reads first
 */
export type Summary = string;
/**
 * True only if the user said how to divide the work
 */
export type Stated = boolean;
/**
 * False when the user wants one unit to do it all itself
 */
export type Split = boolean;
/**
 * How many units the user asked for at the top level, 0 if not said
 */
export type Count = number;
/**
 * The unit's name as the user gave it (or a short name for the part they described)
 */
export type Title = string;
/**
 * One line: what this unit does, if the user said
 */
export type Goal1 = string;
/**
 * The top-level units the user named, in order
 */
export type Units = UserUnit[];
/**
 * The user's own words about the structure
 */
export type Quote = string;
/**
 * Assigned by the event store on append
 */
export type Seq9 = number;
export type Ts9 = string;
export type ProjectId9 = string;
export type UnitId9 = string | null;
export type Type9 = "design_proposed";
export type Name2 = string;
export type Description = string;
export type Activities = Activity[];
/**
 * One or two plain words, e.g. skill, audience, country
 */
export type Name3 = string;
/**
 * One short line: what in this work differs along it
 */
export type Evidence = string;
/**
 * The one that matters most here first
 */
export type Axes = Axis[];
/**
 * Percent (0 to 100): how likely one worker does the whole job well, alone
 */
export type Chance = number;
/**
 * One plain line a person reads: which skill, context size, tool or variety decides it
 */
export type Reason1 = string;
/**
 * What stops one worker. Only the first three can be a reason to split.
 *
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "LimitKind".
 */
export type LimitKind =
  | "too_much_work"
  | "too_much_at_once"
  | "too_slow"
  | "missing_information"
  | "missing_tool"
  | "wrong_requirement"
  | "short_budget"
  | "repeated_failure"
  | "lost_thread";
/**
 * What in this job, or in the work so far, shows it: facts someone else can check, never a feeling or the budget
 */
export type Evidence1 = string;
/**
 * Ids of the criteria it puts at risk; before there are ids, the requirement in a few words
 */
export type Threatens = string[];
/**
 * What stops one worker from doing the job well. Empty when nothing does: the normal case
 */
export type Limits = Limit[];
/**
 * What to do about a limit, the simplest first.
 *
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "Remedy".
 */
export type Remedy = "go_on" | "guide" | "fresh_worker" | "budget" | "review_contract" | "ask_user" | "split";
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "CostDriver".
 */
export type CostDriver = "volume" | "reasoning" | "research" | "execution" | "verification" | "coordination";
/**
 * At most 10 words
 */
export type Work = string;
/**
 * The few that drive the cost
 */
export type Activities1 = EstimatedActivity[];
/**
 * One line
 */
export type Assumptions = string;
/**
 * One line: what could move it from expected to high
 */
export type Uncertainty = string;
/**
 * Comparable past work, rates seen in this run, your breakdown of the activities, or only a fallback guess
 */
export type EstimateBasis = "past_outcomes" | "observed_rates" | "breakdown" | "fallback";
/**
 * One line
 */
export type Evidence2 = string;
/**
 * Short names of risks other units share; the same name in each of them
 */
export type SharedRisks = string[];
export type Notes1 = string;
/**
 * For change requests: units whose work the change touches
 *
 * Items: Stable unit id, e.g. 'u-root' or 'u-3f2a'
 */
export type AffectedUnitIds = string[];
/**
 * The item's id, as listed under 'What we already have'
 */
export type ItemId = string;
/**
 * use it as it is, adapt it, or ignore it
 */
export type Use = "use" | "adapt" | "ignore";
/**
 * One sentence
 */
export type Why1 = string;
/**
 * Set by Sutra; leave empty
 */
export type Kind = string;
/**
 * Set by Sutra; leave empty
 */
export type Title1 = string;
/**
 * Set by Sutra; leave empty
 */
export type FromProject = string;
/**
 * Set by Sutra; leave empty
 */
export type Path1 = string;
/**
 * Set by Sutra; leave empty
 */
export type Facts = string;
/**
 * Only when the turn lists 'What we already have': one entry per item. Otherwise empty
 */
export type Reuse = ReuseChoice[];
export type Id = string;
/**
 * Stable unit id, e.g. 'u-root' or 'u-3f2a'
 */
export type UnitId10 = string;
export type Goal2 = string;
/**
 * Who reads or uses the result, and what they need from it
 */
export type Reader = string;
export type Id1 = string;
/**
 * What a person reads first: at most 12 words
 */
export type Title2 = string;
export type Description1 = string;
/**
 * How S3* can check it with tools (a command, a file to inspect, a source to fetch). Empty means an LLM judgement.
 */
export type Check = string;
/**
 * Ids of the criteria of the unit above that this one helps to meet. Empty for a project's own criteria
 */
export type Serves = string[];
export type Acceptance = AcceptanceCriterion[];
/**
 * InterfaceSpec ids this unit must publish
 */
export type Provides = string[];
/**
 * InterfaceSpec ids delivered to this unit
 */
export type Consumes = string[];
/**
 * Files the user attached that this unit works from (workspace paths under inputs/), as its parent's S3 assigned them
 */
export type Inputs = string[];
export type Notes2 = string;
/**
 * Stable unit id, e.g. 'u-root' or 'u-3f2a'
 */
export type UnitId11 = string;
export type Reason2 = string;
/**
 * The axis the work is split along, one or two plain words, e.g. skill, country
 */
export type Driver = string;
/**
 * One line: which units start at once, and which wait for what
 */
export type Order = string;
/**
 * The decisions several parts share, made now and written out (the exact names, formats, rules, choices), not that they were made: this text goes into every part's contract. Empty when they share nothing
 */
export type Settled = string;
/**
 * @minItems 2
 */
export type Children = [ProposedChild, ProposedChild, ...ProposedChild[]];
/**
 * Proposal-local id (required whenever the proposal declares interfaces), e.g. 'backend'. In a proposal, InterfaceSpec.provider/consumers hold these keys; the engine rewrites them to unit ids when the split is applied.
 */
export type Key = string;
export type Title3 = string;
export type Goal3 = string;
/**
 * Who reads or uses the result, and what they need from it. Never another unit's name
 */
export type Reader1 = string;
export type Acceptance1 = AcceptanceCriterion[];
/**
 * Why Sutra dropped its estimate
 */
export type NoEstimate = string;
export type Provides1 = string[];
export type Consumes1 = string[];
/**
 * Workspace paths (under inputs/) of the attached files this child needs; copied into its contract
 */
export type Inputs1 = string[];
export type Id2 = string;
export type Name4 = string;
export type Description2 = string;
/**
 * Where it will be published, relative to the workspace: <parent unit folder>/_interfaces/<id>/<file>. Never inside the provider's folder (ADR 0002).
 */
export type Path2 = string;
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
 * Ids of the splitting unit's own criteria that no child serves: it meets them itself, with finished work or when it joins the parts
 */
export type Kept = string[];
/**
 * One line: how the parts become the whole, and how the whole is tested
 */
export type Join = string;
/**
 * Why Sutra dropped own_work
 */
export type NoOwnWork = string;
/**
 * How a plan fits what there is, for money and for turns.
 *
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "Case".
 */
export type Case = "expected" | "minimum" | "not_feasible";
/**
 * The child's key in the structure
 */
export type Key1 = string;
/**
 * Why the grant isn't the expected amount; empty when it is
 */
export type Reason3 = string;
/**
 * Empty when one unit does it all
 */
export type Units1 = DesignUnit[];
/**
 * too_few_units | too_deep | limit | differs | not_feasible | underfunded | time (old: low_fit, scaled, budget_per_unit)
 */
export type Code = string;
export type Text = string;
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "QuickFixKind".
 */
export type QuickFixKind = "raise_budget" | "use_units" | "sutra_decides";
/**
 * Short, e.g. 'Raise the budget to $8'
 */
export type Label = string;
/**
 * use_units: how many units
 */
export type Units2 = number | null;
export type Fixes = QuickFix[];
/**
 * Feasibility warnings on the user's structure, with quick fixes
 */
export type Warnings = DesignWarning[];
/**
 * Assigned by the event store on append
 */
export type Seq10 = number;
export type Ts10 = string;
export type ProjectId10 = string;
export type UnitId12 = string | null;
export type Type10 = "design_decided";
export type Approved = boolean;
/**
 * When the user chose 'edit and redesign'
 */
export type EditNotes = string;
/**
 * False: the root does the work itself
 */
export type Split1 = boolean;
export type Title4 = string;
/**
 * The unit's one-line goal
 */
export type Goal4 = string;
/**
 * The child units when split is true
 */
export type Units3 = UnitEdit[];
/**
 * A redesign where S3 is not bound by the user's structure
 */
export type SutraDecides = boolean;
/**
 * Assigned by the event store on append
 */
export type Seq11 = number;
export type Ts11 = string;
export type ProjectId11 = string;
export type UnitId13 = string | null;
export type Type11 = "structure_written";
/**
 * Assigned by the event store on append
 */
export type Seq12 = number;
export type Ts12 = string;
export type ProjectId12 = string;
export type UnitId14 = string | null;
export type Type12 = "unit_created";
export type ParentId = string | null;
export type Depth = number;
export type Title5 = string;
export type Path3 = string;
/**
 * Assigned by the event store on append
 */
export type Seq13 = number;
export type Ts13 = string;
export type ProjectId13 = string;
export type UnitId15 = string | null;
export type Type13 = "child_identity_written";
/**
 * The parent unit whose S5 wrote it
 */
export type WrittenBy = string;
/**
 * Assigned by the event store on append
 */
export type Seq14 = number;
export type Ts14 = string;
export type ProjectId14 = string;
export type UnitId16 = string | null;
export type Type14 = "unit_kind_changed";
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "UnitKind".
 */
export type UnitKind = "leaf" | "viable";
/**
 * Assigned by the event store on append
 */
export type Seq15 = number;
export type Ts15 = string;
export type ProjectId15 = string;
export type UnitId17 = string | null;
export type Type15 = "contract_signed";
/**
 * Assigned by the event store on append
 */
export type Seq16 = number;
export type Ts16 = string;
export type ProjectId16 = string;
export type UnitId18 = string | null;
export type Type16 = "contract_review_requested";
export type ParentUnitId = string;
export type CriterionId = string;
export type Trigger = "repeated_failure" | "leaf_blocked" | "continues_exhausted" | "empty_note";
export type Reason4 = string;
/**
 * Assigned by the event store on append
 */
export type Seq17 = number;
export type Ts17 = string;
export type ProjectId17 = string;
export type UnitId19 = string | null;
export type Type17 = "contract_reviewed";
export type ParentUnitId1 = string;
export type RequestSeq = number;
export type Decision = "revise" | "guide" | "escalate";
export type Notes3 = string;
/**
 * Assigned by the event store on append
 */
export type Seq18 = number;
export type Ts18 = string;
export type ProjectId18 = string;
export type UnitId20 = string | null;
export type Type18 = "unit_held";
/**
 * What it is blocked on, user-facing (the unit's own words)
 */
export type Reason5 = string;
export type Needs = "note_or_stop";
/**
 * Assigned by the event store on append
 */
export type Seq19 = number;
export type Ts19 = string;
export type ProjectId19 = string;
export type UnitId21 = string | null;
export type Type19 = "unit_released";
export type By = "note" | "stop" | "new_work";
/**
 * The human's note when by == 'note'
 */
export type Note1 = string;
/**
 * Assigned by the event store on append
 */
export type Seq20 = number;
export type Ts20 = string;
export type ProjectId20 = string;
export type UnitId22 = string | null;
export type Type20 = "analysis_recorded";
/**
 * One sentence
 */
export type Goal5 = string;
/**
 * Who reads or uses the result, and what they need from it
 */
export type Reader2 = string;
/**
 * @minItems 1
 */
export type Acceptance2 = [AcceptanceCriterion, ...AcceptanceCriterion[]];
/**
 * Assigned by the event store on append
 */
export type Seq21 = number;
export type Ts21 = string;
export type ProjectId21 = string;
export type UnitId23 = string | null;
export type Type21 = "split_proposed";
export type MidWork = boolean;
/**
 * Assigned by the event store on append
 */
export type Seq22 = number;
export type Ts22 = string;
export type ProjectId22 = string;
export type UnitId24 = string | null;
export type Type22 = "split_weighed";
/**
 * False when settling what the parts share already did most of the job, or when what the split buys isn't worth what it adds
 */
export type Divide = boolean;
/**
 * One line: what is still to be done once the shared decisions are made, and how much of the job that is
 */
export type Left = string;
/**
 * One line: what the user gets for what the split costs more
 */
export type Buys = string;
/**
 * One plain line a person reads
 */
export type Reason6 = string;
export type ExtraCalls = number;
export type DecidedBy = string;
/**
 * Assigned by the event store on append
 */
export type Seq23 = number;
export type Ts23 = string;
export type ProjectId23 = string;
export type UnitId25 = string | null;
export type Type23 = "split_decided";
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "Verdict".
 */
export type Verdict = "approve" | "reject" | "counter";
/**
 * A short explanation in plain words; in a reject also what the unit does instead
 */
export type Reason7 = string;
/**
 * Only in a reject: the split is right but its plan isn't. The unit corrects the plan as the reason says and proposes again
 */
export type Again = boolean;
export type Axis1 = string;
/**
 * v0.1's split rubric. Old projects still show their scores; new verdicts follow the fit.
 *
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
export type Note2 = string;
export type Scores = FactorScore[];
/**
 * The parent unit whose S3 judged it
 */
export type DecidedBy1 = string;
/**
 * Assigned by the event store on append
 */
export type Seq24 = number;
export type Ts24 = string;
export type ProjectId24 = string;
export type UnitId26 = string | null;
export type Type24 = "limit_reported";
export type ReportId = string;
export type Done = string;
export type Left1 = string;
/**
 * What the worker already tried against it
 */
export type Tried = string;
export type ContextUsed = number;
export type ContextWindow = number;
export type Turns1 = number;
export type FailedChecks = number;
export type SameFailure = string[];
export type Files1 = number;
export type RefusedBefore = number;
/**
 * Assigned by the event store on append
 */
export type Seq25 = number;
export type Ts25 = string;
export type ProjectId25 = string;
export type UnitId27 = string | null;
export type Type25 = "limit_decided";
export type ReportId1 = string;
export type Reason8 = string;
export type Guidance = string;
/**
 * The unit whose S3 decided, or "sutra" when code did
 */
export type DecidedBy2 = string;
/**
 * Assigned by the event store on append
 */
export type Seq26 = number;
export type Ts26 = string;
export type ProjectId26 = string;
export type UnitId28 = string | null;
export type Type26 = "budget_requested";
export type RequestId = string;
export type Reason9 = string;
export type Done1 = string;
export type Left2 = string;
/**
 * What happens to the work without it
 */
export type IfRefused = string;
/**
 * Assigned by the event store on append
 */
export type Seq27 = number;
export type Ts27 = string;
export type ProjectId27 = string;
export type UnitId29 = string | null;
export type Type27 = "budget_request_decided";
export type RequestId1 = string;
export type Reason10 = string;
/**
 * The unit whose S3 decided; "user" when nobody above could pay and the user answered
 */
export type DecidedBy3 = string;
/**
 * Assigned by the event store on append
 */
export type Seq28 = number;
export type Ts28 = string;
export type ProjectId28 = string;
export type UnitId30 = string | null;
export type Type28 = "unit_state_changed";
/**
 * A unit's work state (Q30). Done means FINAL.
 *
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "UnitState".
 */
export type UnitState = "working" | "delivered" | "accepted" | "final";
export type Reason11 = string;
/**
 * Assigned by the event store on append
 */
export type Seq29 = number;
export type Ts29 = string;
export type ProjectId29 = string;
export type UnitId31 = string | null;
export type Type29 = "check_recorded";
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
export type Seq30 = number;
export type Ts30 = string;
export type ProjectId30 = string;
export type UnitId32 = string | null;
export type Type30 = "interface_registered";
/**
 * Assigned by the event store on append
 */
export type Seq31 = number;
export type Ts31 = string;
export type ProjectId31 = string;
export type UnitId33 = string | null;
export type Type31 = "interface_published";
export type InterfaceId = string;
export type Path4 = string;
export type Valid = boolean;
export type Problems = string[];
/**
 * Hash of the published file, so an unchanged re-publish is seen as one
 */
export type Digest = string;
/**
 * Assigned by the event store on append
 */
export type Seq32 = number;
export type Ts32 = string;
export type ProjectId32 = string;
export type UnitId34 = string | null;
export type Type32 = "unit_blocked";
/**
 * Interface ids not yet published
 */
export type WaitingFor = string[];
/**
 * Assigned by the event store on append
 */
export type Seq33 = number;
export type Ts33 = string;
export type ProjectId33 = string;
export type UnitId35 = string | null;
export type Type33 = "unit_unblocked";
/**
 * Assigned by the event store on append
 */
export type Seq34 = number;
export type Ts34 = string;
export type ProjectId34 = string;
export type UnitId36 = string | null;
export type Type34 = "board_decision_posted";
export type Id3 = string;
export type Text1 = string;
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
export type Seq35 = number;
export type Ts35 = string;
export type ProjectId35 = string;
export type UnitId37 = string | null;
export type Type35 = "s2_message_posted";
export type Topic = string;
export type Text2 = string;
export type DeliveredTo = string[];
/**
 * Assigned by the event store on append
 */
export type Seq36 = number;
export type Ts36 = string;
export type ProjectId36 = string;
export type UnitId38 = string | null;
export type Type36 = "conflict_raised";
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
export type Seq37 = number;
export type Ts37 = string;
export type ProjectId37 = string;
export type UnitId39 = string | null;
export type Type37 = "conflict_resolved";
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
export type Seq38 = number;
export type Ts38 = string;
export type ProjectId38 = string;
export type UnitId40 = string | null;
export type Type38 = "progress_reported";
export type Text3 = string;
/**
 * Assigned by the event store on append
 */
export type Seq39 = number;
export type Ts39 = string;
export type ProjectId39 = string;
export type UnitId41 = string | null;
export type Type39 = "deliverable_submitted";
export type Summary1 = string;
export type Paths = string[];
/**
 * Assigned by the event store on append
 */
export type Seq40 = number;
export type Ts40 = string;
export type ProjectId40 = string;
export type UnitId42 = string | null;
export type Type40 = "audit_completed";
/**
 * Stable unit id, e.g. 'u-root' or 'u-3f2a'
 */
export type UnitId43 = string;
/**
 * 'unit' (own S3*) or 'parent' (parent's S3*) or 'root'
 */
export type Level = string;
export type Passed1 = boolean;
export type CriterionId1 = string;
export type Passed2 = boolean;
export type Evidence3 = string;
/**
 * How you checked it: ran = you ran or opened the thing itself and saw it work; read = you judged it from the files; not_possible = the check needs something you don't have (evidence says what), so it isn't passed
 */
export type How = ("ran" | "read" | "not_possible") | null;
/**
 * The user accepted it without a check
 */
export type Accepted = boolean;
/**
 * Only in a focused check, for a criterion you didn't check yourself: the operational units whose own check it rests on
 *
 * Items: Stable unit id, e.g. 'u-root' or 'u-3f2a'
 */
export type RestsOn = string[];
export type Results = CriterionResult[];
export type Summary2 = string;
/**
 * Set by Sutra: '✓ 6/6' or '✗ failed: <criterion title>'
 */
export type Headline = string;
/**
 * On failure at a parent level: which direct children own the problem
 *
 * Items: Stable unit id, e.g. 'u-root' or 'u-3f2a'
 */
export type ReworkFor = string[];
/**
 * On failure, only when the work follows what was planned or agreed (the contract, the split, a shared agreement, a decision) and that itself is wrong: what it says, and what the original requirement or the user says instead
 */
export type PlanFault = string;
/**
 * Up to three changes that would most improve the result for its reader, the most valuable first, even when it passes. Each is one line the user could send as a request
 */
export type CouldBeBetter = string[];
/**
 * Hash of what was audited: files, criteria and the units below
 */
export type Fingerprint = string;
/**
 * No new audit: the last failure, repeated for identical work
 */
export type Repeated = boolean;
/**
 * Assigned by the event store on append
 */
export type Seq41 = number;
export type Ts41 = string;
export type ProjectId41 = string;
export type UnitId44 = string | null;
export type Type41 = "rework_routed";
export type FromUnitId = string;
export type ToUnitId = string;
export type Reason12 = string;
/**
 * What the sending unit must fix itself when it assembles again
 */
export type FixHere = string;
/**
 * What the sending unit decided for all its parts; it stands above what its plan settled
 */
export type Agreed = string;
/**
 * Assigned by the event store on append
 */
export type Seq42 = number;
export type Ts42 = string;
export type ProjectId42 = string;
export type UnitId45 = string | null;
export type Type42 = "integration_completed";
export type Summary3 = string;
/**
 * A file, a folder (its contents) or a glob, relative to your folder, e.g. "u-brief/output/" or "u-model/output/*.csv"
 */
export type Source = string;
/**
 * Where it goes, inside output/. End it with / for a folder; a path without / at the end renames a single file
 */
export type To = string;
/**
 * The copy list Sutra carried out
 */
export type Copies = CopyStep[];
/**
 * Assigned by the event store on append
 */
export type Seq43 = number;
export type Ts43 = string;
export type ProjectId43 = string;
export type UnitId46 = string | null;
export type Type43 = "estimate_recorded";
/**
 * The unit has split: this is what it still has to do itself from then on
 */
export type OwnWork = boolean;
export type ByUnitId = string;
/**
 * The VSM roles that run as agent sessions. Each (unit, role) pair is one CLI session.
 *
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "Role".
 */
export type Role = "leaf" | "s2" | "s3" | "s3*" | "s4" | "s5";
export type Reason13 = string;
/**
 * seq of the unit's estimate this one replaces
 */
export type Revises = number | null;
/**
 * Assigned by the event store on append
 */
export type Seq44 = number;
export type Ts44 = string;
export type ProjectId44 = string;
export type UnitId47 = string | null;
export type Type44 = "budget_planned";
export type UnitId48 = string;
/**
 * Why the grant isn't the expected amount; empty when it is
 */
export type Reason14 = string;
/**
 * The new units
 */
export type Units4 = PlannedUnit[];
/**
 * Assigned by the event store on append
 */
export type Seq45 = number;
export type Ts45 = string;
export type ProjectId45 = string;
export type UnitId49 = string | null;
export type Type45 = "shortage_accepted";
export type By1 = "user";
/**
 * seq of the event with the plan: design_proposed, structure_written, split_decided or change_routed
 */
export type PlanSeq = number;
/**
 * Assigned by the event store on append
 */
export type Seq46 = number;
export type Ts46 = string;
export type ProjectId46 = string;
export type UnitId50 = string | null;
export type Type46 = "budget_allocated";
/**
 * None for the project's top-level budget
 */
export type FromUnitId1 = string | null;
/**
 * Assigned by the event store on append
 */
export type Seq47 = number;
export type Ts47 = string;
export type ProjectId47 = string;
export type UnitId51 = string | null;
export type Type47 = "budget_consumed";
/**
 * Assigned by the event store on append
 */
export type Seq48 = number;
export type Ts48 = string;
export type ProjectId48 = string;
export type UnitId52 = string | null;
export type Type48 = "budget_returned";
export type ToUnitId1 = string;
/**
 * Assigned by the event store on append
 */
export type Seq49 = number;
export type Ts49 = string;
export type ProjectId49 = string;
export type UnitId53 = string | null;
export type Type49 = "reserve_drawn";
export type FromUnitId2 = string;
export type Reason15 = string;
/**
 * Assigned by the event store on append
 */
export type Seq50 = number;
export type Ts50 = string;
export type ProjectId50 = string;
export type UnitId54 = string | null;
export type Type50 = "budget_topped_up";
export type ChangeRequestId = string | null;
/**
 * Why, when not a change request (e.g. 'root low on turns: granted')
 */
export type Reason16 = string;
/**
 * Assigned by the event store on append
 */
export type Seq51 = number;
export type Ts51 = string;
export type ProjectId51 = string;
export type UnitId55 = string | null;
export type Type51 = "algedonic_signal_raised";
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
export type Seq52 = number;
export type Ts52 = string;
export type ProjectId52 = string;
export type UnitId56 = string | null;
export type Type52 = "approval_requested";
export type ApprovalId = string;
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "ApprovalKind".
 */
export type ApprovalKind = "design" | "permission" | "escalation" | "signal" | "change_request";
export type Title6 = string;
export type Detail1 = string;
export type ToolName = string | null;
export type ToolInput = {
  [k: string]: unknown;
} | null;
export type Options1 = string[];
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
export type Seq53 = number;
export type Ts53 = string;
export type ProjectId53 = string;
export type UnitId57 = string | null;
export type Type53 = "approval_resolved";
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
export type Note3 = string;
/**
 * Assigned by the event store on append
 */
export type Seq54 = number;
export type Ts54 = string;
export type ProjectId54 = string;
export type UnitId58 = string | null;
export type Type54 = "policy_violation_blocked";
export type ToolName1 = string;
export type Detail2 = string;
/**
 * Assigned by the event store on append
 */
export type Seq55 = number;
export type Ts55 = string;
export type ProjectId55 = string;
export type UnitId59 = string | null;
export type Type55 = "agent_call_started";
export type CallId = string;
export type SessionId = string;
export type Model = string;
export type Purpose = string;
/**
 * The call whose job this call does a part of, or joins
 */
export type ParentCallId = string;
/**
 * The part's title; empty on the call that joins the parts
 */
export type Part = string;
/**
 * The routed changes and limit decisions (their seq) this turn takes up
 */
export type Handles = number[];
/**
 * The unit whose function ran the call: a worker has no S2-S5 of its own, so an S2, S3, S3*, S4 or S5 call on a worker is its parent's. None (logs from before the field): the same as unit_id
 */
export type ActingUnitId = string | null;
/**
 * The unit the call is about when that isn't unit_id: a parent's call about one of its units (a child identity, a contract review, a split judgement). None: unit_id
 */
export type AboutUnitId = string | null;
/**
 * Assigned by the event store on append
 */
export type Seq56 = number;
export type Ts56 = string;
export type ProjectId56 = string;
export type UnitId60 = string | null;
export type Type56 = "role_split";
/**
 * The call that answered with the split
 */
export type CallId1 = string;
export type Purpose1 = string;
/**
 * One or two plain words: what the job differs along, e.g. area, kind of check
 */
export type Axis2 = string;
/**
 * One plain line a person reads: why one go isn't good enough
 */
export type Reason17 = string;
/**
 * At most 5 words; a person reads it
 */
export type Title7 = string;
/**
 * What this part does, and what it must know that the inputs it covers don't say
 */
export type Brief = string;
/**
 * Ids from the list of what parts can cover
 */
export type Covers = string[];
export type Parts = JobPart[];
/**
 * Assigned by the event store on append
 */
export type Seq57 = number;
export type Ts57 = string;
export type ProjectId57 = string;
export type UnitId61 = string | null;
export type Type57 = "agent_call_finished";
export type CallId2 = string;
export type Ok = boolean;
export type CostUsd1 = number;
export type Turns2 = number;
export type DurationMs = number;
export type Error = string;
/**
 * The CLI session's running total after this call (None: not known, or before v0.2)
 */
export type SessionTotalUsd = number | null;
/**
 * The most this call held in its context at once
 */
export type ContextTokens = number | null;
/**
 * How much its model can hold
 */
export type ContextWindow1 = number | null;
/**
 * Assigned by the event store on append
 */
export type Seq58 = number;
export type Ts58 = string;
export type ProjectId58 = string;
export type UnitId62 = string | null;
export type Type58 = "driver_failed";
/**
 * Seq of the event the driver was handling
 */
export type TriggerSeq = number;
export type Error1 = string;
export type Retryable = boolean;
/**
 * Assigned by the event store on append
 */
export type Seq59 = number;
export type Ts59 = string;
export type ProjectId59 = string;
export type UnitId63 = string | null;
export type Type59 = "driver_retried";
/**
 * Seq of the DriverFailed being retried
 */
export type FailureSeq = number;
/**
 * Assigned by the event store on append
 */
export type Seq60 = number;
export type Ts60 = string;
export type ProjectId60 = string;
export type UnitId64 = string | null;
export type Type60 = "rate_limit_paused";
export type ResumeAt = string | null;
export type Detail3 = string;
/**
 * Assigned by the event store on append
 */
export type Seq61 = number;
export type Ts61 = string;
export type ProjectId61 = string;
export type UnitId65 = string | null;
export type Type61 = "rate_limit_resumed";
/**
 * Assigned by the event store on append
 */
export type Seq62 = number;
export type Ts62 = string;
export type ProjectId62 = string;
export type UnitId66 = string | null;
export type Type62 = "follow_up_received";
export type FollowUpId = string;
export type Text4 = string;
/**
 * Assigned by the event store on append
 */
export type Seq63 = number;
export type Ts63 = string;
export type ProjectId63 = string;
export type UnitId67 = string | null;
export type Type63 = "follow_up_classified";
export type FollowUpId1 = string;
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "FollowUpKind".
 */
export type FollowUpKind = "question" | "change_request";
export type Reason18 = string;
/**
 * True if the change alters what the product is
 */
export type IdentityChange = boolean;
export type OverriddenByUser = boolean;
/**
 * Assigned by the event store on append
 */
export type Seq64 = number;
export type Ts64 = string;
export type ProjectId64 = string;
export type UnitId68 = string | null;
export type Type64 = "question_answered";
export type FollowUpId2 = string;
export type Answer = string;
/**
 * Assigned by the event store on append
 */
export type Seq65 = number;
export type Ts65 = string;
export type ProjectId65 = string;
export type UnitId69 = string | null;
export type Type65 = "change_request_queued";
export type ChangeRequestId2 = string;
export type FollowUpId3 = string;
export type Text5 = string;
export type Position = number;
/**
 * Assigned by the event store on append
 */
export type Seq66 = number;
export type Ts66 = string;
export type ProjectId66 = string;
export type UnitId70 = string | null;
export type Type66 = "change_request_edited";
export type ChangeRequestId3 = string;
export type Text6 = string;
/**
 * Assigned by the event store on append
 */
export type Seq67 = number;
export type Ts67 = string;
export type ProjectId67 = string;
export type UnitId71 = string | null;
export type Type67 = "change_request_withdrawn";
export type ChangeRequestId4 = string;
/**
 * Assigned by the event store on append
 */
export type Seq68 = number;
export type Ts68 = string;
export type ProjectId68 = string;
export type UnitId72 = string | null;
export type Type68 = "change_request_started";
export type ChangeRequestId5 = string;
/**
 * Assigned by the event store on append
 */
export type Seq69 = number;
export type Ts69 = string;
export type ProjectId69 = string;
export type UnitId73 = string | null;
export type Type69 = "change_routed";
export type ChangeRequestId6 = string;
/**
 * Stable unit id, e.g. 'u-root' or 'u-3f2a'
 */
export type AtUnitId = string;
export type ToExistingChild = string | null;
export type Reason19 = string;
/**
 * Assigned by the event store on append
 */
export type Seq70 = number;
export type Ts70 = string;
export type ProjectId70 = string;
export type UnitId74 = string | null;
export type Type70 = "change_request_completed";
export type ChangeRequestId7 = string;
/**
 * Assigned by the event store on append
 */
export type Seq71 = number;
export type Ts71 = string;
export type ProjectId71 = string;
export type UnitId75 = string | null;
export type Type71 = "workspace_snapshotted";
export type Commit = string;
export type Label1 = string;
/**
 * Assigned by the event store on append
 */
export type Seq72 = number;
export type Ts72 = string;
export type ProjectId72 = string;
export type UnitId76 = string | null;
export type Type72 = "workspace_rolled_back";
export type ToCommit = string;
/**
 * Assigned by the event store on append
 */
export type Seq73 = number;
export type Ts73 = string;
export type ProjectId73 = string;
export type UnitId77 = string | null;
export type Type73 = "deliverable_manifest_written";
export type Name5 = string;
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
export type Summary4 = string;
/**
 * Assigned by the event store on append
 */
export type Seq74 = number;
export type Ts74 = string;
export type ProjectId74 = string;
export type UnitId78 = string | null;
export type Type74 = "deliverable_run_started";
export type RunId = string;
export type Index = number;
export type Command = string;
/**
 * Assigned by the event store on append
 */
export type Seq75 = number;
export type Ts75 = string;
export type ProjectId75 = string;
export type UnitId79 = string | null;
export type Type75 = "deliverable_run_finished";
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
export type Seq76 = number;
export type Ts76 = string;
export type ProjectId76 = string;
export type UnitId80 = string | null;
export type Type76 = "failure_analysed";
/**
 * Items: Stable unit id, e.g. 'u-root' or 'u-3f2a'
 */
export type FailedUnitIds = string[];
/**
 * One short sentence (about 20 words at most) a person reads first
 */
export type Cause = string;
/**
 * Optional: a few Markdown bullets with what the log shows
 */
export type Details = string;
/**
 * Items: Stable unit id, e.g. 'u-root' or 'u-3f2a'
 */
export type CompletedUnitIds = string[];
export type Title8 = string;
/**
 * The change request text the user can send as-is
 */
export type ChangeRequest = string;
export type Suggestions = SuggestedFix[];
/**
 * Assigned by the event store on append
 */
export type Seq77 = number;
export type Ts77 = string;
export type ProjectId77 = string;
export type UnitId81 = string | null;
export type Type77 = "run_report_written";
export type Path5 = string;
/**
 * A run that ended early: the folder with what exists so far
 */
export type Unfinished = string;
export type Kind1 = "event" | "backlog_done" | "ping" | "run_output" | "agent_step";
export type Event1 =
  | (
      | ProjectCreated
      | ProjectStatusChanged
      | ProjectPaused
      | ProjectResumed
      | ProjectCancelled
      | IntakeQuestionsAsked
      | IntakeAnswered
      | AttachmentsAdded
      | IdentityProposed
      | DesignProposed
      | DesignDecided
      | StructureWritten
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
      | SplitWeighed
      | SplitDecided
      | LimitReported
      | LimitDecided
      | BudgetRequested
      | BudgetRequestDecided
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
      | EstimateRecorded
      | BudgetPlanned
      | ShortageAccepted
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
      | RoleSplit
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
export type Text7 = string;
export type ProjectId78 = string;
export type UnitId82 = string;
/**
 * AgentCallStarted.call_id of the call this step belongs to
 */
export type CallId3 = string;
/**
 * Position in the call, from 0; orders steps with equal ts
 */
export type Index1 = number;
export type Ts78 = string;
export type Kind2 = "tool" | "text" | "result";
/**
 * Tool name as the CLI gives it, e.g. Bash, mcp__sutra__submit_deliverable
 */
export type Tool = string;
/**
 * Pairs a `result` with its `tool` step
 */
export type ToolUseId = string;
export type Summary5 = string;
/**
 * `result` steps only: false when the tool call failed
 */
export type Ok1 = boolean | null;
export type Id5 = string;
export type Name6 = string;
export type Goal6 = string;
export type Workspace1 = string;
export type NeedsApproval = number;
export type CreatedAt = string;
export type LastEventSeq = number;
export type Name7 = string;
export type Goal7 = string;
/**
 * Existing folder, or a new folder to create
 */
export type Workspace2 = string;
/**
 * upload_ids from POST /api/uploads
 *
 * @maxItems 10
 */
export type Attachments = string[];
/**
 * One per question; "" (or a missing one) means use its default
 */
export type Answers1 = string[];
/**
 * 'Anything else?': free notes for the design
 */
export type Notes4 = string;
/**
 * upload_ids from POST /api/uploads
 *
 * @maxItems 10
 */
export type Attachments1 = string[];
export type Approved2 = boolean;
export type EditNotes1 = string;
/**
 * With approved=true, when a warning says the plan isn't feasible: the user knows and goes on anyway. Without it the user is asked before the work starts
 */
export type GoOn = boolean;
/**
 * With approved=false: redesign, not bound by the user's structure (the 'let Sutra decide' quick fix)
 */
export type SutraDecides1 = boolean;
/**
 * upload_ids from POST /api/uploads
 *
 * @maxItems 10
 */
export type Attachments2 = string[];
export type Text8 = string;
/**
 * upload_ids from POST /api/uploads
 *
 * @maxItems 10
 */
export type Attachments3 = string[];
export type Text9 = string;
export type Action = "pause" | "resume" | "cancel";
export type UnitId83 = string | null;
export type Approved3 = boolean;
export type Choice1 = string;
export type Note4 = string;
/**
 * upload_ids from POST /api/uploads
 *
 * @maxItems 10
 */
export type Attachments4 = string[];
export type ClaudeCliFound = boolean;
export type ClaudeCliVersion = string;
export type LoggedIn = boolean;
export type Detail4 = string;
export type MaxDepth = number;
export type MaxConcurrentCalls = number;
/**
 * Kept by a unit that splits when an estimate is missing
 */
export type ReserveFraction = number;
/**
 * Of the project's budget: once replanning for lack of budget has cost this much, the user is asked instead
 */
export type ReplanShare = number;
export type LowBudgetFraction = number;
export type RepeatedAuditFailures = number;
/**
 * Retries per failed CLI call (Q54)
 */
export type CallRetries = number;
/**
 * Keep finished work and offer it to new projects (sutra/library)
 */
export type LibraryEnabled = boolean;
/**
 * Most turns a worker gets to check and improve its first version before the audit (0: none)
 */
export type ImproveRounds = number;
/**
 * How a unit that split is checked against its own criteria: everything again from the evidence, or in full only what its parts' checks don't show and what crosses between them
 */
export type ParentCheck = "full" | "focused";
/**
 * Reports of a limit one worker may make before a person is asked
 */
export type LimitReports = number;
/**
 * The observer's own spend cap per project (docs/observer.md); never the run's budget
 */
export type ObserverCapUsd = number;
/**
 * What an estimate rests on, best first.
 *
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "EstimateBasis".
 */
export type EstimateBasis1 = "past_outcomes" | "observed_rates" | "breakdown" | "fallback";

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
  options?: Options;
  default?: Default;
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
  notes?: Notes;
}
/**
 * Files the user attached to one message, appended just before the message's own event.
 *
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "AttachmentsAdded".
 */
export interface AttachmentsAdded {
  seq?: Seq7;
  ts: Ts7;
  project_id: ProjectId7;
  unit_id?: UnitId7;
  type?: Type7;
  message_ref: MessageRef;
  files: Files;
}
/**
 * A file the user attached to a message, copied into the workspace's inputs/ (read-only to units).
 *
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "AttachedFile".
 */
export interface AttachedFile {
  path: Path;
  name: Name1;
  kind: AttachmentKind;
  converted?: Converted;
  annotated_of?: AnnotatedOf;
  note?: Note;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "IdentityProposed".
 */
export interface IdentityProposed {
  seq?: Seq8;
  ts: Ts8;
  project_id: ProjectId8;
  unit_id?: UnitId8;
  type?: Type8;
  identity: IdentityStatement;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "IdentityStatement".
 */
export interface IdentityStatement {
  tascoi: Tascoi;
  statement: Statement;
  summary?: Summary;
  /**
   * How the user said to divide the work, if they did (binding on S3)
   */
  user_structure?: UserStructure | null;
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
 * How the user said the work must be divided, extracted from the goal, the intake answers, the notes and the
 * edit notes. Binding on S3 (decision 7). Empty (stated=false) when the user said nothing about it.
 *
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "UserStructure".
 */
export interface UserStructure {
  stated?: Stated;
  split?: Split;
  count?: Count;
  units?: Units;
  sub_splits?: SubSplits;
  quote?: Quote;
}
/**
 * One unit as the user named it (intake redesign, decisions 7 and 9).
 *
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "UserUnit".
 */
export interface UserUnit {
  title: Title;
  goal?: Goal1;
}
/**
 * Deeper levels: a top-level unit's title -> the units it must split into
 */
export interface SubSplits {
  [k: string]: UserUnit[];
}
/**
 * The full intake design awaiting the user's approval: S4 analysis + root S3's first structure.
 *
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "DesignProposed".
 */
export interface DesignProposed {
  seq?: Seq9;
  ts: Ts9;
  project_id: ProjectId9;
  unit_id?: UnitId9;
  type?: Type9;
  analysis: S4Analysis;
  contract: Contract;
  /**
   * Root S3's first structure. None = the root stays a leaf unit and does the work itself. On approval the engine applies the split only when this is set.
   */
  structure?: SplitProposal | null;
  /**
   * None in old logs, and when nothing was estimated for a job one unit does alone
   */
  plan?: DesignPlan | null;
  warnings?: Warnings;
}
/**
 * Activities, the axes the work differs along and how well one worker fits it, or the impact of a change.
 *
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "S4Analysis".
 */
export interface S4Analysis {
  activities: Activities;
  axes?: Axes;
  fit?: Fit | null;
  limits?: Limits;
  /**
   * The simplest thing that deals with the limits; go_on when there are none
   */
  remedy?: Remedy | null;
  /**
   * What one worker needs for the whole job, or for what is left of it, also when you advise a split
   */
  alone?: ResourceEstimate | null;
  notes?: Notes1;
  affected_unit_ids?: AffectedUnitIds;
  reuse?: Reuse;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "Activity".
 */
export interface Activity {
  name: Name2;
  description: Description;
}
/**
 * Something that changes who should do the work, or how, as you move along it.
 *
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "Axis".
 */
export interface Axis {
  name: Name3;
  evidence?: Evidence;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "Fit".
 */
export interface Fit {
  chance: Chance;
  reason: Reason1;
}
/**
 * What stops one worker from doing a job well. Difficulty, the number of requirements and how many of them are tied
 * together are no limits by themselves.
 *
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "Limit".
 */
export interface Limit {
  kind: LimitKind;
  evidence: Evidence1;
  threatens?: Threatens;
}
/**
 * What a unit's whole job needs, what is already spent included (own_work: what the unit still has to do itself),
 * whatever there is to spend. Code works out what remains. It is never changed to match a budget.
 *
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "ResourceEstimate".
 */
export interface ResourceEstimate {
  minimum: BudgetBundle;
  expected: BudgetBundle;
  high: BudgetBundle;
  activities: Activities1;
  assumptions?: Assumptions;
  uncertainty?: Uncertainty;
  basis: EstimateBasis;
  evidence?: Evidence2;
  shared_risks?: SharedRisks;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "EstimatedActivity".
 */
export interface EstimatedActivity {
  driver: CostDriver;
  work: Work;
}
/**
 * S4's decision on one library item it was shown (sutra/library). The rest is filled in by Sutra.
 *
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "ReuseChoice".
 */
export interface ReuseChoice {
  item_id: ItemId;
  use: Use;
  why: Why1;
  kind?: Kind;
  title?: Title1;
  from_project?: FromProject;
  path?: Path1;
  facts?: Facts;
}
/**
 * Agreement between a parent's S3 and a child unit (Q8, Q41).
 */
export interface Contract {
  id: Id;
  unit_id: UnitId10;
  goal: Goal2;
  reader?: Reader;
  acceptance: Acceptance;
  budget: BudgetBundle;
  provides?: Provides;
  consumes?: Consumes;
  inputs?: Inputs;
  notes?: Notes2;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "AcceptanceCriterion".
 */
export interface AcceptanceCriterion {
  id: Id1;
  title?: Title2;
  description: Description1;
  check?: Check;
  serves?: Serves;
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
  unit_id: UnitId11;
  reason: Reason2;
  driver: Driver;
  order?: Order;
  /**
   * What stops one worker: the reason to split at all
   */
  limit?: Limit | null;
  settled?: Settled;
  children: Children;
  interfaces?: Interfaces;
  keep_completed_work?: KeepCompletedWork;
  kept?: Kept;
  join?: Join;
  /**
   * What the splitting unit still has to do itself from now on
   */
  own_work?: ResourceEstimate | null;
  no_own_work?: NoOwnWork;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "ProposedChild".
 */
export interface ProposedChild {
  key?: Key;
  title: Title3;
  goal: Goal3;
  reader?: Reader1;
  acceptance: Acceptance1;
  /**
   * What this unit's work needs
   */
  estimate?: ResourceEstimate | null;
  no_estimate?: NoEstimate;
  budget: BudgetBundle1;
  provides?: Provides1;
  consumes?: Consumes1;
  inputs?: Inputs1;
}
/**
 * A budget: estimated cost, agent turns and wall-clock time (Q24).
 */
export interface BudgetBundle1 {
  cost_usd: CostUsd;
  turns: Turns;
  seconds: Seconds;
}
/**
 * An artifact one operational unit provides through S2 (Q37a). Consumers never see the provider.
 *
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "InterfaceSpec".
 */
export interface InterfaceSpec {
  id: Id2;
  name: Name4;
  description: Description2;
  path: Path2;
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
 * What the design comes to with the budget as it is: what budget_planned will say when it is approved unchanged.
 *
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "DesignPlan".
 */
export interface DesignPlan {
  own: BudgetBundle2;
  pot: BudgetBundle3;
  unallocated: BudgetBundle4;
  cases: Cases;
  short: BudgetBundle5;
  short_minimum: BudgetBundle6;
  units?: Units1;
}
/**
 * A budget: estimated cost, agent turns and wall-clock time (Q24).
 */
export interface BudgetBundle2 {
  cost_usd: CostUsd;
  turns: Turns;
  seconds: Seconds;
}
/**
 * A budget: estimated cost, agent turns and wall-clock time (Q24).
 */
export interface BudgetBundle3 {
  cost_usd: CostUsd;
  turns: Turns;
  seconds: Seconds;
}
/**
 * A budget: estimated cost, agent turns and wall-clock time (Q24).
 */
export interface BudgetBundle4 {
  cost_usd: CostUsd;
  turns: Turns;
  seconds: Seconds;
}
/**
 * By dimension: cost_usd, turns
 */
export interface Cases {
  [k: string]: Case;
}
/**
 * A budget: estimated cost, agent turns and wall-clock time (Q24).
 */
export interface BudgetBundle5 {
  cost_usd: CostUsd;
  turns: Turns;
  seconds: Seconds;
}
/**
 * A budget: estimated cost, agent turns and wall-clock time (Q24).
 */
export interface BudgetBundle6 {
  cost_usd: CostUsd;
  turns: Turns;
  seconds: Seconds;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "DesignUnit".
 */
export interface DesignUnit {
  key: Key1;
  grant: BudgetBundle;
  reason?: Reason3;
}
/**
 * A user structure that can't be done as stated (decision 11), with its quick fixes.
 *
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "DesignWarning".
 */
export interface DesignWarning {
  code: Code;
  text: Text;
  fixes?: Fixes;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "QuickFix".
 */
export interface QuickFix {
  kind: QuickFixKind;
  label: Label;
  /**
   * raise_budget: the new project total
   */
  budget?: BudgetBundle | null;
  units?: Units2;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "DesignDecided".
 */
export interface DesignDecided {
  seq?: Seq10;
  ts: Ts10;
  project_id: ProjectId10;
  unit_id?: UnitId12;
  type?: Type10;
  approved: Approved;
  edit_notes?: EditNotes;
  /**
   * Set on approval when the user changed the structure. split=False: the root does the work and starts at once. split=True: root S3 writes the contracts (StructureWritten), then the split is applied.
   */
  structure?: StructureEdit | null;
  /**
   * The new project total after 'raise the budget'
   */
  budget?: BudgetBundle | null;
  sutra_decides?: SutraDecides;
}
/**
 * The user's edited structure at the design approval (decision 8).
 *
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "StructureEdit".
 */
export interface StructureEdit {
  split: Split1;
  units?: Units3;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "UnitEdit".
 */
export interface UnitEdit {
  title: Title4;
  goal?: Goal4;
}
/**
 * Root S3's contracts for the user's edited structure (decision 10). The engine signs the root contract
 * (this one, or the design's when None) and applies the split. No second approval.
 *
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "StructureWritten".
 */
export interface StructureWritten {
  seq?: Seq11;
  ts: Ts11;
  project_id: ProjectId11;
  unit_id?: UnitId13;
  type?: Type11;
  structure: SplitProposal;
  contract?: Contract1 | null;
}
/**
 * Agreement between a parent's S3 and a child unit (Q8, Q41).
 *
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "Contract".
 */
export interface Contract1 {
  id: Id;
  unit_id: UnitId10;
  goal: Goal2;
  reader?: Reader;
  acceptance: Acceptance;
  budget: BudgetBundle;
  provides?: Provides;
  consumes?: Consumes;
  inputs?: Inputs;
  notes?: Notes2;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "UnitCreated".
 */
export interface UnitCreated {
  seq?: Seq12;
  ts: Ts12;
  project_id: ProjectId12;
  unit_id?: UnitId14;
  type?: Type12;
  parent_id: ParentId;
  depth: Depth;
  title: Title5;
  path: Path3;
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
  seq?: Seq13;
  ts: Ts13;
  project_id: ProjectId13;
  unit_id?: UnitId15;
  type?: Type13;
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
  seq?: Seq14;
  ts: Ts14;
  project_id: ProjectId14;
  unit_id?: UnitId16;
  type?: Type14;
  kind: UnitKind;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "ContractSigned".
 */
export interface ContractSigned {
  seq?: Seq15;
  ts: Ts15;
  project_id: ProjectId15;
  unit_id?: UnitId17;
  type?: Type15;
  contract: Contract1;
}
/**
 * The parent's S3 is asked to review a child's contract (unit_id = the child).
 *
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "ContractReviewRequested".
 */
export interface ContractReviewRequested {
  seq?: Seq16;
  ts: Ts16;
  project_id: ProjectId16;
  unit_id?: UnitId18;
  type?: Type16;
  parent_unit_id: ParentUnitId;
  criterion_id?: CriterionId;
  trigger: Trigger;
  reason: Reason4;
}
/**
 * The parent's S3 decision on a review (unit_id = the child). `revise` is followed by ContractSigned events.
 *
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "ContractReviewed".
 */
export interface ContractReviewed {
  seq?: Seq17;
  ts: Ts17;
  project_id: ProjectId17;
  unit_id?: UnitId19;
  type?: Type17;
  parent_unit_id: ParentUnitId1;
  request_seq: RequestSeq;
  decision: Decision;
  notes?: Notes3;
}
/**
 * A unit waits on a human: it can't go on, and an empty "continue" changed nothing (unit_id = the unit).
 * Raised once per hold; never again without a UnitReleased in between.
 *
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "UnitHeld".
 */
export interface UnitHeld {
  seq?: Seq18;
  ts: Ts18;
  project_id: ProjectId18;
  unit_id?: UnitId20;
  type?: Type18;
  reason: Reason5;
  needs?: Needs;
}
/**
 * The hold ended (unit_id = the unit): the human sent a note or stopped it, or new work reached it.
 *
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "UnitReleased".
 */
export interface UnitReleased {
  seq?: Seq19;
  ts: Ts19;
  project_id: ProjectId19;
  unit_id?: UnitId21;
  type?: Type19;
  by: By;
  note?: Note1;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "AnalysisRecorded".
 */
export interface AnalysisRecorded {
  seq?: Seq20;
  ts: Ts20;
  project_id: ProjectId20;
  unit_id?: UnitId22;
  type?: Type20;
  analysis: S4Analysis;
  /**
   * At intake, when one worker fits: S4's draft of the root contract. Root S3 signs it without a call if it passes the checks
   */
  draft?: ContractDraft | null;
}
/**
 * S4's contract for work one unit does alone; root S3 signs it without a call of its own.
 *
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "ContractDraft".
 */
export interface ContractDraft {
  goal: Goal5;
  reader?: Reader2;
  acceptance: Acceptance2;
  /**
   * The whole job
   */
  estimate?: ResourceEstimate | null;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "SplitProposed".
 */
export interface SplitProposed {
  seq?: Seq21;
  ts: Ts21;
  project_id: ProjectId21;
  unit_id?: UnitId23;
  type?: Type21;
  proposal: SplitProposal;
  mid_work?: MidWork;
}
/**
 * A split was compared with one worker after its plan was made (unit_id = the unit that would split).
 *
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "SplitWeighed".
 */
export interface SplitWeighed {
  seq?: Seq22;
  ts: Ts22;
  project_id: ProjectId22;
  unit_id?: UnitId24;
  type?: Type22;
  weighing: SplitWeighing;
  /**
   * The limit the split answers: the plan's own, or else S4's
   */
  limit?: Limit | null;
  decided_by: DecidedBy;
}
/**
 * A split looked at again once its plan exists: is what the plan leaves open still worth dividing?
 *
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "SplitWeighing".
 */
export interface SplitWeighing {
  divide: Divide;
  left: Left;
  buys?: Buys;
  reason: Reason6;
  alone?: BudgetBundle | null;
  divided?: BudgetBundle | null;
  extra_calls?: ExtraCalls;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "SplitDecided".
 */
export interface SplitDecided {
  seq?: Seq23;
  ts: Ts23;
  project_id: ProjectId23;
  unit_id?: UnitId25;
  type?: Type23;
  verdict: RubricVerdict;
  decided_by: DecidedBy1;
}
/**
 * S3's judgement of a split proposal (Q25). Logged in full for future learning.
 *
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "RubricVerdict".
 */
export interface RubricVerdict {
  verdict: Verdict;
  reason: Reason7;
  again?: Again;
  counter?: SplitProposal | null;
  top_up?: BudgetBundle | null;
  fit?: Fit | null;
  axis?: Axis1;
  scores?: Scores;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "FactorScore".
 */
export interface FactorScore {
  factor: RubricFactor;
  score: Score;
  note: Note2;
}
/**
 * A worker says what stops it, not what structure it wants. It waits until its parent decides (the root: itself).
 *
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "LimitReported".
 */
export interface LimitReported {
  seq?: Seq24;
  ts: Ts24;
  project_id: ProjectId24;
  unit_id?: UnitId26;
  type?: Type24;
  report_id: ReportId;
  limit: Limit;
  done: Done;
  left: Left1;
  tried?: Tried;
  facts?: LimitFacts;
}
/**
 * What the log says about a worker when it reports a limit. Counted by Sutra, never by the worker.
 *
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "LimitFacts".
 */
export interface LimitFacts {
  context_used?: ContextUsed;
  context_window?: ContextWindow;
  turns?: Turns1;
  spent?: BudgetBundle;
  expected?: BudgetBundle | null;
  failed_checks?: FailedChecks;
  same_failure?: SameFailure;
  files?: Files1;
  refused_before?: RefusedBefore;
}
/**
 * What is done about a reported limit (unit_id = the worker).
 *
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "LimitDecided".
 */
export interface LimitDecided {
  seq?: Seq25;
  ts: Ts25;
  project_id: ProjectId25;
  unit_id?: UnitId27;
  type?: Type25;
  report_id: ReportId1;
  remedy: Remedy;
  reason: Reason8;
  guidance?: Guidance;
  decided_by: DecidedBy2;
}
/**
 * A worker asks its parent for more budget without splitting: the job is fine for one agent, the budget too small.
 * The worker waits until it is decided.
 *
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "BudgetRequested".
 */
export interface BudgetRequested {
  seq?: Seq26;
  ts: Ts26;
  project_id: ProjectId26;
  unit_id?: UnitId28;
  type?: Type26;
  request_id: RequestId;
  amount: BudgetBundle7;
  reason: Reason9;
  done?: Done1;
  left?: Left2;
  if_refused?: IfRefused;
  /**
   * The whole job as the unit sees it now
   */
  estimate?: ResourceEstimate | null;
  /**
   * Less than this doesn't help
   */
  least?: BudgetBundle | null;
}
/**
 * A budget: estimated cost, agent turns and wall-clock time (Q24).
 */
export interface BudgetBundle7 {
  cost_usd: CostUsd;
  turns: Turns;
  seconds: Seconds;
}
/**
 * The parent's S3 on a budget request (unit_id: the worker that asked). `granted` is moved to the worker from its
 * parent, and on up the parent links for what the parent lacks; None: refused.
 *
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "BudgetRequestDecided".
 */
export interface BudgetRequestDecided {
  seq?: Seq27;
  ts: Ts27;
  project_id: ProjectId27;
  unit_id?: UnitId29;
  type?: Type27;
  request_id: RequestId1;
  granted?: BudgetBundle | null;
  reason: Reason10;
  decided_by: DecidedBy3;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "UnitStateChanged".
 */
export interface UnitStateChanged {
  seq?: Seq28;
  ts: Ts28;
  project_id: ProjectId28;
  unit_id?: UnitId30;
  type?: Type28;
  state: UnitState;
  reason?: Reason11;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "CheckRecorded".
 */
export interface CheckRecorded {
  seq?: Seq29;
  ts: Ts29;
  project_id: ProjectId29;
  unit_id?: UnitId31;
  type?: Type29;
  level: CheckLevel;
  passed: Passed;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "InterfaceRegistered".
 */
export interface InterfaceRegistered {
  seq?: Seq30;
  ts: Ts30;
  project_id: ProjectId30;
  unit_id?: UnitId32;
  type?: Type30;
  interface: InterfaceSpec;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "InterfacePublished".
 */
export interface InterfacePublished {
  seq?: Seq31;
  ts: Ts31;
  project_id: ProjectId31;
  unit_id?: UnitId33;
  type?: Type31;
  interface_id: InterfaceId;
  path: Path4;
  valid: Valid;
  problems?: Problems;
  digest?: Digest;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "UnitBlocked".
 */
export interface UnitBlocked {
  seq?: Seq32;
  ts: Ts32;
  project_id: ProjectId32;
  unit_id?: UnitId34;
  type?: Type32;
  waiting_for: WaitingFor;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "UnitUnblocked".
 */
export interface UnitUnblocked {
  seq?: Seq33;
  ts: Ts33;
  project_id: ProjectId33;
  unit_id?: UnitId35;
  type?: Type33;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "BoardDecisionPosted".
 */
export interface BoardDecisionPosted {
  seq?: Seq34;
  ts: Ts34;
  project_id: ProjectId34;
  unit_id?: UnitId36;
  type?: Type34;
  decision: BoardDecision;
  board_of: BoardOf;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "BoardDecision".
 */
export interface BoardDecision {
  id: Id3;
  text: Text1;
  tag?: Tag;
  posted_by: PostedBy;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "S2MessagePosted".
 */
export interface S2MessagePosted {
  seq?: Seq35;
  ts: Ts35;
  project_id: ProjectId35;
  unit_id?: UnitId37;
  type?: Type35;
  topic: Topic;
  text: Text2;
  delivered_to?: DeliveredTo;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "ConflictRaised".
 */
export interface ConflictRaised {
  seq?: Seq36;
  ts: Ts36;
  project_id: ProjectId36;
  unit_id?: UnitId38;
  type?: Type36;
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
  seq?: Seq37;
  ts: Ts37;
  project_id: ProjectId37;
  unit_id?: UnitId39;
  type?: Type37;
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
  seq?: Seq38;
  ts: Ts38;
  project_id: ProjectId38;
  unit_id?: UnitId40;
  type?: Type38;
  text: Text3;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "DeliverableSubmitted".
 */
export interface DeliverableSubmitted {
  seq?: Seq39;
  ts: Ts39;
  project_id: ProjectId39;
  unit_id?: UnitId41;
  type?: Type39;
  summary: Summary1;
  paths?: Paths;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "AuditCompleted".
 */
export interface AuditCompleted {
  seq?: Seq40;
  ts: Ts40;
  project_id: ProjectId40;
  unit_id?: UnitId42;
  type?: Type40;
  result: AuditResult;
  fingerprint?: Fingerprint;
  repeated?: Repeated;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "AuditResult".
 */
export interface AuditResult {
  unit_id: UnitId43;
  level: Level;
  passed: Passed1;
  results: Results;
  summary: Summary2;
  headline?: Headline;
  rework_for?: ReworkFor;
  plan_fault?: PlanFault;
  could_be_better?: CouldBeBetter;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "CriterionResult".
 */
export interface CriterionResult {
  criterion_id: CriterionId1;
  passed: Passed2;
  evidence: Evidence3;
  how?: How;
  accepted?: Accepted;
  rests_on?: RestsOn;
}
/**
 * A rejection travelling one level down (Q32).
 *
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "ReworkRouted".
 */
export interface ReworkRouted {
  seq?: Seq41;
  ts: Ts41;
  project_id: ProjectId41;
  unit_id?: UnitId44;
  type?: Type41;
  from_unit_id: FromUnitId;
  to_unit_id: ToUnitId;
  reason: Reason12;
  fix_here?: FixHere;
  agreed?: Agreed;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "IntegrationCompleted".
 */
export interface IntegrationCompleted {
  seq?: Seq42;
  ts: Ts42;
  project_id: ProjectId42;
  unit_id?: UnitId45;
  type?: Type42;
  summary: Summary3;
  copies?: Copies;
  copied?: Copied;
}
/**
 * One line of an integration's copy list: Sutra's own code copies the files, byte for byte.
 *
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "CopyStep".
 */
export interface CopyStep {
  source: Source;
  to?: To;
}
/**
 * Each file Sutra put in output/, and its hash
 */
export interface Copied {
  [k: string]: string;
}
/**
 * What a unit's work needs, by whoever plans it (unit_id = the estimated unit). The latest one counts.
 *
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "EstimateRecorded".
 */
export interface EstimateRecorded {
  seq?: Seq43;
  ts: Ts43;
  project_id: ProjectId43;
  unit_id?: UnitId46;
  type?: Type43;
  estimate: ResourceEstimate;
  own_work?: OwnWork;
  by_unit_id: ByUnitId;
  by_role: Role;
  reason: Reason13;
  revises?: Revises;
}
/**
 * Who gets what when a unit splits or gets another unit (unit_id = the unit that splits). Its `BudgetAllocated`
 * events follow. Amounts are money and turns.
 *
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "BudgetPlanned".
 */
export interface BudgetPlanned {
  seq?: Seq44;
  ts: Ts44;
  project_id: ProjectId44;
  unit_id?: UnitId47;
  own: BudgetBundle8;
  pot: BudgetBundle9;
  unallocated: BudgetBundle10;
  cases: Cases1;
  short: BudgetBundle11;
  short_minimum: BudgetBundle12;
  type?: Type44;
  units: Units4;
}
/**
 * A budget: estimated cost, agent turns and wall-clock time (Q24).
 */
export interface BudgetBundle8 {
  cost_usd: CostUsd;
  turns: Turns;
  seconds: Seconds;
}
/**
 * A budget: estimated cost, agent turns and wall-clock time (Q24).
 */
export interface BudgetBundle9 {
  cost_usd: CostUsd;
  turns: Turns;
  seconds: Seconds;
}
/**
 * A budget: estimated cost, agent turns and wall-clock time (Q24).
 */
export interface BudgetBundle10 {
  cost_usd: CostUsd;
  turns: Turns;
  seconds: Seconds;
}
/**
 * By dimension: cost_usd, turns
 */
export interface Cases1 {
  [k: string]: Case;
}
/**
 * A budget: estimated cost, agent turns and wall-clock time (Q24).
 */
export interface BudgetBundle11 {
  cost_usd: CostUsd;
  turns: Turns;
  seconds: Seconds;
}
/**
 * A budget: estimated cost, agent turns and wall-clock time (Q24).
 */
export interface BudgetBundle12 {
  cost_usd: CostUsd;
  turns: Turns;
  seconds: Seconds;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "PlannedUnit".
 */
export interface PlannedUnit {
  unit_id: UnitId48;
  /**
   * None: it had none, so it got an even share
   */
  estimate?: ResourceEstimate | null;
  grant: BudgetBundle;
  reason?: Reason14;
}
/**
 * Somebody chose to go on with a plan that isn't feasible (unit_id = the unit that splits, or does the job alone).
 * Its own decision, not an approval of the plan; the budget's hard limit still holds.
 *
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "ShortageAccepted".
 */
export interface ShortageAccepted {
  seq?: Seq45;
  ts: Ts45;
  project_id: ProjectId45;
  unit_id?: UnitId49;
  type?: Type45;
  by?: By1;
  plan_seq: PlanSeq;
  cases: Cases2;
  short: BudgetBundle13;
  short_minimum: BudgetBundle14;
}
export interface Cases2 {
  [k: string]: Case;
}
/**
 * A budget: estimated cost, agent turns and wall-clock time (Q24).
 */
export interface BudgetBundle13 {
  cost_usd: CostUsd;
  turns: Turns;
  seconds: Seconds;
}
/**
 * A budget: estimated cost, agent turns and wall-clock time (Q24).
 */
export interface BudgetBundle14 {
  cost_usd: CostUsd;
  turns: Turns;
  seconds: Seconds;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "BudgetAllocated".
 */
export interface BudgetAllocated {
  seq?: Seq46;
  ts: Ts46;
  project_id: ProjectId46;
  unit_id?: UnitId50;
  type?: Type46;
  from_unit_id: FromUnitId1;
  amount: BudgetBundle;
  reserve: BudgetBundle;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "BudgetConsumed".
 */
export interface BudgetConsumed {
  seq?: Seq47;
  ts: Ts47;
  project_id: ProjectId47;
  unit_id?: UnitId51;
  type?: Type47;
  role: Role;
  amount: BudgetBundle;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "BudgetReturned".
 */
export interface BudgetReturned {
  seq?: Seq48;
  ts: Ts48;
  project_id: ProjectId48;
  unit_id?: UnitId52;
  type?: Type48;
  to_unit_id: ToUnitId1;
  amount: BudgetBundle;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "ReserveDrawn".
 */
export interface ReserveDrawn {
  seq?: Seq49;
  ts: Ts49;
  project_id: ProjectId49;
  unit_id?: UnitId53;
  type?: Type49;
  from_unit_id: FromUnitId2;
  amount: BudgetBundle;
  reason: Reason15;
}
/**
 * Budget added to the root: a change request's own budget (Q59), or the human granting the root more turns or
 * seconds when it runs low on them but not on cost (Q-E12; change_request_id is then None).
 *
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "BudgetToppedUp".
 */
export interface BudgetToppedUp {
  seq?: Seq50;
  ts: Ts50;
  project_id: ProjectId50;
  unit_id?: UnitId54;
  type?: Type50;
  amount: BudgetBundle;
  change_request_id?: ChangeRequestId;
  reason?: Reason16;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "AlgedonicSignalRaised".
 */
export interface AlgedonicSignalRaised {
  seq?: Seq51;
  ts: Ts51;
  project_id: ProjectId51;
  unit_id?: UnitId55;
  type?: Type51;
  signal_id: SignalId;
  trigger: AlgedonicTrigger;
  detail: Detail;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "ApprovalRequested".
 */
export interface ApprovalRequested {
  seq?: Seq52;
  ts: Ts52;
  project_id: ProjectId52;
  unit_id?: UnitId56;
  type?: Type52;
  approval_id: ApprovalId;
  kind: ApprovalKind;
  title: Title6;
  detail: Detail1;
  tool_name?: ToolName;
  tool_input?: ToolInput;
  options?: Options1;
  change_request_id?: ChangeRequestId1;
  signal_id?: SignalId1;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "ApprovalResolved".
 */
export interface ApprovalResolved {
  seq?: Seq53;
  ts: Ts53;
  project_id: ProjectId53;
  unit_id?: UnitId57;
  type?: Type53;
  approval_id: ApprovalId1;
  approved: Approved1;
  scope?: ApprovalScope | null;
  choice?: Choice;
  note?: Note3;
}
/**
 * The sandbox hook blocked an action outside the workspace (Q22).
 *
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "PolicyViolationBlocked".
 */
export interface PolicyViolationBlocked {
  seq?: Seq54;
  ts: Ts54;
  project_id: ProjectId54;
  unit_id?: UnitId58;
  type?: Type54;
  tool_name: ToolName1;
  detail: Detail2;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "AgentCallStarted".
 */
export interface AgentCallStarted {
  seq?: Seq55;
  ts: Ts55;
  project_id: ProjectId55;
  unit_id?: UnitId59;
  type?: Type55;
  call_id: CallId;
  role: Role;
  session_id: SessionId;
  model: Model;
  purpose: Purpose;
  parent_call_id?: ParentCallId;
  part?: Part;
  handles?: Handles;
  acting_unit_id?: ActingUnitId;
  about_unit_id?: AboutUnitId;
}
/**
 * A role found one decision too much for one go and split it. Its parts are the calls with this parent_call_id.
 *
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "RoleSplit".
 */
export interface RoleSplit {
  seq?: Seq56;
  ts: Ts56;
  project_id: ProjectId56;
  unit_id?: UnitId60;
  type?: Type56;
  call_id: CallId1;
  role: Role;
  purpose: Purpose1;
  split: JobSplit;
}
/**
 * A role's answer when one decision is too much to do well in one go: its own job in parts.
 *
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "JobSplit".
 */
export interface JobSplit {
  axis: Axis2;
  reason: Reason17;
  parts: Parts;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "JobPart".
 */
export interface JobPart {
  title: Title7;
  brief: Brief;
  covers?: Covers;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "AgentCallFinished".
 */
export interface AgentCallFinished {
  seq?: Seq57;
  ts: Ts57;
  project_id: ProjectId57;
  unit_id?: UnitId61;
  type?: Type57;
  call_id: CallId2;
  role: Role;
  ok: Ok;
  cost_usd: CostUsd1;
  turns: Turns2;
  duration_ms: DurationMs;
  error?: Error;
  session_total_usd?: SessionTotalUsd;
  context_tokens?: ContextTokens;
  context_window?: ContextWindow1;
}
/**
 * A role driver raised while handling an event, after the engine's retries. Nothing is running for
 * this (unit, role) until the user retries via POST /api/projects/{id}/units/{uid}/retry.
 *
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "DriverFailed".
 */
export interface DriverFailed {
  seq?: Seq58;
  ts: Ts58;
  project_id: ProjectId58;
  unit_id?: UnitId62;
  type?: Type58;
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
  seq?: Seq59;
  ts: Ts59;
  project_id: ProjectId59;
  unit_id?: UnitId63;
  type?: Type59;
  role: Role;
  failure_seq: FailureSeq;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "RateLimitPaused".
 */
export interface RateLimitPaused {
  seq?: Seq60;
  ts: Ts60;
  project_id: ProjectId60;
  unit_id?: UnitId64;
  type?: Type60;
  resume_at: ResumeAt;
  detail: Detail3;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "RateLimitResumed".
 */
export interface RateLimitResumed {
  seq?: Seq61;
  ts: Ts61;
  project_id: ProjectId61;
  unit_id?: UnitId65;
  type?: Type61;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "FollowUpReceived".
 */
export interface FollowUpReceived {
  seq?: Seq62;
  ts: Ts62;
  project_id: ProjectId62;
  unit_id?: UnitId66;
  type?: Type62;
  follow_up_id: FollowUpId;
  text: Text4;
  budget?: BudgetBundle | null;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "FollowUpClassified".
 */
export interface FollowUpClassified {
  seq?: Seq63;
  ts: Ts63;
  project_id: ProjectId63;
  unit_id?: UnitId67;
  type?: Type63;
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
  reason: Reason18;
  identity_change?: IdentityChange;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "QuestionAnswered".
 */
export interface QuestionAnswered {
  seq?: Seq64;
  ts: Ts64;
  project_id: ProjectId64;
  unit_id?: UnitId68;
  type?: Type64;
  follow_up_id: FollowUpId2;
  answer: Answer;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "ChangeRequestQueued".
 */
export interface ChangeRequestQueued {
  seq?: Seq65;
  ts: Ts65;
  project_id: ProjectId65;
  unit_id?: UnitId69;
  type?: Type65;
  change_request_id: ChangeRequestId2;
  follow_up_id: FollowUpId3;
  text: Text5;
  position: Position;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "ChangeRequestEdited".
 */
export interface ChangeRequestEdited {
  seq?: Seq66;
  ts: Ts66;
  project_id: ProjectId66;
  unit_id?: UnitId70;
  type?: Type66;
  change_request_id: ChangeRequestId3;
  text: Text6;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "ChangeRequestWithdrawn".
 */
export interface ChangeRequestWithdrawn {
  seq?: Seq67;
  ts: Ts67;
  project_id: ProjectId67;
  unit_id?: UnitId71;
  type?: Type67;
  change_request_id: ChangeRequestId4;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "ChangeRequestStarted".
 */
export interface ChangeRequestStarted {
  seq?: Seq68;
  ts: Ts68;
  project_id: ProjectId68;
  unit_id?: UnitId72;
  type?: Type68;
  change_request_id: ChangeRequestId5;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "ChangeRouted".
 */
export interface ChangeRouted {
  seq?: Seq69;
  ts: Ts69;
  project_id: ProjectId69;
  unit_id?: UnitId73;
  type?: Type69;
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
  reason: Reason19;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "ChangeRequestCompleted".
 */
export interface ChangeRequestCompleted {
  seq?: Seq70;
  ts: Ts70;
  project_id: ProjectId70;
  unit_id?: UnitId74;
  type?: Type70;
  change_request_id: ChangeRequestId7;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "WorkspaceSnapshotted".
 */
export interface WorkspaceSnapshotted {
  seq?: Seq71;
  ts: Ts71;
  project_id: ProjectId71;
  unit_id?: UnitId75;
  type?: Type71;
  commit: Commit;
  label: Label1;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "WorkspaceRolledBack".
 */
export interface WorkspaceRolledBack {
  seq?: Seq72;
  ts: Ts72;
  project_id: ProjectId72;
  unit_id?: UnitId76;
  type?: Type72;
  to_commit: ToCommit;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "DeliverableManifestWritten".
 */
export interface DeliverableManifestWritten {
  seq?: Seq73;
  ts: Ts73;
  project_id: ProjectId73;
  unit_id?: UnitId77;
  type?: Type73;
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
  summary: Summary4;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "DeliverableItem".
 */
export interface DeliverableItem {
  name: Name5;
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
  seq?: Seq74;
  ts: Ts74;
  project_id: ProjectId74;
  unit_id?: UnitId78;
  type?: Type74;
  run_id: RunId;
  index: Index;
  command: Command;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "DeliverableRunFinished".
 */
export interface DeliverableRunFinished {
  seq?: Seq75;
  ts: Ts75;
  project_id: ProjectId75;
  unit_id?: UnitId79;
  type?: Type75;
  run_id: RunId1;
  exit_code: ExitCode;
  log_path: LogPath;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "FailureAnalysed".
 */
export interface FailureAnalysed {
  seq?: Seq76;
  ts: Ts76;
  project_id: ProjectId76;
  unit_id?: UnitId80;
  type?: Type76;
  analysis: FailureAnalysis;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "FailureAnalysis".
 */
export interface FailureAnalysis {
  failed_unit_ids: FailedUnitIds;
  cause: Cause;
  details?: Details;
  completed_unit_ids: CompletedUnitIds;
  suggestions: Suggestions;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "SuggestedFix".
 */
export interface SuggestedFix {
  title: Title8;
  change_request: ChangeRequest;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "RunReportWritten".
 */
export interface RunReportWritten {
  seq?: Seq77;
  ts: Ts77;
  project_id: ProjectId77;
  unit_id?: UnitId81;
  type?: Type77;
  path: Path5;
  unfinished?: Unfinished;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "StreamMessage".
 */
export interface StreamMessage {
  kind: Kind1;
  event?: Event1;
  run_output?: RunOutput | null;
  /**
   * kind agent_step: live only, never an event
   */
  agent_step?: AgentStep | null;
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
  text: Text7;
}
/**
 * One step of a running agent call, streamed live and kept in the project's step store, never the event
 * log (docs/vsm-view.md, decisions 10 and 22-24). `kind`: `tool` = a tool call (`summary` is the command, the
 * path with its action, the query or the URL); `result` = that call's result (`ok` from its is_error,
 * `summary` its first line); `text` = the first line of a narration block. Summaries are at most 200
 * characters, secrets masked; the full output stays in the transcript.
 *
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "AgentStep".
 */
export interface AgentStep {
  project_id: ProjectId78;
  unit_id: UnitId82;
  role: Role;
  call_id: CallId3;
  index: Index1;
  ts: Ts78;
  kind: Kind2;
  tool?: Tool;
  tool_use_id?: ToolUseId;
  summary: Summary5;
  ok?: Ok1;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "ProjectSummary".
 */
export interface ProjectSummary {
  id: Id5;
  name: Name6;
  goal: Goal6;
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
  name: Name7;
  goal: Goal7;
  workspace: Workspace2;
  budget: BudgetBundle;
  goal_brief: Policy;
  attachments?: Attachments;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "IntakeAnswersRequest".
 */
export interface IntakeAnswersRequest {
  answers?: Answers1;
  notes?: Notes4;
  attachments?: Attachments1;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "DesignDecisionRequest".
 */
export interface DesignDecisionRequest {
  approved: Approved2;
  edit_notes?: EditNotes1;
  /**
   * Approve with the user's edited structure: root S3 writes its contracts, then work starts (no second approval). split=False: the root does the work itself.
   */
  structure?: StructureEdit | null;
  /**
   * Approve with this new project total (a quick fix)
   */
  budget?: BudgetBundle | null;
  go_on?: GoOn;
  sutra_decides?: SutraDecides1;
  attachments?: Attachments2;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "FollowUpRequest".
 */
export interface FollowUpRequest {
  text: Text8;
  /**
   * Change requests: the top-up (Q59)
   */
  budget?: BudgetBundle | null;
  attachments?: Attachments3;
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
  text: Text9;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "ControlRequest".
 */
export interface ControlRequest {
  action: Action;
  unit_id?: UnitId83;
}
/**
 * This interface was referenced by `SutraContracts`'s JSON-Schema
 * via the `definition` "ApprovalDecisionRequest".
 */
export interface ApprovalDecisionRequest {
  approved: Approved3;
  scope?: ApprovalScope | null;
  choice?: Choice1;
  note?: Note4;
  attachments?: Attachments4;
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
  replan_share?: ReplanShare;
  thresholds?: AlgedonicThresholds;
  organisation_policy?: Policy;
  question_budget?: BudgetBundle15;
  call_retries?: CallRetries;
  library_enabled?: LibraryEnabled;
  improve_rounds?: ImproveRounds;
  parent_check?: ParentCheck;
  limit_reports?: LimitReports;
  observer_cap_usd?: ObserverCapUsd;
  observer_models?: ObserverModels;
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
export interface BudgetBundle15 {
  cost_usd: CostUsd;
  turns: Turns;
  seconds: Seconds;
}
export interface ObserverModels {
  [k: string]: string;
}
