"""Intake redesign (docs/intake-redesign.md): the user's structure binds S3, and what can't be done as stated is a
warning with quick fixes, never a silent change."""

from __future__ import annotations

from sutra.core.documents import (
    AcceptanceCriterion, ProposedChild, QuickFixKind, SplitProposal, UserStructure, UserUnit,
)
from sutra.core.domain import BudgetBundle
from sutra.vsm import feasibility, render
from sutra.vsm.rubric import titled, user_structure_problems


def _proposal(*titles: str) -> SplitProposal:
    return SplitProposal(unit_id="u-root", reason="r", driver="technology", children=[
        ProposedChild(title=t, goal=t, budget=BudgetBundle(cost_usd=1, turns=50, seconds=600),
                      acceptance=[AcceptanceCriterion(id="c1", description="works")]) for t in titles])


THREE = UserStructure(stated=True, count=3, quote="divide this into three viable systems")
NAMED = UserStructure(stated=True, units=[UserUnit(title="Engine"), UserUnit(title="Editor")])


def test_a_stated_structure_binds_the_first_structure():
    assert user_structure_problems(THREE, True, _proposal("A", "B", "C")) == []
    assert "exactly 3" in user_structure_problems(THREE, True, _proposal("A", "B"))[0]
    assert "exactly 3" in user_structure_problems(THREE, False, None)[0]  # "one leaf can do it" doesn't override
    assert user_structure_problems(NAMED, True, _proposal("Game engine", "Level editor")) == []
    assert "Editor" in user_structure_problems(NAMED, True, _proposal("Engine", "Physics"))[-1]
    one = UserStructure(stated=True, split=False)
    assert user_structure_problems(one, True, _proposal("A", "B")) and user_structure_problems(one, False, None) == []
    assert user_structure_problems(UserStructure(), True, _proposal("A", "B")) == []  # nothing stated


def test_the_structure_renders_for_s3_and_sutra_decides_lifts_it():
    text = render.user_structure(NAMED.model_copy(update={"sub_splits": {"Engine": [UserUnit(title="Rendering"),
                                                                                       UserUnit(title="Simulation")]}}))
    assert "Exactly 2" in text and "- Engine" in text and "Engine must itself split into: Rendering; Simulation" in text
    assert "decide it yourself" in render.user_structure(NAMED, bound=False)
    assert "didn't say" in render.user_structure(None)


def test_infeasible_user_structures_become_warnings_with_quick_fixes():
    total = BudgetBundle(cost_usd=3, turns=200, seconds=3000)
    available = BudgetBundle(cost_usd=2.5, turns=170, seconds=2500)
    w = feasibility.warnings(UserStructure(stated=True, count=1), available=available, total=total, max_depth=3)
    assert [x.code for x in w] == ["too_few_units"] and w[0].fixes[0].units == 2
    w = feasibility.warnings(UserStructure(stated=True, count=5), available=available, total=total, max_depth=3)
    assert [x.code for x in w] == ["budget_per_unit"]
    kinds = [f.kind for f in w[0].fixes]
    assert kinds[0] == QuickFixKind.RAISE_BUDGET and w[0].fixes[0].budget.cost_usd > 3
    assert QuickFixKind.USE_UNITS in kinds and kinds[-1] == QuickFixKind.SUTRA_DECIDES
    deep = NAMED.model_copy(update={"sub_splits": {"Engine": [UserUnit(title="R"), UserUnit(title="S")]}})
    assert "too_deep" in [x.code for x in feasibility.warnings(deep, available=BudgetBundle(cost_usd=50, turns=2000,
                          seconds=9000), total=total, max_depth=1)]
    assert feasibility.warnings(None, available=available, total=total, max_depth=3) == []
    scaled = feasibility.warnings(None, available=available, total=total, max_depth=3,
                                  fixes=["the children's budgets (...) exceeded ..., so each was scaled to 50%"],
                                  requested=BudgetBundle(cost_usd=4, turns=300, seconds=100))
    assert [x.code for x in scaled] == ["scaled"] and scaled[0].fixes[0].kind == QuickFixKind.RAISE_BUDGET


def test_criteria_get_a_short_title():
    c = AcceptanceCriterion(id="c1", description="The page lists at least six dishes, each with a name and a price "
                            "such as $9.50, in a table. More detail follows.")
    (t,) = titled([c])
    assert t.title and len(t.title.split()) <= 12 and t.description == c.description
    assert titled([c.model_copy(update={"title": "Six priced dishes"})])[0].title == "Six priced dishes"


async def test_an_approved_edited_structure_gets_contracts_for_exactly_the_users_units():
    from sutra.core import events as ev
    from sutra.core.documents import StructureEdit, UnitEdit
    from sutra.vsm.decisions import FirstStructure
    from sutra.vsm.drivers.intake import StructureDriver
    from vsm_helpers import FIXED_TS, ScriptedRunner, make_view, unit

    decided = ev.DesignDecided(ts=FIXED_TS, project_id="p1", unit_id="u-root", seq=9, approved=True,
                               structure=StructureEdit(split=True, units=[UnitEdit(title="Engine", goal="Runs it"),
                                                                          UnitEdit(title="Editor")]))
    answer = FirstStructure(root_goal="A game", root_acceptance=[AcceptanceCriterion(id="r1", description="It runs.")],
                            split=True, structure=_proposal("Game engine", "Editor"))
    runner = ScriptedRunner().add("write structure", answer)
    view = make_view(unit("u-root", title="Root"), history=[decided])
    (out,) = await StructureDriver(now=lambda: FIXED_TS).handle(decided, view, runner)
    assert isinstance(out, ev.StructureWritten)
    assert [(c.title, c.goal) for c in out.structure.children] == [("Engine", "Runs it"), ("Editor", "Editor")]
    assert out.contract is not None and out.contract.acceptance[0].title == "It runs."
    assert "- Engine: Runs it" in runner.calls[0].turn.prompt
    # "do it itself", or an approval without an edit: nothing for S3 to write
    plain = decided.model_copy(update={"structure": None})
    assert await StructureDriver(now=lambda: FIXED_TS).handle(plain, view, ScriptedRunner()) == []


def _identity_with_sub_split():
    from sutra.core import events as ev
    from sutra.core.documents import IdentityStatement, Tascoi
    from vsm_helpers import FIXED_TS
    us = UserStructure(stated=True, units=[UserUnit(title="Engine"), UserUnit(title="Editor")],
                       sub_splits={"Engine": [UserUnit(title="Rendering"), UserUnit(title="Simulation")]})
    identity = IdentityStatement(tascoi=Tascoi(transformation="t", actors=[], suppliers=[], customers=[], owners=[],
                                               interveners=[]), statement="s", user_structure=us)
    return ev.IdentityProposed(ts=FIXED_TS, project_id="p1", unit_id="u-root", seq=1, identity=identity)


def test_a_deeper_user_split_is_found_for_its_unit_and_lifted_by_sutra_decides():
    from sutra.core import events as ev
    from sutra.vsm.drivers.intake import user_sub_split
    from vsm_helpers import FIXED_TS
    h = [_identity_with_sub_split()]
    assert [u.title for u in user_sub_split(h, "Game engine")] == ["Rendering", "Simulation"]
    assert user_sub_split(h, "Editor") is None
    lifted = ev.DesignDecided(ts=FIXED_TS, project_id="p1", unit_id="u-root", seq=2, approved=False,
                              sutra_decides=True, edit_notes="Let Sutra decide how to divide the work.")
    assert user_sub_split([*h, lifted], "Engine") is None


async def test_the_parent_approves_the_users_own_sub_split_without_a_model_call():
    from sutra.core import events as ev
    from sutra.core.documents import Verdict
    from sutra.core.domain import UnitKind
    from sutra.vsm.drivers.splits import SplitJudgeDriver
    from vsm_helpers import FIXED_TS, History, ScriptedRunner, make_view, unit
    root = unit("u-root", title="Root", kind=UnitKind.VIABLE)
    engine = unit("u-engine", parent="u-root", depth=1, title="Engine")
    h = History()
    h.events.append(_identity_with_sub_split())
    h.unit(root)
    h.add(ev.BudgetAllocated, "u-root", from_unit_id=None, amount=BudgetBundle(cost_usd=10, turns=600, seconds=7200),
          reserve=BudgetBundle(cost_usd=1, turns=60, seconds=700))
    h.unit(engine)
    h.add(ev.BudgetAllocated, "u-engine", from_unit_id="u-root", amount=BudgetBundle(cost_usd=4, turns=300,
          seconds=3000), reserve=BudgetBundle(cost_usd=0.4, turns=30, seconds=300))
    proposal = _proposal("Rendering", "Simulation").model_copy(update={"unit_id": "u-engine"})
    asked = h.add(ev.SplitProposed, "u-engine", proposal=proposal)
    view = make_view(root, history=h.events, children=[engine])
    (out,) = await SplitJudgeDriver(now=lambda: FIXED_TS).handle(asked, view, ScriptedRunner())
    assert out.verdict.verdict == Verdict.APPROVE and "The user asked for this split" in out.verdict.reason


def test_an_audit_reads_short_first():
    from sutra.core.documents import Contract, CriterionResult
    from sutra.vsm.drivers.audit import headline
    k = Contract(id="k", unit_id="u", goal="g", budget=BudgetBundle(cost_usd=1, turns=1, seconds=1), acceptance=[
        AcceptanceCriterion(id="m1", title="Six priced dishes", description="..."),
        AcceptanceCriterion(id="m2", description="The page links to about.html. It uses a nav bar.")])
    ok = [CriterionResult(criterion_id=i, passed=True, evidence="e") for i in ("m1", "m2")]
    assert headline(k, ok, True, []) == "✓ 2/2"
    bad = [ok[0], CriterionResult(criterion_id="m2", passed=False, evidence="no link")]
    assert headline(k, bad, False, []) == "✗ failed: The page links to about.html."


def test_attached_files_reach_the_receiving_role_and_every_turn():
    from sutra.vsm import attachments
    from vsm_helpers import FIXED_TS
    added = {"type": "attachments_added", "seq": 3, "message_ref": "follow-up:f1", "files": [
        {"path": "inputs/2026-12-18-101500/mockup.png", "name": "mockup.png", "kind": "image"},
        {"path": "inputs/2026-12-18-101500/mockup.annotated.png", "name": "mockup.annotated.png", "kind": "image",
         "annotated_of": "inputs/2026-12-18-101500/mockup.png"},
        {"path": "inputs/2026-12-18-101500/brief.docx", "kind": "office",
         "converted": ["inputs/2026-12-18-101500/brief.md"]}]}
    fs = attachments.for_message([added], ["f1"], 4)
    text = attachments.block(fs, workspace="C:/ws")
    assert text.index("mockup.annotated.png") < text.index("mockup.png ")  # the annotated one first
    assert "Look at this one first" in text and "C:/ws" in text.replace("\\", "/") and "brief.md" in text
    assert attachments.for_message([added], ["f2"], 9, since=3) == []  # another message's files
    assert attachments.block([]) == ""
    from sutra.core.documents import ProposedChild
    from sutra.vsm.rubric import known_inputs
    p = _proposal("A", "B")
    p = p.model_copy(update={"children": [p.children[0].model_copy(update={
        "inputs": ["inputs\\2026-12-18-101500\\brief.md", "made/up.png"]}), p.children[1]]})
    notes: list[str] = []
    kept = known_inputs(p, {"inputs/2026-12-18-101500/brief.md"}, notes)
    assert kept.children[0].inputs == ["inputs/2026-12-18-101500/brief.md"] and "made/up.png" in notes[0]
