"""Engine mechanics on fake drivers: concurrency cap, session serialisation, pause/resume/cancel,
retries, rate limits, budget ledger and signals, guards, approvals, follow-up queue, recovery."""

from __future__ import annotations

import asyncio

import pytest

from sutra.core import documents as d
from sutra.core import events as e
from sutra.core.domain import BudgetBundle, ProjectStatus, Role, UnitState
from sutra.core.protocols import AgentResult, RunErrorKind
from sutra.core.settings import Settings
from sutra.orchestrator import Engine, EngineError
from sutra.orchestrator.engine import Limiter

from .fakes import FnDriver, ScriptedRunner, call, change_done, create_children, ev, fail, ok, proposed


async def spawn_children(orch, n: int, parent: str = "u-root", budget: float = 1.0, prefix: str = "u-k"):
    """Create n children of `parent` through the guarded path, as a parent's S3 would."""
    from sutra.orchestrator.context import unit_view

    view = unit_view(orch.state, parent, orch.settings)
    kids = [(f"{prefix}{i}", proposed(f"K{i}", cost=budget, turns=50, seconds=600)) for i in range(n)]
    await orch.submit(create_children(view, kids))
    await orch.idle()
    return [k for k, _ in kids]


def leaf_driver(trigger: str = "progress_reported", **kw) -> FnDriver:
    async def work(event, view, runner):
        r = await call(view, runner, Role.LEAF)
        return [ev(e.DeliverableSubmitted, view, summary=f"ok={r.ok} {r.error_kind}")]

    return FnDriver(Role.LEAF, [trigger], work, **kw)


async def poke(orch, unit_id: str, text: str = "go"):
    await orch.append(e.ProgressReported(ts=orch.now(), project_id=orch.project_id, unit_id=unit_id, text=text))


async def until(pred, timeout: float = 2.0) -> None:
    loop = asyncio.get_running_loop()
    end = loop.time() + timeout
    while not pred():
        if loop.time() > end:
            raise TimeoutError("condition not met")
        await asyncio.sleep(0.001)


def submissions(orch) -> dict[str, str]:
    return {u: s.summary for u, s in orch.state.submissions.items()}


# ------------------------------------------------------------------ concurrency
async def test_global_concurrency_cap(make_engine, new_project, runner):
    engine = make_engine([leaf_driver()], settings=Settings(max_concurrent_calls=2))
    orch = await new_project(engine)
    kids = await spawn_children(orch, 5)
    runner.hold()
    for k in kids:
        await poke(orch, k)
    await asyncio.wait_for(runner.started.wait(), 1)
    for _ in range(20):
        await asyncio.sleep(0)
    assert runner.running == 2
    runner.release()
    await orch.idle()
    assert runner.peak == 2 and engine.limiter.peak == 2
    assert len(submissions(orch)) == 5


async def test_planning_does_not_wait_behind_workers():
    """Real runs: four new projects sat for minutes because workers held every place."""
    cap, held = Limiter(1), []

    async def hold(role):
        async with cap.place(role):
            held.append(role)
            await asyncio.Event().wait()

    tasks = [asyncio.create_task(hold(r)) for r in (Role.LEAF, Role.LEAF, Role.S3_STAR, Role.S5, Role.S3, Role.S4)]
    await until(lambda: len(held) == 3)
    await asyncio.sleep(0)
    assert held == [Role.LEAF, Role.S5, Role.S3]
    for t in tasks:
        t.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)
    assert cap.running == 0


async def test_cap_is_shared_by_projects(make_engine, new_project, runner):
    engine = make_engine([leaf_driver()], settings=Settings(max_concurrent_calls=3))
    a = await new_project(engine, project_id="p-a")
    b = await new_project(engine, project_id="p-b")
    ka = await spawn_children(a, 3)
    kb = await spawn_children(b, 3)
    runner.hold()
    for k in ka:
        await poke(a, k)
    for k in kb:
        await poke(b, k)
    await until(lambda: runner.running == 3)
    for _ in range(30):
        await asyncio.sleep(0)
    assert runner.running == 3
    runner.release()
    await a.idle()
    await b.idle()
    assert runner.peak == 3


async def test_one_turn_at_a_time_per_session(make_engine, new_project, runner):
    engine = make_engine([leaf_driver()])
    orch = await new_project(engine)
    [k] = await spawn_children(orch, 1)
    runner.hold()
    await poke(orch, k, "one")
    await poke(orch, k, "two")
    await until(lambda: runner.running == 1)
    for _ in range(20):
        await asyncio.sleep(0)
    assert runner.running == 1  # the second job waits for the session
    runner.release()
    await orch.idle()
    assert runner.peak == 1 and len([c for c in runner.calls if c[0].unit_id == k]) == 2


# ------------------------------------------------------------------ pause, resume, cancel (Q29)
async def test_pause_and_resume_project(make_engine, new_project, runner):
    engine = make_engine([leaf_driver()])
    orch = await new_project(engine)
    [k] = await spawn_children(orch, 1)
    await orch.control("pause")
    await poke(orch, k)
    await orch.idle()  # the job is parked, so the project counts as idle
    assert runner.calls == []
    await orch.control("resume")
    await orch.idle()
    assert len(runner.calls) == 1 and k in submissions(orch)


async def test_pause_one_unit_pauses_only_its_subtree(make_engine, new_project, runner):
    engine = make_engine([leaf_driver()])
    orch = await new_project(engine)
    a, b = await spawn_children(orch, 2)
    await orch.control("pause", unit_id=a)
    await poke(orch, a)
    await poke(orch, b)
    await orch.idle()
    assert [c[0].unit_id for c in runner.calls] == [b]
    await orch.control("resume", unit_id=a)
    await orch.idle()
    assert sorted(submissions(orch)) == sorted([a, b])


async def test_pause_stops_new_calls_between_turns(make_engine, new_project, runner):
    async def two_calls(event, view, r):
        await call(view, r, Role.LEAF, "first")
        await call(view, r, Role.LEAF, "second")
        return [ev(e.DeliverableSubmitted, view, summary="both")]

    engine = make_engine([FnDriver(Role.LEAF, ["progress_reported"], two_calls)])
    orch = await new_project(engine)
    [k] = await spawn_children(orch, 1)
    runner.hold()
    await poke(orch, k)
    await asyncio.wait_for(runner.started.wait(), 1)
    await orch.control("pause")
    runner.release()
    await orch.idle()
    assert len(runner.calls) == 1  # the running call finished; the next waits
    await orch.control("resume")
    await orch.idle()
    assert len(runner.calls) == 2


async def test_cancel_unit_drops_its_parked_work_and_kills_processes(make_engine, new_project, runner):
    engine = make_engine([leaf_driver()])
    orch = await new_project(engine)
    a, b = await spawn_children(orch, 2)
    await orch.control("pause")
    await poke(orch, a)
    await poke(orch, b)
    await orch.idle()
    await orch.control("cancel", unit_id=a)
    await orch.control("resume")
    await orch.idle()
    assert [c[0].unit_id for c in runner.calls] == [b]
    assert ("p-test", a) in runner.cancelled
    assert orch.state.project.status == ProjectStatus.INTAKE  # cancelling one unit doesn't fail the project


async def test_cancel_project_fails_it(make_engine, new_project, runner):
    engine = make_engine()
    orch = await new_project(engine)
    await orch.control("cancel")
    await orch.idle()
    assert orch.state.project.status == ProjectStatus.FAILED and orch.state.cancelled
    assert ("p-test", None) in runner.cancelled
    with pytest.raises(EngineError):
        await orch.control("explode")


# ------------------------------------------------------------------ retries and rate limits (Q54)
async def test_failed_call_is_retried_twice_with_backoff(make_engine, new_project, runner, clock):
    engine = make_engine([leaf_driver()])
    orch = await new_project(engine)
    [k] = await spawn_children(orch, 1)
    context = {"context_tokens": 70, "context_window": 200}
    runner.script(k, Role.LEAF, fail().model_copy(update=context), fail(), ok().model_copy(update=context))
    await poke(orch, k)
    await orch.idle()
    assert len(runner.calls) == 3 and clock.sleeps == [2.0, 8.0]
    assert submissions(orch)[k].startswith("ok=True")
    finished = [x for x in orch.state.recent_events(k) if x.type == "agent_call_finished"]
    assert [f.ok for f in finished] == [False, False, True]
    assert [(f.context_tokens, f.context_window) for f in finished] == [(70, 200), (None, None), (70, 200)]


async def test_failure_after_retries_goes_back_to_the_driver(make_engine, new_project, runner):
    engine = make_engine([leaf_driver()])
    orch = await new_project(engine)
    [k] = await spawn_children(orch, 1)
    runner.script(k, Role.LEAF, fail(), fail(), fail(), ok())
    await poke(orch, k)
    await orch.idle()
    assert len(runner.calls) == 3
    assert submissions(orch)[k] == "ok=False crash"


async def test_auth_errors_are_not_retried(make_engine, new_project, runner):
    engine = make_engine([leaf_driver()])
    orch = await new_project(engine)
    [k] = await spawn_children(orch, 1)
    runner.script(k, Role.LEAF, fail(RunErrorKind.AUTH))
    await poke(orch, k)
    await orch.idle()
    assert len(runner.calls) == 1 and submissions(orch)[k] == "ok=False auth"


async def test_rate_limit_pauses_every_project_and_resumes(make_engine, new_project, runner, clock):
    engine = make_engine([leaf_driver()])
    a = await new_project(engine, project_id="p-a")
    b = await new_project(engine, project_id="p-b")
    [ka] = await spawn_children(a, 1)
    runner.script(ka, Role.LEAF, fail(RunErrorKind.RATE_LIMIT, retry_after=90), ok())
    t0 = clock.now()
    await poke(a, ka)
    await a.idle()
    await b.idle()
    assert 90 in clock.sleeps
    for orch in (a, b):
        kinds = [x for x in orch.state.recent_events(None) if x.type.startswith("rate_limit")]
        assert [x.type for x in kinds] == ["rate_limit_paused", "rate_limit_resumed"]
        assert (kinds[0].resume_at - t0).total_seconds() == 90
        assert not orch.state.rate_limited
    assert submissions(a)[ka].startswith("ok=True")
    assert len(runner.calls) == 2  # the rate-limited call didn't use up a retry


async def test_work_waits_during_a_rate_limit(make_engine, new_project, runner, clock):
    engine = make_engine([leaf_driver()])
    orch = await new_project(engine)
    a, b = await spawn_children(orch, 2)
    engine.rate_limited = True
    await poke(orch, b)
    await orch.idle()
    assert runner.calls == []
    engine.rate_limited = False
    await orch.notify()
    await orch.idle()
    assert len(runner.calls) == 1


# ------------------------------------------------------------------ budget ledger and signals
async def test_call_cost_ceiling_is_what_is_left(make_engine, new_project, runner):
    engine = make_engine([leaf_driver()])
    orch = await new_project(engine)
    [k] = await spawn_children(orch, 1, budget=1.0)
    await poke(orch, k)
    await orch.idle()
    assert runner.calls[0][1].max_cost_usd == pytest.approx(1.0)


async def test_a_unit_that_runs_low_gets_more_without_asking(make_engine, new_project, runner):
    engine = make_engine([leaf_driver()])
    orch = await new_project(engine)
    [k] = await spawn_children(orch, 1, budget=1.0)
    runner.script(k, Role.LEAF, ok(cost=0.95), ok(cost=0.1))
    for _ in range(2):
        await poke(orch, k)
        await orch.idle()
    s = orch.state
    assert not s.signals and len(runner.calls) == 2 and orch.errors == []
    # before its second call it got a quarter of its contract again: 0.05 left, so 0.45 more (half of it is enough
    # for a call like its biggest)
    assert runner.calls[1][1].max_cost_usd == pytest.approx(0.5)
    assert s.budgets["u-root"].allocated.cost_usd == 10  # moved, not added


async def running(orch) -> None:
    await orch.append(e.ProjectStatusChanged(ts=orch.now(), project_id=orch.project_id, status=ProjectStatus.RUNNING))
    await orch.idle()


async def test_the_project_asks_once_and_waits_when_nothing_is_left(make_engine, new_project, runner):
    engine = make_engine([leaf_driver()])
    orch = await new_project(engine)
    await running(orch)
    [a, b] = await spawn_children(orch, 2, budget=3.0)
    runner.script(a, Role.LEAF, ok(cost=9.3))  # the project has $0.70 of $10 left
    await poke(orch, a)
    await orch.idle()
    s = orch.state
    [ap] = s.pending_approvals()
    assert ap.request.unit_id == "u-root" and ap.request.options == ["add budget", "deliver what exists", "stop"]
    assert ap.request.detail.startswith("Spent: $9.30 of $10.00") and "Left: K0, K1." in ap.request.detail
    runner.script(b, Role.LEAF, ok(cost=0.7))
    await poke(orch, b)  # b still has some: it goes on while the human decides
    await orch.idle()
    assert len(runner.calls) == 2
    await poke(orch, a)
    await poke(orch, b)
    await orch.idle()
    assert len(runner.calls) == 2 and len(s.signals) == 1  # both wait, one question
    assert s.project.status == ProjectStatus.RUNNING
    await orch.resolve_approval(ap.id, approved=True, choice="add budget")
    await orch.idle()
    assert len(runner.calls) == 4 and orch.errors == []
    [top] = [x for x in s.history if x.type == "budget_topped_up"]
    assert top.unit_id == "u-root" and top.amount.cost_usd == pytest.approx(5)  # half of the approved budget


@pytest.mark.parametrize("choice, approved, reason", [
    ("stop", False, "Out of budget: stopped by the user"),
    ("deliver what exists", True, "Delivered unfinished at your request")])
async def test_out_of_budget_ends_only_by_the_humans_choice(make_engine, new_project, runner, choice, approved, reason):
    async def analyse(event, view, runner_):
        if event.status == ProjectStatus.FAILED:
            r = await call(view, runner_, Role.S4, "failure analysis")
            return [ev(e.ProgressReported, view, text=f"analysed ok={r.ok}")]

    engine = make_engine([leaf_driver(), FnDriver(Role.S4, ["project_status_changed"], analyse,
                                                  target=lambda event, state: "u-k0")])
    orch = await new_project(engine, budget=BudgetBundle(cost_usd=1.0, turns=100, seconds=3600))
    await running(orch)
    [k] = await spawn_children(orch, 1, budget=0.8)
    runner.script(k, Role.LEAF, ok(cost=0.95))
    await poke(orch, k)
    await orch.idle()
    [ap] = orch.state.pending_approvals()
    await orch.resolve_approval(ap.id, approved=approved, choice=choice)
    await orch.idle()
    s = orch.state
    assert s.project.status == ProjectStatus.FAILED and s.is_cancelled()
    assert [x for x in s.history if x.type == "project_status_changed"][-1].reason == reason
    assert orch.errors == []
    # what runs after the failure runs at any time, even on the exhausted unit, with what was kept for it
    assert [c[1].purpose for c in runner.calls] == ["work", "failure analysis"]
    assert runner.calls[-1][1].max_cost_usd == pytest.approx(0.05)

@pytest.mark.parametrize("choice, reason", [("deliver what exists", e.DELIVERED_UNFINISHED), ("try again", ""),
                                            ("stop this unit", "Stopped by the user: Root")])  # nothing above it goes on
async def test_an_escalation_can_end_the_project(make_engine, new_project, choice, reason):
    orch = await new_project(make_engine())
    await running(orch)
    await orch.append(e.ApprovalRequested(ts=orch.now(), project_id="p-test", unit_id="u-root", approval_id="ap-unchecked-u-root-1",
                                          kind=e.ApprovalKind.ESCALATION, title="t", detail="d", options=[choice]))
    await orch.resolve_approval("ap-unchecked-u-root-1", approved=True, choice=choice)
    await orch.idle()
    assert orch.errors == [] and (orch.state.project.status == ProjectStatus.FAILED) == bool(reason)
    assert [x.reason for x in orch.state.history if x.type == "project_status_changed"][-1] == reason


async def test_a_call_cut_off_by_its_units_budget_goes_on_with_more(make_engine, new_project, runner):
    engine = make_engine([leaf_driver()])
    orch = await new_project(engine)
    await running(orch)
    [k] = await spawn_children(orch, 1, budget=1.0)
    hit_ceiling = AgentResult(ok=False, session_id="", error_kind=RunErrorKind.BUDGET, error="max budget",
                              cost_usd=1.0, turns=3, duration_ms=1000)
    runner.script(k, Role.LEAF, hit_ceiling, ok())
    await poke(orch, k)
    await orch.idle()
    assert len(runner.calls) == 2 and runner.calls[1][2] is True  # resumed the session it started, nobody asked
    assert list(submissions(orch).values())[-1] == "ok=True None"
    assert orch.state.project.status == ProjectStatus.RUNNING and orch.errors == [] and not orch.state.signals


async def test_per_call_ceiling_alone_is_not_exhaustion(make_engine, new_project, runner):
    engine = make_engine([leaf_driver()])
    orch = await new_project(engine)
    await running(orch)
    [k] = await spawn_children(orch, 1, budget=1.0)
    runner.script(k, Role.LEAF, AgentResult(ok=False, session_id="", error_kind=RunErrorKind.BUDGET,
                                            error="max budget", cost_usd=0.2, turns=1, duration_ms=1000))
    await poke(orch, k)
    await orch.idle()
    assert len(runner.calls) == 1 and list(submissions(orch).values())[-1] == "ok=False budget"
    assert orch.state.project.status == ProjectStatus.RUNNING and not orch.state.signals


async def test_change_request_reopens_a_failed_project(make_engine, new_project, runner):
    engine = make_engine([leaf_driver(), FnDriver(Role.S5, ["follow_up_received"], _classify)])
    orch = await new_project(engine)
    s = orch.state
    await orch.append(e.ContractSigned(ts=orch.now(), project_id="p-test", unit_id="u-root", contract=d.Contract(
        id="k-root", unit_id="u-root", goal="g", acceptance=[d.AcceptanceCriterion(id="a", description="a")],
        budget=BudgetBundle(cost_usd=10, turns=600, seconds=7200))))
    await running(orch)
    await orch.control("cancel")
    await orch.idle()
    assert s.project.status == ProjectStatus.FAILED
    fid = await orch.follow_up("Redo it smaller", budget=BudgetBundle(cost_usd=2, turns=100, seconds=1200))
    await orch.idle()
    [ap] = [a for a in s.pending_approvals() if a.request.kind == e.ApprovalKind.CHANGE_REQUEST]
    await orch.resolve_approval(ap.id, approved=True)
    await orch.idle()
    assert s.project.status == ProjectStatus.RUNNING and not s.is_cancelled()
    assert s.running_change_requests()[0].follow_up_id == fid
    topped = [x for x in s.history if x.type == "budget_topped_up"]
    assert topped[-1].amount.cost_usd == 2
    await poke(orch, "u-root")  # work runs again
    await orch.idle()
    assert list(submissions(orch).values())[-1] == "ok=True None"
    await change_done(orch, f"cr-{fid}")
    await orch.append(e.UnitStateChanged(ts=orch.now(), project_id="p-test", unit_id="u-root",
                                         state=UnitState.FINAL))
    await orch.idle()
    assert s.project.status == ProjectStatus.READY
    assert s.change_requests[f"cr-{fid}"].status.value == "completed"


async def test_no_change_request_for_a_project_failed_at_intake(make_engine, new_project):
    engine = make_engine([FnDriver(Role.S5, ["follow_up_received"], _classify)])
    orch = await new_project(engine)
    await orch.control("cancel")
    await orch.follow_up("Try again")
    await orch.idle()
    assert orch.state.project.status == ProjectStatus.FAILED
    assert not [a for a in orch.state.pending_approvals() if a.request.kind == e.ApprovalKind.CHANGE_REQUEST]


async def test_driver_failing_after_cancel_is_not_an_engine_error(make_engine, new_project, runner):
    async def boom(event, view, runner_):
        await orch.control("cancel")
        await until(lambda: orch.state.is_cancelled())
        raise RuntimeError("the session was killed")

    engine = make_engine([FnDriver(Role.LEAF, ["progress_reported"], boom)])
    orch = await new_project(engine)
    await poke(orch, "u-root")
    await orch.idle()
    assert orch.errors == []


async def test_only_the_projects_deadline_stops_a_unit(make_engine, new_project, runner, clock):
    engine = make_engine([leaf_driver()])
    orch = await new_project(engine)
    await running(orch)  # the deadline clock runs only while the project is Running
    [k] = await spawn_children(orch, 1)
    clock.advance(601)  # the child's 600 s have passed: only a plan, the project has time
    await poke(orch, k)
    await orch.idle()
    assert len(runner.calls) == 1
    clock.advance(7200)
    await poke(orch, k)
    await orch.idle()
    assert len(runner.calls) == 1
    [ap] = orch.state.pending_approvals()
    assert "120 min of 120 min" in ap.request.detail
    await orch.resolve_approval(ap.id, approved=True)  # no choice: carry on, with half the time again
    await orch.idle()
    assert len(runner.calls) == 2
    [top] = [x for x in orch.state.history if x.type == "budget_topped_up"]
    assert top.amount == BudgetBundle(cost_usd=0, turns=0, seconds=3600)


async def test_rework_paid_from_leftover_then_parent_reserve(make_engine, new_project, runner):
    engine = make_engine()
    orch = await new_project(engine)
    [k] = await spawn_children(orch, 1, budget=1.0)
    s = orch.state
    # rework needs 15% of the contract (0.15, 7 turns, 90 s); the leftover (0.05, 5, 500) is short by (0.10, 2, 0)
    await orch.append(e.BudgetConsumed(ts=orch.now(), project_id="p-test", unit_id=k, role=Role.LEAF,
                                       amount=BudgetBundle(cost_usd=0.95, turns=45, seconds=100)))
    await orch.idle()
    pot, zero = BudgetBundle(cost_usd=1.0, turns=50, seconds=0), BudgetBundle.zero()
    await orch.append(e.BudgetPlanned(ts=orch.now(), project_id="p-test", unit_id="u-root", own=zero, pot=pot, cases={},
                                      unallocated=zero, short=zero, short_minimum=zero, units=[]))
    await orch.append(e.ReworkRouted(ts=orch.now(), project_id="p-test", unit_id="u-root", from_unit_id="u-root",
                                     to_unit_id=k, reason="fix it"))
    await orch.idle()
    [draw] = [x for x in s.recent_events(k) if x.type == "reserve_drawn"]
    assert draw.from_unit_id == "u-root"
    assert draw.amount.cost_usd == pytest.approx(0.10, abs=1e-9) and draw.amount.turns == 2 and draw.amount.seconds == 0
    assert s.budgets["u-root"].reserve == pot - draw.amount


async def test_no_reserve_draw_when_leftover_covers_rework(make_engine, new_project):
    engine = make_engine()
    orch = await new_project(engine)
    [k] = await spawn_children(orch, 1, budget=1.0)
    await orch.append(e.ReworkRouted(ts=orch.now(), project_id="p-test", unit_id="u-root", from_unit_id="u-root",
                                     to_unit_id=k, reason="fix it"))
    await orch.idle()
    assert not [x for x in orch.state.recent_events(k) if x.type == "reserve_drawn"]


# ------------------------------------------------------------------ guards and limit signals
@pytest.mark.parametrize("old_log", [False, True])
async def test_a_split_past_the_depth_cap_is_refused_and_the_worker_goes_on(make_engine, new_project, runner, tmp_path, old_log):
    from sutra.vsm.drivers.splits import SplitJudgeDriver

    drivers = [leaf_driver("split_decided"), *([] if old_log else [SplitJudgeDriver()])]
    engine = make_engine(drivers, settings=Settings(max_depth=1))
    orch = await new_project(engine)
    await running(orch)
    [k] = await spawn_children(orch, 1)
    proposal = d.SplitProposal(unit_id=k, reason="big", driver=d.ComplexityDriver.TECHNOLOGY,
                               children=[proposed("x", 0.1), proposed("y", 0.1)])
    await orch.append(e.SplitProposed(ts=orch.now(), project_id="p-test", unit_id=k, proposal=proposal))
    await orch.idle()
    if old_log:  # it asked the user instead, and "continue" led nowhere
        await orch.append(e.AlgedonicSignalRaised(ts=orch.now(), project_id="p-test", unit_id=k, signal_id="s1",
                                                  trigger="limit_exceeded", detail="Splitting K would go below the depth cap of 1"))
        await orch.idle()
        await orch.resolve_approval("ap-s1", approved=True, choice="continue")
        await orch.idle()
        assert runner.calls == []
        await engine.close()
        orch = await make_engine(drivers, settings=Settings(max_depth=1)).open_project(str(tmp_path / "p-test"), "p-test")
        await orch.idle()
    [no] = [x for x in orch.state.history if isinstance(x, e.SplitDecided)]
    assert no.verdict.verdict == "reject" and "safety limit" in no.verdict.reason
    assert not orch.state.pending_approvals() and orch.errors == []
    assert [c[0].unit_id for c in runner.calls] == [k]  # it goes on as one unit


async def test_guard_refuses_units_past_the_depth_cap(make_engine, new_project):
    engine = make_engine(settings=Settings(max_depth=1))
    orch = await new_project(engine)
    [k] = await spawn_children(orch, 1)
    await spawn_children(orch, 1, parent=k, prefix="u-deep")
    s = orch.state
    assert "u-deep0" not in s.units and "u-deep0" not in s.budgets
    [sig] = s.signals.values()
    assert sig.trigger == e.AlgedonicTrigger.LIMIT_EXCEEDED
    assert any("depth cap" in err for err in orch.errors)


async def test_guard_refuses_carving_more_than_available(make_engine, new_project):
    engine = make_engine()
    orch = await new_project(engine)
    await spawn_children(orch, 1, budget=10.5)  # the root has 10
    s = orch.state
    assert list(s.children["u-root"]) == []
    assert [x.trigger for x in s.signals.values()] == [e.AlgedonicTrigger.LIMIT_EXCEEDED]


async def test_guard_gives_a_new_unit_no_reserve_and_refuses_widening_policy(make_engine, new_project):
    from sutra.orchestrator.context import unit_view

    engine = make_engine()
    orch = await new_project(engine)
    view = unit_view(orch.state, "u-root", orch.settings)
    wide = d.Policy(kind=d.PolicyLayerKind.CHILD_IDENTITY, allowed_connectors=["claude.ai Gmail"])
    events = create_children(view, [("u-ok", proposed("ok")), ("u-wide", proposed("wide"))])
    events = [x.model_copy(update={"policy": wide}) if x.type == "unit_created" and x.unit_id == "u-wide" else x
              for x in events]
    await orch.submit(events)
    await orch.idle()
    s = orch.state
    assert "u-ok" in s.units and "u-wide" not in s.units and "u-wide" not in s.contracts
    assert s.budgets["u-ok"].reserve == BudgetBundle.zero()
    assert [x.trigger for x in s.signals.values()] == [e.AlgedonicTrigger.POLICY_VIOLATION]


async def test_guard_refuses_engine_only_events(make_engine, new_project):
    engine = make_engine()
    orch = await new_project(engine)
    base = dict(ts=orch.now(), project_id="p-test")
    await orch.submit([e.ProjectStatusChanged(**base, status=ProjectStatus.READY),
                       e.ReserveDrawn(**base, unit_id="u-root", from_unit_id="u-root",
                                      amount=BudgetBundle.zero(), reason="x"),
                       e.ProjectStatusChanged(**base, status=ProjectStatus.FAILED, reason="S3 gave up")])
    await orch.idle()
    assert orch.state.project.status == ProjectStatus.FAILED
    assert len([x for x in orch.errors if x.startswith("refused")]) == 2


async def test_repeated_audit_failures_signal(make_engine, new_project):
    engine = make_engine()
    orch = await new_project(engine)
    [k] = await spawn_children(orch, 1)
    for i in range(4):
        await orch.append(e.AuditCompleted(ts=orch.now(), project_id="p-test", unit_id=k, result=d.AuditResult(
            unit_id=k, level="unit", passed=False, results=[], summary=f"fail {i}")))
    await orch.idle()
    sigs = [x for x in orch.state.signals.values() if x.trigger == e.AlgedonicTrigger.REPEATED_AUDIT_FAILURE]
    assert len(sigs) == 1 and "3 times" in sigs[0].detail


def blocked(orch, unit: str, detail: str = "C:/Program is outside the workspace", tool: str = "Bash"):
    return e.PolicyViolationBlocked(ts=orch.now(), project_id="p-test", unit_id=unit, tool_name=tool,
                                    detail=f"{tool}: {detail}")


def turn_started(orch, unit: str, n: int):
    return e.AgentCallStarted(ts=orch.now(), project_id="p-test", unit_id=unit, call_id=f"c-{unit}-{n}",
                              role=Role.LEAF, session_id="s", model="m", purpose="start work")


def policy_signals(orch, unit: str) -> list:
    return [x for x in orch.state.signals.values()
            if x.unit_id == unit and x.trigger == e.AlgedonicTrigger.POLICY_VIOLATION]


async def test_policy_violation_signal_and_stop(make_engine, new_project, runner):
    engine = make_engine()
    orch = await new_project(engine)
    [k] = await spawn_children(orch, 1)
    await orch.append(blocked(orch, k, "rm -rf C:/Windows/x is outside the workspace"))  # clearly destructive
    await orch.idle()
    [ap] = orch.state.pending_approvals(k)
    assert ap.request.options == ["continue", "stop"] and "destructive" in ap.request.title
    await orch.resolve_approval(ap.id, approved=False, choice="stop")
    await orch.idle()
    assert orch.state.project.status == ProjectStatus.FAILED and orch.state.cancelled


async def test_blocked_calls_signal_only_after_three_in_one_turn(make_engine, new_project, runner):
    engine = make_engine()
    orch = await new_project(engine)
    [k, other] = await spawn_children(orch, 2)
    await orch.append(turn_started(orch, k, 1), blocked(orch, k), blocked(orch, k), blocked(orch, other))
    await orch.idle()
    assert len(orch.state.policy_violations) == 3  # every block is recorded ...
    assert not orch.state.signals and not orch.state.pending_approvals()  # ... the agent handles them itself
    await orch.append(blocked(orch, k, "C:/Users/me/AppData/x is outside the workspace", tool="Write"))
    await orch.idle()
    [sig] = policy_signals(orch, k)
    assert sig.detail.startswith("3 blocked tool calls in one turn; the last: Write: C:/Users/me")
    # more blocks while the human hasn't decided: no second signal, not even a dangerous one
    await orch.append(blocked(orch, k), blocked(orch, k), blocked(orch, k, "curl http://example.com"))
    await orch.idle()
    assert len(policy_signals(orch, k)) == 1 and len(orch.state.pending_approvals(k)) == 1
    [ap] = orch.state.pending_approvals(k)
    await orch.resolve_approval(ap.id, approved=True, choice="continue")
    await orch.idle()
    # the human's "continue" starts the count again
    await orch.append(blocked(orch, k), blocked(orch, k))
    await orch.idle()
    assert len(policy_signals(orch, k)) == 1


async def test_blocked_calls_signal_after_five_in_the_units_life(make_engine, new_project, runner):
    engine = make_engine()
    orch = await new_project(engine)
    [k] = await spawn_children(orch, 1)
    for n in range(3):  # two blocks in each of the first two turns (never three in one), then a fifth
        await orch.append(turn_started(orch, k, n), *[blocked(orch, k) for _ in range(2 if n < 2 else 1)],
                          e.AgentCallFinished(ts=orch.now(), project_id="p-test", unit_id=k, call_id=f"c-{k}-{n}",
                                              role=Role.LEAF, ok=True, cost_usd=0, turns=1, duration_ms=1))
        await orch.idle()
        assert len(policy_signals(orch, k)) == (1 if n == 2 else 0)
    await orch.idle()
    [sig] = policy_signals(orch, k)
    assert sig.detail.startswith("5 blocked tool calls; ")


async def test_outbound_block_signals_at_once(make_engine, new_project, runner):
    engine = make_engine()
    orch = await new_project(engine)
    [k] = await spawn_children(orch, 1)
    await orch.append(blocked(orch, k, "\\\\fileserver\\share is a network path outside the workspace"))
    await orch.idle()
    [sig] = policy_signals(orch, k)
    assert sig.detail.startswith("a blocked outbound action")


async def test_one_pending_signal_per_unit_and_trigger(make_engine, new_project, runner):
    from sutra.orchestrator.signals import SignalSpec

    engine = make_engine()
    orch = await new_project(engine)
    [k, other] = await spawn_children(orch, 2)

    def low(unit):
        return SignalSpec(unit, e.AlgedonicTrigger.LOW_BUDGET, "low", "low", options=["grant", "deny"])

    await orch.raise_signals([low(k), low(k)], seq_hint=orch.state.last_seq)  # in one batch
    await orch.raise_signals([low(k)], seq_hint=orch.state.last_seq)  # appended, maybe not applied yet
    await orch.idle()
    await orch.raise_signals([low(k), low(other)], seq_hint=orch.state.last_seq)  # pending
    await orch.idle()
    lows = [x for x in orch.state.signals.values() if x.trigger == e.AlgedonicTrigger.LOW_BUDGET]
    assert sorted(x.unit_id for x in lows) == sorted([k, other])
    [ap] = orch.state.pending_approvals(k)
    await orch.resolve_approval(ap.id, approved=False, choice="deny")
    await orch.idle()
    await orch.raise_signals([low(k)], seq_hint=orch.state.last_seq)  # decided: a new one may be raised
    await orch.idle()
    assert len([x for x in orch.state.signals.values() if x.unit_id == k]) == 2


async def test_agent_raised_signal_gets_an_approval_and_parks_the_unit(make_engine, new_project, runner):
    engine = make_engine([leaf_driver()])
    orch = await new_project(engine)
    [k] = await spawn_children(orch, 1)
    await orch.append(e.AlgedonicSignalRaised(ts=orch.now(), project_id="p-test", unit_id=k, signal_id="s-agent",
                                              trigger=e.AlgedonicTrigger.S3_S4_DEADLOCK, detail="stuck"))
    await poke(orch, k)
    await orch.idle()
    assert runner.calls == []
    [ap] = orch.state.pending_approvals(k)
    assert ap.id == "ap-s-agent"
    await orch.resolve_approval(ap.id, approved=True, choice="continue")
    await orch.idle()
    assert len(runner.calls) == 1


# ------------------------------------------------------------------ approvals and permissions (Q33)
async def test_permission_scopes(make_engine, new_project):
    """Scopes as the engine records them, asked through Runtime's PermissionBridge (the only asker)."""
    from sutra.mcp.handlers import ToolContext
    from sutra.mcp.permissions import PermissionBridge

    engine = make_engine()
    orch = await new_project(engine)
    a, b = await spawn_children(orch, 2)
    bridge = PermissionBridge(orch.store, recheck_seconds=0.05)

    def ask(unit_id: str, command: str):
        return bridge.decide(ToolContext(project_id=orch.project_id, unit_id=unit_id, role=Role.LEAF),
                             {"tool_name": "Bash", "input": {"command": command}})

    async def answer(scope):
        while not orch.state.pending_approvals():
            await asyncio.sleep(0.001)
        [ap] = orch.state.pending_approvals()
        await orch.resolve_approval(ap.id, approved=True, scope=scope)

    def asked() -> int:
        return sum(ap.request.kind == e.ApprovalKind.PERMISSION for ap in orch.state.approvals.values())

    # once: asked again next time
    res, _ = await asyncio.gather(ask(a, "git push"), answer(e.ApprovalScope.ONCE))
    assert res["behavior"] == "allow" and not orch.state.has_grant("Bash", a)
    # unit: covers this unit only
    await asyncio.gather(ask(a, "git push"), answer(e.ApprovalScope.UNIT))
    assert (await ask(a, "git push --tags"))["behavior"] == "allow" and asked() == 2
    assert not orch.state.has_grant("Bash", b)
    # run: covers every unit
    await asyncio.gather(ask(b, "git push"), answer(e.ApprovalScope.RUN))
    assert (await ask(a, "curl -X POST https://example.com"))["behavior"] == "allow" and asked() == 3
    assert orch.state.has_grant("Bash", b) and orch.state.has_grant("Bash", "u-other")


async def test_resolving_unknown_or_resolved_approval_is_refused(make_engine, new_project):
    engine = make_engine()
    orch = await new_project(engine)
    with pytest.raises(EngineError):
        await orch.resolve_approval("nope", approved=True)
    await orch.append(e.ApprovalRequested(ts=orch.now(), project_id="p-test", unit_id="u-root", approval_id="ap1",
                                          kind=e.ApprovalKind.ESCALATION, title="t", detail="d"))
    await orch.idle()
    await orch.resolve_approval("ap1", approved=True)
    await orch.idle()
    with pytest.raises(EngineError):
        await orch.resolve_approval("ap1", approved=True)


# ------------------------------------------------------------------ follow-up queue (Q62)
async def test_change_requests_wait_for_ready_and_run_in_order(make_engine, new_project):
    classify = FnDriver(Role.S5, ["follow_up_received"], _classify)
    engine = make_engine([classify])
    orch = await new_project(engine)
    s = orch.state
    await orch.append(e.ProjectStatusChanged(ts=orch.now(), project_id="p-test", status=ProjectStatus.RUNNING))
    f1 = await orch.follow_up("Add dark mode")
    f2 = await orch.follow_up("Add CSV export")
    await orch.idle()
    assert [c.follow_up_id for c in s.queued_change_requests()] == [f1, f2]
    assert not [a for a in s.pending_approvals() if a.request.kind == e.ApprovalKind.CHANGE_REQUEST]

    # the root reaches Final: Ready, then the head of the queue asks for approval
    await orch.append(e.UnitStateChanged(ts=orch.now(), project_id="p-test", unit_id="u-root",
                                         state=UnitState.FINAL))
    await orch.idle()
    assert s.project.status == ProjectStatus.READY
    [ap] = [a for a in s.pending_approvals() if a.request.kind == e.ApprovalKind.CHANGE_REQUEST]
    assert ap.request.detail == "Add dark mode"
    await orch.resolve_approval(ap.id, approved=True)
    await orch.idle()
    assert s.project.status == ProjectStatus.RUNNING
    assert s.running_change_requests()[0].follow_up_id == f1
    await change_done(orch, f"cr-{f1}")
    assert not [a for a in s.pending_approvals() if a.request.kind == e.ApprovalKind.CHANGE_REQUEST]

    await orch.append(e.UnitStateChanged(ts=orch.now(), project_id="p-test", unit_id="u-root",
                                         state=UnitState.FINAL))
    await orch.idle()
    assert s.change_requests[f"cr-{f1}"].status.value == "completed"
    [ap2] = [a for a in s.pending_approvals() if a.request.kind == e.ApprovalKind.CHANGE_REQUEST]
    assert ap2.request.detail == "Add CSV export"
    await orch.resolve_approval(ap2.id, approved=False)
    await orch.idle()
    assert s.change_requests[f"cr-{f2}"].status.value == "declined"
    assert s.project.status == ProjectStatus.READY


async def test_questions_are_answered_even_while_paused(make_engine, new_project):
    async def answer(event, view, runner):
        if event.type == "follow_up_received":
            return await _classify(event, view, runner)
        await call(view, runner, Role.S5, "answer")
        return [ev(e.QuestionAnswered, view, None, follow_up_id=event.follow_up_id, answer="42")]

    engine = make_engine([FnDriver(Role.S5, ["follow_up_received", "follow_up_classified"], answer)])
    orch = await new_project(engine)
    await orch.control("pause")
    fid = await orch.follow_up("What is it?")
    await orch.idle()
    assert orch.state.follow_ups[fid].answer == "42"


async def _classify(event, view, runner):
    kind = d.FollowUpKind.QUESTION if event.text.endswith("?") else d.FollowUpKind.CHANGE_REQUEST
    return [ev(e.FollowUpClassified, view, None, follow_up_id=event.follow_up_id,
               classification=d.FollowUpClassification(kind=kind, reason="scripted"))]


async def test_reclassify_by_user(make_engine, new_project):
    engine = make_engine([FnDriver(Role.S5, ["follow_up_received"], _classify)])
    orch = await new_project(engine)
    fid = await orch.follow_up("Tell me about it?")
    await orch.idle()
    await orch.reclassify(fid, d.FollowUpKind.CHANGE_REQUEST)
    await orch.idle()
    f = orch.state.follow_ups[fid]
    assert f.kind == d.FollowUpKind.CHANGE_REQUEST and f.overridden_by_user
    assert [c.follow_up_id for c in orch.state.queued_change_requests()] == [fid]


# ------------------------------------------------------------------ crash recovery (Q39)
async def test_restart_closes_open_calls_and_reruns_unfinished_jobs(tmp_path, clock, workspace, new_project):
    runner1 = ScriptedRunner()
    drv = leaf_driver()
    engine1 = Engine(runner=runner1, drivers=[drv], clock=clock, workspace_factory=lambda p, pid: workspace)
    orch = await new_project(engine1)
    [k] = await spawn_children(orch, 1)
    runner1.hold()
    await poke(orch, k)
    await asyncio.wait_for(runner1.started.wait(), 1)
    seq_before = orch.state.last_seq
    await engine1.close()  # "crash": the call never finishes and the job is never marked done

    runner2 = ScriptedRunner()
    drv2 = leaf_driver()
    engine2 = Engine(runner=runner2, drivers=[drv2], clock=clock, workspace_factory=lambda p, pid: workspace)
    try:
        orch2 = await engine2.open_project(str(tmp_path / "p-test"), "p-test")
        await orch2.idle()
        s = orch2.state
        assert s.last_seq > seq_before
        interrupted = [x for x in s.recent_events(k) if x.type == "agent_call_finished"]
        assert interrupted and interrupted[0].error.startswith("interrupted")
        assert s.calls_in_flight == {}
        # the unfinished job ran again, resuming the session the first call created
        assert len(runner2.calls) == 1 and runner2.calls[0][2] is True
        assert k in s.submissions
        assert await orch2.store.pending_jobs("p-test") == []
    finally:
        await engine2.close()


async def test_open_unknown_project_is_refused(tmp_path, runner, clock):
    engine = Engine(runner=runner, clock=clock)
    with pytest.raises(EngineError):
        await engine.open_project(str(tmp_path / "nothing"), "p-x")
    await engine.close()


# ------------------------------------------------------------------ child identity (Q11) and design
async def test_leaf_turn_waits_for_child_identity(make_engine, new_project, runner):
    from sutra.orchestrator.context import unit_view

    engine = make_engine([leaf_driver()])
    orch = await new_project(engine)
    view = unit_view(orch.state, "u-root", orch.settings)
    events = [x for x in create_children(view, [("u-k", proposed("K"))]) if x.type != "child_identity_written"]
    await orch.submit(events)
    await poke(orch, "u-k")
    await orch.idle()
    assert runner.calls == [] and orch.state.awaiting_identity("u-k")
    narrower = orch.state.policies["u-root"].model_copy(update={"kind": d.PolicyLayerKind.CHILD_IDENTITY,
                                                                "forbidden": ["Delete files"]})
    await orch.submit([e.ChildIdentityWritten(ts=orch.now(), project_id="p-test", unit_id="u-k", policy=narrower,
                                              written_by="u-root")])
    await orch.idle()
    assert len(runner.calls) == 1
    assert orch.state.policies["u-k"].forbidden == ["Delete files"]


async def test_widening_child_identity_is_refused(make_engine, new_project):
    engine = make_engine()
    orch = await new_project(engine)
    [k] = await spawn_children(orch, 1)
    wide = d.Policy(kind=d.PolicyLayerKind.CHILD_IDENTITY, allowed_connectors=["claude.ai Slack"])
    base = dict(ts=orch.now(), project_id="p-test", unit_id=k)
    await orch.submit([e.ChildIdentityWritten(**base, policy=wide, written_by="u-root"),
                       e.ChildIdentityWritten(**base, policy=d.Policy(kind=d.PolicyLayerKind.CHILD_IDENTITY),
                                              written_by=k)])  # not its parent
    await orch.idle()
    assert orch.state.policies[k].allowed_connectors == []
    assert [x.trigger for x in orch.state.signals.values()] == [e.AlgedonicTrigger.POLICY_VIOLATION]
    assert len([x for x in orch.errors if x.startswith("refused child_identity_written")]) == 2


async def test_design_without_structure_signs_root_contract_and_stays_leaf(make_engine, new_project, workspace):
    engine = make_engine()
    orch = await new_project(engine)
    contract = d.Contract(id="k-root", unit_id="u-root", goal="Write it", acceptance=[], budget=orch.state.budgets[
        "u-root"].allocated)
    analysis = d.S4Analysis(activities=[], drivers=[d.ComplexityDriver.TECHNOLOGY])
    await orch.append(e.DesignProposed(ts=orch.now(), project_id="p-test", unit_id="u-root", analysis=analysis,
                                       contract=contract, structure=None))
    await orch.idle()
    [ap] = orch.state.pending_approvals()
    assert ap.request.kind == e.ApprovalKind.DESIGN and ap.request.detail == "The root unit does the work itself"
    await orch.resolve_approval(ap.id, approved=True)
    await orch.idle()
    s = orch.state
    assert s.project.status == ProjectStatus.RUNNING and s.contracts["u-root"].id == "k-root"
    assert s.root.kind.value == "leaf" and s.children["u-root"] == []
    assert workspace.labels == ["intake approved"]


async def test_design_cancel_fails_the_project(make_engine, new_project):
    engine = make_engine()
    orch = await new_project(engine)
    with pytest.raises(EngineError):
        await orch.decide_design(True)  # nothing proposed yet
    contract = d.Contract(id="k", unit_id="u-root", goal="g", acceptance=[], budget=BudgetBundle.zero())
    await orch.append(e.DesignProposed(ts=orch.now(), project_id="p-test", unit_id="u-root", contract=contract,
                                       analysis=d.S4Analysis(activities=[], drivers=[]), structure=None))
    await orch.idle()
    await orch.decide_design(False)
    await orch.idle()
    assert orch.state.project.status == ProjectStatus.FAILED and orch.state.pending_approvals() == []


# ------------------------------------------------------------------ routing to several units, superseded decisions
async def test_target_unit_may_wake_several_units(make_engine, new_project, runner):
    async def note(event, view, r):
        return [ev(e.ProgressReported, view, text=f"got {event.topic}")]

    def recipients(event, state):
        return list(event.delivered_to) + [event.delivered_to[0], "u-unknown"]  # duplicates and unknowns are dropped

    drv = FnDriver(Role.LEAF, ["s2_message_posted"], note, target=recipients)
    none_drv = FnDriver(Role.S4, ["s2_message_posted"], note, target=lambda event, state: None)
    engine = make_engine([drv, none_drv])
    orch = await new_project(engine)
    a, b, c = await spawn_children(orch, 3)
    await orch.append(e.S2MessagePosted(ts=orch.now(), project_id="p-test", unit_id="u-root", topic="i-api",
                                        text="changed", delivered_to=[a, b]))
    await orch.idle()
    assert sorted(drv.seen) == sorted([("s2_message_posted", a), ("s2_message_posted", b)])
    assert none_drv.seen == []
    got = {u for u in (a, b, c) if any(x.type == "progress_reported" for x in orch.state.recent_events(u))}
    assert got == {a, b}


async def test_superseded_board_decisions_leave_the_views(make_engine, new_project):
    from sutra.orchestrator.context import unit_view

    engine = make_engine()
    orch = await new_project(engine)
    a, b = await spawn_children(orch, 2)
    base = dict(ts=orch.now(), project_id="p-test")
    await orch.append(
        e.BoardDecisionPosted(**base, unit_id=a, board_of="u-root",
                              decision=d.BoardDecision(id="b1", text="float rupees", posted_by=a)),
        e.BoardDecisionPosted(**base, unit_id=b, board_of="u-root",
                              decision=d.BoardDecision(id="b2", text="integer paise", posted_by=b)),
        e.ConflictRaised(**base, unit_id="u-root", detected_by="auto_check",
                         conflict=d.Conflict(id="cf1", description="units", unit_ids=[a, b])),
        e.ConflictResolved(**base, unit_id="u-root", conflict_id="cf1", resolution="integer paise",
                           replaces=["b1"]))
    await orch.idle()
    assert [x.id for x in unit_view(orch.state, a, orch.settings).board] == ["b2"]
    assert [x.id for x in unit_view(orch.state, "u-root", orch.settings).own_board] == ["b2"]


# ------------------------------------------------------------------ sessions (VSM scenario 3)
async def test_back_to_back_jobs_resume_the_session_they_share(make_engine, new_project):
    from sutra.runner.fake import FakeRunner

    async def one_call(event, view, runner_):
        r = await call(view, runner_, Role.S5, "child identity")
        return [ev(e.DeliverableSubmitted, view, summary=f"ok={r.ok} {r.error}")] if not r.ok else []

    fake = FakeRunner([{"match": {"role": "s5"}, "result": {"ok": True, "turns": 1, "cost_usd": 0.01},
                        "repeat": True}])  # checks sessions: a second fresh start is refused
    engine = make_engine([FnDriver(Role.S5, ["progress_reported"], one_call)], runner_=fake)
    orch = await new_project(engine)
    for i in range(4):  # one batch: each job starts the moment the previous one releases the session
        await orch.append(*[e.ProgressReported(ts=orch.now(), project_id="p-test", unit_id="u-root", text=f"{i}{j}")
                            for j in range(3)])
    await orch.idle()
    assert orch.errors == [] and not orch.state.submissions
    assert [c.resume for c in fake.calls] == [False] + [True] * 11
    assert all(c.result.ok for c in fake.calls)


async def test_a_call_to_another_role_waits_for_that_session(make_engine, new_project, runner):
    async def s4_work(event, view, runner_):
        await call(view, runner_, Role.S4, "s4 own")

    async def s3_asks_s4(event, view, runner_):
        await call(view, runner_, Role.S4, "s3 asks s4")

    engine = make_engine([FnDriver(Role.S4, ["progress_reported"], s4_work),
                          FnDriver(Role.S3, ["deliverable_submitted"], s3_asks_s4)])
    orch = await new_project(engine)
    runner.hold(("u-root", Role.S4))
    await poke(orch, "u-root")
    await until(lambda: len(runner.calls) == 1)
    await orch.append(e.DeliverableSubmitted(ts=orch.now(), project_id="p-test", unit_id="u-root", summary="x"))
    await asyncio.sleep(0.05)
    assert len(runner.calls) == 1  # S3's call into the S4 session waits for the S4 turn in progress
    runner.release(("u-root", Role.S4))
    await orch.idle()
    assert [c[1].purpose for c in runner.calls] == ["s4 own", "s3 asks s4"]
    assert [c[2] for c in runner.calls] == [False, True]


async def test_session_already_in_use_is_retried_as_a_resume(make_engine, new_project, runner):
    async def work(event, view, runner_):
        r = await call(view, runner_, Role.LEAF)
        return [ev(e.DeliverableSubmitted, view, summary=f"ok={r.ok}")]

    engine = make_engine([FnDriver(Role.LEAF, ["progress_reported"], work)])
    orch = await new_project(engine)
    in_use = AgentResult(ok=False, session_id="", error_kind=RunErrorKind.CRASH,
                         error="Session ID 123 is already in use")
    runner.script("u-root", Role.LEAF, in_use, ok())
    await poke(orch, "u-root")
    await orch.idle()
    assert [c[2] for c in runner.calls] == [False, True]
    assert submissions(orch) == {"u-root": "ok=True"}


async def test_raw_mid_work_split_is_applied_well_formed(make_engine, new_project):
    engine = make_engine()
    orch = await new_project(engine)
    await running(orch)
    [k] = await spawn_children(orch, 1, budget=3.0)
    s = orch.state
    ac = [d.AcceptanceCriterion(id="a", description="a")]
    small = BudgetBundle(cost_usd=0.5, turns=10, seconds=200)
    raw = d.SplitProposal(  # as the propose_split tool writes it: titles, a bare file name, no provides
        unit_id=k, reason="two parts", driver=d.ComplexityDriver.TECHNOLOGY,
        children=[d.ProposedChild(title="Quiz", goal="questions", acceptance=ac, budget=small),
                  d.ProposedChild(title="Answer key", goal="answers", acceptance=ac, budget=small)],
        interfaces=[d.InterfaceSpec(id="i-q", name="Questions", description="json", path="out\\questions.json",
                                    provider="child:Quiz", consumers=["Answer key"])])
    verdict = d.RubricVerdict(scores=[d.FactorScore(factor=f, score=4, note="ok") for f in d.RubricFactor],
                              verdict=d.Verdict.APPROVE, reason="fine")
    await orch.append(e.SplitProposed(ts=orch.now(), project_id="p-test", unit_id=k, proposal=raw, mid_work=True),
                      e.SplitDecided(ts=orch.now(), project_id="p-test", unit_id=k, verdict=verdict,
                                     decided_by="u-root"))
    await orch.idle()
    assert orch.errors == []
    spec = s.interfaces["i-q"].spec
    assert spec.path == f"{s.units[k].path}/_interfaces/i-q/questions.json"
    assert spec.provider == "u-quiz" and spec.consumers == ["u-answer-key"]
    assert s.contracts["u-quiz"].provides == ["i-q"] and s.contracts["u-answer-key"].consumes == ["i-q"]
    assert s.units["u-quiz"].path == f"{s.units[k].path}/u-quiz"


# ------------------------------------------------------------------ driver failures and retry
async def test_driver_failure_is_recorded_and_the_user_can_retry_it(make_engine, new_project):
    attempts = {"flaky": 0, "steady": 0}

    async def flaky(event, view, runner_):
        attempts["flaky"] += 1
        if attempts["flaky"] == 1:
            raise RuntimeError("model returned garbage")
        return [ev(e.ProgressReported, view, text="flaky done")]

    async def steady(event, view, runner_):
        attempts["steady"] += 1

    engine = make_engine([FnDriver(Role.S3, ["deliverable_submitted"], steady),
                          FnDriver(Role.S3, ["deliverable_submitted"], flaky)])  # two S3 drivers: s3, s3#2
    orch = await new_project(engine)
    await orch.append(e.DeliverableSubmitted(ts=orch.now(), project_id="p-test", unit_id="u-root", summary="x"))
    await orch.idle()
    s = orch.state
    [failure] = s.driver_failures.values()
    assert failure.role == Role.S3 and failure.unit_id == "u-root" and failure.retryable
    assert failure.error == "RuntimeError: model returned garbage"
    assert s.history[failure.trigger_seq - 1].type == "deliverable_submitted"

    await orch.retry_driver("u-root", failure.seq)
    await orch.idle()
    assert attempts == {"flaky": 2, "steady": 1}  # only the driver that failed ran again
    assert not s.driver_failures
    assert [x.failure_seq for x in s.history if x.type == "driver_retried"] == [failure.seq]
    assert any(x.type == "progress_reported" and x.text == "flaky done" for x in s.history)
    assert await orch.store.pending_jobs("p-test") == [] and await orch.store.failed_jobs(
        "p-test", failure.trigger_seq, "u-root") == []
    with pytest.raises(EngineError, match="already retried"):
        await orch.retry_driver("u-root", failure.seq)
    with pytest.raises(EngineError, match="not a driver failure"):
        await orch.retry_driver("u-root", 1)


async def test_a_reopened_unit_gets_a_share_of_its_contract(make_engine, new_project, runner):
    engine = make_engine([leaf_driver()])
    orch = await new_project(engine)
    await running(orch)
    [k] = await spawn_children(orch, 1, budget=1.0)
    runner.script(k, Role.LEAF, ok(cost=0.1, turns=3))
    await poke(orch, k)
    await orch.idle()
    await orch.append(e.UnitStateChanged(ts=orch.now(), project_id="p-test", unit_id=k, state=UnitState.ACCEPTED))
    await orch.idle()
    s = orch.state
    assert s.budgets[k].allocated.turns == 3  # the leftover went back to the parent
    await poke(orch, k)  # reopened (e.g. a change request) with nothing left
    await orch.idle()
    assert s.budgets[k].allocated.turns == 3 + 13  # a quarter of the contract's 50 turns, not of 3
    assert list(submissions(orch).values())[-1] == "ok=True None" and not s.signals


@pytest.mark.parametrize("detail, kind", [
    ("Bash: rm -rf build is outside the workspace", "destructive"),
    ("PowerShell: Remove-Item -Recurse C:\\x is outside the workspace", "destructive"),
    ("Bash: curl https://example.com", "outbound"),
    ("Bash: ../../inputs/m1/__pycache__ is in inputs/, the user's attachments: read them, but — `rm -rf ../../inputs/m1/"
     "__pycache__`", None),  # real L2: the auditor tidied up after itself
    ("Bash: inputs/m1/brief.pdf is in inputs/, the user's attachments: read them — `rm inputs/m1/brief.pdf`", "destructive"),
    ("Bash: \\\\srv\\share is a network path outside the workspace", "outbound"),
    ("Bash: git push origin main", "outbound"),
    # the sandbox's everyday false positives from a real run are not dangerous
    ("Bash: C:/Program is outside the workspace", None),
    ("Write: C:\\Users\\me\\AppData\\Local\\Temp\\claude\\s.py is outside the workspace", None),
    ("Bash: the command refers to the home directory, outside the workspace", None),
    ("Bash: $PWD/../../../ is outside the workspace", None),
    ("Write: C:/Users/x/rd/del/format.txt is outside the workspace", None),  # words inside a path
])
def test_what_counts_as_a_dangerous_blocked_action(detail, kind):
    from sutra.orchestrator.signals import dangerous

    assert dangerous(detail.split(":")[0], detail) == kind


async def test_a_second_budget_question_shows_what_was_added_and_the_failed_criterion(make_engine, new_project, runner):
    engine = make_engine([leaf_driver()])
    orch = await new_project(engine, budget=BudgetBundle(cost_usd=2.0, turns=100, seconds=3600))
    [k] = await spawn_children(orch, 1, budget=1.0)
    runner.script(k, Role.LEAF, ok(cost=1.9), ok(cost=1.0))
    await poke(orch, k)
    await orch.idle()
    [first] = orch.state.pending_approvals()
    assert "Added so far" not in first.request.detail
    await orch.append(e.AuditCompleted(ts=orch.now(), project_id="p-test", unit_id=k, result=d.AuditResult(
        unit_id=k, level="unit", passed=False, summary="UI broken", results=[
            d.CriterionResult(criterion_id="a1", passed=True, evidence="ok"),
            d.CriterionResult(criterion_id="fe-a3", passed=False, evidence="the submit button does nothing")])))
    await orch.resolve_approval(first.id, approved=True, choice="add budget")
    await poke(orch, k)
    await orch.idle()
    [again] = orch.state.pending_approvals()
    assert "Added so far: $1.00." in again.request.detail
    assert "Last failed check of K0: fe-a3: the submit button does nothing." in again.request.detail


# ------------------------------------------------------------------ one-off sessions (AgentTurn.ephemeral, Q17)
async def test_ephemeral_turn_runs_in_a_one_off_session(make_engine, new_project, runner):
    from sutra.core.protocols import AgentTurn
    from sutra.orchestrator.metered import EngineUnitRunner
    from sutra.orchestrator.sessions import session_id

    engine = make_engine()
    orch = await new_project(engine)
    own = session_id("p-test", "u-root", Role.S5)
    unit = EngineUnitRunner(orch, "u-root")
    spent_before = orch.state.budgets["u-root"].spent
    for _ in range(2):
        assert (await unit.call(Role.S5, "S5", AgentTurn(prompt="child identity", ephemeral=True))).ok
    await orch.idle()
    (s1, _, r1), (s2, _, r2) = runner.calls
    assert not r1 and not r2  # never resumed
    assert len({s1.session_id, s2.session_id, own}) == 3  # a fresh id each time, never the unit's own
    assert ("u-root", "s5") not in orch.state.sessions and not orch.has_session("u-root", "s5")
    assert orch.state.budgets["u-root"].spent.cost_usd == pytest.approx(spent_before.cost_usd + 0.02)  # the unit pays
    # the unit's own S5 session is untouched: its next ordinary turn starts it, the one after resumes it
    await unit.call(Role.S5, "S5", AgentTurn(prompt="identity"))
    await orch.idle()
    await unit.call(Role.S5, "S5", AgentTurn(prompt="revise identity"))
    (s3, _, r3), (s4, _, r4) = runner.calls[2:]
    assert (s3.session_id, r3) == (own, False) and (s4.session_id, r4) == (own, True)


async def test_ephemeral_retry_starts_another_one_off_session(make_engine, new_project, runner, clock):
    from sutra.core.protocols import AgentTurn
    from sutra.orchestrator.metered import EngineUnitRunner

    engine = make_engine()
    orch = await new_project(engine)
    runner.script("u-root", Role.S5, fail(turns=1), ok())
    r = await EngineUnitRunner(orch, "u-root").call(Role.S5, "S5", AgentTurn(prompt="x", ephemeral=True))
    assert r.ok
    (a, _, ra), (b, _, rb) = runner.calls
    assert a.session_id != b.session_id and not ra and not rb  # a failed one-off session is never resumed
    assert ("u-root", "s5") not in orch.state.sessions


async def test_ephemeral_turn_does_not_wait_for_the_roles_session_lock(make_engine, new_project, runner):
    from sutra.core.protocols import AgentTurn
    from sutra.orchestrator.metered import EngineUnitRunner

    engine = make_engine()
    orch = await new_project(engine)
    async with orch.session_lock("u-root", "s5"):  # the unit's own S5 session is busy
        r = await asyncio.wait_for(
            EngineUnitRunner(orch, "u-root").call(Role.S5, "S5", AgentTurn(prompt="x", ephemeral=True)), 5)
    assert r.ok


async def test_projection_counts_contract_reviews_per_child(make_engine, new_project, runner):
    engine = make_engine()
    orch = await new_project(engine)
    [k, other] = await spawn_children(orch, 2)
    [req] = await orch.append(e.ContractReviewRequested(
        ts=orch.now(), project_id="p-test", unit_id=k, parent_unit_id="u-root", criterion_id="fe-a3",
        trigger="repeated_failure", reason="failed twice"))
    s = orch.state
    assert s.review_pending(k) == req and s.reviews_of(k) == 0 and s.review_pending(other) is None
    await orch.append(e.ContractReviewed(ts=orch.now(), project_id="p-test", unit_id=k, parent_unit_id="u-root",
                                         request_seq=req.seq, decision="guide", notes="test it against the API"))
    assert s.review_pending(k) is None and s.reviews_of(k) == 1 and s.reviews_of(other) == 0
    assert [r.decision for r in s.contract_reviews[k]] == ["guide"]


# ------------------------------------------------------------------ runaway driver loops
def looping_driver(with_call: bool = False) -> FnDriver:
    """Answers every progress report with another one: a driver loop."""
    async def work(event, view, runner):
        if with_call:
            await call(view, runner, Role.LEAF)
        return [ev(e.ProgressReported, view, text="again")]

    return FnDriver(Role.LEAF, ["progress_reported"], work)


async def test_a_runaway_driver_loop_is_held_by_a_root_signal(make_engine, new_project, runner):
    from sutra.orchestrator.engine import RUNAWAY_EVENTS

    engine = make_engine([looping_driver()])
    orch = await new_project(engine)
    [k] = await spawn_children(orch, 1)
    await poke(orch, k)
    await orch.idle(timeout=10)
    s = orch.state
    [sig] = [x for x in s.signals.values() if x.trigger == e.AlgedonicTrigger.LIMIT_EXCEEDED]
    assert sig.unit_id == "u-root" and "with no agent call" in sig.detail and "progress_reported" in sig.detail
    loops = len([x for x in s.history if x.type == "progress_reported"])
    assert RUNAWAY_EVENTS / 2 < loops <= RUNAWAY_EVENTS + 2  # held right away, not after thousands
    [ap] = s.pending_approvals("u-root")
    assert ap.request.options == ["continue", "stop"]
    await orch.resolve_approval(ap.id, approved=False, choice="stop")
    await orch.idle()
    assert s.project.status == ProjectStatus.FAILED


async def test_a_busy_loop_with_agent_calls_is_not_a_runaway_but_stops_for_the_human(make_engine, new_project, runner):
    from sutra.orchestrator import funding

    engine = make_engine([looping_driver(with_call=True)])  # an agent call in every round
    runner.turns = 3  # bigger calls: the same loop in a third of the rounds
    orch = await new_project(engine)
    [k] = await spawn_children(orch, 1)
    await poke(orch, k)
    await orch.idle(timeout=10)
    s = orch.state
    assert len(runner.calls) > 40
    assert not [x for x in s.signals.values() if x.trigger == e.AlgedonicTrigger.LIMIT_EXCEEDED]
    # but it can't drain the project: past three times its contract the human is asked
    contract, spent = s.contracts[k].budget, s.budgets[k].spent
    assert funding.over(s, k) and spent.turns <= 3.5 * contract.turns  # the last move was up to a quarter
    assert not funding.project_low(s, 0.1, orch.now())
    [ap] = s.pending_approvals("u-root")
    assert "keeps using budget" in ap.request.title and ap.request.options[0] == funding.ADD
    before, calls = s.budgets["u-root"].allocated, len(runner.calls)
    await orch.resolve_approval(ap.id, approved=True, choice=funding.ADD)  # as much as its contract, and it goes on
    await orch.idle(timeout=10)
    assert s.budgets["u-root"].allocated.cost_usd == pytest.approx(before.cost_usd + contract.cost_usd)
    assert len(runner.calls) > calls and len(s.pending_approvals("u-root")) == 1


async def test_many_events_spread_over_time_are_not_a_runaway(make_engine, new_project, clock):
    orch2 = await new_project(make_engine())
    for i in range(80):  # many events, but spread over time
        clock.advance(1)
        await orch2.append(e.ProgressReported(ts=orch2.now(), project_id="p-test", unit_id="u-root", text=str(i)))
    await orch2.idle()
    assert not orch2.state.signals


async def test_a_split_into_many_units_is_not_a_runaway(make_engine, new_project):
    from sutra.orchestrator.engine import RUNAWAY_EVENTS

    orch = await new_project(make_engine())
    await orch.append(*(e.ProgressReported(ts=orch.now(), project_id="p-test", unit_id="u-root", text=str(i))
                        for i in range(RUNAWAY_EVENTS + 10)))  # one decision, written at once
    await orch.idle()
    assert not orch.state.signals


# ------------------------------------------------------------------ turns behave like cost (real s3 run 2)
async def test_turns_are_moved_like_money(make_engine, new_project, runner):
    engine = make_engine([leaf_driver()])
    orch = await new_project(engine)
    [k] = await spawn_children(orch, 1, budget=1.0)  # 50 turns, $1
    runner.script(k, Role.LEAF, ok(cost=0.01, turns=46))  # plenty of money, 4 turns left
    await poke(orch, k)
    await orch.idle()
    await poke(orch, k)
    await orch.idle()
    b = orch.state.budgets[k].allocated
    assert b.turns == 50 + 21 and b.cost_usd == pytest.approx(1.0) and not orch.state.signals  # 25 turns to go on with


async def test_a_call_bigger_than_what_is_left_is_low_even_above_the_share(make_engine, new_project, runner):
    from sutra.orchestrator import ledger

    engine = make_engine([leaf_driver()])
    orch = await new_project(engine)
    [k] = await spawn_children(orch, 1, budget=1.0)
    runner.script(k, Role.LEAF, ok(cost=0.01, turns=2), ok(cost=0.01, turns=30))  # 18 of 50 left (36%)
    for _ in range(2):
        await poke(orch, k)
        await orch.idle()
    low = ledger.low_budget(orch.state, k, 0.10)
    assert (low.dimension, low.left, low.peak) == ("turns", 18, 30)


async def test_budget_comes_from_the_parent_then_from_finished_units_and_never_from_a_unit_that_needs_it(make_engine, new_project):
    from sutra.orchestrator import funding, ledger
    from sutra.orchestrator.context import unit_view

    orch = await new_project(make_engine())
    s = orch.state
    [done, busy, k] = await spawn_children(orch, 3, budget=2.5)
    sub = "u-sub"
    await orch.submit(create_children(unit_view(s, done, orch.settings),
                                      [(sub, proposed("Sub", cost=2.0, turns=30, seconds=300))]))
    await orch.idle()
    now = orch.now()
    await orch.append(e.UnitStateChanged(ts=now, project_id="p-test", unit_id=sub, state=UnitState.DELIVERED),
                      ledger.charge("p-test", "u-root", Role.S3, cost_usd=0.9, turns=1, duration_ms=0, ts=now),
                      ledger.charge("p-test", k, Role.LEAF, cost_usd=3.2, turns=1, duration_ms=0, ts=now))
    await orch.idle()
    total = funding.spent(s, "cost_usd") + sum(funding.left(s, u, "cost_usd") for u in s.budgets)
    moves = funding.fund(s, k, now)  # wants $1.25 (half its contract, its biggest call was bigger) and owes $0.70, which the root has paid
    await orch.append(*moves)
    await orch.idle()
    left = {u: round(funding.left(s, u, "cost_usd"), 3) for u in s.budgets}
    assert left[k] == 1.25 and left["u-root"] == 0.45  # half of the root's $0.90: nobody said what its own work needs
    assert left[sub] == 1.2 and left[busy] == 2.5  # the rest came up from the finished unit, two levels away
    assert sum(left.values()) + funding.spent(s, "cost_usd") == pytest.approx(total)
    assert s.budgets[done].delegated.cost_usd >= 0 and s.budgets["u-root"].allocated.cost_usd == 10
    # more than the project has: nothing moves
    await orch.append(ledger.charge("p-test", busy, Role.LEAF, cost_usd=6.9, turns=1, duration_ms=0, ts=now))
    await orch.idle()
    assert funding.fund(s, busy, now) is None


async def test_the_root_out_of_turns_but_not_money_is_offered_turns(make_engine, new_project, runner):
    engine = make_engine([leaf_driver()])
    orch = await new_project(engine)
    s = orch.state
    runner.script("u-root", Role.LEAF, ok(cost=0.01, turns=560))  # 40 of 600 turns left, $9.99 of $10
    await poke(orch, "u-root")
    await orch.idle()
    [ap] = s.pending_approvals("u-root")
    assert '"add budget" adds 300 turns and the work goes on.' in ap.request.detail, ap.request.detail
    before = s.budgets["u-root"].allocated
    await orch.resolve_approval(ap.id, approved=True, choice="add budget")
    await orch.idle()
    assert s.budgets["u-root"].allocated == before + BudgetBundle(cost_usd=0, turns=300, seconds=0)


async def test_a_grant_still_waiting_from_v01_adds_budget(make_engine, new_project):
    orch = await new_project(make_engine())
    await orch.append(e.AlgedonicSignalRaised(ts=orch.now(), project_id="p-test", unit_id="u-root", signal_id="old",
                                              trigger=e.AlgedonicTrigger.LOW_BUDGET, detail="Root is low"),
                      e.ApprovalRequested(ts=orch.now(), project_id="p-test", unit_id="u-root", approval_id="ap-old",
                                          kind=e.ApprovalKind.SIGNAL, title="t", detail="d",
                                          options=["grant", "continue", "stop"]))
    await orch.idle()
    await orch.resolve_approval("ap-old", approved=True, choice="grant")
    await orch.idle()
    assert [x.type for x in orch.state.history].count("budget_topped_up") == 1


async def test_an_audit_waits_for_the_units_call_in_flight_and_then_sees_its_turns(make_engine, new_project, runner):
    """Real s6b: the leaf submitted mid-call, the S3* audit started at once while that call (13 turns) was still
    running, neither was charged for the other, and the root reached Ready on 25 of its 15 turns. One call at a
    time per unit: the audit waits for the leaf call to end, sees no turns left, and the human is asked."""
    from sutra.orchestrator import ledger

    async def leaf(event, view, runner_):
        await call(view, runner_, Role.LEAF)  # submits through its tool while the call runs
        return []

    async def audit(event, view, runner_):
        r = await call(view, runner_, Role.S3_STAR, "audit")
        return [ev(e.ProgressReported, view, text=f"audited ok={r.ok}")]

    engine = make_engine([FnDriver(Role.LEAF, ["progress_reported"], leaf),
                          FnDriver(Role.S3_STAR, ["deliverable_submitted"], audit)])
    orch = await new_project(engine, budget=BudgetBundle(cost_usd=1.0, turns=15, seconds=1800))
    await running(orch)
    s = orch.state
    for _ in range(8):  # intake and planning: 8 one-turn calls
        await orch.append(ledger.charge(orch.project_id, "u-root", Role.S5, cost_usd=0.001, turns=1,
                                        duration_ms=1000, ts=orch.now()))
    await orch.idle()
    assert s.pending_approvals("u-root") == []

    runner.script("u-root", Role.LEAF, ok(cost=0.02, turns=13))
    runner.hold(("u-root", Role.LEAF))
    await poke(orch, "u-root")
    await until(lambda: runner.running == 1)
    await orch.append(e.DeliverableSubmitted(ts=orch.now(), project_id=orch.project_id, unit_id="u-root",
                                             summary="the guide"))  # the leaf's submit_deliverable, mid-call
    await until(lambda: len(runner.calls) > 1 or any(
        j.parked and j.driver.role == Role.S3_STAR for j in orch._jobs.values()))  # the audit started, or waits
    assert [c[0].role for c in runner.calls] == [Role.LEAF], "the audit started while the leaf call ran"

    runner.release(("u-root", Role.LEAF))
    await orch.idle()
    assert s.budgets["u-root"].spent.turns == 21
    [ap] = s.pending_approvals("u-root")
    assert "21 of 15 turns" in ap.request.detail, ap.request.detail
    assert [c[0].role for c in runner.calls] == [Role.LEAF]  # the audit waits for the decision
    await orch.resolve_approval(ap.id, approved=True, choice="add budget")
    await orch.idle()
    [top] = [x for x in s.history if x.type == "budget_topped_up"]
    assert top.amount.turns == 6 + 8  # what was overspent, and half of the 15 again
    assert [c[0].role for c in runner.calls][:2] == [Role.LEAF, Role.S3_STAR]
    assert s.project.status == ProjectStatus.RUNNING


async def test_a_change_requests_top_up_survives_a_restart(tmp_path, clock, workspace, new_project):
    """Q-E5: the top-up sent with a follow-up is in its event, so a restart before the change request is
    approved still tops up by that amount (not the Small preset)."""
    engine1 = Engine(runner=ScriptedRunner(), drivers=[FnDriver(Role.S5, ["follow_up_received"], _classify)],
                     clock=clock, workspace_factory=lambda p, pid: workspace)
    orch = await new_project(engine1)
    await orch.append(e.ContractSigned(ts=orch.now(), project_id="p-test", unit_id="u-root", contract=d.Contract(
        id="k-root", unit_id="u-root", goal="g", acceptance=[d.AcceptanceCriterion(id="a", description="a")],
        budget=BudgetBundle(cost_usd=10, turns=600, seconds=7200))))
    await running(orch)
    await orch.control("cancel")
    await orch.idle()
    top_up = BudgetBundle(cost_usd=2.5, turns=150, seconds=2400)
    fid = await orch.follow_up("Redo it smaller", budget=top_up)
    await orch.idle()
    assert [a for a in orch.state.pending_approvals() if a.request.kind == e.ApprovalKind.CHANGE_REQUEST]
    await engine1.close()

    engine2 = Engine(runner=ScriptedRunner(), drivers=[], clock=clock, workspace_factory=lambda p, pid: workspace)
    try:
        orch2 = await engine2.open_project(str(tmp_path / "p-test"), "p-test")
        await orch2.idle()
        s = orch2.state
        assert s.follow_ups[fid].budget == top_up
        [ap] = [a for a in s.pending_approvals() if a.request.kind == e.ApprovalKind.CHANGE_REQUEST]
        before = s.budgets["u-root"].allocated
        await orch2.resolve_approval(ap.id, approved=True)
        await orch2.idle()
        [topped] = [x for x in s.history if x.type == "budget_topped_up"]
        assert (topped.amount, topped.change_request_id) == (top_up, f"cr-{fid}")
        assert s.budgets["u-root"].allocated == before + top_up
        assert s.project.status == ProjectStatus.RUNNING
    finally:
        await engine2.close()


# ------------------------------------------------------------------ open questions end with what they are about (B4)
async def test_questions_close_when_the_unit_is_final_or_the_project_ends(make_engine, new_project):
    orch = await new_project(make_engine())
    s = orch.state
    [k, other] = await spawn_children(orch, 2)
    now = orch.now()

    def signal(uid, sid):
        return e.AlgedonicSignalRaised(ts=now, project_id="p-test", unit_id=uid, signal_id=sid,
                                       trigger=e.AlgedonicTrigger.REPEATED_AUDIT_FAILURE, detail="d")
    await orch.append(signal(k, "a"), signal(other, "b"), e.ApprovalRequested(
        ts=now, project_id="p-test", unit_id="u-root", approval_id="ap-q", kind=e.ApprovalKind.ESCALATION, title="t",
        detail="d", options=["x"]))
    await orch.idle()
    await orch.append(e.UnitStateChanged(ts=now, project_id="p-test", unit_id=k, state=UnitState.FINAL))
    await orch.idle()
    assert {a.id for a in s.pending_approvals()} == {"ap-b", "ap-q"}
    await orch.append(e.ProjectStatusChanged(ts=now, project_id="p-test", status=ProjectStatus.READY))
    await orch.idle()
    assert s.pending_approvals() == [] and s.approvals["ap-b"].resolution.choice == "closed"
    assert s.project.status == ProjectStatus.READY and not s.is_cancelled()  # closing is not a "stop"


async def test_a_refused_kill_is_the_agents_to_fix_not_an_alarm(make_engine, new_project):
    from sutra.workspace.sandbox import KILL_HINT
    orch = await new_project(make_engine([]))
    for i in range(6):
        await orch.append(e.PolicyViolationBlocked(ts=orch.now(), project_id=orch.project_id, unit_id="u-root",
                                                   tool_name="Bash", detail=f"{KILL_HINT} — `curl localhost; kill $pid`"))
    await orch.idle()
    assert not orch.state.signals
