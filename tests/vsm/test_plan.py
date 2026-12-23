"""v0.2 planning: the user's words reach every unit and auditor (B1), and a small clear goal needs two planning
calls (I1)."""

from __future__ import annotations

from sutra.core import events as ev
from sutra.core.documents import (
    AcceptanceCriterion, Axis, Contract, ContractDraft, Fit, IntakeQuestion, IntakeQuestions, Remedy, UserStructure,
)
from sutra.core.domain import ProjectStatus, Role, UnitKind
from sutra.vsm.decisions import FirstStructure, IntakeAnalysis, IntakeStart
from sutra.vsm.drivers.audit import AuditDriver
from sutra.vsm.drivers.intake import S3IntakeDriver, S4IntakeDriver, S5Driver
from sutra.vsm.drivers.leaf import LeafDriver
from sutra.vsm.situation import REQUEST_MAX, user_words
from sutra.vsm.structured import schema_of

from test_drivers_audit_control import BE, FE, audit, org
from test_drivers_intake import IDENTITY, first_structure_split
from vsm_helpers import FIXED_TS, ROOT_POLICY, TOO_MUCH, History, ScriptedRunner, budget, estimate, make_view, unit

GOAL = 'Build a booking page. POST /api/slots takes {"day": "2026-01-05", "name": "Asha"}.'
ROOT = unit("u-root", title="Root")
AC = [AcceptanceCriterion(id="a1", title="Books a slot", description="A slot can be booked", check="open the page")]
DRAFT = ContractDraft(goal="A booking page", reader="Asha's customers, who book on a phone", acceptance=AC, estimate=estimate())


def d(cls):
    return cls(now=lambda: FIXED_TS)


def small(chance: int = 92, draft: ContractDraft | None = DRAFT, **kw) -> IntakeAnalysis:
    return IntakeAnalysis(activities=[], axes=[Axis(name="skill", evidence="one page, one language")],
                          fit=Fit(chance=chance, reason="One small page"), draft=draft, **kw)


def answered() -> History:
    h = History()
    h.unit(unit("u-root", kind=UnitKind.VIABLE))
    h.add(ev.IntakeQuestionsAsked, "u-root", questions=IntakeQuestions(
        questions=[IntakeQuestion(question="Who books?", why="tone")]))
    h.add(ev.IntakeAnswered, "u-root", answers=["Patients"], notes="No cookies")
    return h


# ------------------------------------------------------------------ B1
async def test_a_deep_worker_and_its_auditor_get_the_users_words(tmp_path):
    h = answered()
    deep = unit("u-api", parent="u-server", depth=2, title="API", path="units/root/u-server/u-api")
    h.unit(deep)
    contract = Contract(id="k", unit_id="u-api", goal="The slots API", reader="the program behind the page", acceptance=AC,
                        budget=budget(1, 50, 600))
    view = make_view(deep, contract=contract, history=h.events, goal=GOAL, intake_answers=["Patients"],
                     workspace=str(tmp_path))
    r = ScriptedRunner().add("start work", "done")
    await d(LeafDriver).handle(ev.ChildIdentityWritten(ts=FIXED_TS, project_id="p1", unit_id="u-api", policy=ROOT_POLICY,
                                                       written_by="u-server"), view, r)
    submitted = h.add(ev.DeliverableSubmitted, "u-api", summary="done", paths=[])
    r.add("audit", audit("u-api", ids=("a1",)))
    await d(AuditDriver).handle(submitted, view.model_copy(update={"history": h.events}), r)
    work, check = (c.turn.prompt for c in r.calls)
    for prompt in (work, check):
        assert '{"day": "2026-01-05", "name": "Asha"}' in prompt
        assert "Q: Who books?\nA: Patients" in prompt and "No cookies" in prompt
        assert "the program behind the page" in prompt  # who uses the result
        assert prompt.index("The slots API") > prompt.index("own words")  # the contract stands apart


def test_the_users_later_changes_are_part_of_their_words():
    h = answered()
    for i, text in enumerate(("Make it blue", "Add a map")):
        h.add(ev.ChangeRequestQueued, None, change_request_id=f"cr{i}", follow_up_id=f"f{i}", text=text, position=i)
    h.add(ev.ChangeRequestEdited, None, change_request_id="cr0", text="Make it green")
    h.add(ev.ChangeRequestStarted, None, change_request_id="cr0")
    words = user_words(make_view(ROOT, history=h.events, goal=GOAL))
    assert "- Make it green" in words and "blue" not in words and "map" not in words  # that one hasn't started


def test_what_the_user_answered_reaches_the_unit_that_asked_and_who_checks_it_but_not_its_siblings():
    h = org()
    for i, (unit, note) in enumerate((("u-be", "Adults pay 12 euros"), ("u-root", "Print it in blue"), ("u-be", " "))):
        h.add(ev.ApprovalRequested, unit, approval_id=f"ap{i}", kind=ev.ApprovalKind.ESCALATION, title="t", detail="d", options=["go"])
        h.add(ev.ApprovalResolved, None, approval_id=f"ap{i}", approved=True, choice="go", note=note)
    said = {u.id: user_words(make_view(u, history=h.events, goal=GOAL)) for u in (ROOT, BE, FE)}
    assert "- Adults pay 12 euros" in said["u-root"] and "- Adults pay 12 euros" in said["u-be"] and "euros" not in said["u-fe"]
    assert all("- Print it in blue" in x and "\n-  " not in x for x in said.values())


def test_a_very_long_request_is_kept_whole_in_a_file(tmp_path):
    goal = "Start. " + "x" * REQUEST_MAX + " THE END"
    view = make_view(ROOT, goal=goal, workspace=str(tmp_path))
    words = user_words(view)
    assert words.startswith("(The start only") and "Start. " in words and "THE END" not in words and len(words) < REQUEST_MAX
    assert str(tmp_path / "inputs" / "request.md") in words
    assert goal in (tmp_path / "inputs" / "request.md").read_text(encoding="utf-8")
    assert user_words(view, whole=True) == goal  # the planners read all of it


# ------------------------------------------------------------------ I1
async def plan(start: IntakeStart, analysis: IntakeAnalysis, r: ScriptedRunner, identity=None):
    """Root created to design proposed, as the engine would chain it."""
    r.add("intake questions", start).add("activities", analysis)
    view = make_view(ROOT, status=ProjectStatus.INTAKE, goal=GOAL)
    created = ev.UnitCreated(ts=FIXED_TS, project_id="p1", unit_id="u-root", parent_id=None, depth=0, title="Root",
                             path="units/root", policy=ROOT_POLICY)
    asked, proposed = await d(S5Driver).handle(created, view, r)
    view = view.model_copy(update={"identity": proposed.identity})
    (recorded,) = await d(S4IntakeDriver).handle(proposed, view, r)
    (*_, design) = await d(S3IntakeDriver).handle(recorded, view, r)
    return asked, proposed, recorded, design


async def test_a_small_clear_goal_needs_two_planning_calls():
    r = ScriptedRunner()
    asked, proposed, recorded, design = await plan(IntakeStart(questions=[], identity=IDENTITY), small(), r)
    assert [(c.role, c.turn.purpose) for c in r.calls] == [(Role.S5, "intake questions"), (Role.S4, "activities")]
    # the identity, the reasoning and the approval are still there to see
    assert asked.questions.questions == [] and proposed.identity == IDENTITY
    assert recorded.analysis.fit.chance == 92 and design.analysis.axes[0].name == "skill"
    assert design.structure is None and design.contract.goal == "A booking page"
    assert design.contract.reader.startswith("Asha's customers")
    assert [c.id for c in design.contract.acceptance] == ["a1", "root-manifest", "root-usage"]


async def test_s3_writes_the_contract_when_the_draft_is_unsound_or_the_user_wants_a_split():
    bad = DRAFT.model_copy(update={"acceptance": [AcceptanceCriterion(id="a1", description="propose_split is called")]})
    fs = FirstStructure(root_goal="S3's goal", root_acceptance=AC, split=False, estimate=estimate())
    r = ScriptedRunner().add("first structure", fs)
    *_, design = await plan(IntakeStart(questions=[], identity=IDENTITY), small(draft=bad), r)
    assert design.contract.goal == "S3's goal" and GOAL in r.calls[-1].turn.prompt

    two = IDENTITY.model_copy(update={"user_structure": UserStructure(stated=True, count=2)})
    r = ScriptedRunner().add("first structure", first_structure_split())
    *_, design = await plan(IntakeStart(questions=[], identity=two), small(), r)
    assert len(design.structure.children) == 2


async def test_a_limit_calls_for_a_split_and_a_low_fit_does_not():
    *_, recorded, design = await plan(IntakeStart(questions=[], identity=IDENTITY), small(chance=40), r := ScriptedRunner())
    assert len(r.calls) == 2 and design.structure is None and recorded.analysis.fit.chance == 40

    r = ScriptedRunner().add("first structure", first_structure_split())
    *_, recorded, design = await plan(IntakeStart(questions=[], identity=IDENTITY),
                                      small(limits=[TOO_MUCH], remedy=Remedy.SPLIT), r)
    assert recorded.draft is None and r.purposes()[2:] == ["first structure", "weigh split"]
    assert design.structure.limit == TOO_MUCH and design.warnings == []

    # a simpler remedy: one worker, and the user hears what may stop it
    *_, design = await plan(IntakeStart(questions=[], identity=IDENTITY), small(limits=[TOO_MUCH], remedy=Remedy.GUIDE),
                            r := ScriptedRunner())
    assert len(r.calls) == 2 and design.structure is None
    assert [w.code for w in design.warnings] == ["limit"] and TOO_MUCH.evidence in design.warnings[0].text


def test_the_schema_asks_s4_for_what_decides():
    schema = schema_of(IntakeAnalysis)
    assert schema["required"] == ["activities", "axes", "fit", "limits", "remedy", "alone"] and "draft" in schema["properties"]
