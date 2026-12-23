from types import SimpleNamespace

import pytest

from sutra.core import events as ev
from sutra.core.documents import (
    AcceptanceCriterion, Axis, BoardDecision, ComplexityDriver, Conflict, Contract, Fit, IdentityStatement, InterfaceSpec,
    ProposedChild, RubricVerdict, S4Analysis, SplitProposal, Tascoi, UserStructure, Verdict,
)
from sutra.core.domain import ProjectStatus, Role, UnitKind
from sutra.core.settings import Settings
from sutra.vsm.decisions import ConflictResolution, DecisionCheck
from sutra.vsm.drivers.leaf import LeafDriver
from sutra.vsm.drivers.s2 import RESOLUTION_TAG, S2Driver
from sutra.vsm.drivers.splits import SplitJudgeDriver

from vsm_helpers import FIXED_TS, ROOT_POLICY, TOO_MUCH, FakeState, ScriptedRunner, budget, estimate, make_view, unit

AC = [AcceptanceCriterion(id="c1", description="works")]
ROOT = unit("u-root", kind=UnitKind.VIABLE, title="Root")
BE = unit("u-be", parent="u-root", depth=1, title="Backend")
FE = unit("u-fe", parent="u-root", depth=1, title="Frontend")


def base(seq=0, **kw):
    return {"ts": FIXED_TS, "project_id": "p1", "seq": seq, **kw}


def d(cls):
    return cls(now=lambda: FIXED_TS)


def created(u, seq):
    return ev.UnitCreated(**base(seq, unit_id=u.id), parent_id=u.parent_id, depth=u.depth, title=u.title,
                          path=u.path, policy=ROOT_POLICY)


def backend_history():
    return [
        created(BE, 1),
        ev.BudgetAllocated(**base(2, unit_id="u-be"), from_unit_id="u-root", amount=budget(2.5, 150, 1800),
                           reserve=budget(0.375, 22, 270)),
        ev.BudgetConsumed(**base(3, unit_id="u-be"), role=Role.LEAF, amount=budget(0.5, 20, 100)),
        created(FE, 4),
    ]


def be_proposal(cost=0.8) -> SplitProposal:
    children = [ProposedChild(key="api", title="API & storage", goal="REST API", acceptance=AC,
                              budget=budget(cost, 50, 600)),
                ProposedChild(key="settle", title="Settlement", goal="Settlement", acceptance=AC,
                              budget=budget(cost, 50, 600))]
    spec = InterfaceSpec(id="i-settle", name="Settlement module", description="d", path="units/root/u-be/s.py",
                         provider="settle", consumers=["api"])
    return SplitProposal(unit_id="u-be", reason="specialism", driver=ComplexityDriver.TECHNOLOGY, kept=[a.id for a in AC],
                         children=children, interfaces=[spec])


def verdict(v=Verdict.APPROVE, counter=None) -> RubricVerdict:
    return RubricVerdict(verdict=v, reason="clear specialisms", counter=counter)


def split_view(**kw):
    contract = Contract(id="k-u-be", unit_id="u-be", goal="API, storage and settlement", acceptance=AC,
                        budget=budget(2.5, 150, 1800))
    return make_view(ROOT, children=[BE, FE], child_contracts={"u-be": contract}, history=backend_history(), **kw)


ANALYSIS = S4Analysis(activities=[], axes=[Axis(name="skill")], notes="fine", limits=[TOO_MUCH])


# ------------------------------------------------------------------ split judgement
async def test_split_is_analysed_then_judged():
    r = ScriptedRunner().add("split analysis", ANALYSIS).add("judge split", verdict())
    proposed = ev.SplitProposed(**base(10, unit_id="u-be"), proposal=be_proposal(), mid_work=True)
    out = await d(SplitJudgeDriver).handle(proposed, split_view(), r)
    assert [type(e) for e in out] == [ev.AnalysisRecorded, ev.SplitWeighed, ev.SplitDecided]
    assert out[1].limit == TOO_MUCH  # what the split answers, for the screens
    assert out[0].unit_id == "u-root" and out[0].analysis.affected_unit_ids == ["u-be"]
    assert out[1].unit_id == out[2].unit_id == "u-be" and out[2].decided_by == "u-root" and out[2].verdict.verdict == Verdict.APPROVE
    assert [c.role for c in r.calls] == [Role.S4, Role.S3, Role.S3]
    judge = r.calls[1].turn.prompt
    assert "units/root/u-be/_interfaces/i-settle/s.py" in judge  # normalised before judging
    assert "Mid-work split: yes" in judge and "depth 2 (cap 3)" in judge
    assert "$2.00" not in judge and "What it has left" not in judge  # it may write a counter with estimates


async def test_depth_cap_refuses_without_calls():
    r = ScriptedRunner()
    view = split_view(settings=Settings(max_depth=1))
    out = await d(SplitJudgeDriver).handle(ev.SplitProposed(**base(10, unit_id="u-be"), proposal=be_proposal()), view, r)
    assert r.calls == []
    (decided,) = out  # the engine raises the limit_exceeded signal itself
    assert decided.verdict.verdict == Verdict.REJECT and "safety limit" in decided.verdict.reason


async def test_a_split_without_a_limit_is_questioned_and_the_verdict_keeps_the_fit():
    fits = ANALYSIS.model_copy(update={"limits": [], "axes": [Axis(name="skill", evidence="two languages")],
                                       "fit": Fit(chance=90, reason="one small API")})
    r = ScriptedRunner().add("split analysis", fits).add("judge split", verdict()) \
        .add("judge split (repair)", verdict(Verdict.REJECT))
    out = await d(SplitJudgeDriver).handle(ev.SplitProposed(**base(10, unit_id="u-be"), proposal=be_proposal()),
                                           split_view(), r)
    assert "a split needs a limit" in r.calls[2].turn.prompt
    v = out[1].verdict
    assert v.verdict == Verdict.REJECT and v.fit.chance == 90 and v.axis == "skill" and v.scores == []
    assert "Build an expense-sharing web app" in r.calls[1].turn.prompt  # the user's words, for the contracts


async def test_the_root_judges_its_own_split_unless_the_user_asked_for_one_unit():
    root = unit("u-root", title="Root")
    p = be_proposal().model_copy(update={"unit_id": "u-root"})
    asked = ev.SplitProposed(**base(10, unit_id="u-root"), proposal=p)
    assert d(SplitJudgeDriver).target_unit(asked, FakeState([root])) == "u-root"
    history = [created(root, 1), ev.BudgetAllocated(**base(2, unit_id="u-root"), from_unit_id=None,
                                                   amount=budget(), reserve=budget(1.5, 90, 1000))]
    r = ScriptedRunner().add("split analysis", ANALYSIS).add("judge split", verdict())
    out = await d(SplitJudgeDriver).handle(asked, make_view(root, history=history), r)
    assert out[-1].unit_id == out[-1].decided_by == "u-root" and out[-1].verdict.verdict == Verdict.APPROVE

    one = IdentityStatement(tascoi=Tascoi(transformation="t", actors=[], suppliers=[], customers=[], owners=[],
                                          interveners=[]), statement="s", user_structure=UserStructure(stated=True, split=False))
    (out,) = await d(SplitJudgeDriver).handle(asked, make_view(root, history=history, identity=one), ScriptedRunner())
    assert out.verdict.verdict == Verdict.REJECT and "one unit" in out.verdict.reason


async def test_approving_an_unusable_proposal_sends_it_back():
    unusable = be_proposal()
    unusable.children[0].acceptance = []
    r = ScriptedRunner().add("split analysis", ANALYSIS).add("judge split", verdict())
    out = await d(SplitJudgeDriver).handle(ev.SplitProposed(**base(10, unit_id="u-be"), proposal=unusable), split_view(), r)
    v = out[1].verdict
    assert v.verdict == Verdict.REJECT and v.again and "not usable as it stands" in v.reason


@pytest.mark.parametrize("before, usable, end", [(0, True, "again"), (1, True, "again"), (1, False, "again"), (2, True, "approve"),
                                                 (2, False, "reject")])
async def test_a_faulty_plan_goes_back_to_its_unit_at_most_twice_in_a_row(before, usable, end):
    said = verdict(Verdict.REJECT).model_copy(update={"again": True})
    view, plan = split_view(), be_proposal()
    if not usable:
        plan.children[0].acceptance = []
    past = [e for i in range(before) for e in (
        ev.SplitProposed(**base(4 + 2 * i, unit_id="u-be"), proposal=plan),
        ev.SplitDecided(**base(5 + 2 * i, unit_id="u-be"), verdict=said, decided_by="u-root"))]
    view = view.model_copy(update={"history": [*view.history, *past]})
    r = ScriptedRunner().add("split analysis", ANALYSIS).add("judge split", said)
    out = await d(SplitJudgeDriver).handle(ev.SplitProposed(**base(10, unit_id="u-be"), proposal=plan), view, r)
    v = out[-1].verdict  # judged each time, never refused as the same split
    assert ("again" if v.again else v.verdict.value) == end and ("weigh split" in r.purposes()) == (end == "approve")
    assert ("Don't send it back again" in r.calls[1].turn.prompt) == (before == 2)


@pytest.mark.parametrize("again, words", [(True, "call propose_split again"), (False, "as one unit within your contract")])
async def test_the_unit_is_told_to_correct_its_plan_or_go_on_alone(again, words):
    said = verdict(Verdict.REJECT).model_copy(update={"again": again})
    wake = d(LeafDriver)._wake(ev.SplitDecided(**base(11, unit_id="u-be"), verdict=said, decided_by="u-root"),
                               SimpleNamespace(unit=SimpleNamespace(id="u-be")))
    assert wake.turn == "split_decided" and said.reason in wake.values["reason"] and words in wake.values["reason"]


def test_judge_targets_the_proposers_parent():
    state = FakeState([ROOT, BE, FE])
    assert d(SplitJudgeDriver).target_unit(ev.SplitProposed(**base(unit_id="u-be"), proposal=be_proposal()), state) \
        == "u-root"


# ------------------------------------------------------------------ leaf
def frontend_history():
    api = InterfaceSpec(id="i-api", name="REST API schema", description="OpenAPI for expenses",
                        path="units/root/_interfaces/i-api/api.json", provider="u-be", consumers=["u-fe"])
    return [
        created(BE, 1), created(FE, 2),
        ev.InterfaceRegistered(**base(3, unit_id="u-root"), interface=api),
        ev.BoardDecisionPosted(**base(4, unit_id="u-be"), board_of="u-root",
                               decision=BoardDecision(id="b1", text="Amounts are integer paise", posted_by="u-be")),
    ]


def fe_view(history=None, **kw):
    contract = Contract(id="k-u-fe", unit_id="u-fe", goal="React UI for groups", acceptance=AC,
                        budget=budget(2.5, 150, 1800))
    return make_view(FE, contract=contract, history=history or frontend_history(), **kw)


async def test_leaf_start_prompt_never_reveals_siblings():
    r = ScriptedRunner().add("start work", "ok")
    out = await d(LeafDriver).handle(ev.ChildIdentityWritten(**base(5, unit_id="u-fe"), policy=ROOT_POLICY,
                                                             written_by="u-root"), fe_view(), r)
    assert [e.text for e in out] == ["Worker's report: [no report] ok"]  # the turn-ended marker
    call = r.calls[0]
    assert call.role == Role.LEAF and call.turn.json_schema["properties"]["status"]["enum"][0] == "submitted"
    prompt = call.turn.prompt
    assert "React UI for groups" in prompt and "REST API schema" in prompt and "not available yet" in prompt
    assert "Amounts are integer paise" in prompt and "Still waiting for: i-api" in prompt
    for secret in ("u-be", "Backend", "u-root", "posted_by"):
        assert secret not in prompt and secret not in call.system


async def test_leaf_unblocked_rework_and_rejected_split():
    hist = frontend_history() + [ev.InterfacePublished(**base(6, unit_id="u-be"), interface_id="i-api",
                                                       path="units/root/_interfaces/i-api/api.json", valid=True)]
    r = ScriptedRunner().add("inputs available", "ok").add("rework", "ok").add("split rejected", "ok")
    leaf = d(LeafDriver)
    await leaf.handle(ev.UnitUnblocked(**base(7, unit_id="u-fe")), fe_view(hist), r)
    assert "REST API schema at units/root/_interfaces/i-api/api.json" in r.calls[0].turn.prompt
    await leaf.handle(ev.ReworkRouted(**base(8, unit_id="u-root"), from_unit_id="u-root", to_unit_id="u-fe",
                                      reason="Totals are off by one"), fe_view(hist), r)
    assert "Totals are off by one" in r.calls[1].turn.prompt
    await leaf.handle(ev.SplitDecided(**base(9, unit_id="u-fe"), verdict=verdict(Verdict.REJECT), decided_by="u-root"),
                      fe_view(hist), r)
    assert "rejected" in r.calls[2].turn.prompt
    assert await leaf.handle(ev.SplitDecided(**base(9, unit_id="u-fe"), verdict=verdict(), decided_by="u-root"),
                             fe_view(hist), r) == []


async def test_leaf_does_nothing_when_viable_or_not_running():
    r = ScriptedRunner()
    e = ev.UnitUnblocked(**base(7, unit_id="u-fe"))
    assert await d(LeafDriver).handle(e, fe_view(status=ProjectStatus.INTAKE), r) == []
    viable = make_view(FE.model_copy(update={"kind": UnitKind.VIABLE}), history=frontend_history())
    assert await d(LeafDriver).handle(e, viable, r) == []
    assert r.calls == []


async def test_root_leaf_starts_on_its_contract():
    root_leaf = unit("u-root", title="Root")
    contract = Contract(id="k-root", unit_id="u-root", goal="Write the report", acceptance=AC, budget=budget())
    r = ScriptedRunner().add("start work", "ok")
    await d(LeafDriver).handle(ev.ContractSigned(**base(5, unit_id="u-root"), contract=contract),
                               make_view(root_leaf, contract=contract), r)
    assert "Write the report" in r.calls[0].turn.prompt


# ------------------------------------------------------------------ S2 judgement
def board_history():
    return [created(BE, 1), created(FE, 2),
            ev.BoardDecisionPosted(**base(3, unit_id="u-be"), board_of="u-root",
                                   decision=BoardDecision(id="b1", text="Amounts as float rupees", posted_by="u-be"))]


async def test_decision_check_raises_conflict():
    new = ev.BoardDecisionPosted(**base(4, unit_id="u-fe"), board_of="u-root",
                                 decision=BoardDecision(id="b2", text="Amounts are integer paise", posted_by="u-fe"))
    r = ScriptedRunner().add("decision check", DecisionCheck(conflicts=True, conflicting_ids=["b1"],
                                                             description="Float rupees vs integer paise",
                                                             proposed_fix="Use paise everywhere"))
    view = make_view(ROOT, children=[BE, FE], history=[*board_history(), new])
    (raised,) = await d(S2Driver).handle(new, view, r)
    assert raised.detected_by == "auto_check" and raised.unit_id == "u-root"
    assert raised.conflict.unit_ids == ["u-fe", "u-be"]
    assert r.calls[0].role == Role.S2 and "b1: Amounts as float rupees" in r.calls[0].turn.prompt
    assert "u-be" not in r.calls[0].turn.prompt


async def test_decision_check_no_conflict_and_untagged_posts():
    new = ev.BoardDecisionPosted(**base(4, unit_id="u-fe"), board_of="u-root",
                                 decision=BoardDecision(id="b2", text="Use ISO dates", posted_by="u-fe"))
    r = ScriptedRunner().add("decision check", DecisionCheck(conflicts=False))
    view = make_view(ROOT, children=[BE, FE], history=[*board_history(), new])
    assert await d(S2Driver).handle(new, view, r) == []
    note = new.model_copy(update={"decision": new.decision.model_copy(update={"tag": RESOLUTION_TAG})})
    assert await d(S2Driver).handle(note, view, ScriptedRunner()) == []


async def test_conflict_resolved_without_contract_change_posts_resolution():
    cf = Conflict(id="cf1", description="Float rupees vs integer paise", unit_ids=["u-be", "u-fe"])
    raised = ev.ConflictRaised(**base(5, unit_id="u-root"), conflict=cf, detected_by="auto_check")
    view = make_view(ROOT, children=[BE, FE], history=[*board_history(), raised])
    r = ScriptedRunner().add("resolve conflict", ConflictResolution(resolution="Integer paise everywhere",
                                                                    replaces_decision_ids=["b1"]))
    resolved, posted = await d(S2Driver).handle(raised, view, r)
    assert isinstance(resolved, ev.ConflictResolved) and not resolved.escalated_to_s3
    assert posted.decision.tag == RESOLUTION_TAG and posted.board_of == "u-root"


async def test_conflict_needing_contract_change_is_escalated():
    cf = Conflict(id="cf1", description="Interface shape disagreement", unit_ids=["u-be", "u-fe"])
    raised = ev.ConflictRaised(**base(5, unit_id="u-root"), conflict=cf, detected_by="agent")
    view = make_view(ROOT, children=[BE, FE], history=[*board_history(), raised])
    r = ScriptedRunner().add("resolve conflict", ConflictResolution(resolution="Change i-api", needs_contract_change=True))
    (resolved,) = await d(S2Driver).handle(raised, view, r)
    assert resolved.escalated_to_s3


# ------------------------------------------------------------------ S2 code driver
from sutra.vsm.drivers.s2_code import S2CoordinationDriver  # noqa: E402

API = InterfaceSpec(id="i-api", name="REST API schema", description="OpenAPI",
                    path="units/root/_interfaces/i-api/api.json", provider="u-be", consumers=["u-fe"])


def coord_history():
    return [created(BE, 1), created(FE, 2), ev.InterfaceRegistered(**base(3, unit_id="u-root"), interface=API)]


async def test_registration_blocks_consumers():
    h = coord_history()
    out = await d(S2CoordinationDriver).handle(h[-1], make_view(ROOT, children=[BE, FE], history=h), ScriptedRunner())
    assert [(type(e), e.unit_id, e.waiting_for) for e in out] == [(ev.UnitBlocked, "u-fe", ["i-api"])]


async def test_publish_releases_and_a_republish_waits_for_the_providers_audit():
    pub = ev.InterfacePublished(**base(4, unit_id="u-be"), interface_id="i-api", path=API.path, valid=True)
    h = [*coord_history(), pub]
    view = make_view(ROOT, children=[BE, FE], history=h)
    (unblocked,) = await d(S2CoordinationDriver).handle(pub, view, ScriptedRunner())
    assert isinstance(unblocked, ev.UnitUnblocked) and unblocked.unit_id == "u-fe"

    again = pub.model_copy(update={"seq": 5})
    assert await d(S2CoordinationDriver).handle(again, make_view(ROOT, children=[BE, FE], history=[*h, again]),
                                                ScriptedRunner()) == []

    bad = pub.model_copy(update={"seq": 6, "valid": False})
    assert await d(S2CoordinationDriver).handle(bad, view, ScriptedRunner()) == []


async def test_a_submission_publishes_what_the_unit_promised(tmp_path):
    """Real X2: the checking unit waited for a formal publish of files that were already in their place."""
    sub = ev.DeliverableSubmitted(**base(4, unit_id="u-be"), summary="done", paths=[])

    async def submit(*since):
        view = make_view(ROOT, children=[BE, FE], history=[*coord_history(), *since, sub], workspace=str(tmp_path))
        return await d(S2CoordinationDriver).handle(sub, view, ScriptedRunner())

    assert await submit() == []  # nothing in place: nothing to publish
    (tmp_path / API.path).parent.mkdir(parents=True)
    (tmp_path / API.path).write_text("{}")
    (pub,) = await submit()
    assert pub.valid and pub.unit_id == "u-be" and pub.interface_id == "i-api" and pub.digest
    assert await submit(pub) == []  # published as it is
    (tmp_path / API.path).write_text('{"a": 1}')
    assert (await submit(pub))[0].digest != pub.digest  # changed since: published again


async def test_messages_are_routed_by_interface_topic_or_broadcast():
    doc = unit("u-doc", parent="u-root", depth=1)
    h = [*coord_history(), created(doc, 4)]
    view = make_view(ROOT, children=[BE, FE, doc], history=h)
    on_iface = ev.S2MessagePosted(**base(5, unit_id="u-fe"), topic="i-api", text="Need a currency field")
    (routed,) = await d(S2CoordinationDriver).handle(on_iface, view, ScriptedRunner())
    assert routed.delivered_to == ["u-be"] and routed.unit_id == "u-root"
    general = ev.S2MessagePosted(**base(6, unit_id="u-fe"), topic="style", text="Tabs not spaces")
    (routed,) = await d(S2CoordinationDriver).handle(general, view, ScriptedRunner())
    assert routed.delivered_to == ["u-be", "u-doc"]
    named = ev.S2MessagePosted(**base(7, unit_id="u-fe"), topic="publishing failed", text="i-api is in its folder anyway")
    (routed,) = await d(S2CoordinationDriver).handle(named, view, ScriptedRunner())
    assert routed.delivered_to == ["u-be"]  # it is about one interface: nobody else is woken
    state = FakeState([ROOT, BE, FE, doc])
    assert d(S2CoordinationDriver).target_unit(general, state) == "u-root"
    assert d(S2CoordinationDriver).target_unit(routed, state) is None


# ------------------------------------------------------------------ budget for splits (worker-until-split.md)
BE_VIABLE = unit("u-be", parent="u-root", depth=1, title="Backend", kind=UnitKind.VIABLE)
API_UNIT = unit("u-api", parent="u-be", depth=2, title="API")


def judging(level: int):
    """(judge's view, proposer id): Root judges Backend, or Backend (viable, inside Root) judges API. Both proposers
    have 2 USD left; the judge has more to give."""
    if level == 1:
        return split_view(), "u-be"
    history = backend_history() + [
        created(API_UNIT, 5),
        ev.BudgetAllocated(**base(6, unit_id="u-api"), from_unit_id="u-be", amount=budget(2.5, 150, 1800),
                           reserve=budget(0.375, 22, 270)),
        ev.BudgetConsumed(**base(7, unit_id="u-api"), role=Role.LEAF, amount=budget(0.5, 20, 100)),
    ]
    view = make_view(BE_VIABLE, children=[API_UNIT], history=history, allocated=budget(10, 600, 7200),
                     child_contracts={"u-api": Contract(id="k-u-api", unit_id="u-api", goal="API", acceptance=AC,
                                                        budget=budget(2.5, 150, 1800))})
    return view, "u-api"


def proposal_of(uid: str, cost: float) -> SplitProposal:
    return be_proposal(cost=cost).model_copy(update={"unit_id": uid, "interfaces": []})


@pytest.mark.parametrize("level", [1, 2])
@pytest.mark.parametrize("cost,said,calls", [
    (2, "none. What the units above don't need is counted in. Every child gets", ["split analysis", "judge split"]),
    (50, "% more money than there is", ["split analysis", "judge split", "judge split (replan)"]),  # goes back once, then it's the engine's
])
async def test_the_judging_turns_hear_what_the_split_gets(level, cost, said, calls):
    view, uid = judging(level)
    p = proposal_of(uid, 1)
    p.children = [c.model_copy(update={"estimate": estimate(cost)}) for c in p.children]
    r = ScriptedRunner().add("split analysis", ANALYSIS).add("judge split", verdict()).add("judge split (replan)", verdict())
    out = await d(SplitJudgeDriver).handle(ev.SplitProposed(**base(10, unit_id=uid), proposal=p), view, r)
    assert r.purposes() == [*calls, "weigh split"] and all(said in c.turn.prompt for c in r.calls[:2])
    assert out[-1].verdict.verdict == Verdict.APPROVE and out[-1].decided_by == view.unit.id


