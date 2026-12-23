"""HTTP and WebSocket contract between the engine and the UI.

REST (all JSON, prefix /api):
  GET    /api/projects                       -> list[ProjectSummary]
  POST   /api/projects                       NewProjectRequest -> ProjectSummary
  GET    /api/projects/{id}                  -> ProjectSummary
  GET    /api/projects/{id}/events?after=N   -> list[Event]
  POST   /api/projects/{id}/intake/answers   IntakeAnswersRequest
  POST   /api/projects/{id}/design           DesignDecisionRequest
  POST   /api/uploads                        multipart file (+ annotates=<upload_id>) -> UploadInfo
  GET    /api/projects/{id}/files/raw?path=  the file, read-only (thumbnails)
  GET    /api/projects/{id}/design           -> DesignView (the design waiting for approval, its warnings and quick fixes)
  POST   /api/projects/{id}/follow-ups       FollowUpRequest -> {"follow_up_id": str}
  POST   /api/projects/{id}/follow-ups/{fid}/reclassify  ReclassifyRequest
  PATCH  /api/projects/{id}/change-requests/{cid}        EditChangeRequest (queued only)
  DELETE /api/projects/{id}/change-requests/{cid}
  POST   /api/projects/{id}/control          ControlRequest (pause/resume/cancel, project or unit)
  POST   /api/approvals/{approval_id}        ApprovalDecisionRequest
  GET    /api/projects/{id}/diff?from=&to=   -> {"diff": str}
  POST   /api/projects/{id}/rollback         {"to_commit": str}
  POST   /api/projects/{id}/deliverables/{index}/open   -> {"url": str | None}
  POST   /api/projects/{id}/deliverables/{index}/reveal (show in folder)
  POST   /api/projects/{id}/deliverables/{index}/run    -> {"run_id": str, "kind": "run"|"serve", "url": str | None}
  POST   /api/projects/{id}/deliverables/runs/{run_id}/stop
  GET    /api/projects/{id}/deliverables/runs/{run_id}/log -> {"text": str}
  GET    /api/projects/{id}/units/{uid}/transcript      -> {"lines": list[dict]}
  POST   /api/projects/{id}/units/{uid}/retry           RetryRequest (re-runs the DriverFailed handler)
  POST   /api/projects/{id}/units/{uid}/note            UnitNoteRequest -> UnitReleased(by="note"); 409 unless held, 422 if empty
  POST   /api/projects/{id}/units/{uid}/stop            -> UnitReleased(by="stop"); 409 unless held
  GET    /api/projects/{id}/report           -> {"markdown": str}
  GET    /api/settings  / PUT /api/settings  Settings
  GET    /api/connectors                     -> list[str]
  GET    /api/health                         -> HealthStatus

WebSocket /api/stream?project={id}&after={seq}:
  server -> client: StreamMessage frames. Sends the backlog after `after`, then live events,
  `run_output` chunks and `agent_step` frames (steps of running agent calls; their backlog is a route).
  The UI rebuilds all state (including the replay scrubber) by folding events in seq order.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import Field

from sutra.core.documents import AttachmentKind, DesignWarning, FollowUpKind, Policy, QuickFix, StructureEdit
from sutra.core.domain import BudgetBundle, Model, ProjectStatus, Role
from sutra.core.events import ApprovalScope, DesignProposed, Event


class ProjectSummary(Model):
    id: str
    name: str
    goal: str
    workspace: str
    status: ProjectStatus
    needs_approval: int = 0
    created_at: str
    last_event_seq: int = 0


class NewProjectRequest(Model):
    name: str
    goal: str
    workspace: str = Field(description="Existing folder, or a new folder to create")
    budget: BudgetBundle
    goal_brief: Policy
    attachments: list[str] = Field(default_factory=list, max_length=10, description="upload_ids from POST /api/uploads")


class IntakeAnswersRequest(Model):
    answers: list[str] = Field(default_factory=list,
                               description='One per question; "" (or a missing one) means use its default')
    notes: str = Field(default="", description="'Anything else?': free notes for the design")
    attachments: list[str] = Field(default_factory=list, max_length=10, description="upload_ids from POST /api/uploads")


class DesignDecisionRequest(Model):
    approved: bool
    edit_notes: str = ""
    structure: StructureEdit | None = Field(
        default=None, description="Approve with the user's edited structure: root S3 writes its contracts, then work "
        "starts (no second approval). split=False: the root does the work itself.")
    budget: BudgetBundle | None = Field(default=None, description="Approve with this new project total (a quick fix)")
    go_on: bool = Field(default=False, description="With approved=true, when a warning says the plan isn't feasible: the "
                        "user knows and goes on anyway. Without it the user is asked before the work starts")
    sutra_decides: bool = Field(default=False, description="With approved=false: redesign, not bound by the user's "
                                "structure (the 'let Sutra decide' quick fix)")
    attachments: list[str] = Field(default_factory=list, max_length=10, description="upload_ids from POST /api/uploads")


class UploadInfo(Model):
    upload_id: str
    name: str
    kind: AttachmentKind
    size: int
    converted: list[str] = Field(default_factory=list, description="Office files: names of the conversions")
    annotated: str | None = Field(default=None, description="The annotated PNG's name, once one is uploaded")
    note: str = Field(default="", description="A conversion problem; the original is still attached")


class QuickFixAction(Model):
    fix: QuickFix
    request: DesignDecisionRequest = Field(description="POST this to /design to apply the fix")


class WarningView(Model):
    warning: DesignWarning
    actions: list[QuickFixAction] = Field(default_factory=list)


class DesignView(Model):
    """The design waiting for the user's decision, with its warnings and their quick fixes as ready requests."""

    approval_id: str | None = Field(default=None, description="The pending design approval, if any")
    design: DesignProposed
    structure: StructureEdit = Field(description="The proposed structure in the editable shape (the editor's start)")
    budget: BudgetBundle = Field(description="The project's current total")
    warnings: list[WarningView] = Field(default_factory=list)


class FollowUpRequest(Model):
    text: str
    budget: BudgetBundle | None = Field(default=None, description="Change requests: the top-up (Q59)")
    attachments: list[str] = Field(default_factory=list, max_length=10, description="upload_ids from POST /api/uploads")


class ReclassifyRequest(Model):
    kind: FollowUpKind


class EditChangeRequest(Model):
    text: str


class ControlRequest(Model):
    action: Literal["pause", "resume", "cancel"]
    unit_id: str | None = None


class ApprovalDecisionRequest(Model):
    approved: bool
    scope: ApprovalScope | None = None
    choice: str = ""
    note: str = ""
    attachments: list[str] = Field(default_factory=list, max_length=10, description="upload_ids from POST /api/uploads")


class HealthStatus(Model):
    claude_cli_found: bool
    claude_cli_version: str = ""
    logged_in: bool
    detail: str = ""


class RunOutput(Model):
    """One chunk of a deliverable run's output (ephemeral; the full log is saved under .sutra/runs/)."""

    run_id: str
    stream: Literal["stdout", "stderr"]
    text: str


class AgentStep(Model):
    """One step of a running agent call, streamed live and kept in the project's step store, never the event
    log (docs/vsm-view.md, decisions 10 and 22-24). `kind`: `tool` = a tool call (`summary` is the command, the
    path with its action, the query or the URL); `result` = that call's result (`ok` from its is_error,
    `summary` its first line); `text` = the first line of a narration block. Summaries are at most 200
    characters, secrets masked; the full output stays in the transcript."""

    project_id: str
    unit_id: str
    role: Role
    call_id: str = Field(description="AgentCallStarted.call_id of the call this step belongs to")
    index: int = Field(description="Position in the call, from 0; orders steps with equal ts")
    ts: datetime
    kind: Literal["tool", "text", "result"]
    tool: str = Field(default="", description="Tool name as the CLI gives it, e.g. Bash, mcp__sutra__submit_deliverable")
    tool_use_id: str = Field(default="", description="Pairs a `result` with its `tool` step")
    summary: str
    ok: bool | None = Field(default=None, description="`result` steps only: false when the tool call failed")


class StreamMessage(Model):
    kind: Literal["event", "backlog_done", "ping", "run_output", "agent_step"]
    event: Event | None = None
    run_output: RunOutput | None = None
    agent_step: AgentStep | None = Field(default=None, description="kind agent_step: live only, never an event")


class UnitNoteRequest(Model):
    note: str = Field(min_length=1, description="The human's note to a held unit")


class RetryRequest(Model):
    failure_seq: int = Field(description="Seq of the DriverFailed event to retry")
