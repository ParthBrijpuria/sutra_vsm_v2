"""Whole runs in which a worker reports what stops it, scripted: nothing is paid."""

from __future__ import annotations

import asyncio
import dataclasses

import pytest

from sutra.core import events as e
from sutra.core.documents import Policy, PolicyLayerKind, Remedy
from sutra.core.domain import BudgetBundle, ProjectStatus, UnitKind, UnitState
from sutra.core.settings import Settings
from sutra.mcp.handlers import SutraToolHandlers
from sutra.runner.fake import FakeRunner
from sutra.vsm.drivers import default_drivers

from .harness import ROOT_CRITERIA, audit, calls, child_policy, criterion, drive, identity, step, write_files
from .scenarios import SCENARIO_1
from .test_budget_run import est, submit, unit

ROOT, GUIDE, DATA, COLLECT, CLEAN = "u-root", "u-guide", "u-data", "u-collect", "u-clean"
AC = [criterion("a1", "It is complete", "open it")]
TOO_MUCH = {"kind": "too_much_work", "evidence": "400 sources, and one filled the turn", "threatens": ["a1"]}
MORE = {"status": "needs_more_turns", "note": "reported it"}


def report(limit: dict) -> tuple[str, dict]:
    return "report_limit", {"limit": limit, "done": "one source", "left": "399 sources", "tried": "shorter notes"}


def checked(uid: str) -> dict:
    return step("s3*", uid, "audit", structured=audit(uid, True, ["a1"]))


SPLIT = [
    step("s5", ROOT, "intake questions", structured={"questions": [], "identity": identity("notes", "A guide")}),
    step("s4", ROOT, "activities", structured={
        "activities": [{"name": "All", "description": "Two jobs"}], "axes": [{"name": "skill", "evidence": "they differ"}],
        "limits": [TOO_MUCH], "remedy": "split"}),
    step("s3", ROOT, "first structure", structured={
        "root_goal": "A guide with its data", "root_acceptance": AC, "split": True, "structure": {
            "unit_id": "?", "reason": "Two jobs", "driver": "skill", "own_work": est(0.1, 0.2, 0.3), "kept": ["a1"], "limit": TOO_MUCH,
            "children": [unit(GUIDE, 0.3, 0.5, 0.8), unit(DATA, 1, 2, 3)]}}),
    step("s3", ROOT, "weigh split", structured={"divide": True, "left": "all of it", "reason": "Two whole jobs"}, repeat=True),
    step("s5", ROOT, "child identity", structured=child_policy(), repeat=True),
    step("leaf", GUIDE, "start work", **submit(GUIDE)), checked(GUIDE),
    step("leaf", DATA, "start work", structured=MORE, tools=[report(TOO_MUCH)]),
    step("s3", ROOT, "judge limit", structured={"remedy": "split", "reason": "One worker can't read them all"},
         prompt_contains=["399 sources", "shorter notes"]),
    step("leaf", DATA, "limit decided", structured={"status": "split_proposed"}, prompt_contains="Call propose_split", tools=[
        ("propose_split", {"reason": "Two jobs", "driver": "skill", "order": "both at once", "own_work": est(0.1, 0.2, 0.3), "limit": TOO_MUCH,
                           "settled": "One row per source: id, year, value", "kept": ["a1"],
                           "children": [unit(COLLECT, 0.2, 0.4, 0.6), unit(CLEAN, 0.2, 0.4, 0.6)]})]),
    step("s4", ROOT, "split analysis", structured={
        "activities": [{"name": "Data", "description": "Two jobs"}], "axes": [{"name": "skill", "evidence": "they differ"}],
        "limits": [TOO_MUCH], "remedy": "split"}),
    step("s3", ROOT, "judge split", structured={"verdict": "approve", "reason": "Two jobs"}),
    step("s5", DATA, "child identity", structured=child_policy(), repeat=True),
    step("leaf", COLLECT, "start work", **submit(COLLECT)), checked(COLLECT),
    step("leaf", CLEAN, "start work", **submit(CLEAN)), checked(CLEAN),
    checked(DATA),
    step("s3*", ROOT, "audit", structured=audit(ROOT, True, ["a1", *ROOT_CRITERIA])),
]


async def test_a_worker_with_too_much_work_reports_it_and_its_parent_lets_it_split(make_engine, tmp_path):
    fake = FakeRunner(SPLIT)
    engine = make_engine(drivers=default_drivers(), settings=Settings(), runner=fake)
    fake.tool_handlers = SutraToolHandlers(engine.hub)
    orch = await engine.create_project(
        name="Guide", goal="A guide with its data", workspace=str(tmp_path / "run"), project_id="p-run",
        budget=BudgetBundle(cost_usd=10, turns=600, seconds=7200), goal_brief=Policy(kind=PolicyLayerKind.GOAL_BRIEF))
    await orch.idle()
    [design] = orch.state.pending_approvals()
    await orch.resolve_approval(design.id, approved=True)
    for _ in range(400):
        await asyncio.sleep(0.025)
        if orch.state.project.status == ProjectStatus.READY or orch.errors or orch.state.pending_approvals():
            break
    await orch.idle()
    s = orch.state
    assert orch.errors == [] and not s.pending_approvals(), [a.request.title for a in s.pending_approvals()]
    fake.assert_exhausted()
    assert s.project.status == ProjectStatus.READY and {u.state for u in s.units.values()} == {UnitState.FINAL}
    [reported], [decided], [proposed] = (calls(s, t) for t in ("limit_reported", "limit_decided", "split_proposed"))
    assert (reported.unit_id, decided.unit_id, decided.decided_by, decided.remedy) == (DATA, DATA, ROOT, Remedy.SPLIT)
    assert proposed.seq > decided.seq and proposed.proposal.limit.kind == "too_much_work" and proposed.proposal.settled.startswith("One row")
    assert s.units[DATA].kind == UnitKind.VIABLE and s.children[DATA] == [COLLECT, CLEAN] and not s.limit_reports


SUBMIT = {"tools": [("submit_deliverable", {"summary": "Report written", "paths": ["output/report.md"]})],
          "structured": {"status": "submitted"}}
NOTE = "Compare the 2026 versions"


@pytest.mark.parametrize("remedy, purpose", [
    ("go_on", "limit decided"), ("guide", "limit decided"), ("fresh_worker", "fresh worker"), ("ask_user", "human guidance"),
    ("review_contract", "human guidance")])  # with no unit above it, the user is who can change its contract
async def test_a_worker_with_no_parent_goes_on_after_every_remedy(make_engine, tmp_path, remedy, purpose):
    decision = {"remedy": remedy, "reason": "because", "guidance": "" if remedy == "go_on" else "Use the table"}
    sc = dataclasses.replace(SCENARIO_1, key=f"limit-{remedy}", script=[
        *SCENARIO_1.script[:4],
        step("leaf", ROOT, "start work", structured={"status": "blocked", "note": "I lost track"},
             tools=[report({"kind": "lost_thread", "evidence": "The same table came out three ways"})]),
        step("s3", ROOT, "judge limit", structured=decision),
        step("leaf", ROOT, purpose, resume=remedy != "fresh_worker", **SUBMIT), SCENARIO_1.script[-1]])
    fake = FakeRunner(sc.script)
    engine = make_engine(drivers=default_drivers(), settings=Settings(), runner=fake)
    fake.tool_handlers = SutraToolHandlers(engine.hub)
    ws = tmp_path / sc.key
    orch = await engine.create_project(name=sc.title, goal=sc.goal, workspace=str(ws), budget=sc.budget, goal_brief=sc.brief(),
                                       project_id="p-limit")
    write_files(ws, sc.files)
    await drive(orch, sc, wait=asyncio.sleep, timeout_s=20, escalation_note=NOTE)
    await orch.idle()
    assert orch.errors == [], orch.errors
    fake.assert_exhausted()
    s = orch.state
    assert s.project.status == ProjectStatus.READY
    asked = [x for x in s.history if isinstance(x, e.ApprovalRequested) and x.kind == e.ApprovalKind.ESCALATION]
    assert len(asked) == (purpose == "human guidance")  # "blocked" after a report asks for nothing more
    workers = {c.spec.session_id for c in fake.calls if c.spec.role.value == "leaf"}
    assert len(workers) == (2 if remedy == "fresh_worker" else 1)
