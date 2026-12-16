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
