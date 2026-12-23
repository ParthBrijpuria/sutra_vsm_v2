"""Budget requests and a fit that judges the job only. Two depths."""

import pytest

from sutra.core import events as ev
from sutra.core.documents import Fit, Verdict
from sutra.vsm.decisions import BudgetDecision, BudgetGrant
from sutra.vsm.drivers.budget import BudgetRequestDriver
from sutra.vsm.drivers.leaf import LeafDriver
from sutra.vsm.drivers.splits import SplitJudgeDriver
from sutra.vsm.drivers.stall import waiting_on
from sutra.vsm.rubric import budget_in_fit

from test_drivers_split_leaf_s2 import ANALYSIS, API_UNIT, BE, FE, ROOT, base, d, judging, proposal_of, verdict
from vsm_helpers import FakeState, ScriptedRunner, budget, estimate


def asked(uid: str, seq: int = 10) -> ev.BudgetRequested:
    return ev.BudgetRequested(**base(seq, unit_id=uid), request_id="br-1", amount=budget(1, 40, 600),
                              reason="The report needs one more pass over 40 sources")


def test_the_request_goes_to_the_parent_by_parent_link():
    state = FakeState([ROOT, BE, FE, API_UNIT])
    assert BudgetRequestDriver().target_unit(asked("u-be"), state) == "u-root"
    assert BudgetRequestDriver().target_unit(asked("u-api"), state) == "u-be"


@pytest.mark.parametrize("level", [1, 2])
@pytest.mark.parametrize("decision,granted", [
    (BudgetDecision(decision=BudgetGrant.ALL, reason="needed"), budget(1, 40, 600)),
    (BudgetDecision(decision=BudgetGrant.PART, amount=budget(0.5, 20, 300), reason="half will do"), budget(0.5, 20, 300)),
    (BudgetDecision(decision=BudgetGrant.REFUSE, reason="the money goes to the frontend"), None),
])
async def test_the_parents_s3_grants_all_part_or_nothing(level, decision, granted):
    view, uid = judging(level)
    r = ScriptedRunner().add("judge budget request", decision)
    (out,) = await d(BudgetRequestDriver).handle(asked(uid), view, r)
    assert isinstance(out, ev.BudgetRequestDecided) and out.unit_id == uid and out.request_id == "br-1"
    assert out.granted == granted and out.reason == decision.reason and out.decided_by == view.unit.id
    prompt = r.calls[0].turn.prompt
    assert "40 sources" in prompt and "can give together" in prompt and r.calls[0].turn.about_unit_id == uid


@pytest.mark.parametrize("level", [1, 2])
async def test_a_part_bigger_than_asked_is_sent_back(level):
    view, uid = judging(level)
    r = ScriptedRunner().add("judge budget request", BudgetDecision(decision=BudgetGrant.PART, amount=budget(5, 40, 600),
                                                                   reason="r")) \
        .add("judge budget request (repair)", BudgetDecision(decision=BudgetGrant.ALL, reason="r"))
    (out,) = await d(BudgetRequestDriver).handle(asked(uid), view, r)
    assert "grant_part gives less than asked" in r.calls[1].turn.prompt and out.granted == budget(1, 40, 600)


@pytest.mark.parametrize("level", [1, 2])
async def test_a_grant_too_small_to_help_is_sent_back(level):
    view, uid = judging(level)  # it used $0.50 and 20 turns
    request = asked(uid).model_copy(update={"done": "30 sources", "left": "40 sources", "if_refused": "no table",
                                            "least": budget(0.4, 15, 0), "estimate": estimate(3, 100)})
    r = ScriptedRunner().add("judge budget request", BudgetDecision(decision=BudgetGrant.PART, amount=budget(0.3, 20, 0), reason="r")) \
        .add("judge budget request (repair)", BudgetDecision(decision=BudgetGrant.PART, amount=budget(0.5, 20, 0), reason="r"))
    (out,) = await d(BudgetRequestDriver).handle(request, view, r)
    for said in ("Done: 30 sources", "Without it: no table", "Used so far: $0.50, 20 turns. To finish, by its new estimate: $2.50, 80 turns"):
        assert said in r.calls[0].turn.prompt
    assert "$0.40, 15 turns" in r.calls[1].turn.prompt and out.granted.cost_usd == 0.5


async def test_a_request_the_engine_already_answered_is_left_alone():
    view, uid = judging(1)
    view = view.model_copy(update={"history": view.history + [ev.BudgetRequestDecided(
        **base(11, unit_id=uid), request_id="br-1", reason="nobody above can pay", decided_by="sutra")]})
    assert await d(BudgetRequestDriver).handle(asked(uid), view, ScriptedRunner()) == []


@pytest.mark.parametrize("level", [1, 2])
def test_the_worker_waits_and_then_hears_the_decision(level):
    view, uid = judging(level)
    history = view.history + [asked(uid)]
    assert waiting_on(history, uid, 0) == "budget request pending"
    decided = ev.BudgetRequestDecided(**base(11, unit_id=uid), request_id="br-1", granted=budget(1, 40, 600),
                                      reason="needed", decided_by=view.unit.id)
    assert waiting_on(history + [decided], uid, 0) != "budget request pending"
    worker = next(c for c in view.children if c.id == uid)
    wake = d(LeafDriver)._wake(decided, view.model_copy(update={"unit": worker, "history": history + [decided]}))
    assert wake.turn == "budget_decided" and wake.values["decision"].startswith("granted") and wake.values["reason"] == "needed"


# ------------------------------------------------------------------ the fit judges the job only
def test_budget_words_in_a_fit_reason_are_pointed_out():
    for leaning in ["only $2 left", "40 turns is too few", "it needs 90 minutes", "over budget", "1.5 USD"]:
        assert "mentions the budget" in budget_in_fit(leaning)[0]
    for job in ["six countries, three languages", "it turns out to need two skills", "one small page"]:
        assert budget_in_fit(job) == []


@pytest.mark.parametrize("level", [1, 2])
async def test_s4_and_s3_hear_when_a_fit_leans_on_the_budget(level):
    view, uid = judging(level)
    leaning = ANALYSIS.model_copy(update={"fit": Fit(chance=50, reason="only 40 turns left for all of it")})
    fixed = ANALYSIS.model_copy(update={"fit": Fit(chance=50, reason="two skills: law and statistics")})
    p = proposal_of(uid, 1).model_copy(update={"reason": "the budget is too small for one worker"})
    r = ScriptedRunner().add("split analysis", leaning).add("split analysis (repair)", fixed) \
        .add("judge split", verdict(Verdict.REJECT))
    await d(SplitJudgeDriver).handle(ev.SplitProposed(**base(10, unit_id=uid), proposal=p), view, r)
    assert "S4's fit reason mentions the budget" in r.calls[1].turn.prompt
    assert "The worker's split reason mentions the budget" in r.calls[2].turn.prompt
