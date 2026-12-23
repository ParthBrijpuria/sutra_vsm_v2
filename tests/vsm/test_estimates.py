"""Estimates: what would go unnoticed if it broke."""

from __future__ import annotations

import pytest

from sutra.core import events as ev
from sutra.core.documents import (
    ContractDraft, ProposedChild, SplitProposal, StructureEdit, UnitEdit, Verdict,
)
from sutra.core.domain import Role
from sutra.mcp.handlers import SutraToolHandlers, ToolContext, ToolError
from sutra.runner.memory_store import InMemoryEventStore
from sutra.vsm.decisions import FirstStructure
from sutra.vsm.drivers.intake import S3IntakeDriver, S4IntakeDriver, StructureDriver
from sutra.vsm.drivers.splits import SplitJudgeDriver
from sutra.vsm.structured import schema_of

from test_drivers_intake import AC, ANALYSIS, IDENTITY, base as at, driver, first_structure_split, intake_view
from test_drivers_split_leaf_s2 import base, d, judging, verdict
from vsm_helpers import FIXED_TS, ScriptedRunner, budget, estimate as est


BAD = est(high=0.8)  # its high is under its expected


def split(*estimates, own=None) -> SplitProposal:
    return SplitProposal(unit_id="u-be", reason="two skills", driver="skill", own_work=own, children=[
        ProposedChild(key=f"k{i}", title=f"Unit {i}", goal="g", acceptance=AC, estimate=e)
        for i, e in enumerate(estimates)])


def analysed(**kw):
    return ev.AnalysisRecorded(**at(unit_id="u-root"), analysis=ANALYSIS, **kw)


# ---------------------------------------------------------------- old logs
def test_an_old_child_keeps_its_budget_and_has_no_estimate():
    old = {"title": "A", "goal": "g", "acceptance": [], "budget": {"cost_usd": 2, "turns": 60, "seconds": 600}}
    plan = SplitProposal(unit_id="u", reason="r", driver="skill", children=[old, old])
    assert plan.children[0].budget == budget(2, 60, 600) and plan.children[0].estimate is None
    assert plan.estimate_problems() == [] and plan.usable() == plan


def test_a_model_is_asked_for_the_estimate_and_never_for_the_budget():
    child = schema_of(SplitProposal)["properties"]["children"]["items"]
    assert "budget" not in child["properties"] and "budget" not in child["required"]
    assert "estimate" in child["required"] and child["properties"]["estimate"]["type"] == "object"
    assert split(est(), est()).children[0].budget == est().expected


def test_the_time_plan_covers_the_joining():
    assert split(est(), est(), own=est(seconds=200)).need().seconds == 500


# ---------------------------------------------------------------- an estimate that can't be used
@pytest.mark.parametrize("bad", [BAD, est(cost=0), est(turns=40, seconds=5)])
async def test_a_bad_estimate_goes_back_once_then_the_plan_goes_on_without_it(bad):
    fs = FirstStructure(root_goal="g", root_acceptance=AC, split=True, structure=split(est(), bad, own=BAD))
    r = ScriptedRunner().add("first structure", fs).add("first structure (repair)", fs)
    (out,) = await driver(S3IntakeDriver).handle(analysed(), intake_view(identity=IDENTITY), r)
    good, wrong = out.structure.children
    assert good.estimate == est() and wrong.estimate is None and out.structure.own_work is None
    assert wrong.budget.cost_usd > 0 and wrong.budget.turns > 0
    assert 'no usable estimate for "Unit 1"' in out.analysis.notes and "own_work" in out.analysis.notes


async def test_a_workers_bad_split_goes_back_once_then_is_proposed_without_it():
    store = InMemoryEventStore()
    tools, ctx = SutraToolHandlers(store, clock=lambda: FIXED_TS), ToolContext("p1", "u-be", Role.LEAF)
    asked = split(est(), BAD).model_dump(mode="json", exclude={"unit_id", "no_own_work"})
    for c in asked["children"]:
        del c["budget"], c["no_estimate"]
    with pytest.raises(ToolError, match="(?s)Unit 1.*minimum <= expected <= high"):
        await tools.call(ctx, "propose_split", asked)
    await tools.call(ctx, "propose_split", asked)
    logged = store.all("p1")[-1].proposal
    assert [c.estimate for c in logged.children] == [est(), None]
    assert "minimum <= expected <= high" in logged.children[1].no_estimate and logged.no_own_work == "none was given"


@pytest.mark.parametrize("level", [1, 2])
async def test_a_counter_says_which_estimate_it_dropped_at_every_depth(level):
    from test_drivers_split_leaf_s2 import ANALYSIS as SEEN

    view, uid = judging(level)
    counter = verdict(Verdict.COUNTER, counter=split(est(0.5), est(0.5, high=0.8)))
    r = ScriptedRunner().add("split analysis", SEEN).add("judge split", counter).add("judge split (repair)", counter)
    proposed = ev.SplitProposed(**base(10, unit_id=uid), proposal=split(est(0.5), est(0.5)))
    out = await d(SplitJudgeDriver).handle(proposed, view, r)
    assert out[1].verdict.counter.children[1].estimate is None and 'for "Unit 1"' in out[1].verdict.reason


# ---------------------------------------------------------------- one unit does it all
@pytest.mark.parametrize("by", [Role.S4, Role.S3])
async def test_a_job_for_one_unit_is_recorded_with_who_estimated_it(by):
    draft = ContractDraft(goal="g", acceptance=AC, estimate=est())
    r = ScriptedRunner().add("first structure", FirstStructure(root_goal="g", root_acceptance=AC, split=False,
                                                               estimate=est()))
    out = await driver(S3IntakeDriver).handle(analysed(draft=draft if by == Role.S4 else None),
                                              intake_view(identity=IDENTITY), r)
    assert [e.type for e in out] == ["estimate_recorded", "design_proposed"]
    assert out[0].estimate == est() and out[0].by_role == by and out[0].unit_id == "u-root"


async def test_a_job_nobody_estimated_goes_back_once_then_says_so():
    fs = FirstStructure(root_goal="g", root_acceptance=AC, split=False)
    r = ScriptedRunner().add("first structure", fs).add("first structure (repair)", fs)
    (out,) = await driver(S3IntakeDriver).handle(analysed(), intake_view(identity=IDENTITY), r)
    assert "none was given" in r.calls[1].turn.prompt and "no usable estimate for the job" in out.analysis.notes


# ---------------------------------------------------------------- a turn that estimates never sees the money
async def test_the_turns_that_estimate_never_see_the_budget():
    view = intake_view(identity=IDENTITY, allocated=budget(43.21, 787, 9180))
    big = first_structure_split(cost_each=60)  # over the budget: nothing may say so either
    big.structure.children[0].estimate = BAD   # so that there is a repair turn to look at
    r = ScriptedRunner().add("activities", ANALYSIS).add("first structure", big).add("first structure (repair)", big)
    r.add("write structure", big).add("write structure (repair)", big)
    await driver(S4IntakeDriver).handle(ev.IdentityProposed(**at(unit_id="u-root"), identity=IDENTITY), view, r)
    design = (await driver(S3IntakeDriver).handle(analysed(), view, r))[-1]
    assert design.contract.budget == budget(43.21, 787, 9180)
    decided = ev.DesignDecided(**at(unit_id="u-root"), seq=9, approved=True, structure=StructureEdit(
        split=True, units=[UnitEdit(title="Backend"), UnitEdit(title="Frontend")]))
    await driver(StructureDriver).handle(decided, view.model_copy(update={"history": [design, decided]}), r)
    assert len(r.calls) == 5
    left = view.budget.available
    for call in r.calls:
        text = call.system + call.turn.prompt
        for number in ("43.21", "787", "9180", "153 min", f"{left.cost_usd:.2f}", str(left.turns), "can carve", "own share"):
            assert number not in text, (call.turn.purpose, number)
        assert "never what there is to spend" in text


# ---------------------------------------------------------------- the log
@pytest.mark.parametrize("parent", ["u-root", "u-a"])
def test_applying_a_split_records_every_estimate_at_every_depth(parent):
    from sutra.orchestrator.splits import split_events
    from sutra.store.projection import ProjectState
    from vsm_helpers import ROOT_POLICY

    state = ProjectState()
    common = {"ts": FIXED_TS, "project_id": "p1"}
    state.apply(ev.ProjectCreated(**common, seq=1, unit_id=None, name="n", goal="g", workspace="w", budget=budget(),
                                  goal_brief=ROOT_POLICY, organisation_policy=ROOT_POLICY))
    for n, (uid, up) in enumerate([("u-root", None), ("u-a", "u-root")]):
        state.apply(ev.UnitCreated(**common, seq=2 + n, unit_id=uid, parent_id=up, depth=n, title=uid, path=uid,
                                   policy=ROOT_POLICY))
    state.apply(ev.EstimateRecorded(**common, seq=4, unit_id=parent, estimate=est(9), by_unit_id="u-root",
                                    by_role=Role.S3, reason="first"))
    for n, (uid, up) in enumerate([("u-root", None), ("u-a", "u-root")]):
        state.apply(ev.BudgetAllocated(**common, seq=5 + n, unit_id=uid, from_unit_id=up, amount=budget(20 - 10 * n),
                                       reserve=budget(0, 0, 0)))
    plan = split(est(1), None, own=est(3)).model_copy(update={"unit_id": parent})
    seen = [e for e in split_events(state, plan, FIXED_TS, (parent, Role.LEAF), fallback=0.15)
            if e.type == "estimate_recorded"]
    assert [(e.unit_id, e.own_work, e.revises, e.estimate.expected.cost_usd) for e in seen] == [
        (parent, True, 4, 3), ("u-k0", False, None, 1)]
    assert {(e.by_unit_id, e.by_role, e.reason) for e in seen} == {(parent, Role.LEAF, "two skills")}
