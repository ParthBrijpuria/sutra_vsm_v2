"""The design approval of the intake redesign (docs/intake-redesign.md): intake defaults and notes, the user's
edited structure, the budget quick fix and the warnings' quick fixes as decision requests."""

from __future__ import annotations

import pytest

from sutra.core import documents as d
from sutra.core import events as e
from sutra.core.domain import BudgetBundle, ProjectStatus
from sutra.core.settings import Settings
from sutra.orchestrator import EngineError, signals
from sutra.orchestrator.context import unit_view
from sutra.orchestrator.design import NO_PREFERENCE, design_view

from .fakes import proposed


def _design(orch, structure: bool = True, warnings: list[d.DesignWarning] | None = None) -> e.DesignProposed:
    contract = d.Contract(id="k-root", unit_id="u-root", goal="Build it", acceptance=[],
                          budget=orch.state.budgets["u-root"].allocated)
    split = d.SplitProposal(unit_id="u-root", reason="two parts", driver=d.ComplexityDriver.TECHNOLOGY,
                            children=[proposed("A"), proposed("B")]) if structure else None
    return e.DesignProposed(ts=orch.now(), project_id="p-test", unit_id="u-root", contract=contract,
                            analysis=d.S4Analysis(activities=[], drivers=[]), structure=split,
                            warnings=warnings or [])


async def _proposed(make_engine, new_project, **kw):
    orch = await new_project(make_engine())
    await orch.append(_design(orch, **kw))
    await orch.idle()
    return orch


def _decided(orch) -> e.DesignDecided:
    return orch.state.design_decision


async def test_blank_answers_take_the_default_and_notes_reach_the_view(make_engine, new_project):
    orch = await new_project(make_engine())
    await orch.append(e.IntakeQuestionsAsked(ts=orch.now(), project_id="p-test", unit_id="u-root",
                                             questions=d.IntakeQuestions(questions=[
                                                 d.IntakeQuestion(question="Who?", why="w", options=["Me", "Team"],
                                                                  default="Me"),
                                                 d.IntakeQuestion(question="Style?", why="w"),
                                                 d.IntakeQuestion(question="Tests?", why="w", default="Yes")])))
    await orch.idle()
    await orch.answer_intake(["", "Plain"], notes="  Divide it into three viable systems.  ")
    await orch.idle()
    s = orch.state
    assert s.intake_answers == ["Me", "Plain", "Yes"]
    assert s.intake_notes == "Divide it into three viable systems."
    assert unit_view(s, "u-root", Settings()).intake_notes == "Divide it into three viable systems."
    await orch.append(e.IntakeQuestionsAsked(ts=orch.now(), project_id="p-test", unit_id="u-root",
                                             questions=d.IntakeQuestions(questions=[
                                                 d.IntakeQuestion(question="Who?", why="w")])))
    await orch.idle()
    await orch.answer_intake([])
    await orch.idle()
    assert s.intake_answers == [NO_PREFERENCE]


async def test_same_structure_is_applied_as_designed(make_engine, new_project):
    orch = await _proposed(make_engine, new_project)
    same = d.StructureEdit(split=True, units=[d.UnitEdit(title="A", goal="Do A"), d.UnitEdit(title="B", goal="Do B")])
    await orch.decide_design(True, structure=same)
    await orch.idle()
    s = orch.state
    assert _decided(orch).structure is None
    assert s.project.status == ProjectStatus.RUNNING and "u-root" in s.contracts
    assert sorted(u.title for u in s.units.values() if u.parent_id == "u-root") == ["A", "B"]


async def test_do_it_itself_signs_the_root_contract_and_stays_leaf(make_engine, new_project):
    orch = await _proposed(make_engine, new_project)
    await orch.decide_design(True, structure=d.StructureEdit(split=False))
    await orch.idle()
    s = orch.state
    assert _decided(orch).structure == d.StructureEdit(split=False)
    assert s.project.status == ProjectStatus.RUNNING and s.contracts["u-root"].id == "k-root"
    assert s.root.kind.value == "leaf" and [u for u in s.units.values() if u.parent_id] == []


async def test_edited_split_waits_for_root_s3_then_applies_its_contracts(make_engine, new_project):
    orch = await _proposed(make_engine, new_project)
    edit = d.StructureEdit(split=True, units=[d.UnitEdit(title="Engine", goal="Simulate"),
                                              d.UnitEdit(title="Renderer", goal="Draw"),
                                              d.UnitEdit(title="Sound", goal="Play")])
    await orch.decide_design(True, structure=edit)
    await orch.idle()
    s = orch.state
    assert _decided(orch).structure == edit
    assert s.project.status == ProjectStatus.RUNNING
    assert "u-root" not in s.contracts and len(s.units) == 1  # nothing starts before the contracts exist

    written = d.SplitProposal(unit_id="ignored", reason="the user's structure", driver=d.ComplexityDriver.TECHNOLOGY,
                              children=[proposed("Engine"), proposed("Renderer"), proposed("Sound", cost=1.0)])
    root_contract = d.Contract(id="k-root-2", unit_id="u-root", goal="Build the game", acceptance=[],
                               budget=BudgetBundle.zero())
    await orch.append(e.StructureWritten(ts=orch.now(), project_id="p-test", unit_id="u-root", structure=written,
                                         contract=root_contract))
    await orch.idle()
    assert s.contracts["u-root"].id == "k-root-2"
    assert s.contracts["u-root"].budget == s.budgets["u-root"].allocated
    assert sorted(u.title for u in s.units.values() if u.parent_id == "u-root") == ["Engine", "Renderer", "Sound"]
    # a second StructureWritten changes nothing
    await orch.append(e.StructureWritten(ts=orch.now(), project_id="p-test", unit_id="u-root", structure=written))
    await orch.idle()
    assert len(s.units) == 4


async def test_a_split_of_one_unit_is_refused(make_engine, new_project):
    orch = await _proposed(make_engine, new_project)
    with pytest.raises(EngineError, match="at least two"):
        await orch.decide_design(True, structure=d.StructureEdit(split=True, units=[d.UnitEdit(title="Only")]))
    assert orch.state.project.status == ProjectStatus.INTAKE


async def test_raise_the_budget_tops_up_the_root(make_engine, new_project):
    orch = await _proposed(make_engine, new_project, structure=False)
    before = orch.state.budgets["u-root"].allocated
    new_total = before + BudgetBundle(cost_usd=5.0, turns=100, seconds=600)
    await orch.decide_design(True, budget=new_total)
    await orch.idle()
    s = orch.state
    assert s.budgets["u-root"].allocated == new_total and _decided(orch).budget == new_total
    assert s.contracts["u-root"].budget == new_total


async def test_raise_the_budget_on_a_split_is_planned_from_the_estimates_again(make_engine, new_project):
    orch = await new_project(make_engine())  # $10
    design = _design(orch)
    design.structure.children = [proposed(x, 8.0).model_copy(update={"budget": BudgetBundle(cost_usd=4.2, turns=90, seconds=1200)})
                                 for x in ("A", "B")]  # what the design showed: already less than expected
    await orch.append(design)
    await orch.idle()
    await orch.decide_design(True, budget=orch.state.budgets["u-root"].allocated + BudgetBundle(cost_usd=10, turns=0, seconds=0))
    await orch.idle()
    s = orch.state
    assert _decided(orch).structure is None and "u-root" in s.contracts  # no call of S3 is needed
    assert [s.contracts[u].budget.cost_usd for u in ("u-a", "u-b")] == [8, 8]


@pytest.mark.parametrize("go_on", [True, False])
async def test_going_on_with_too_little_is_the_users_own_decision(make_engine, new_project, go_on):
    orch = await new_project(make_engine())
    design = _design(orch)
    design.structure.children = [proposed("A", 30.0), proposed("B", 30.0)]  # $15 each at least, of $10
    [design] = await orch.append(design)
    await orch.idle()
    await orch.decide_design(True, go_on=go_on)
    await orch.idle()
    s = orch.state
    if not go_on:  # approved without knowing it: asked before anything starts
        assert "u-root" not in s.contracts and not s.children.get("u-root")
        [ap] = s.pending_approvals("u-root")
        await orch.resolve_approval(ap.id, approved=True, choice=signals.GO_ON)
        await orch.idle()
    [accepted] = [x for x in s.history if isinstance(x, e.ShortageAccepted)]
    assert (accepted.by, accepted.plan_seq) == ("user", design.seq) and accepted.short_minimum.cost_usd >= 20
    assert "u-root" in s.contracts and s.budgets["u-a"].allocated.cost_usd == pytest.approx(4.25)  # half of what isn't kept
    assert sum(b.allocated.cost_usd for b in s.budgets.values() if b is not s.budgets["u-root"]) <= 10


async def test_let_sutra_decide_is_a_free_redesign(make_engine, new_project):
    orch = await _proposed(make_engine, new_project)
    await orch.decide_design(True, sutra_decides=True)
    await orch.idle()
    dd = _decided(orch)
    assert not dd.approved and dd.sutra_decides and dd.edit_notes
    assert orch.state.project.status == ProjectStatus.INTAKE


async def test_warnings_carry_their_quick_fixes_as_requests(make_engine, new_project):
    raise_to = BudgetBundle(cost_usd=8.0, turns=400, seconds=7200)
    warning = d.DesignWarning(code="budget_per_unit", text="Under $1 per unit", fixes=[
        d.QuickFix(kind=d.QuickFixKind.RAISE_BUDGET, label="Raise the budget to $8", budget=raise_to),
        d.QuickFix(kind=d.QuickFixKind.USE_UNITS, label="Use 2 units", units=2),
        d.QuickFix(kind=d.QuickFixKind.SUTRA_DECIDES, label="Let Sutra decide")])
    orch = await _proposed(make_engine, new_project, warnings=[warning])
    [ap] = orch.state.pending_approvals()
    assert ap.request.detail.endswith("(1 warning)")
    view = design_view(orch.state)
    assert view.approval_id == ap.id and view.structure.split and len(view.structure.units) == 2
    [w] = view.warnings
    raise_, units, free = (a.request for a in w.actions)
    assert raise_.approved and raise_.budget == raise_to
    assert not units.approved and "2 units" in units.edit_notes
    assert not free.approved and free.sutra_decides
