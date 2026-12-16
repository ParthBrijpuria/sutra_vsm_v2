"""HTTP and WebSocket contract between the engine and the UI.

REST (all JSON, prefix /api):
  GET    /api/projects                       -> list[ProjectSummary]
  POST   /api/projects                       NewProjectRequest -> ProjectSummary
  GET    /api/projects/{id}                  -> ProjectSummary
  GET    /api/projects/{id}/events?after=N   -> list[Event]
  POST   /api/projects/{id}/intake/answers   IntakeAnswersRequest
  POST   /api/projects/{id}/design           DesignDecisionRequest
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
  server -> client: StreamMessage frames. Sends the backlog after `after`, then live events.
  The UI rebuilds all state (including the replay scrubber) by folding events in seq order.
"""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from sutra.core.documents import FollowUpKind, Policy
from sutra.core.domain import BudgetBundle, Model, ProjectStatus
from sutra.core.events import ApprovalScope, Event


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


class IntakeAnswersRequest(Model):
    answers: list[str]


class DesignDecisionRequest(Model):
    approved: bool
    edit_notes: str = ""


class FollowUpRequest(Model):
    text: str
    budget: BudgetBundle | None = Field(default=None, description="Change requests: the top-up (Q59)")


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


class StreamMessage(Model):
    kind: Literal["event", "backlog_done", "ping", "run_output"]
    event: Event | None = None
    run_output: RunOutput | None = None


class UnitNoteRequest(Model):
    note: str = Field(min_length=1, description="The human's note to a held unit")


class RetryRequest(Model):
    failure_seq: int = Field(description="Seq of the DriverFailed event to retry")
