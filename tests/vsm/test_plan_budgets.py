"""A plan's total, its time as a schedule, and each dimension by itself."""

from __future__ import annotations

import pytest

from sutra.core import allocation
from sutra.core import events as ev
from sutra.core.documents import AcceptanceCriterion, InterfaceSpec, ProposedChild, SplitProposal, Verdict, schedule
from sutra.vsm import feasibility
from sutra.vsm.drivers.followups import part_budgets
from sutra.vsm.drivers.intake import S3IntakeDriver
from sutra.vsm.drivers.splits import SplitJudgeDriver

from test_drivers_intake import ANALYSIS as INTAKE_ANALYSIS, IDENTITY, base as at, driver, first_structure_split, intake_view
from test_drivers_split_leaf_s2 import ANALYSIS, base, d, judging, verdict
from vsm_helpers import ScriptedRunner, budget, estimate as est


def plan(*budgets, waits: dict[int, list[int]] | None = None) -> SplitProposal:
    """Children k0, k1, …; `waits[i]`: the children that wait for child i."""
    return SplitProposal(unit_id="u", reason="two skills", driver="skill", children=[
        ProposedChild(key=f"k{i}", title=f"Unit {i}", goal="g", budget=b,
                      acceptance=[AcceptanceCriterion(id="c1", description="works")]) for i, b in enumerate(budgets)],
        interfaces=[InterfaceSpec(id=f"i{p}", name="n", description="d", path="x.json", provider=f"k{p}",
                                  consumers=[f"k{c}" for c in cs]) for p, cs in (waits or {}).items()])


# ---------------------------------------------------------------- time as a schedule
@pytest.mark.parametrize("seconds,after,places,expected", [
    ([450, 450], {}, None, 450),                        # side by side
    ([100, 200, 300], {1: {0}, 2: {1}}, 4, 600),        # one after another
    ([100, 200, 300, 50], {1: {0}, 2: {0}}, 4, 400),    # mixed: 0, then 1 and 2 together
    ([100] * 6, {}, 4, 200),                            # six workers, four places
    ([100] * 6, {}, None, 100),                         # the longest chain is only a lower bound
    ([100, 100, 100, 300], {3: {2}}, 2, 500 - 100),     # the longest remaining chain goes first
    ([100, 200], {0: {1}, 1: {0}}, 4, 300),             # a cycle ends (check_proposal reports it)
    ([], {}, 4, 0),
])
def test_the_schedule(seconds, after, places, expected):
    assert schedule(seconds, after, places) == expected
    assert schedule(seconds, after, places) >= schedule(seconds, after)


def test_need_uses_the_places():
    p = plan(*[budget(1, 50, 100)] * 6)
    assert p.need() == budget(6, 300, 100) and p.need(4) == budget(6, 300, 200)


def test_a_key_wins_over_another_childs_title():
    p = plan(budget(1, 50, 100), budget(1, 50, 200), budget(1, 50, 400), waits={0: [1]})
    p.children[2] = p.children[2].model_copy(update={"title": "k0"})
    assert p.need().seconds == 400  # not 400 + 200: k0 is the first child


# ---------------------------------------------------------------- the design's warnings
def warn(p, available, total, places=4, **funding):
    return {w.code: w for w in feasibility.warnings(None, seconds_left=available.seconds, total=total, max_depth=3, plan=p,
                                                    places=places, **funding)}


def test_a_plan_that_does_not_fit_in_time_warns_and_offers_only_time():
    w = warn(plan(*[budget(1, 50, 600)] * 6), budget(20, 900, 900), budget(24, 1000, 900))
    assert set(w) == {"time"} and "20 min" in w["time"].text and "15 min" in w["time"].text
    assert w["time"].fixes[0].budget == budget(24, 1000, 1200) and "minutes" in w["time"].fixes[0].label
    assert warn(plan(*[budget(1, 50, 600)] * 4), budget(20, 900, 900), budget(24, 1000, 900)) == {}


@pytest.mark.parametrize("have,code,short,raised", [
    (budget(4, 1000), "underfunded", "money", True),       # $3.25 at least, $6.50 expected
    (budget(100, 90), "underfunded", "turns", False),      # 65 at least, 130 expected
    (budget(2, 1000), "not_feasible", "$1.25 short", True),
])
def test_a_shortage_is_shown_and_its_raise_changes_only_what_is_short(have, code, short, raised):
    p = plan(*[budget()] * 2)
    p.children = [c.model_copy(update={"estimate": est(3, 60)}) for c in p.children]
    funded = allocation.plan([], "u", have, {c.key: c for c in p.children}, est(0.5, 10), fallback=0.15)
    w = warn(p, have, have, funded=funded, have=have)
    assert set(w) == {code} and short in w[code].text
    fix = w[code].fixes[0]
    assert (fix.budget.cost_usd > have.cost_usd, fix.budget.turns > have.turns) == (raised, not raised)
    assert "(expected need)" in fix.label and ("$" in fix.label) == raised


@pytest.mark.parametrize("cost,grant,calls,code", [
    (6, pytest.approx(3.918, abs=0.001), ["first structure"], "underfunded"),
    (15, pytest.approx(7.5 * 10 / 15.25), ["first structure", "first structure (replan)"], "not_feasible"),  # $15 of $10 at least: goes back once
])
async def test_a_design_over_budget_shows_the_grants_and_keeps_the_estimates(cost, grant, calls, code):
    fs = first_structure_split()
    fs.structure.children = [c.model_copy(update={"estimate": est(cost, 100, 1000)}) for c in fs.structure.children]
    fs.structure.own_work = est(0.5, 10)
    r = ScriptedRunner().add("first structure", fs).add("first structure (replan)", fs)
    out = (await driver(S3IntakeDriver).handle(ev.AnalysisRecorded(**at(unit_id="u-root"), analysis=INTAKE_ANALYSIS),
                                               intake_view(identity=IDENTITY), r))[-1]
    assert r.purposes() == [*calls, "weigh split"] and [w.code for w in out.warnings] == [code]
    assert [c.budget.cost_usd for c in out.structure.children] == [u.grant.cost_usd for u in out.plan.units] == [grant, grant]
    assert all(c.estimate.expected.cost_usd == cost for c in out.structure.children) and all(u.reason for u in out.plan.units)


async def test_a_first_structure_over_time_keeps_its_numbers_and_warns_on_the_design():
    r = ScriptedRunner().add("first structure", first_structure_split())  # Frontend waits for Backend: 2000 s
    view = intake_view(identity=IDENTITY).model_copy(update={"seconds_left": 1500})
    (_, out) = await driver(S3IntakeDriver).handle(ev.AnalysisRecorded(**at(unit_id="u-root"), analysis=INTAKE_ANALYSIS),
                                                 view, r)
    assert r.purposes() == ["first structure", "weigh split"]
    assert [c.budget.seconds for c in out.structure.children] == [1000, 1000]
    assert [w.code for w in out.warnings] == ["time"]


# ---------------------------------------------------------------- a split, at two depths
@pytest.mark.parametrize("level", [1, 2])
async def test_a_split_short_only_of_time_is_judged_and_can_be_approved(level):
    view, uid = judging(level)
    view = view.model_copy(update={"seconds_left": 700})
    p = plan(budget(0.7, 50, 600), budget(0.7, 50, 600), waits={0: [1]}).model_copy(update={"unit_id": uid})
    r = ScriptedRunner().add("split analysis", ANALYSIS).add("judge split", verdict())
    out = await d(SplitJudgeDriver).handle(ev.SplitProposed(**base(10, unit_id=uid), proposal=p), view, r)
    for call in r.calls[:2]:
        assert "Budget shortfall: none" in call.turn.prompt and "20 min" in call.turn.prompt and "11 min" in call.turn.prompt
    assert out[-1].verdict.verdict == Verdict.APPROVE


@pytest.mark.parametrize("level", [1, 2])
async def test_side_by_side_children_fit_the_time_at_every_depth(level):
    view, uid = judging(level)
    view = view.model_copy(update={"seconds_left": 700})
    p = plan(budget(0.7, 50, 600), budget(0.7, 50, 600)).model_copy(update={"unit_id": uid})
    r = ScriptedRunner().add("split analysis", ANALYSIS).add("judge split", verdict())
    await d(SplitJudgeDriver).handle(ev.SplitProposed(**base(10, unit_id=uid), proposal=p), view, r)
    assert "until the project's deadline" not in r.calls[1].turn.prompt


# ---------------------------------------------------------------- the other places that weighed time like money
async def test_an_edited_structure_says_what_is_late():
    from sutra.core.documents import StructureEdit, UnitEdit
    from sutra.vsm.drivers.intake import StructureDriver

    decided = ev.DesignDecided(**at(unit_id="u-root"), seq=9, approved=True, structure=StructureEdit(
        split=True, units=[UnitEdit(title="Backend"), UnitEdit(title="Frontend")]))
    r = ScriptedRunner().add("write structure", first_structure_split(cost_each=5))
    view = intake_view(identity=IDENTITY, history=[decided]).model_copy(update={"seconds_left": 1500})
    (out,) = await driver(StructureDriver).handle(decided, view, r)
    assert [c.budget.turns for c in out.structure.children] == [100, 100]
    assert [c.budget.seconds for c in out.structure.children] == [1000, 1000]
    assert "until the project's deadline" in out.contract.notes


def test_the_time_of_a_changed_unit_isnt_shared_out_like_money():
    from sutra.vsm.decisions import ChangePlan, RouteStep
    from sutra.vsm.history import Tree

    plan_ = ChangePlan(routes=[RouteStep(at_unit_id="u", to_existing_child=k, reason="r") for k in ("a", "b")])
    out = part_budgets(plan_, Tree(), [], budget(4, 100, 1000), {})
    assert out == {0: budget(2, 50, 1000), 1: budget(2, 50, 1000)}


def test_an_improve_turn_isnt_stopped_by_the_units_own_seconds():
    from sutra.vsm.drivers.improve import _affordable

    view = intake_view()
    spent = view.budget.model_copy(update={"spent": budget(1, 50, 7200)})
    assert _affordable(view.model_copy(update={"budget": spent}))
    spent = view.budget.model_copy(update={"spent": budget(1, 599, 0)})
    assert not _affordable(view.model_copy(update={"budget": spent}))
