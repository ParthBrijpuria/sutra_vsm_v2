"""Phase 1 gate: a whole project through the real Engine, VSM's real drivers (`default_drivers()`)
and Runtime's scripted `FakeRunner` (no real CLI). Tool calls in the script run through
`SutraToolHandlers`, so they write the same events a real run would.

The run: intake -> design approval -> split into two children -> child identities -> S2 blocking
-> leaf work, interface publish, unblock -> both deliverables submitted -> each child's S3* audit
-> root S3 integrates -> root S3* audit (with units/root/output/deliverable.json) -> everything Final -> Ready.
The rework path: the first root audit fails and blames the frontend; root S3 routes the rework;
the frontend fixes and resubmits; it is audited again, re-integrated, and the root passes.
"""

from __future__ import annotations

import json

import pytest

from sutra.core.documents import (
    AcceptanceCriterion, Activity, ComplexityDriver, IdentityStatement, IntakeQuestion, IntakeQuestions,
    InterfaceSpec, Limit, Policy, PolicyLayerKind, ProposedChild, S4Analysis, SplitProposal, Tascoi,
)
from sutra.core.domain import BudgetBundle, ProjectStatus, UnitKind, UnitState
from sutra.core.settings import Settings
from sutra.mcp.handlers import SutraToolHandlers
from sutra.orchestrator import Engine
from sutra.runner.fake import FakeRunner
from sutra.vsm.decisions import FirstStructure
from sutra.vsm.drivers import default_drivers

ROOT, BACKEND, FRONTEND = "u-root", "u-backend", "u-frontend"
API_PATH = "units/root/_interfaces/i-api/api.json"
AC = [AcceptanceCriterion(id="a1", description="It works", check="run it")]


def j(model) -> dict:
    return model.model_dump(mode="json")


IDENTITY = IdentityStatement(
    tascoi=Tascoi(transformation="Shared expenses into settled balances", actors=["Sutra units"], suppliers=["User"],
                  customers=["Students"], owners=["User"], interveners=["Organisation policy"]),
    statement="Turns shared student expenses into fair settlements.",
)
ANALYSIS = S4Analysis(activities=[Activity(name="Backend", description="API"),
                                  Activity(name="Frontend", description="UI")],
                      drivers=[ComplexityDriver.TECHNOLOGY], notes="The UI depends on the API",
                      limits=[Limit(kind="too_much_work", evidence="Two systems to build")])
DESIGN = FirstStructure(
    root_goal="A working expense app", root_acceptance=AC, split=True,
    structure=SplitProposal(
        unit_id="?", reason="two specialisms", driver=ComplexityDriver.TECHNOLOGY, kept=["a1"],
        children=[ProposedChild(key="backend", title="Backend", goal="Serve the API", acceptance=AC,
                                budget=BudgetBundle(cost_usd=2.0, turns=100, seconds=1000)),
                  ProposedChild(key="frontend", title="Frontend", goal="Build the UI", acceptance=AC,
                                budget=BudgetBundle(cost_usd=2.0, turns=100, seconds=1000))],
        interfaces=[InterfaceSpec(id="i-api", name="REST API schema", description="OpenAPI", path="api.json",
                                  provider="backend", consumers=["frontend"])],
    ),
)
CHILD_POLICY = Policy(kind=PolicyLayerKind.CHILD_IDENTITY, rules=["Stay inside your contract"])


def step(role: str, unit: str | None, purpose: str | None = None, *, structured=None, tools=(), repeat=False,
         files=None, **match) -> dict:
    m = {"role": role, **match}
    if unit:
        m["unit_id"] = unit
    if purpose:
        m["purpose"] = purpose
    result = {"ok": True, "turns": 1, "cost_usd": 0.01, "duration_ms": 1000}
    if structured is not None:
        result["structured"] = structured
    return {"match": m, "result": result, "tool_calls": [{"tool": t, "input": i} for t, i in tools],
            "repeat": repeat, "files": files or {}}


INTAKE_AND_DESIGN = [
    step("s5", ROOT, "intake questions",
         structured=j(IntakeQuestions(questions=[IntakeQuestion(question="Who uses it?", why="tone")]))),
    step("s5", ROOT, "identity", structured=j(IDENTITY)),
    step("s4", ROOT, "activities", structured=j(ANALYSIS)),
    step("s3", ROOT, "first structure", structured=j(DESIGN)),
    step("s3", ROOT, "weigh split", structured={"divide": True, "left": "nearly all of it", "reason": "Little is shared"}),
]
CHILD_IDENTITIES = [
    step("s5", ROOT, "child identity", structured=j(CHILD_POLICY)),
    step("s5", ROOT, "child identity", structured=j(CHILD_POLICY)),
]
LEAF_WORK = [
    # The backend publishes the API schema its sibling waits for, then delivers.
    step("leaf", BACKEND, "start work", tools=[
        ("publish_interface", {"interface_id": "i-api", "path": API_PATH}),
        ("submit_deliverable", {"summary": "API done", "paths": ["units/root/backend/server.py"]}),
    ]),
    # The frontend starts blocked, so it only reports; it delivers once the input is published.
    step("leaf", FRONTEND, "start work", tools=[("report_progress", {"text": "waiting for the API schema"})]),
    step("leaf", FRONTEND, "inputs available", tools=[
        ("submit_deliverable", {"summary": "UI done", "paths": ["units/root/frontend/index.html"]}),
    ]),
]


def audit(unit: str, passed: bool, criteria=("a1",), rework_for=()) -> dict:
    return {"unit_id": unit, "level": "unit", "passed": passed, "summary": "checked" if passed else "the UI is broken",
            "results": [{"criterion_id": c, "passed": passed, "evidence": "ran it"} for c in criteria],
            "rework_for": list(rework_for)}


ROOT_CRITERIA = ("a1", "root-manifest", "root-usage")  # the contract's own + the root requirements
CHILD_AUDITS = [  # every submitted deliverable is audited by the unit's own S3*
    step("s3*", BACKEND, "audit", structured=audit(BACKEND, True), repeat=True),
    step("s3*", FRONTEND, "audit", structured=audit(FRONTEND, True), repeat=True),
]
INTEGRATION = [  # both children Delivered -> root S3 integrates and submits to root S3*
    step("s3", ROOT, "integrate", structured={"summary": "API and UI wired together",
                                              "paths": ["output/deliverable.json"]}, repeat=True),
]
ROOT_AUDIT = [step("s3*", ROOT, "audit", structured=audit(ROOT, True, ROOT_CRITERIA), repeat=True)]
# Rework: the root audit fails first and blames the frontend; root S3 routes the rework to it; the frontend
# fixes and resubmits; its audit passes; root integrates again; the second root audit passes.
REWORK = [
    step("s3*", ROOT, "audit", structured=audit(ROOT, False, ROOT_CRITERIA, rework_for=[FRONTEND])),
    step("s3", ROOT, "route rework", structured={"fix_here": False, "assignments": [
        {"unit_id": FRONTEND, "reason": "The UI doesn't load the expense list"}]}),
    step("leaf", FRONTEND, "rework", files={"../frontend/index.html": "<h1>Expenses</h1> fixed"}, tools=[
        ("submit_deliverable", {"summary": "UI fixed", "paths": ["units/root/frontend/index.html"]}),
    ]),
]
# A second root audit failure: S4 advises root S3 before it routes the rework again (Q38, S4_ADVICE_AFTER = 2).
REWORK_AGAIN = [
    step("s3*", ROOT, "audit", structured=audit(ROOT, False, ROOT_CRITERIA, rework_for=[FRONTEND])),
    step("s4", ROOT, "audit failures advice", structured={
        "activities": [{"name": "UI", "description": "The expense list"}], "drivers": [],
        "notes": "Both failures are the UI's data loading: have the frontend test against the real API"}),
    step("s3", ROOT, "route rework", structured={"fix_here": False, "assignments": [
        {"unit_id": FRONTEND, "reason": "Still no expense list: load it from the API"}]}),
    step("leaf", FRONTEND, "rework", files={"../frontend/index.html": "<h1>Expenses</h1> loads"}, tools=[
        ("submit_deliverable", {"summary": "UI loads the list", "paths": ["units/root/frontend/index.html"]}),
    ]),
]
FULL = INTAKE_AND_DESIGN + CHILD_IDENTITIES + LEAF_WORK + CHILD_AUDITS + INTEGRATION + ROOT_AUDIT


def write_workspace(ws) -> None:
    """The files the scripted sessions would have written (the fake runner edits nothing)."""
    files = {
        API_PATH: json.dumps({"openapi": "3.1.0", "paths": {}}),
        "units/root/backend/server.py": "print('api')\n",
        "units/root/frontend/index.html": "<h1>Expenses</h1>\n",
        # the root's output (entry points relative to its folder), published to <workspace>/output/ on Final
        "units/root/output/index.html": "<h1>Expenses</h1>\n",
        "units/root/output/deliverable.json": json.dumps({"summary": "An expense-sharing app", "items": [
            {"name": "Expense app", "type": "static_site", "entry_point": "output/index.html"}]}),
    }
    for rel, text in files.items():
        f = ws / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text, encoding="utf-8")


async def run_project(make_engine, new_project, tmp_path, script: list[dict]):
    fake = FakeRunner(script)
    engine: Engine = make_engine(default_drivers(), settings=Settings(), runner_=fake)
    fake.tool_handlers = SutraToolHandlers(engine.hub)
    orch = await new_project(engine)
    write_workspace(tmp_path / "p-test")

    await orch.idle()
    s = orch.state
    assert orch.errors == [], orch.errors
    assert s.intake_questions is not None and len(s.intake_questions.questions) == 1
    await orch.answer_intake(["Students sharing a flat"])
    await orch.idle()
    assert orch.errors == [], orch.errors
    assert s.identity is not None and s.design is not None
    design = [a for a in s.pending_approvals() if a.request.kind.value == "design"]
    assert len(design) == 1
    await orch.resolve_approval(design[0].id, approved=True)
    await orch.idle(timeout=10)
    return engine, orch, fake


async def test_gate_intake_design_split_and_leaf_work(make_engine, new_project, tmp_path):
    _, orch, fake = await run_project(make_engine, new_project, tmp_path, FULL)
    s = orch.state
    assert orch.errors == [], orch.errors
    fake.assert_exhausted()

    assert s.contracts[ROOT].goal == "A working expense app"
    assert [c.id for c in s.contracts[ROOT].acceptance] == list(ROOT_CRITERIA)
    assert s.root.kind == UnitKind.VIABLE
    assert set(s.units) == {ROOT, BACKEND, FRONTEND} and set(s.children[ROOT]) == {BACKEND, FRONTEND}
    assert s.identity_written == {BACKEND, FRONTEND}
    assert all(s.policies[u].narrows(s.policies[ROOT]) for u in (BACKEND, FRONTEND))
    iface = s.interfaces["i-api"]
    assert iface.spec.provider == BACKEND and iface.spec.consumers == [FRONTEND]
    assert iface.spec.path == API_PATH
    assert FRONTEND not in s.blocked  # unblocked by the publish

    # both deliverables went in, through the same tool handlers a real session uses
    assert {BACKEND, FRONTEND} <= set(s.submissions)
    seen = [(c.spec.unit_id, c.turn.purpose) for c in fake.calls]
    assert (BACKEND, "start work") in seen and (FRONTEND, "inputs available") in seen
    published = next(i for i, e in enumerate(s.history) if e.type == "interface_published")
    unblocked = next(i for i, e in enumerate(s.history) if e.type == "unit_unblocked")
    assert s.history[published].valid and published < unblocked

    # sessions: each (unit, role) started fresh once and resumed after that
    first: dict[str, bool] = {}
    for c in fake.calls:
        first.setdefault(c.spec.session_id, c.resume)
        assert c.result.ok, c.result.error
    assert not any(first.values())

    # every call was metered to the unit whose role ran
    for uid in s.units:
        calls = [c for c in fake.calls if c.spec.unit_id == uid]
        assert s.budgets[uid].spent.turns == len(calls)
        assert abs(s.budgets[uid].spent.cost_usd - 0.01 * len(calls)) < 1e-9


async def test_gate_audits_integration_ready(make_engine, new_project, tmp_path, workspace):
    _, orch, fake = await run_project(make_engine, new_project, tmp_path, FULL)
    s = orch.state
    assert orch.errors == [], orch.errors
    fake.assert_exhausted()
    seen = [(c.spec.role.value, c.spec.unit_id, c.turn.purpose) for c in fake.calls]
    assert ("s3*", BACKEND, "audit") in seen and ("s3*", FRONTEND, "audit") in seen
    # integration comes after both child audits, and the root audit after integration
    integrate = seen.index(("s3", ROOT, "integrate"))
    assert integrate > max(seen.index(("s3*", u, "audit")) for u in (BACKEND, FRONTEND))
    assert seen.index(("s3*", ROOT, "audit")) > integrate
    assert seen.count(("s3", ROOT, "integrate")) == 1

    assert s.project.status == ProjectStatus.READY
    assert all(u.state == UnitState.FINAL for u in s.units.values())
    states = [(e.unit_id, e.state) for e in s.history if e.type == "unit_state_changed"]
    for child in (BACKEND, FRONTEND):  # Delivered -> Accepted (by the root's audit) -> Final
        mine = [st for u, st in states if u == child]
        assert mine[-3:] == [UnitState.DELIVERED, UnitState.ACCEPTED, UnitState.FINAL]
    assert workspace.labels == ["intake approved", "final"]
    assert s.manifest is not None and s.manifest.items[0].entry_point == "output/index.html"
    out = tmp_path / "p-test" / "output"  # the root's output folder is published to the workspace on Final
    assert (out / "index.html").is_file() and (out / "deliverable.json").is_file()
    assert s.run_report_path and (tmp_path / "p-test" / s.run_report_path).is_file()
    # accepted children returned their leftovers to the root
    for child in (BACKEND, FRONTEND):
        b = s.budgets[child]
        assert b.allocated.cost_usd == pytest.approx(b.spent.cost_usd)
    assert s.budgets[ROOT].delegated.cost_usd < 4.0


async def test_gate_rework_path(make_engine, new_project, tmp_path):
    script = INTAKE_AND_DESIGN + CHILD_IDENTITIES + LEAF_WORK + REWORK + CHILD_AUDITS + INTEGRATION + ROOT_AUDIT
    _, orch, fake = await run_project(make_engine, new_project, tmp_path, script)
    s = orch.state
    assert orch.errors == [], orch.errors
    fake.assert_exhausted()
    seen = [(c.spec.role.value, c.spec.unit_id, c.turn.purpose) for c in fake.calls]
    assert seen.count(("s3*", ROOT, "audit")) == 2
    assert seen.count(("s3", ROOT, "integrate")) == 2
    assert seen.count(("s3*", FRONTEND, "audit")) == 2 and seen.count(("s3*", BACKEND, "audit")) == 1
    rework = seen.index(("leaf", FRONTEND, "rework"))
    assert seen.index(("s3", ROOT, "route rework")) < rework

    routed = [e for e in s.history if e.type == "rework_routed"]
    assert [(e.from_unit_id, e.to_unit_id) for e in routed] == [(ROOT, FRONTEND)]
    audits = [(e.result.unit_id, e.result.passed) for e in s.history if e.type == "audit_completed"]
    assert audits.count((ROOT, False)) == 1 and audits[-1] == (ROOT, True)
    assert s.project.status == ProjectStatus.READY
    assert all(u.state == UnitState.FINAL for u in s.units.values())


async def test_gate_second_root_failure_brings_s4_advice(make_engine, new_project, tmp_path):
    script = (INTAKE_AND_DESIGN + CHILD_IDENTITIES + LEAF_WORK + REWORK + REWORK_AGAIN + CHILD_AUDITS + INTEGRATION
              + ROOT_AUDIT)
    _, orch, fake = await run_project(make_engine, new_project, tmp_path, script)
    s = orch.state
    assert orch.errors == [], orch.errors
    fake.assert_exhausted()
    seen = [(c.spec.role.value, c.spec.unit_id, c.turn.purpose) for c in fake.calls]
    assert seen.count(("s3*", ROOT, "audit")) == 3 and seen.count(("s3", ROOT, "route rework")) == 2
    advice = seen.index(("s4", ROOT, "audit failures advice"))
    routes = [i for i, c in enumerate(seen) if c == ("s3", ROOT, "route rework")]
    assert routes[0] < advice < routes[1]  # only the second routing is advised
    [route] = [c for c in fake.calls if c.turn.purpose == "route rework"][1:]
    assert "test against the real API" in route.turn.prompt  # the advice reaches root S3
    [analysis] = [e for e in s.history if e.type == "analysis_recorded" and e.unit_id == ROOT][-1:]
    assert analysis.analysis.notes.startswith("Both failures")
    routed = [(e.from_unit_id, e.to_unit_id) for e in s.history if e.type == "rework_routed"]
    assert routed == [(ROOT, FRONTEND), (ROOT, FRONTEND)]
    assert s.project.status == ProjectStatus.READY
    assert all(u.state == UnitState.FINAL for u in s.units.values())
