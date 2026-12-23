"""A reported limit in the engine: the worker waits and its S3 doesn't, a stop closes the report, a fresh worker gets its own
session, and a restart picks all of it up."""

from __future__ import annotations

import asyncio

import pytest

from sutra.core import events as e
from sutra.core.documents import Limit, LimitKind, Remedy
from sutra.core.domain import Role
from sutra.orchestrator import signals
from sutra.vsm.drivers.leaf import LeafDriver
from sutra.vsm.drivers.limits import LimitDriver
from sutra.vsm.drivers.stall import LeafWatchDriver

from .fakes import ScriptedRunner, ok
from .test_budget_requests import b, two_levels

WAITS = "waiting for a decision on what stops it"
DRIVERS = [LimitDriver(), LeafDriver(), LeafWatchDriver()]
FRESH = {"remedy": "fresh_worker", "reason": "It lost the thread", "guidance": "Start from the table"}


async def report(orch, uid: str = "u-w", rid: str = "lr-1") -> None:
    await orch.append(e.LimitReported(ts=orch.now(), project_id="p-test", unit_id=uid, report_id=rid, done="half", left="half",
                                      limit=Limit(kind=LimitKind.LOST_THREAD, evidence="it goes round in circles")))


async def decide(orch, remedy: Remedy, uid: str = "u-w", rid: str = "lr-1") -> None:
    await orch.append(e.LimitDecided(ts=orch.now(), project_id="p-test", unit_id=uid, report_id=rid, remedy=remedy, reason="r",
                                     guidance="g", decided_by="u-k"))
    await orch.idle()


async def running(orch) -> None:
    from sutra.core.domain import ProjectStatus
    await orch.append(e.ProjectStatusChanged(ts=orch.now(), project_id="p-test", status=ProjectStatus.RUNNING))
    await orch.idle()


@pytest.mark.parametrize("uid", ["u-root", "u-w"])
async def test_the_worker_waits_but_the_s3_that_decides_does_not(make_engine, new_project, uid):
    orch = await new_project(make_engine())
    if uid == "u-w":
        await two_levels(orch)
    await report(orch, uid)
    await orch.idle()
    assert orch.blocked_reason(uid) == WAITS and orch.blocked_reason(uid, role=Role.S3) is None
    await decide(orch, Remedy.GO_ON, uid)
    assert orch.blocked_reason(uid) is None and not orch.state.limit_reports


@pytest.mark.parametrize("stopped", ["u-w", "u-k"])  # itself, or the unit above it
async def test_a_stop_closes_the_report(make_engine, new_project, stopped):
    orch = await new_project(make_engine())
    await two_levels(orch)
    await report(orch)
    await orch.idle()
    await orch.append(e.ProjectCancelled(ts=orch.now(), project_id="p-test", unit_id=stopped))
    await orch.idle()
    [closed] = [x for x in orch.state.history if isinstance(x, e.LimitDecided)]
    assert closed.decided_by == "sutra" and closed.remedy == Remedy.GO_ON and not orch.state.limit_reports and orch.errors == []


async def test_a_decision_made_while_the_user_stopped_the_worker_is_dropped(make_engine, new_project, runner):
    orch = await new_project(make_engine(DRIVERS))
    await two_levels(orch)
    await running(orch)
    runner.script("u-k", Role.S3, ok(structured={"remedy": "ask_user", "reason": "r"}))
    hold = runner.hold(("u-k", Role.S3))
    await report(orch)
    while not runner.calls:
        await asyncio.sleep(0.001)
    await orch.append(e.ProjectCancelled(ts=orch.now(), project_id="p-test", unit_id="u-w"))
    while orch.state.limit_reports:
        await asyncio.sleep(0.001)
    hold.set()
    await orch.idle()
    [closed] = [x for x in orch.state.history if isinstance(x, e.LimitDecided)]
    assert closed.decided_by == "sutra" and not orch.state.pending_approvals() and orch.errors == []


async def test_each_fresh_worker_gets_a_session_of_its_own(make_engine, new_project):
    orch = await new_project(make_engine())
    await two_levels(orch)
    seen = [orch.state.session_of("u-w", Role.LEAF)]
    others = {r: orch.state.session_of("u-w", r) for r in Role if r != Role.LEAF}
    orch.started_sessions.add(seen[0])
    assert orch.has_session("u-w", "leaf")
    for n in (1, 2):
        await report(orch, rid=f"lr-{n}")
        await decide(orch, Remedy.FRESH_WORKER, rid=f"lr-{n}")
        await decide(orch, Remedy.FRESH_WORKER, rid=f"lr-{n}")  # the same decision twice counts once
        assert not orch.has_session("u-w", "leaf")
        seen.append(orch.state.session_of("u-w", Role.LEAF))
    assert len(set(seen)) == 3 and orch.state.session_of("u-k", Role.LEAF) not in seen
    assert others == {r: orch.state.session_of("u-w", r) for r in others}


async def test_a_restart_decides_the_report_and_then_resumes_the_fresh_session(make_engine, new_project, tmp_path):
    first = ScriptedRunner()
    orch = await new_project(make_engine(DRIVERS, runner_=first))
    await two_levels(orch)
    await running(orch)
    old = orch.state.session_of("u-w", Role.LEAF)
    first.hold(("u-k", Role.S3))
    await report(orch)
    while not first.calls:
        await asyncio.sleep(0.001)
    await orch.engine.close()  # while its parent decides

    second = ScriptedRunner()
    second.script("u-k", Role.S3, ok(structured=FRESH))
    second.hold(("u-w", Role.LEAF))
    orch = await make_engine(DRIVERS, runner_=second).open_project(str(tmp_path / "p-test"), "p-test")
    while len(second.calls) < 2:
        await asyncio.sleep(0.001)
    spec, turn, resume = second.calls[1]
    assert turn.purpose == "fresh worker" and "Start from the table" in turn.prompt and spec.session_id != old and not resume
    await orch.engine.close()  # while the fresh worker works

    third = ScriptedRunner()
    third.script("u-w", Role.LEAF, ok(structured={"status": "waiting_for_inputs", "note": "n"}))
    third.hold("*")
    orch = await make_engine(DRIVERS, runner_=third).open_project(str(tmp_path / "p-test"), "p-test")
    while not third.calls:
        await asyncio.sleep(0.001)
    again, turn, resume = third.calls[0]
    assert again.session_id == spec.session_id and resume and turn.purpose == "fresh worker"
    assert len([x for x in orch.state.history if isinstance(x, e.LimitDecided)]) == 1 and orch.errors == []


async def test_an_s3_out_of_budget_asks_the_user_while_its_own_worker_waits(make_engine, new_project, runner):
    orch = await new_project(make_engine(DRIVERS))
    await running(orch)
    await orch.append(e.BudgetConsumed(ts=orch.now(), project_id="p-test", unit_id="u-root", role=Role.LEAF, amount=b(10, 10, 0)))
    await report(orch, "u-root")
    await orch.idle()
    assert not runner.calls and len(orch.state.pending_approvals()) == 1
    assert signals.STOP in orch.state.pending_approvals()[0].request.options
