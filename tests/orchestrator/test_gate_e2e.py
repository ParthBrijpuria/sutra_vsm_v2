"""Phase 1 gate: a whole project through the real Engine, VSM's real drivers (`default_drivers()`)
and Runtime's scripted `FakeRunner` (no real CLI). Tool calls in the script run through
`SutraToolHandlers`, so they write the same events a real run would.

What runs today: intake -> design approval -> split into two children -> child identities ->
S2 blocking -> leaf work, interface publish, unblock -> both deliverables submitted.

Audits, integration, Ready and the rework path need VSM milestone 3 (S3* audit driver,
parent S3 integration, Working -> Delivered -> Accepted -> Final, rework routing). Those tests
are marked xfail until it lands; they carry the full script so they should start passing then.
"""

from __future__ import annotations

import json

import pytest

from sutra.core.documents import (
    AcceptanceCriterion, Activity, ComplexityDriver, IdentityStatement, IntakeQuestion, IntakeQuestions,
    InterfaceSpec, Policy, PolicyLayerKind, ProposedChild, S4Analysis, SplitProposal, Tascoi,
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
                      drivers=[ComplexityDriver.TECHNOLOGY], notes="The UI depends on the API")
DESIGN = FirstStructure(
    root_goal="A working expense app", root_acceptance=AC, split=True,
    structure=SplitProposal(
        unit_id="?", reason="two specialisms", driver=ComplexityDriver.TECHNOLOGY,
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
         **match) -> dict:
    m = {"role": role, **match}
    if unit:
        m["unit_id"] = unit
    if purpose:
        m["purpose"] = purpose
    result = {"ok": True, "turns": 1, "cost_usd": 0.01, "duration_ms": 1000}
    if structured is not None:
        result["structured"] = structured
    return {"match": m, "result": result, "tool_calls": [{"tool": t, "input": i} for t, i in tools],
            "repeat": repeat}


INTAKE_AND_DESIGN = [
    step("s5", ROOT, "intake questions",
         structured=j(IntakeQuestions(questions=[IntakeQuestion(question="Who uses it?", why="tone")]))),
    step("s5", ROOT, "identity", structured=j(IDENTITY)),
    step("s4", ROOT, "activities", structured=j(ANALYSIS)),
    step("s3", ROOT, "first structure", structured=j(DESIGN)),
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


def audit(unit: str, passed: bool, level: str = "unit") -> dict:
    return {"unit_id": unit, "level": level, "passed": passed, "summary": "checked",
            "results": [{"criterion_id": "a1", "passed": passed, "evidence": "ran it"}],
            "rework_for": []}


# Milestone 3 turns. Matched by role and unit only (VSM hasn't fixed their purposes yet).
AUDITS_AND_INTEGRATION = [
    step("s3_star", BACKEND, structured=audit(BACKEND, True), repeat=True),
    step("s3_star", FRONTEND, structured=audit(FRONTEND, True), repeat=True),
    step("s3_star", ROOT, structured=audit(ROOT, True, level="root"), repeat=True),
    step("s3", ROOT, has_schema=False, repeat=True),  # integration of the children's work
]
REWORK = [  # the frontend's first audit fails; it reworks and resubmits; the next audit passes
    step("s3_star", FRONTEND, structured=audit(FRONTEND, False)),
    step("leaf", FRONTEND, "rework", tools=[
        ("submit_deliverable", {"summary": "UI fixed", "paths": ["units/root/frontend/index.html"]}),
    ]),
]


async def run_project(make_engine, new_project, tmp_path, script: list[dict]):
    fake = FakeRunner(script)
    engine: Engine = make_engine(default_drivers(), settings=Settings(), runner_=fake)
    fake.tool_handlers = SutraToolHandlers(engine.hub)
    orch = await new_project(engine)
    # the backend "writes" the interface file (the scripted runner makes no file edits)
    api = tmp_path / "p-test" / API_PATH
    api.parent.mkdir(parents=True, exist_ok=True)
    api.write_text(json.dumps({"openapi": "3.1.0", "paths": {}}), encoding="utf-8")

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


async def test_gate_intake_design_split_and_leaf_work(make_engine, new_project, tmp_path, workspace):
    script = INTAKE_AND_DESIGN + CHILD_IDENTITIES + LEAF_WORK
    _, orch, fake = await run_project(make_engine, new_project, tmp_path, script)
    s = orch.state
    assert orch.errors == [], orch.errors
    fake.assert_exhausted()

    assert s.project.status == ProjectStatus.RUNNING
    assert workspace.labels == ["intake approved"]
    assert s.contracts[ROOT].goal == "A working expense app"
    assert s.root.kind == UnitKind.VIABLE
    assert set(s.units) == {ROOT, BACKEND, FRONTEND} and set(s.children[ROOT]) == {BACKEND, FRONTEND}
    assert s.identity_written == {BACKEND, FRONTEND}
    assert all(s.policies[u].narrows(s.policies[ROOT]) for u in (BACKEND, FRONTEND))
    iface = s.interfaces["i-api"]
    assert iface.spec.provider == BACKEND and iface.spec.consumers == [FRONTEND]
    assert iface.spec.path == API_PATH
    assert FRONTEND not in s.blocked  # unblocked by the publish

    # both deliverables went in, through the same tool handlers a real session uses
    assert set(s.submissions) == {BACKEND, FRONTEND}
    seen = [(c.spec.unit_id, c.turn.purpose) for c in fake.calls]
    assert (BACKEND, "start work") in seen and (FRONTEND, "inputs available") in seen
    published = next(i for i, e in enumerate(orch.state.history) if e.type == "interface_published")
    unblocked = next(i for i, e in enumerate(orch.state.history) if e.type == "unit_unblocked")
    assert orch.state.history[published].valid and published < unblocked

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
    assert s.budgets[BACKEND].allocated.cost_usd == pytest.approx(2.0)


@pytest.mark.xfail(reason="VSM milestone 3: S3* audits, parent integration, Delivered/Accepted/Final, Ready",
                   strict=False)
async def test_gate_audits_integration_ready(make_engine, new_project, tmp_path, workspace):
    script = INTAKE_AND_DESIGN + CHILD_IDENTITIES + LEAF_WORK + AUDITS_AND_INTEGRATION
    _, orch, fake = await run_project(make_engine, new_project, tmp_path, script)
    s = orch.state
    assert orch.errors == [], orch.errors
    assert s.project.status == ProjectStatus.READY
    assert all(u.state == UnitState.FINAL for u in s.units.values())
    assert workspace.labels[-1] == "final"
    fake.assert_exhausted()


@pytest.mark.xfail(reason="VSM milestone 3: audit failure -> ReworkRouted -> leaf rework -> re-audit",
                   strict=False)
async def test_gate_rework_path(make_engine, new_project, tmp_path):
    script = INTAKE_AND_DESIGN + CHILD_IDENTITIES + LEAF_WORK + REWORK + AUDITS_AND_INTEGRATION
    _, orch, fake = await run_project(make_engine, new_project, tmp_path, script)
    s = orch.state
    assert orch.errors == [], orch.errors
    assert any(c.spec.unit_id == FRONTEND and c.turn.purpose == "rework" for c in fake.calls)
    assert s.project.status == ProjectStatus.READY
    fake.assert_exhausted()
