"""What the user finds in `output/` when a run ends. Code only, no agent calls.

Ready (also after each change request): the run report is written again with the final status. Failed or stopped: the
report, and what exists so far in `output/unfinished/` (`unfinished.py`); the failure analysis (FailureDriver) adds
its findings to the report later."""

from __future__ import annotations

from sutra.core import events as ev
from sutra.core.domain import ProjectStatus, Role
from sutra.core.views import UnitRunner, UnitView
from sutra.vsm.drivers.base import BaseDriver
from sutra.vsm.report import write_run_report
from sutra.vsm.unfinished import remove_unfinished, write_unfinished


class ReportDriver(BaseDriver):
    role = Role.S5
    name = "report"
    trigger_types = ("project_status_changed",)

    def target_unit(self, event, state) -> str | None:
        if isinstance(event, ev.ProjectStatusChanged) and event.status in (ProjectStatus.READY, ProjectStatus.FAILED):
            return state.project.root_unit_id
        return None

    async def handle(self, event, view: UnitView, runner: UnitRunner) -> list:
        if not isinstance(event, ev.ProjectStatusChanged) or view.project.status != event.status:
            return []
        workspace, unfinished = view.project.workspace, ""
        if event.status == ProjectStatus.READY:
            if not any(isinstance(e, ev.RunReportWritten) for e in view.history):
                return []  # Ready only follows a root pass, which writes the first report
            remove_unfinished(workspace)
        elif event.status == ProjectStatus.FAILED and view.contract is not None:
            unfinished = write_unfinished(workspace, view.history, event.reason)
        else:
            return []  # still at intake: nothing was made
        path = write_run_report(workspace, view.history)
        return [ev.RunReportWritten(**self.base(view, None), path=path, unfinished=unfinished)]
