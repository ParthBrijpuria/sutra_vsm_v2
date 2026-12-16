import pytest

from sutra.core import events as ev
from sutra.core.documents import (
    AcceptanceCriterion, Activity, ComplexityDriver, Contract, IdentityStatement, InterfaceSpec, IntakeQuestion,
    IntakeQuestions, Policy, PolicyLayerKind, ProposedChild, S4Analysis, SplitProposal, Tascoi,
)
from sutra.core.domain import ProjectStatus, Role, UnitKind
from sutra.core.protocols import AgentResult
from sutra.vsm.decisions import FirstStructure
from sutra.vsm.drivers.base import DriverError
from sutra.vsm.drivers.intake import ROOT_REQUIREMENTS, S3IntakeDriver, S4IntakeDriver, S5Driver

from vsm_helpers import FIXED_TS, ROOT_POLICY, FakeState, ScriptedRunner, budget, make_view, unit

ROOT = unit("u-root", title="Root")
IDENTITY = IdentityStatement(
    tascoi=Tascoi(transformation="Expense chaos into settled balances", actors=["Sutra units"], suppliers=["User"],
                  customers=["Students"], owners=["User"], interveners=["Organisation policy"]),
    statement="Transforms shared student expenses into fair settlements for students, without spending money.",
    summary="Fair expense settlements for students.",
)
ANALYSIS = S4Analysis(activities=[Activity(name="Backend", description="API"), Activity(name="Frontend", description="UI")],
                      drivers=[ComplexityDriver.TECHNOLOGY], notes="Frontend depends on the API")
AC = [AcceptanceCriterion(id="a1", description="App runs", check="npm start")]


def base(**kw):
    return {"ts": FIXED_TS, "project_id": "p1", **kw}


def intake_view(**kw):
    return make_view(ROOT, status=ProjectStatus.INTAKE, **kw)


def driver(cls):
    return cls(now=lambda: FIXED_TS)


# ------------------------------------------------------------------ S5
async def test_root_created_asks_questions():
    r = ScriptedRunner().add("intake questions", IntakeQuestions(questions=[IntakeQuestion(question="Who?", why="tone")]))
    created = ev.UnitCreated(**base(unit_id="u-root"), parent_id=None, depth=0, title="Root", path="units/root",
                             policy=ROOT_POLICY)
    out = await driver(S5Driver).handle(created, intake_view(), r)
    assert [type(e) for e in out] == [ev.IntakeQuestionsAsked]
    assert out[0].questions.questions[0].question == "Who?"
    call = r.calls[0]
    assert call.role == Role.S5 and call.turn.json_schema is not None
    assert "Build an expense-sharing web app" in call.turn.prompt and "Spend money" in call.turn.prompt
    assert "S5 (Identity)" in call.system and "Root" in call.system


async def test_no_questions_goes_straight_to_identity():
    r = ScriptedRunner().add("intake questions", IntakeQuestions(questions=[])).add("identity", IDENTITY)
    created = ev.UnitCreated(**base(unit_id="u-root"), parent_id=None, depth=0, title="Root", path="units/root",
                             policy=ROOT_POLICY)
    out = await driver(S5Driver).handle(created, intake_view(), r)
    assert [type(e) for e in out] == [ev.IntakeQuestionsAsked, ev.IdentityProposed]
    assert "(no questions were needed)" in r.calls[1].turn.prompt


async def test_answers_produce_identity_with_question_and_answer_pairs():
    history = [ev.IntakeQuestionsAsked(**base(unit_id="u-root", seq=7), questions=IntakeQuestions(
        questions=[IntakeQuestion(question="Who is the audience?", why="tone")]))]
    r = ScriptedRunner().add("identity", IDENTITY)
    out = await driver(S5Driver).handle(ev.IntakeAnswered(**base(unit_id="u-root"), answers=["Students in India"]),
                                        intake_view(history=history), r)
    assert out[0].identity == IDENTITY
    assert "Q: Who is the audience?\nA: Students in India" in r.calls[0].turn.prompt


async def test_edit_notes_trigger_a_redesign_and_plain_rejection_does_not():
    r = ScriptedRunner().add("identity", IDENTITY)
    view = intake_view(intake_answers=["Students"])
    out = await driver(S5Driver).handle(ev.DesignDecided(**base(unit_id="u-root"), approved=False,
                                                         edit_notes="Make it mobile-first"), view, r)
    assert isinstance(out[0], ev.IdentityProposed)
    assert "Make it mobile-first" in r.calls[0].turn.prompt
    assert await driver(S5Driver).handle(ev.DesignDecided(**base(unit_id="u-root"), approved=False), view, r) == []


async def test_intake_events_are_ignored_once_running():
    r = ScriptedRunner()
    assert await driver(S5Driver).handle(ev.IntakeAnswered(**base(unit_id="u-root"), answers=["x"]), make_view(ROOT), r) == []


async def test_invalid_answer_gets_one_repair_turn_then_fails():
    too_many = {"questions": [{"question": f"q{i}", "why": "w"} for i in range(6)]}
    r = ScriptedRunner().add("intake questions", too_many).add("intake questions (repair)", {"questions": []}) \
        .add("identity", IDENTITY)
    created = ev.UnitCreated(**base(unit_id="u-root"), parent_id=None, depth=0, title="Root", path="units/root",
                             policy=ROOT_POLICY)
    out = await driver(S5Driver).handle(created, intake_view(), r)
    assert r.purposes() == ["intake questions", "intake questions (repair)", "identity"]
    assert "can't be used" in r.calls[1].turn.prompt and "questions" in r.calls[1].turn.prompt
    assert len(out) == 2

    r2 = ScriptedRunner().add("intake questions", too_many).add("intake questions (repair)", too_many)
    with pytest.raises(DriverError):
        await driver(S5Driver).handle(created, intake_view(), r2)


async def test_failed_call_raises():
    r = ScriptedRunner().add("identity", AgentResult(ok=False, session_id="s", error="crash"))
    with pytest.raises(DriverError, match="crash"):
        await driver(S5Driver).handle(ev.IntakeAnswered(**base(unit_id="u-root"), answers=[]), intake_view(), r)


# ------------------------------------------------------------------ child identity
async def test_parent_s5_writes_a_narrowing_child_identity():
    fe = unit("u-fe", parent="u-root", depth=1, title="Frontend")
    root = unit("u-root", kind=UnitKind.VIABLE)
    contract = Contract(id="k-u-fe", unit_id="u-fe", goal="React UI", acceptance=AC, budget=budget(2, 100, 1000))
    widening = Policy(kind=PolicyLayerKind.ORGANISATION, rules=["UI only"], forbidden=[],
                      allowed_connectors=["claude.ai Slack", "claude.ai Gmail"], outbound_requires_approval=False)
    r = ScriptedRunner().add("child identity", widening)
    view = make_view(root, children=[fe], identity=IDENTITY)
    signed = ev.ContractSigned(**base(unit_id="u-fe"), contract=contract)
    (out,) = await driver(S5Driver).handle(signed, view, r)
    assert isinstance(out, ev.ChildIdentityWritten) and out.unit_id == "u-fe" and out.written_by == "u-root"
    assert out.policy.narrows(ROOT_POLICY)
    assert out.policy.allowed_connectors == ["claude.ai Gmail"] and out.policy.forbidden == ["Spend money"]
    assert out.policy.scope == "React UI"
    assert "React UI" in r.calls[0].turn.prompt

    # written only once
    view2 = make_view(root, children=[fe], history=[out])
    assert await driver(S5Driver).handle(signed, view2, ScriptedRunner()) == []


def test_s5_targets_the_parent_for_child_contracts():
    fe = unit("u-fe", parent="u-root", depth=1)
    state = FakeState([unit("u-root"), fe])
    d = driver(S5Driver)
    signed = ev.ContractSigned(**base(unit_id="u-fe"), contract=Contract(id="k", unit_id="u-fe", goal="g",
                                                                        acceptance=AC, budget=budget()))
    assert d.target_unit(signed, state) == "u-root"
    assert d.target_unit(ev.IntakeAnswered(**base(unit_id="u-root"), answers=[]), state) == "u-root"


# ------------------------------------------------------------------ S4 and S3
async def test_s4_records_activities():
    r = ScriptedRunner().add("activities", ANALYSIS.model_copy(update={"affected_unit_ids": ["junk"]}))
    out = await driver(S4IntakeDriver).handle(ev.IdentityProposed(**base(unit_id="u-root"), identity=IDENTITY),
                                              intake_view(), r)
    assert isinstance(out[0], ev.AnalysisRecorded) and out[0].analysis.affected_unit_ids == []
    assert "fair settlements" in r.calls[0].turn.prompt and r.calls[0].role == Role.S4


async def test_first_structure_without_split_keeps_root_as_leaf():
    fs = FirstStructure(root_goal="Write the report", root_acceptance=AC, split=False)
    r = ScriptedRunner().add("first structure", fs)
    (out,) = await driver(S3IntakeDriver).handle(ev.AnalysisRecorded(**base(unit_id="u-root"), analysis=ANALYSIS),
                                                 intake_view(identity=IDENTITY), r)
    assert isinstance(out, ev.DesignProposed) and out.structure is None
    assert out.contract.unit_id == "u-root" and out.contract.goal == "Write the report"
    assert [a.id for a in out.contract.acceptance] == ["a1", *[c.id for c in ROOT_REQUIREMENTS]]
    assert out.contract.budget == budget()
    assert "deliverable.json" in r.calls[0].turn.prompt


def first_structure_split(cost_each: float = 2.0) -> FirstStructure:
    children = [ProposedChild(title="Backend", goal="API", acceptance=AC, budget=budget(cost_each, 100, 1000)),
                ProposedChild(title="Frontend", goal="UI", acceptance=AC, budget=budget(cost_each, 100, 1000))]
    api = InterfaceSpec(id="i-api", name="REST API schema", description="OpenAPI", path="api.json",
                        provider="child:Backend", consumers=["child:Frontend"])
    return FirstStructure(root_goal="A working app", root_acceptance=AC, split=True,
                          structure=SplitProposal(unit_id="?", reason="two specialisms", driver="technology",
                                                  children=children, interfaces=[api]))


async def test_first_structure_with_split_is_normalised():
    r = ScriptedRunner().add("first structure", first_structure_split())
    (out,) = await driver(S3IntakeDriver).handle(ev.AnalysisRecorded(**base(unit_id="u-root"), analysis=ANALYSIS),
                                                 intake_view(identity=IDENTITY), r)
    s = out.structure
    assert s.unit_id == "u-root" and [c.key for c in s.children] == ["backend", "frontend"]
    assert s.interfaces[0].provider == "backend" and s.interfaces[0].consumers == ["frontend"]
    assert s.interfaces[0].path == "units/root/_interfaces/i-api/api.json"
    assert s.children[0].provides == ["i-api"] and s.children[1].consumes == ["i-api"]


async def test_first_structure_over_budget_is_scaled_to_fit_without_a_repair_turn():
    from sutra.vsm.rubric import check_proposal, own_share_problems

    r = ScriptedRunner().add("first structure", first_structure_split(cost_each=50))
    view = intake_view(identity=IDENTITY)
    (out,) = await driver(S3IntakeDriver).handle(ev.AnalysisRecorded(**base(unit_id="u-root"), analysis=ANALYSIS),
                                                 view, r)
    assert r.purposes() == ["first structure"]
    available = view.budget.available
    assert check_proposal(out.structure, available) == [] and own_share_problems(out.structure, available) == []
    assert "budgets" in out.analysis.notes and "scaled to" in out.analysis.notes


async def test_split_flag_without_structure_is_repaired():
    bad = {"root_goal": "g", "root_acceptance": [a.model_dump() for a in AC], "split": True}
    r = ScriptedRunner().add("first structure", bad).add("first structure (repair)", first_structure_split())
    await driver(S3IntakeDriver).handle(ev.AnalysisRecorded(**base(unit_id="u-root"), analysis=ANALYSIS),
                                        intake_view(identity=IDENTITY), r)
    assert "no structure was given" in r.calls[1].turn.prompt


async def test_s3_intake_ignores_non_root_and_running():
    r = ScriptedRunner()
    a = ev.AnalysisRecorded(**base(unit_id="u-root"), analysis=ANALYSIS)
    assert await driver(S3IntakeDriver).handle(a, make_view(ROOT), r) == []
    child = unit("u-be", parent="u-root", depth=1)
    assert await driver(S3IntakeDriver).handle(a, make_view(child, status=ProjectStatus.INTAKE), r) == []
