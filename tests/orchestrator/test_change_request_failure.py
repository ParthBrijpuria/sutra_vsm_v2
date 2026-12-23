"""A failed or cancelled project ends the change request it was running, so the queue moves on (real p-d444fced:
a change request left 'running' by a failure blocked the next one's approval for good)."""

from __future__ import annotations

from sutra.core import events as e
from sutra.core import documents as d
from sutra.core.domain import BudgetBundle, ProjectStatus, UnitState
from sutra.orchestrator import Engine
from sutra.store.projection import ChangeRequestStatus
from sutra.store.sqlite import SqliteEventStore

from .fakes import ScriptedRunner
from .test_mechanics import running


def _queued(orch, cid: str, position: int) -> e.ChangeRequestQueued:
    return e.ChangeRequestQueued(ts=orch.now(), project_id="p-test", change_request_id=cid, follow_up_id=f"f-{cid}",
                                 text=f"change {cid}", position=position)


def _signed(orch) -> e.ContractSigned:  # past intake: a change request has a design to change
    return e.ContractSigned(ts=orch.now(), project_id="p-test", unit_id="u-root", contract=d.Contract(
        id="k-root", unit_id="u-root", goal="g", acceptance=[], budget=BudgetBundle.zero()))


def _cr_approvals(s):
    return [a for a in s.pending_approvals() if a.request.kind == e.ApprovalKind.CHANGE_REQUEST]


async def test_a_failure_ends_the_running_change_request_and_the_next_is_asked(make_engine, new_project):
    orch = await new_project(make_engine())
    await orch.append(_signed(orch))
    await running(orch)
    await orch.append(_queued(orch, "cr-1", 1),
                      e.ChangeRequestStarted(ts=orch.now(), project_id="p-test", change_request_id="cr-1"))
    await orch.idle()
    s = orch.state
    await orch.control("cancel")
    await orch.idle()
    assert s.project.status == ProjectStatus.FAILED
    assert s.change_requests["cr-1"].status == ChangeRequestStatus.FAILED and not s.running_change_requests()
    # a change request queued on the failed project is asked at once, and approving it reopens the project
    await orch.append(_queued(orch, "cr-2", 2))
    await orch.idle()
    [ap] = _cr_approvals(s)
    await orch.resolve_approval(ap.id, approved=True)
    await orch.idle()
    assert s.project.status == ProjectStatus.RUNNING and s.change_requests["cr-2"].status == ChangeRequestStatus.RUNNING
    assert not s.is_cancelled("u-root")


async def test_a_log_stuck_before_the_fix_recovers_on_restart(tmp_path, clock, workspace, new_project):
    """The old engine never closed cr-1 and never asked about cr-2; reopening asks without touching the log."""
    engine1 = Engine(runner=ScriptedRunner(), drivers=[], clock=clock, workspace_factory=lambda p, pid: workspace)
    orch = await new_project(engine1)
    await orch.append(_signed(orch))
    await running(orch)
    await orch.append(_queued(orch, "cr-1", 1),
                      e.ChangeRequestStarted(ts=orch.now(), project_id="p-test", change_request_id="cr-1"))
    await orch.idle()
    await engine1.close()
    # what the old engine left: cancelled and failed with cr-1 running, cr-2 queued, every event dispatched
    store = await SqliteEventStore.open(tmp_path / "p-test" / ".sutra" / "sutra.db")
    try:
        stored = await store.append_many([
            e.ProjectCancelled(ts=clock.now(), project_id="p-test"),
            e.ProjectStatusChanged(ts=clock.now(), project_id="p-test", status=ProjectStatus.FAILED,
                                   reason="Out of budget: Root (the deadline has passed)"),
            _queued(orch, "cr-2", 2)])
        await store.record_dispatch("p-test", stored[-1].seq, [])
    finally:
        await store.close()

    engine2 = Engine(runner=ScriptedRunner(), drivers=[], clock=clock, workspace_factory=lambda p, pid: workspace)
    try:
        orch2 = await engine2.open_project(str(tmp_path / "p-test"), "p-test")
        await orch2.idle()
        s = orch2.state
        assert s.change_requests["cr-1"].status == ChangeRequestStatus.FAILED
        [ap] = _cr_approvals(s)
        assert ap.request.detail == "change cr-2"
    finally:
        await engine2.close()


async def test_a_reopened_project_is_no_longer_cancelled(make_engine, new_project):
    orch = await new_project(make_engine())
    await orch.append(_signed(orch))
    await running(orch)
    await orch.control("cancel")
    await orch.idle()
    s = orch.state
    assert s.is_cancelled() and s.project.status == ProjectStatus.FAILED
    await orch.append(_queued(orch, "cr-1", 1))
    await orch.idle()
    [ap] = _cr_approvals(s)
    await orch.resolve_approval(ap.id, approved=True)
    await orch.idle()
    assert not s.is_cancelled() and s.project.status == ProjectStatus.RUNNING


async def test_a_project_is_not_ready_in_the_moment_a_queued_change_starts(make_engine, new_project):
    orch = await new_project(make_engine())
    await orch.append(_signed(orch))
    await running(orch)
    # handled one after the other: the change starts, and its event comes after the root's
    await orch.append(_queued(orch, "cr-1", 1), e.UnitStateChanged(ts=orch.now(), project_id="p-test", unit_id="u-root",
                                                                  state=UnitState.FINAL))
    await orch.idle()
    s = orch.state
    assert s.project.status == ProjectStatus.RUNNING and s.change_requests["cr-1"].status == ChangeRequestStatus.RUNNING
