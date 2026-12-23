"""Projections: the current state of a project, derived by folding its events in seq order.

`ProjectState.apply` is the only place state is derived from events. The orchestrator,
the API and crash recovery (Q39) all use it, so the live state and a replay can't disagree.
It is pure and deterministic: no clocks, no I/O, no randomness.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Iterable
from datetime import datetime, timedelta
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field

from sutra.core import events as e
from sutra.core.accounts import Accounts
from sutra.store.session_ids import session_id
from sutra.core.documents import (
    MessageAttachments,
    Remedy,
    BoardDecision,
    ChangeRoute,
    Conflict,
    Contract,
    DeliverableManifest,
    FailureAnalysis,
    FollowUpKind,
    IdentityStatement,
    IntakeQuestions,
    InterfaceSpec,
    Policy,
    RubricVerdict,
    S4Analysis,
    SplitProposal,
)
from sutra.core.domain import (
    BudgetBundle,
    CheckLevel,
    Project,
    ProjectStatus,
    Role,
    Unit,
    UnitBudget,
    UnitKind,
    UnitState,
)

RECENT_EVENTS_PER_UNIT = 50


class View(BaseModel):
    """Mutable projection record (not a contract)."""

    model_config = ConfigDict(arbitrary_types_allowed=True)


class ApprovalView(View):
    request: e.ApprovalRequested
    resolution: e.ApprovalResolved | None = None

    @property
    def pending(self) -> bool:
        return self.resolution is None

    @property
    def id(self) -> str:
        return self.request.approval_id


class PermissionGrant(View):
    """A standing permission from 'Allow for this unit' or 'Allow for this run' (Q33)."""

    tool_name: str
    scope: e.ApprovalScope
    unit_id: str | None  # set for unit scope
    approval_id: str


class InterfaceView(View):
    spec: InterfaceSpec
    registered_by: str | None = None  # the unit whose S2 owns it
    published: bool = False
    path: str | None = None
    problems: list[str] = Field(default_factory=list)


class ConflictView(View):
    conflict: Conflict
    on_unit: str | None  # the unit whose S2 handles it
    detected_by: str
    resolved: bool = False
    resolution: str = ""
    escalated_to_s3: bool = False


class FollowUpView(View):
    id: str
    text: str
    received_seq: int
    budget: BudgetBundle | None = None  # the top-up sent with it, for a change request
    kind: FollowUpKind | None = None
    reason: str = ""
    overridden_by_user: bool = False
    answer: str | None = None


class ChangeRequestStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    COMPLETED = "completed"
    DECLINED = "declined"  # its approval was denied
    FAILED = "failed"  # the project failed or was cancelled while it ran
    WITHDRAWN = "withdrawn"  # removed by the user while queued


def signal_approval_id(signal_id: str) -> str:
    """The approval the engine opens for an algedonic signal."""
    return f"ap-{signal_id}"


def change_request_approval_id(change_request_id: str) -> str:
    """The approval the engine opens before a queued change request starts."""
    return f"ap-{change_request_id}"


class ChangeRequestView(View):
    id: str
    follow_up_id: str
    text: str
    position: int
    status: ChangeRequestStatus = ChangeRequestStatus.QUEUED
    routes: list[ChangeRoute] = Field(default_factory=list)
    top_up: BudgetBundle | None = None


class ProjectState:
    """Everything known about one project at some seq. Build with `ProjectState.from_events`."""

    def __init__(self) -> None:
        self.last_seq = 0
        self.project: Project | None = None
        self.organisation_policy: Policy | None = None
        self.goal_brief: Policy | None = None
        self.initial_budget: BudgetBundle | None = None
        self.cancelled = False

        # intake
        self.intake_questions: IntakeQuestions | None = None
        self.intake_answers: list[str] | None = None
        self.intake_notes: str = ""
        self.attachments: list[MessageAttachments] = []
        self.identity: IdentityStatement | None = None
        self.design: e.DesignProposed | None = None
        self.design_decision: e.DesignDecided | None = None

        # organisation
        self.units: dict[str, Unit] = {}
        self.children: dict[str, list[str]] = {}
        self.policies: dict[str, Policy] = {}
        self.identity_written: set[str] = set()  # children whose parent's S5 wrote their identity (Q11)
        self.contracts: dict[str, Contract] = {}
        self.analyses: dict[str, S4Analysis] = {}
        self.pending_splits: dict[str, e.SplitProposed] = {}
        self.budget_requests: dict[str, e.BudgetRequested] = {}  # pending, by the worker that asked
        self.limit_reports: dict[str, e.LimitReported] = {}  # pending, by the worker that reported
        self.fresh_workers: dict[str, int] = {}  # how many times a new session took over a worker's job
        self.split_verdicts: dict[str, RubricVerdict] = {}
        self.cancelled_units: set[str] = set()

        # coordination
        self.interfaces: dict[str, InterfaceView] = {}
        self.blocked: dict[str, list[str]] = {}
        self.boards: dict[str, list[BoardDecision]] = {}
        self.conflicts: dict[str, ConflictView] = {}

        # work and audit
        self.submissions: dict[str, e.DeliverableSubmitted] = {}
        self.audits: dict[str, list[e.AuditCompleted]] = {}
        self.audit_failures_in_row: dict[str, int] = {}
        self.rework_reason: dict[str, str] = {}
        # contract reviews by the parent's S3, per child (unit_id = the child)
        self.contract_review_requests: dict[str, list[e.ContractReviewRequested]] = {}
        self.contract_reviews: dict[str, list[e.ContractReviewed]] = {}
        self.held: dict[str, e.UnitHeld] = {}  # units waiting on a human's note or stop

        # budget
        self.accounts = Accounts()
        self.allocated_at: dict[str, datetime] = {}  # first allocation
        # Wall-clock deadlines count running time only: the clock stops while the project isn't Running (intake,
        # Ready, Failed) or is paused, and every deadline moves on by the stopped time when it starts again.
        # Budget added later extends a deadline from max(deadline, the clock's now), so a grant always lands in
        # the future (real p-d444fced: a change request 11 h after Ready met a deadline long gone, and every
        # 30-minute grant left it in the past).
        self.deadline_at: dict[str, datetime] = {}
        self.clock_stopped_at: datetime | None = None
        self.low_budget_signalled: set[str] = set()  # cleared when the unit receives more budget

        # signals, approvals, runner
        self.signals: dict[str, e.AlgedonicSignalRaised] = {}
        self.approvals: dict[str, ApprovalView] = {}
        self.grants: list[PermissionGrant] = []
        self.policy_violations: list[e.PolicyViolationBlocked] = []
        self.calls_in_flight: dict[str, e.AgentCallStarted] = {}
        self.sessions: set[tuple[str, str]] = set()  # (unit_id, role) whose CLI session exists: resume it
        self.rate_limited_until: datetime | None = None
        self.rate_limited = False

        # follow-ups
        self.follow_ups: dict[str, FollowUpView] = {}
        self.change_requests: dict[str, ChangeRequestView] = {}

        # workspace and outputs
        self.snapshots: list[e.WorkspaceSnapshotted] = []
        self.manifest: DeliverableManifest | None = None
        self.failure: FailureAnalysis | None = None
        self.driver_failures: dict[int, e.DriverFailed] = {}  # by seq; removed when the user retries
        self.run_report_path: str | None = None

        self.recent: dict[str | None, deque[e.EventBase]] = {}
        self.history: list[e.EventBase] = []  # every event in order (drivers' views, S2 rebuilds, answers)

    # ------------------------------------------------------------ building
    @classmethod
    def from_events(cls, events: Iterable[e.EventBase]) -> ProjectState:
        state = cls()
        for ev in events:
            state.apply(ev)
        return state

    def apply(self, ev: e.EventBase) -> None:
        if ev.seq <= self.last_seq:
            raise ValueError(f"event seq {ev.seq} is not after {self.last_seq}: events must be applied in order")
        if self.project is not None and ev.project_id != self.project.id:
            raise ValueError(f"event for project {ev.project_id} applied to {self.project.id}")
        self.last_seq = ev.seq
        handler = getattr(self, "_on_" + ev.type, None)  # type: ignore[attr-defined]
        if handler is not None:
            handler(ev)
        self.recent.setdefault(ev.unit_id, deque(maxlen=RECENT_EVENTS_PER_UNIT)).append(ev)
        self.history.append(ev)

    # ------------------------------------------------------------ queries
    @property
    def budgets(self) -> dict[str, UnitBudget]:
        return self.accounts.budgets

    @property
    def root(self) -> Unit | None:
        if self.project is None or self.project.root_unit_id is None:
            return None
        return self.units.get(self.project.root_unit_id)

    def ancestors(self, unit_id: str) -> list[str]:
        """Ancestor ids from the parent up to the root."""
        out: list[str] = []
        parent = self.units[unit_id].parent_id
        while parent is not None:
            out.append(parent)
            parent = self.units[parent].parent_id
        return out

    def subtree(self, unit_id: str) -> list[str]:
        """The unit and every descendant, parents before children."""
        out, stack = [], [unit_id]
        while stack:
            uid = stack.pop()
            out.append(uid)
            stack.extend(reversed(self.children.get(uid, [])))
        return out

    def is_paused(self, unit_id: str | None = None) -> bool:
        """Paused if the project is paused or the unit or any ancestor is paused."""
        if self.project is not None and self.project.paused:
            return True
        if unit_id is None:
            return False
        return any(self.units[u].paused for u in [unit_id, *self.ancestors(unit_id)])

    def acting_unit(self, unit_id: str, role: Role) -> str:
        """The unit whose function makes a call of `role` on `unit_id`. A worker
        (a unit that hasn't split) has only its work; its S2, S3, S3*, S4 and S5 calls are its parent's. A viable unit,
        or a unit with no parent, runs its own. Decided from kind and the parent link only, the same at every depth."""
        unit = self.units.get(unit_id)
        if unit is None or role == Role.LEAF or unit.kind == UnitKind.VIABLE or unit.parent_id is None:
            return unit_id
        return unit.parent_id

    def session_of(self, unit_id: str, role: Role | str) -> str:
        """The CLI session this function of the unit works in now."""
        return session_id(self._project().id, unit_id, role, self.fresh_workers.get(unit_id, 0) if role == Role.LEAF else 0)

    def awaiting_identity(self, unit_id: str) -> bool:
        """A child unit can't take its first leaf turn until its parent's S5 has written its identity."""
        return self.units[unit_id].parent_id is not None and unit_id not in self.identity_written

    def is_cancelled(self, unit_id: str | None = None) -> bool:
        if self.cancelled:
            return True
        if unit_id is None:
            return False
        return any(u in self.cancelled_units for u in [unit_id, *self.ancestors(unit_id)])

    def policy_chain(self, unit_id: str) -> list[Policy]:
        """Organisation policy, goal brief, then each ancestor's child identity down to the unit's own."""
        chain = [p for p in (self.organisation_policy, self.goal_brief) if p is not None]
        for uid in [*reversed(self.ancestors(unit_id)), unit_id]:
            if uid in self.policies:
                chain.append(self.policies[uid])
        return chain

    def pending_approvals(self, unit_id: str | None = None) -> list[ApprovalView]:
        return [a for a in self.approvals.values() if a.pending and (unit_id is None or a.request.unit_id == unit_id)]

    def has_grant(self, tool_name: str, unit_id: str | None) -> bool:
        for g in self.grants:
            if g.tool_name != tool_name:
                continue
            if g.scope == e.ApprovalScope.RUN or (g.scope == e.ApprovalScope.UNIT and g.unit_id == unit_id):
                return True
        return False

    def recent_events(self, unit_id: str | None) -> list[e.EventBase]:
        return list(self.recent.get(unit_id, ()))

    def running_change_requests(self) -> list[ChangeRequestView]:
        return [c for c in self.change_requests.values() if c.status == ChangeRequestStatus.RUNNING]

    def pending_signal_approvals(self, unit_id: str) -> list[ApprovalView]:
        """Pending signal approvals on the unit or an ancestor: its work waits for the human."""
        chain = {unit_id, *self.ancestors(unit_id)}
        return [a for a in self.approvals.values()
                if a.pending and a.request.kind == e.ApprovalKind.SIGNAL and a.request.unit_id in chain]

    def signal_pending(self, unit_id: str | None, trigger: e.AlgedonicTrigger, title: str | None = None) -> bool:
        """A signal with this trigger (and title) on this unit still waits for the human's decision."""
        for sid, sig in self.signals.items():
            if sig.unit_id == unit_id and sig.trigger == trigger:
                ap = self.approvals.get(signal_approval_id(sid))
                if ap is not None and ap.pending and title in (None, ap.request.title):
                    return True
        return False

    def queued_change_requests(self) -> list[ChangeRequestView]:
        q = [c for c in self.change_requests.values() if c.status == ChangeRequestStatus.QUEUED]
        return sorted(q, key=lambda c: c.position)

    # ------------------------------------------------------------ project lifecycle
    def _on_project_created(self, ev: e.ProjectCreated) -> None:
        self.project = Project(id=ev.project_id, name=ev.name, goal=ev.goal, workspace=ev.workspace,
                               status=ProjectStatus.INTAKE, created_at=ev.ts)
        self.clock_stopped_at = ev.ts  # intake: the clock starts with the work
        self.organisation_policy = ev.organisation_policy
        self.goal_brief = ev.goal_brief
        self.initial_budget = ev.budget

    def _on_project_status_changed(self, ev: e.ProjectStatusChanged) -> None:
        self._project().status = ev.status
        if ev.status == ProjectStatus.FAILED:
            self._end_running_change_requests()
        elif ev.status in (ProjectStatus.RUNNING, ProjectStatus.READY):  # reopened after a cancellation
            self.cancelled = False
            self.cancelled_units.clear()
        self._update_clock(ev.ts)

    # ------------------------------------------------------------ the wall clock of deadlines
    def clock_now(self, now: datetime) -> datetime:
        """`now` on the deadlines' clock: while it is stopped, the moment it stopped."""
        return self.clock_stopped_at if self.clock_stopped_at is not None else now

    def _update_clock(self, ts: datetime) -> None:
        p = self.project
        running = p is not None and p.status == ProjectStatus.RUNNING and not p.paused
        if running and self.clock_stopped_at is not None:
            idle = ts - self.clock_stopped_at
            if idle.total_seconds() > 0:
                self.deadline_at = {u: d + idle for u, d in self.deadline_at.items()}
            self.clock_stopped_at = None
        elif not running and self.clock_stopped_at is None:
            self.clock_stopped_at = ts

    def _extend_deadline(self, uid: str, seconds: int, ts: datetime) -> None:
        now = self.clock_now(ts)
        old = self.deadline_at.get(uid)
        self.deadline_at[uid] = max(old, now) + timedelta(seconds=seconds) if old is not None else (
            now + timedelta(seconds=seconds))

    def _on_project_paused(self, ev: e.ProjectPaused) -> None:
        if ev.unit_id is None:
            self._project().paused = True
            self._update_clock(ev.ts)
        else:
            self.units[ev.unit_id].paused = True

    def _on_project_resumed(self, ev: e.ProjectResumed) -> None:
        if ev.unit_id is None:
            self._project().paused = False
            self._update_clock(ev.ts)
        else:
            self.units[ev.unit_id].paused = False

    def _on_project_cancelled(self, ev: e.ProjectCancelled) -> None:
        if ev.unit_id is None:
            self.cancelled = True
            self._end_running_change_requests()
        else:
            self.cancelled_units.add(ev.unit_id)

    # ------------------------------------------------------------ intake
    def _on_intake_questions_asked(self, ev: e.IntakeQuestionsAsked) -> None:
        self.intake_questions = ev.questions

    def _on_intake_answered(self, ev: e.IntakeAnswered) -> None:
        self.intake_answers = ev.answers
        self.intake_notes = ev.notes

    def _on_attachments_added(self, ev: e.AttachmentsAdded) -> None:
        self.attachments.append(MessageAttachments(message_ref=ev.message_ref, files=list(ev.files)))

    def _on_identity_proposed(self, ev: e.IdentityProposed) -> None:
        self.identity = ev.identity

    def _on_design_proposed(self, ev: e.DesignProposed) -> None:
        self.design = ev
        self.design_decision = None
        if ev.unit_id is not None:
            self.analyses[ev.unit_id] = ev.analysis

    def _on_design_decided(self, ev: e.DesignDecided) -> None:
        self.design_decision = ev

    # ------------------------------------------------------------ organisation
    def _on_unit_created(self, ev: e.UnitCreated) -> None:
        uid = self._unit_id(ev)
        if uid in self.units:
            raise ValueError(f"unit {uid} created twice")
        if ev.parent_id is not None and ev.parent_id not in self.units:
            raise ValueError(f"unit {uid} has unknown parent {ev.parent_id}")
        self.units[uid] = Unit(id=uid, project_id=ev.project_id, parent_id=ev.parent_id, depth=ev.depth,
                               title=ev.title, created_at=ev.ts, path=ev.path)
        self.children[uid] = []
        self.policies[uid] = ev.policy
        if ev.parent_id is None:
            self._project().root_unit_id = uid
        else:
            self.children[ev.parent_id].append(uid)

    def _on_child_identity_written(self, ev: e.ChildIdentityWritten) -> None:
        uid = self._unit_id(ev)
        self.policies[uid] = ev.policy
        self.identity_written.add(uid)

    def _on_unit_kind_changed(self, ev: e.UnitKindChanged) -> None:
        self.units[self._unit_id(ev)].kind = ev.kind

    def _on_contract_signed(self, ev: e.ContractSigned) -> None:
        uid = ev.contract.unit_id
        self.contracts[uid] = ev.contract
        if uid in self.units:
            self.units[uid].contract_id = ev.contract.id

    def _on_contract_review_requested(self, ev: e.ContractReviewRequested) -> None:
        self.contract_review_requests.setdefault(self._unit_id(ev), []).append(ev)

    def _on_unit_held(self, ev: e.UnitHeld) -> None:
        self.held[self._unit_id(ev)] = ev

    def _on_unit_released(self, ev: e.UnitReleased) -> None:
        self.held.pop(self._unit_id(ev), None)

    def needs_attention(self) -> int:
        """What waits on the human: pending approvals plus held units (so the project never looks idle)."""
        return len(self.pending_approvals()) + len(self.held)

    def _on_contract_reviewed(self, ev: e.ContractReviewed) -> None:
        self.contract_reviews.setdefault(self._unit_id(ev), []).append(ev)

    def reviews_of(self, unit_id: str) -> int:
        """How many reviews of the unit's contract its parent has decided."""
        return len(self.contract_reviews.get(unit_id, ()))

    def review_pending(self, unit_id: str) -> e.ContractReviewRequested | None:
        """The unit's latest review request, if its parent hasn't decided it yet."""
        asked = self.contract_review_requests.get(unit_id)
        if not asked:
            return None
        done = {r.request_seq for r in self.contract_reviews.get(unit_id, ())}
        return asked[-1] if asked[-1].seq not in done else None

    def _on_analysis_recorded(self, ev: e.AnalysisRecorded) -> None:
        self.analyses[self._unit_id(ev)] = ev.analysis

    def _on_split_proposed(self, ev: e.SplitProposed) -> None:
        self.pending_splits[self._unit_id(ev)] = ev

    def _on_budget_requested(self, ev: e.BudgetRequested) -> None:
        self.budget_requests[self._unit_id(ev)] = ev

    def _on_budget_request_decided(self, ev: e.BudgetRequestDecided) -> None:
        uid = self._unit_id(ev)
        if uid in self.budget_requests and self.budget_requests[uid].request_id == ev.request_id:
            del self.budget_requests[uid]

    def _on_limit_reported(self, ev: e.LimitReported) -> None:
        self.limit_reports[self._unit_id(ev)] = ev

    def _on_limit_decided(self, ev: e.LimitDecided) -> None:
        uid = self._unit_id(ev)
        if uid not in self.limit_reports or self.limit_reports[uid].report_id != ev.report_id:
            return
        del self.limit_reports[uid]
        if ev.remedy == Remedy.FRESH_WORKER:
            self.fresh_workers[uid] = self.fresh_workers.get(uid, 0) + 1
            self.sessions.discard((uid, str(Role.LEAF)))

    def _on_split_decided(self, ev: e.SplitDecided) -> None:
        uid = self._unit_id(ev)
        self.pending_splits.pop(uid, None)
        self.split_verdicts[uid] = ev.verdict

    def _on_unit_state_changed(self, ev: e.UnitStateChanged) -> None:
        unit = self.units[self._unit_id(ev)]
        unit.state = ev.state
        if ev.state == UnitState.WORKING:
            # Rework or a change request: earlier approvals no longer hold (Q30).
            unit.checks = {}
        elif ev.state == UnitState.DELIVERED:
            self.rework_reason.pop(unit.id, None)

    def _on_check_recorded(self, ev: e.CheckRecorded) -> None:
        self.units[self._unit_id(ev)].checks[CheckLevel(ev.level)] = ev.passed

    # ------------------------------------------------------------ coordination
    def _on_interface_registered(self, ev: e.InterfaceRegistered) -> None:
        self.interfaces[ev.interface.id] = InterfaceView(spec=ev.interface, registered_by=ev.unit_id)

    def _on_interface_published(self, ev: e.InterfacePublished) -> None:
        view = self.interfaces.get(ev.interface_id)
        if view is None:
            return
        view.published = ev.valid
        view.path = ev.path
        view.problems = list(ev.problems)

    def _on_unit_blocked(self, ev: e.UnitBlocked) -> None:
        self.blocked[self._unit_id(ev)] = list(ev.waiting_for)

    def _on_unit_unblocked(self, ev: e.UnitUnblocked) -> None:
        self.blocked.pop(self._unit_id(ev), None)

    def _on_board_decision_posted(self, ev: e.BoardDecisionPosted) -> None:
        self.boards.setdefault(ev.board_of, []).append(ev.decision)

    def _on_conflict_raised(self, ev: e.ConflictRaised) -> None:
        self.conflicts[ev.conflict.id] = ConflictView(conflict=ev.conflict, on_unit=ev.unit_id, detected_by=ev.detected_by)

    def _on_conflict_resolved(self, ev: e.ConflictResolved) -> None:
        view = self.conflicts.get(ev.conflict_id)
        if view is not None:
            view.resolved = True
            view.resolution = ev.resolution
            view.escalated_to_s3 = ev.escalated_to_s3
        if ev.replaces:  # superseded decisions are no longer in force on any board
            gone = set(ev.replaces)
            for board_of, decisions in self.boards.items():
                self.boards[board_of] = [d for d in decisions if d.id not in gone]

    # ------------------------------------------------------------ work and audit
    def _on_deliverable_submitted(self, ev: e.DeliverableSubmitted) -> None:
        self.submissions[self._unit_id(ev)] = ev

    def _on_audit_completed(self, ev: e.AuditCompleted) -> None:
        uid = ev.result.unit_id
        self.audits.setdefault(uid, []).append(ev)
        if not ev.repeated:  # the same failure repeated for identical work isn't another one
            self.audit_failures_in_row[uid] = 0 if ev.result.passed else self.audit_failures_in_row.get(uid, 0) + 1

    def _on_rework_routed(self, ev: e.ReworkRouted) -> None:
        self.rework_reason[ev.to_unit_id] = ev.reason

    # ------------------------------------------------------------ budget (Q9, Q24, Q31)
    def _on_budget_allocated(self, ev: e.BudgetAllocated) -> None:
        uid = self._unit_id(ev)
        self.accounts.apply(ev)
        self.allocated_at.setdefault(uid, ev.ts)
        self._extend_deadline(uid, ev.amount.seconds, ev.ts)
        self.low_budget_signalled.discard(uid)

    def _on_budget_planned(self, ev: e.BudgetPlanned) -> None:
        self.accounts.apply(ev)

    def _on_budget_consumed(self, ev: e.BudgetConsumed) -> None:
        self.accounts.apply(ev)

    def _on_budget_returned(self, ev: e.BudgetReturned) -> None:
        self.accounts.apply(ev)

    def _on_reserve_drawn(self, ev: e.ReserveDrawn) -> None:
        self.accounts.apply(ev)
        self._extend_deadline(self._unit_id(ev), ev.amount.seconds, ev.ts)
        self.low_budget_signalled.discard(self._unit_id(ev))

    def _on_budget_topped_up(self, ev: e.BudgetToppedUp) -> None:
        uid = ev.unit_id or (self.project.root_unit_id if self.project else None)
        if uid is None:
            raise ValueError("budget top-up with no unit and no root")
        self.accounts.apply(ev)
        self._extend_deadline(uid, ev.amount.seconds, ev.ts)
        self.low_budget_signalled.discard(uid)
        cr = self.change_requests.get(ev.change_request_id)
        if cr is not None:
            cr.top_up = ev.amount

    # ------------------------------------------------------------ signals and approvals
    def _on_algedonic_signal_raised(self, ev: e.AlgedonicSignalRaised) -> None:
        self.signals[ev.signal_id] = ev
        if ev.trigger == e.AlgedonicTrigger.LOW_BUDGET and ev.unit_id is not None:
            self.low_budget_signalled.add(ev.unit_id)

    def _on_approval_requested(self, ev: e.ApprovalRequested) -> None:
        self.approvals[ev.approval_id] = ApprovalView(request=ev)

    def _on_approval_resolved(self, ev: e.ApprovalResolved) -> None:
        view = self.approvals.get(ev.approval_id)
        if view is None:
            raise ValueError(f"approval {ev.approval_id} resolved before it was requested")
        view.resolution = ev
        req = view.request
        if req.kind == e.ApprovalKind.CHANGE_REQUEST and not ev.approved:
            for cr in self.change_requests.values():
                if change_request_approval_id(cr.id) == ev.approval_id and cr.status == ChangeRequestStatus.QUEUED:
                    cr.status = ChangeRequestStatus.DECLINED
        if (req.kind == e.ApprovalKind.PERMISSION and ev.approved and req.tool_name
                and ev.scope in (e.ApprovalScope.UNIT, e.ApprovalScope.RUN)):
            self.grants.append(PermissionGrant(
                tool_name=req.tool_name, scope=ev.scope,
                unit_id=req.unit_id if ev.scope == e.ApprovalScope.UNIT else None, approval_id=ev.approval_id))

    def _on_policy_violation_blocked(self, ev: e.PolicyViolationBlocked) -> None:
        self.policy_violations.append(ev)

    def _on_agent_call_started(self, ev: e.AgentCallStarted) -> None:
        self.calls_in_flight[ev.call_id] = ev

    def _on_agent_call_finished(self, ev: e.AgentCallFinished) -> None:
        started = self.calls_in_flight.pop(ev.call_id, None)
        if started is not None and started.session_id != self.session_of(ev.unit_id or "", ev.role):
            return  # a one-off session (AgentTurn.ephemeral) or the one a fresh worker replaced: never resumed
        # The CLI creates the session as soon as a turn runs; a call cut off by a restart may have created it too.
        if ev.unit_id and (ev.ok or ev.turns > 0 or (started and ev.error.startswith("interrupted"))):
            self.sessions.add((ev.unit_id, str(ev.role)))

    def _on_rate_limit_paused(self, ev: e.RateLimitPaused) -> None:
        self.rate_limited = True
        self.rate_limited_until = ev.resume_at

    def _on_rate_limit_resumed(self, ev: e.RateLimitResumed) -> None:
        self.rate_limited = False
        self.rate_limited_until = None

    # ------------------------------------------------------------ follow-ups
    def _on_driver_failed(self, ev: e.DriverFailed) -> None:
        self.driver_failures[ev.seq] = ev

    def _on_driver_retried(self, ev: e.DriverRetried) -> None:
        self.driver_failures.pop(ev.failure_seq, None)

    def _on_follow_up_received(self, ev: e.FollowUpReceived) -> None:
        self.follow_ups[ev.follow_up_id] = FollowUpView(id=ev.follow_up_id, text=ev.text, received_seq=ev.seq,
                                                      budget=ev.budget)

    def _on_follow_up_classified(self, ev: e.FollowUpClassified) -> None:
        f = self.follow_ups[ev.follow_up_id]
        f.kind = ev.classification.kind
        f.reason = ev.classification.reason
        f.overridden_by_user = ev.overridden_by_user

    def _on_question_answered(self, ev: e.QuestionAnswered) -> None:
        self.follow_ups[ev.follow_up_id].answer = ev.answer

    def _on_change_request_queued(self, ev: e.ChangeRequestQueued) -> None:
        self.change_requests[ev.change_request_id] = ChangeRequestView(
            id=ev.change_request_id, follow_up_id=ev.follow_up_id, text=ev.text, position=ev.position)

    def _on_change_request_edited(self, ev: e.ChangeRequestEdited) -> None:
        self.change_requests[ev.change_request_id].text = ev.text

    def _on_change_request_withdrawn(self, ev: e.ChangeRequestWithdrawn) -> None:
        self.change_requests[ev.change_request_id].status = ChangeRequestStatus.WITHDRAWN

    def _on_change_request_started(self, ev: e.ChangeRequestStarted) -> None:
        self.change_requests[ev.change_request_id].status = ChangeRequestStatus.RUNNING
        if self._project().status != ProjectStatus.RUNNING:
            # A change request reopens a cancelled project or branch (Q63: only that work resumes).
            self.cancelled = False
            self.cancelled_units.clear()

    def _on_change_routed(self, ev: e.ChangeRouted) -> None:
        self.change_requests[ev.change_request_id].routes.append(ev.route)
        self.cancelled_units.discard(ev.route.to_existing_child)  # a stopped unit that gets a change works again

    def _end_running_change_requests(self) -> None:
        """A failed or cancelled project ends the change requests it was running (real p-d444fced: one left
        running blocked the queue for good). A rule of the fold, so logs written before it recover too."""
        for cr in self.running_change_requests():
            cr.status = ChangeRequestStatus.FAILED

    def _on_change_request_completed(self, ev: e.ChangeRequestCompleted) -> None:
        self.change_requests[ev.change_request_id].status = ChangeRequestStatus.COMPLETED

    # ------------------------------------------------------------ workspace and outputs
    def _on_workspace_snapshotted(self, ev: e.WorkspaceSnapshotted) -> None:
        self.snapshots.append(ev)

    def _on_deliverable_manifest_written(self, ev: e.DeliverableManifestWritten) -> None:
        self.manifest = ev.manifest

    def _on_failure_analysed(self, ev: e.FailureAnalysed) -> None:
        self.failure = ev.analysis

    def _on_run_report_written(self, ev: e.RunReportWritten) -> None:
        self.run_report_path = ev.path

    # ------------------------------------------------------------ helpers
    def _project(self) -> Project:
        if self.project is None:
            raise ValueError("event before project_created")
        return self.project

    @staticmethod
    def _unit_id(ev: e.EventBase) -> str:
        if ev.unit_id is None:
            raise ValueError(f"{ev.type} needs a unit_id")  # type: ignore[attr-defined]
        return ev.unit_id
