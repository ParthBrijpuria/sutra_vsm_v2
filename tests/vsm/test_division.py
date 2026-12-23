"""When to divide work: a limit, a sound plan, and a look at both ways once the plan exists. The same rule for the first
structure and for a split proposed while working."""

from __future__ import annotations

from itertools import count

import pytest

from sutra.core import events as ev
from sutra.core.domain import BudgetBundle
from sutra.core.documents import (
    AcceptanceCriterion, AuditResult, Contract, Limit, LimitKind, Remedy, S4Analysis, SplitWeighing, UserStructure, UserUnit,
    Verdict,
)
from sutra.orchestrator.splits import split_events
from sutra.store.projection import ProjectState
from sutra.vsm.division import calls_for_split, compare, refused_before, split_problems
from sutra.vsm.drivers.intake import S3IntakeDriver
from sutra.vsm.drivers.splits import SplitJudgeDriver
from sutra.vsm.requirements import joining, settled_text

from test_drivers_intake import ANALYSIS as AT_START, IDENTITY, base as at, driver, first_structure_split, intake_view
from test_drivers_split_leaf_s2 import AC, ANALYSIS, base, be_proposal, d, judging, proposal_of, verdict
from vsm_helpers import FIXED_TS, ROOT_POLICY, TOO_MUCH, History, ScriptedRunner, budget, estimate

STAY = SplitWeighing(divide=False, left="two short pages", reason="The shared format was most of the job")
SETTLED = "Amounts are whole cents; dates are YYYY-MM-DD"


def limit(kind: LimitKind) -> Limit:
    return Limit(kind=kind, evidence="e")


# ---------------------------------------------------------------- what stops one worker
def test_only_a_limit_a_split_can_solve_is_a_reason():
    for kind in LimitKind:
        fine = kind in (LimitKind.TOO_MUCH_WORK, LimitKind.TOO_MUCH_AT_ONCE, LimitKind.TOO_SLOW)
        assert (split_problems([limit(kind).model_copy(update={"evidence": 'they said "by Friday"'})], "I need it by Friday") == []) == fine, kind
    assert "one worker does it" in split_problems([None], "")[0]


@pytest.mark.parametrize("evidence,counts", [
    ('The user wants it "in about a quarter  of an hour."', True), ("“About a quarter of an hour” is too short for one", True),
    ("They don't have long: 'quarter of an hour'", True), ("One worker needs an hour", False), ('They said "by Friday"', False)])
def test_too_slow_counts_only_with_the_users_own_words(evidence, counts):
    slow = Limit(kind=LimitKind.TOO_SLOW, evidence=evidence)
    words = "A guide to Lisbon.\nI need it in about a quarter\nof an hour"
    assert (split_problems([slow], words) == []) == counts
    assert split_problems([limit(LimitKind.TOO_SLOW), Limit(kind=LimitKind.TOO_SLOW, evidence='"a quarter of an hour"')], words) == []


def test_an_old_answer_without_a_remedy_is_one_worker_unless_it_names_a_limit():
    seen = S4Analysis(activities=[])
    assert not calls_for_split(seen) and calls_for_split(seen.model_copy(update={"limits": [TOO_MUCH]}))
    assert not calls_for_split(seen.model_copy(update={"limits": [TOO_MUCH], "remedy": Remedy.GUIDE}))
    assert not calls_for_split(seen.model_copy(update={"limits": [limit(LimitKind.SHORT_BUDGET)], "remedy": Remedy.SPLIT}))


# ---------------------------------------------------------------- the comparison
def test_both_ways_are_counted_from_the_plan():
    p = be_proposal(cost=2)  # two children, one waits for the other, so somebody joins them
    p = p.model_copy(update={"own_work": estimate(0.5, 10, 60)})
    p.children[0].acceptance = [AcceptanceCriterion(id="x", description="d", serves=["c1"])]
    c = compare(p, estimate(2.5, 90, 900), AC, places=4)
    assert c.alone == budget(2.5, 90, 900) and c.divided == budget(4.5, 110, 1260) and c.extra_calls == 5
    assert '"API & storage" alone serves every criterion' in c.facts and '"Settlement" alone' not in c.facts
    assert "is 80% of what one worker needs" in c.facts
    p.interfaces = []
    side_by_side = compare(p, None, AC, places=4)
    assert (side_by_side.alone, side_by_side.divided.seconds, side_by_side.extra_calls) == (None, 660, 4)
    assert compare(p, None, AC, places=1).divided.seconds == 1260 and "One worker: no usable estimate" in side_by_side.facts


def test_a_part_without_an_estimate_is_said_not_counted_as_known():
    p = be_proposal(cost=2)
    p.children[0] = p.children[0].model_copy(update={"estimate": None, "budget": BudgetBundle.zero()})
    facts = compare(p.usable(), estimate(2.5, 90, 900), AC, places=4).facts
    assert "is a guess" in facts and '"API & storage"' in facts and "% of what one worker needs" not in facts


# ---------------------------------------------------------------- weighed: at the start
async def first(answer, identity=IDENTITY, **found):
    fs = first_structure_split()
    fs.structure.settled = SETTLED
    r = ScriptedRunner().add("first structure", fs)
    if answer:
        r.add("weigh split", answer)
    seen = AT_START.model_copy(update={"alone": estimate(3), **found})
    out = await driver(S3IntakeDriver).handle(ev.AnalysisRecorded(**at(unit_id="u-root"), analysis=seen),
                                              intake_view(identity=identity, allocated=budget(43.21, 787, 9180)), r)
    return r, out


async def test_a_first_structure_that_isnt_worth_it_becomes_one_worker_and_keeps_what_was_settled():
    r, out = await first(STAY)
    assert [e.type for e in out] == ["split_weighed", "estimate_recorded", "design_proposed"]
    weighed, estimated, design = out
    assert weighed.unit_id == weighed.decided_by == "u-root"
    assert weighed.weighing.alone == estimate(3).expected and weighed.weighing.divided.cost_usd == 4 and weighed.weighing.extra_calls == 5
    assert design.structure is None and estimated.estimate == estimate(3)
    assert design.contract.goal == "A working app" and SETTLED in design.contract.notes
    assert [w.code for w in design.warnings] == ["limit"]
    asked = r.calls[-1].turn.prompt
    assert SETTLED in asked and TOO_MUCH.evidence in asked and "$3.00" in asked
    assert not any(n in asked for n in ("43.21", "787", "153 min"))  # two needs side by side, never what there is


async def test_a_structure_the_user_stated_is_never_weighed():
    us = UserStructure(stated=True, units=[UserUnit(title="Backend"), UserUnit(title="Frontend")])
    r, out = await first(None, IDENTITY.model_copy(update={"user_structure": us}), limits=[])  # and it needs no limit
    assert r.purposes() == ["first structure"] and [e.type for e in out] == ["design_proposed"]
    assert out[0].structure is not None


@pytest.mark.parametrize("named", [None, LimitKind.SHORT_BUDGET])
async def test_a_first_structure_without_a_limit_becomes_one_worker_without_weighing(named):
    fs = first_structure_split()
    fs.structure = fs.structure.model_copy(update={"settled": SETTLED, "limit": named and limit(named)})
    r = ScriptedRunner().add("first structure", fs).add("first structure (repair)", fs)  # told once, and it stays with it
    seen = AT_START.model_copy(update={"alone": estimate(3), "limits": [limit(LimitKind.LOST_THREAD)]})
    out = await driver(S3IntakeDriver).handle(ev.AnalysisRecorded(**at(unit_id="u-root"), analysis=seen), intake_view(), r)
    assert [e.type for e in out] == ["estimate_recorded", "design_proposed"] and "weigh split" not in r.purposes()
    design = out[-1]
    assert design.structure is None and SETTLED in design.contract.notes and out[0].estimate == estimate(3)
    assert "names nothing that stops one worker" in design.analysis.notes


# ---------------------------------------------------------------- weighed: while working, at two depths
@pytest.mark.parametrize("level", [1, 2])
async def test_a_proposal_that_isnt_worth_it_is_refused_with_what_was_settled(level):
    view, uid = judging(level)
    p = proposal_of(uid, 1).model_copy(update={"settled": SETTLED})
    said = verdict()
    r = ScriptedRunner().add("split analysis", ANALYSIS).add("judge split", said).add("judge split (repair)", said).add("weigh split", STAY)
    out = await d(SplitJudgeDriver).handle(ev.SplitProposed(**base(10, unit_id=uid), proposal=p), view, r)
    assert [e.type for e in out] == ["analysis_recorded", "split_weighed", "split_decided"]
    v = out[-1].verdict
    assert v.verdict == Verdict.REJECT and not v.again and STAY.reason in v.reason and SETTLED in v.reason
    assert out[1].unit_id == uid and r.calls[-1].turn.about_unit_id == uid


@pytest.mark.parametrize("level", [1, 2])
async def test_a_proposal_without_a_limit_is_refused_in_code(level):
    view, uid = judging(level)
    p = proposal_of(uid, 1).model_copy(update={"settled": SETTLED, "limit": limit(LimitKind.WRONG_REQUIREMENT)})
    said = verdict()
    r = (ScriptedRunner().add("split analysis", ANALYSIS.model_copy(update={"limits": []}))
         .add("judge split", said).add("judge split (repair)", said))
    out = await d(SplitJudgeDriver).handle(ev.SplitProposed(**base(10, unit_id=uid), proposal=p), view, r)
    assert [e.type for e in out] == ["analysis_recorded", "split_decided"] and "weigh split" not in r.purposes()
    v = out[-1].verdict
    assert v.verdict == Verdict.REJECT and not v.again
    assert "names nothing that stops one worker" in v.reason and SETTLED in v.reason


# ---------------------------------------------------------------- what the plan settled reaches everyone who works by it
def test_every_part_gets_what_was_settled_at_every_level():
    state, n = ProjectState(), count(1)

    def apply(*events):
        for e in events:
            state.apply(e.model_copy(update={"seq": next(n)}))

    common = {"ts": FIXED_TS, "project_id": "p1"}
    apply(ev.ProjectCreated(**common, name="n", goal="g", workspace="w", budget=budget(), goal_brief=ROOT_POLICY,
                            organisation_policy=ROOT_POLICY),
          ev.UnitCreated(**common, unit_id="u-root", parent_id=None, depth=0, title="Root", path="", policy=ROOT_POLICY),
          ev.BudgetAllocated(**common, unit_id="u-root", from_unit_id=None, amount=budget(90, 900, 9000), reserve=budget(0, 0, 0)))
    unit, told = "u-root", []
    for text in (SETTLED, "", "File names are in English"):  # each time the first part splits again
        told += [text] if text else []
        plan = be_proposal(cost=2).model_copy(update={"unit_id": unit, "settled": text})
        apply(*split_events(state, plan, FIXED_TS, fallback=0.15))
        parts = [state.contracts[k] for k in state.children[unit]]
        assert len(parts) == 2 and all(t in c.notes for c in parts for t in told)
        c = parts[0]
        apply(ev.ContractSigned(**common, unit_id=c.unit_id, contract=c.model_copy(update={"notes": f"{c.notes}\nc1 was reworded"})))
        unit = c.unit_id
        assert "reworded" not in parts[1].notes


@pytest.mark.parametrize("countered", [False, True])
def test_the_unit_that_split_and_its_auditor_see_what_was_settled(countered):
    h, p = History(), be_proposal().model_copy(update={"settled": SETTLED})
    h.add(ev.SplitProposed, "u-be", proposal=be_proposal() if countered else p)
    assert settled_text(h.events, "u-be") == ""  # not decided yet
    h.add(ev.SplitDecided, "u-be", verdict=verdict(Verdict.COUNTER, counter=p) if countered else verdict(), decided_by="u-root")
    assert SETTLED in settled_text(h.events, "u-be") and SETTLED in joining(h.events, "u-be")


# ---------------------------------------------------------------- when it stops
def refused(kind: LimitKind | None = LimitKind.TOO_MUCH_WORK) -> History:
    h = History()
    h.add(ev.SplitProposed, "u-be", proposal=be_proposal().model_copy(update={"limit": kind and limit(kind)}))
    h.add(ev.SplitDecided, "u-be", verdict=verdict(Verdict.REJECT), decided_by="u-root")
    return h


def test_a_refusal_stands_until_something_is_new():
    same, other = limit(LimitKind.TOO_MUCH_WORK), limit(LimitKind.TOO_MUCH_AT_ONCE)
    assert refused_before(refused().events, "u-be", same) and refused_before(refused(None).events, "u-be", None)
    assert not refused_before(refused().events, "u-be", other) and not refused_before(refused().events, "u-fe", same)
    audit = AuditResult(unit_id="u-be", level="unit", passed=False, results=[], summary="s")
    contract = Contract(id="k", unit_id="u-be", goal="g", acceptance=AC, budget=budget())
    for cls, new in ((ev.AuditCompleted, {"result": audit}), (ev.DeliverableSubmitted, {"summary": "s"}),
                     (ev.ContractSigned, {"contract": contract}),
                     (ev.UnitReleased, {"by": "note", "note": "Yes, split it"}),
                     (ev.ApprovalResolved, {"approval_id": "ap-stuck-1", "approved": True, "note": "Yes, split it"}),
                     (ev.BudgetAllocated, {"from_unit_id": "u-root", "amount": budget(), "reserve": budget()}),
                     (ev.LimitDecided, {"report_id": "r", "remedy": Remedy.SPLIT, "reason": "r", "decided_by": "u-root"})):
        h = refused()
        h.add(cls, "u-be", **new)
        assert not refused_before(h.events, "u-be", same), cls
    h = refused()
    h.add(ev.AuditCompleted, "u-be", result=audit, repeated=True)  # not a new check
    h.add(ev.ProgressReported, "u-be", text="still at it")
    assert refused_before(h.events, "u-be", same)
    h = History()  # sent back: the corrected plan is judged
    h.add(ev.SplitProposed, "u-be", proposal=be_proposal().model_copy(update={"limit": same}))
    h.add(ev.SplitDecided, "u-be", decided_by="u-root",
          verdict=verdict(Verdict.REJECT).model_copy(update={"again": True}))
    assert not refused_before(h.events, "u-be", same)


async def test_the_same_proposal_again_costs_no_agent_call():
    view, uid = judging(1)
    p = proposal_of(uid, 1).model_copy(update={"limit": TOO_MUCH})
    n = max(e.seq for e in view.history)
    past = [ev.SplitProposed(**base(n + 1, unit_id=uid), proposal=p),
            ev.SplitDecided(**base(n + 2, unit_id=uid), verdict=verdict(Verdict.REJECT), decided_by="u-root")]
    again = ev.SplitProposed(**base(n + 3, unit_id=uid), proposal=p)
    r = ScriptedRunner()
    (out,) = await d(SplitJudgeDriver).handle(again, view.model_copy(update={"history": [*view.history, *past, again]}), r)
    assert r.calls == [] and out.verdict.verdict == Verdict.REJECT and "nothing is new" in out.verdict.reason
