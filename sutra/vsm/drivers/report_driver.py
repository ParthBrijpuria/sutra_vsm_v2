"""Keeps the run report's status true to the log: rewrites it when the project becomes Ready (also
after each change request). Code only, no agent calls. Failure reports are written by the failure
analysis (FailureDriver), which runs after the Failed status."""

from __future__ import annotations

from sutra.core import events as ev
from sutra.core.domain import ProjectStatus, Role
from sutra.core.views import UnitRunner, UnitView
from sutra.vsm.drivers.base import BaseDriver
from sutra.vsm.report import write_run_report


class ReportDriver(BaseDriver):
    role = Role.S5
    name = "report"
    trigger_types = ("project_status_changed",)

    def target_unit(self, event, state) -> str | None:
        if isinstance(event, ev.ProjectStatusChanged) and event.status == ProjectStatus.READY:
            return state.project.root_unit_id
        return None

    async def handle(self, event, view: UnitView, runner: UnitRunner) -> list:
        if not (isinstance(event, ev.ProjectStatusChanged) and event.status == ProjectStatus.READY):
            return []
        if not any(isinstance(e, ev.RunReportWritten) for e in view.history):
            return []  # Ready only follows a root pass, which writes the first report
        path = write_run_report(view.project.workspace, view.history)
        return [ev.RunReportWritten(**self.base(view, None), path=path)]
