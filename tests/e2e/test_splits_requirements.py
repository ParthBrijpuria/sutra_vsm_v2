"""What the user asked for stays whole: a contract that contradicts itself is settled and the work goes on, no requirement
loses its owner through splits inside splits, and the check of the whole judges the user's own words."""

from __future__ import annotations

import pytest

from sutra.core import events as e
from sutra.core.documents import Remedy, StructureEdit, Verdict
from sutra.core.domain import Role, UnitKind
from sutra.vsm.requirements import ALWAYS_KEPT, trace

from .split_world import (
    MORE, PACK, PROPOSED, ROOT, SETTLED, SITE, STAY, WORDS, World, child, first_split, limited, passed, plan, until,
)

CLASH = {"kind": "wrong_requirement", "evidence": "p1 wants gross, p2 wants net", "threatens": ["p2"]}


def owned(w: World) -> None:
    """At every moment, each criterion of each unit has one unit that answers for it: the unit itself, or one of its own."""
    log = w.s.history
    for n in [i for i, x in enumerate(log, 1) if isinstance(x, (e.ContractSigned, e.SplitDecided, e.UnitCreated))]:
        seen = log[:n]
        now = {x.contract.unit_id: x.contract for x in seen if isinstance(x, e.ContractSigned)}
        parent = {x.unit_id: x.parent_id for x in seen if isinstance(x, e.UnitCreated)}
        for uid, contract in now.items():
            found = trace(seen, uid)
            assert [r.criterion.id for r in found] == [c.id for c in contract.acceptance]
            assert all(r.owner == uid or parent[r.owner] == uid for r in found)


def root_words(w: World) -> None:
    """The root's own check, the last one, judged every criterion in the user's words."""
    prompt = w.turns(ROOT, "audit")[-1].prompt
    assert all(text in prompt for text in WORDS.values())
    last = w.of(e.AuditCompleted, ROOT)[-1].result
    assert last.passed and {r.criterion_id for r in last.results} == set(WORDS) | ALWAYS_KEPT


# ---------------------------------------------------------------- a contract that contradicts itself
async def test_a_contradiction_is_settled_in_the_contract_and_the_work_goes_on(tmp_path):
    w = World(tmp_path)
    w.splits_at_once()
    w.workers[PACK] = limited(limit=CLASH)
    w.say |= {(ROOT, "judge limit"): {"remedy": "review_contract", "reason": "They contradict each other"},
              (ROOT, "contract review"): {"decision": "revise", "criterion_id": "p2", "reason": "Gross was asked for",
                                          "revised_criterion": {"id": "p2", "description": "The totals are gross, as in p1"}}}
    await w.start()
    await w.ready()
    [review] = w.of(e.ContractReviewed)
    assert (review.unit_id, review.decision) == (PACK, "revise") and len(w.turns(ROOT, "judge limit")) == 1
    assert CLASH["evidence"] in w.turns(ROOT, "contract review")[0].prompt
    after = w.turns(PACK, "rework")
    assert len(after) == 1 and "The totals are gross, as in p1" in after[0].prompt + w.turns(PACK, "audit")[-1].prompt
    assert w.s.contracts[PACK].acceptance[1].serves == ["r3"]  # the same requirement above it
    assert not w.of(e.ApprovalRequested)[1:]  # after the design nobody was asked
    owned(w)
    root_words(w)


@pytest.mark.parametrize("crash", [False, True])
async def test_the_user_settles_a_contradiction_and_the_work_goes_on(tmp_path, crash):
    w = World(tmp_path)
    w.splits_at_once()
    w.workers[PACK] = limited(limit=CLASH)
    w.say[ROOT, "judge limit"] = {"remedy": "ask_user", "reason": "Only the user knows", "guidance": "Gross or net?"}
    await w.start()
    await w.quiet()
    [ask] = w.s.pending_approvals()
    assert ask.request.unit_id == PACK and "Gross or net?" in ask.request.detail and CLASH["evidence"] in ask.request.detail
    assert not w.turns(PACK, "continue work")  # it waits
    if crash:
        await w.restart()
        await w.quiet()
        assert [a.id for a in w.s.pending_approvals()] == [ask.id]
    await w.answer("continue with my note", "Gross, always")
    await w.ready()
    [told] = w.turns(PACK, "human guidance")
    assert "Gross, always" in told.prompt and len(w.turns(ROOT, "judge limit")) == 1


# ---------------------------------------------------------------- requirements through splits
def two_levels(tmp_path, **settings) -> World:
    """Root splits into Pack and Site at the start; Pack reports a limit and splits into Memo and Data."""
    w = World(tmp_path, **settings)
    w.splits_at_once()
    w.workers[PACK] = limited(plan(child("Memo", "p1"), child("Data", "p1"), kept=("p2",)))
    w.say |= {(ROOT, "judge limit"): {"remedy": "split", "reason": "Two jobs"}, (ROOT, "judge split"): {"verdict": "approve", "reason": "fine"},
              **{(u, "audit"): passed() for u in (ROOT, PACK, SITE, "u-memo", "u-data")}}
    return w


@pytest.mark.parametrize("mode", ["full", "focused"])
async def test_every_requirement_has_an_owner_through_two_splits_and_the_whole_is_checked_in_the_users_words(tmp_path, mode):
    w = two_levels(tmp_path, parent_check=mode)
    if mode == "focused":  # it still opens one criterion of each part itself
        w.say[ROOT, "audit"] = passed()
    await w.start()
    await w.ready()
    owned(w)
    root_words(w)
    assert {r.criterion.id: r.owner for r in trace(w.s.history, ROOT)} == {
        "r1": PACK, "r2": SITE, "r3": PACK, **dict.fromkeys(ALWAYS_KEPT, ROOT)}
    assert {r.criterion.id: r.owner for r in trace(w.s.history, PACK)} == {"p1": PACK, "p2": PACK}  # shared, and kept
    for uid in ("u-memo", "u-data"):  # two levels down the user's words still reach who works and who judges
        assert WORDS["r1"] in w.turns(uid, "start work")[0].prompt and WORDS["r1"] in w.turns(uid, "audit")[0].prompt
    prompt = w.turns(ROOT, "audit")[-1].prompt
    assert "never a verdict" in prompt and ("focused check" in prompt) == (mode == "focused")


async def test_parts_that_pass_do_not_make_the_whole_pass(tmp_path):
    w = two_levels(tmp_path)

    async def judge(t):
        first = not await t.did(e.AuditCompleted)
        return await passed(but={"r3": "the totals are net"} if first else None)(t)
    w.say[ROOT, "audit"] = judge
    w.say[ROOT, "route rework"] = {"fix_here": False, "assignments": [{"unit_id": SITE, "reason": "Show gross totals"}]}
    await w.start()
    await w.ready()
    assert [a.result.passed for a in w.of(e.AuditCompleted, ROOT)] == [False, True]
    assert all(a.result.passed for a in w.of(e.AuditCompleted) if a.unit_id != ROOT)
    assert "Show gross totals" in w.turns(SITE, "rework")[0].prompt


@pytest.mark.parametrize("who, decided_by", [("u-memo", PACK), (SITE, ROOT)])
async def test_a_fault_in_the_plan_goes_from_the_auditor_to_whoever_decided_it(tmp_path, who, decided_by):
    w, fault = two_levels(tmp_path), "It was agreed to show net amounts; the user asked for gross"
    own = "m1" if who == "u-memo" else "s1"

    async def judge(t):
        first = not await t.did(e.AuditCompleted)
        return await (passed(but={own: "net amounts"}, plan_fault=fault) if first else passed())(t)
    w.say[who, "audit"] = judge
    w.say[decided_by, "contract review"] = {"decision": "revise", "criterion_id": own, "reason": "Gross was asked for", "revised_criterion": {
        "id": own, "description": "It shows gross amounts"}}
    await w.start()
    await w.ready()
    [asked] = w.of(e.ContractReviewRequested)
    assert (asked.unit_id, asked.parent_unit_id, asked.criterion_id) == (who, decided_by, own)
    [heard] = w.turns(decided_by, "contract review")
    assert fault in heard.prompt and "It shows gross amounts" in w.turns(who, "audit")[-1].prompt
    owned(w)


async def test_a_fault_in_the_plan_of_a_unit_that_split_goes_to_its_own_s3(tmp_path):
    w, fault = two_levels(tmp_path), "The parts agreed on net amounts"

    async def judge(t):
        first = not await t.did(e.AuditCompleted)
        return await (passed(but={"p2": "net"}, plan_fault=fault) if first else passed())(t)
    w.say[PACK, "audit"] = judge
    w.say[PACK, "route rework"] = {"fix_here": False, "agreed": "Gross amounts", "assignments": [
        {"unit_id": u, "reason": "Show gross"} for u in ("u-memo", "u-data")]}
    await w.start()
    await w.ready()
    [heard] = w.turns(PACK, "route rework")
    assert fault in heard.prompt and not w.turns(ROOT, "route rework")
    assert all("Gross amounts" in w.turns(u, "rework")[0].prompt for u in ("u-memo", "u-data"))
    for unit, purpose in (("u-memo", "audit"), ("u-data", "audit"), (PACK, "integrate"), (PACK, "audit")):  # not only the rework
        assert w.turns(unit, purpose)[-1].prompt.index("Gross amounts") > w.turns(unit, purpose)[-1].prompt.index(SETTLED), (unit, purpose)


# ---------------------------------------------------------------- a plan that isn't worth it
async def test_a_first_plan_not_worth_it_leaves_one_worker_with_all_of_it(tmp_path):
    w = World(tmp_path)
    w.splits_at_once()
    w.say[ROOT, "weigh split"] = STAY
    await w.start()
    await w.ready()
    assert set(w.s.units) == {ROOT} and w.s.root.kind == UnitKind.LEAF and not w.s.design.structure
    assert SETTLED in w.turns(ROOT, "start work")[0].prompt
    assert {r.criterion.id: r.owner for r in trace(w.s.history, ROOT)} == dict.fromkeys([*WORDS, *ALWAYS_KEPT], ROOT)
    root_words(w)


@pytest.mark.parametrize("who", [ROOT, PACK])
async def test_a_plan_while_working_not_worth_it_leaves_one_worker_with_all_of_it(tmp_path, who):
    w = World(tmp_path)
    if who == PACK:
        w.splits_at_once()
    own = ("r1", "r2", "r3") if who == ROOT else ("p1", "p2")
    w.workers[who] = limited(plan(child("Memo", own[0]), child("Data", *own[1:])))

    def weigh(t):
        return STAY if "400 sources" in t.prompt and w.of(e.LimitReported) else None
    w.say |= {(ROOT, "judge limit"): {"remedy": "split", "reason": "Two jobs"}, (ROOT, "judge split"): {"verdict": "approve", "reason": "fine"},
              (ROOT, "weigh split"): weigh}
    before = None
    await w.start()
    await w.ready()
    [decided], [verdict] = w.of(e.LimitDecided, who), w.of(e.SplitDecided, who)
    assert decided.remedy == Remedy.SPLIT and verdict.verdict.verdict == Verdict.REJECT
    [told] = w.turns(who, "split rejected")
    assert SETTLED in told.prompt and STAY["reason"] in told.prompt
    assert w.s.units[who].kind == UnitKind.LEAF and "u-memo" not in w.s.units
    assert {r.owner for r in trace(w.s.history, who)} == {who}
    owned(w)
    root_words(w)


async def test_one_worker_chosen_by_the_user_keeps_what_the_plan_settled(tmp_path):
    w = World(tmp_path)
    w.splits_at_once()
    await w.start(approve=False)
    await w.orch.decide_design(True, structure=StructureEdit(split=False))
    await w.ready()
    assert set(w.s.units) == {ROOT} and SETTLED in w.turns(ROOT, "start work")[0].prompt


async def test_a_unit_added_by_a_change_has_what_its_siblings_have(tmp_path):
    w = World(tmp_path, budget=20)
    w.splits_at_once()
    w.say[ROOT, "route change"] = {"routes": [{"at_unit_id": ROOT, "new_child": child("Extra", "r2"), "reason": "Add an extra page"}]}
    await w.start()
    await w.ready()
    await w.orch.follow_up("Add an extra page")
    await w.quiet()
    for ask in w.s.pending_approvals():
        await w.orch.resolve_approval(ask.id, approved=True, choice=ask.request.options[0] if ask.request.options else "")
    await until(lambda: "u-extra" in w.s.contracts)
    assert SETTLED in w.s.contracts["u-extra"].notes and SETTLED in w.turns(ROOT, "route change")[0].prompt


async def test_a_fresh_worker_hears_what_the_refused_split_settled(tmp_path):
    w = World(tmp_path)

    async def work(t):
        if not await t.did(e.SplitProposed):
            await t.use("propose_split", **plan(child("Memo", "r1"), child("Data", "r2", "r3")))
            return PROPOSED
        if not await t.did(e.LimitReported):
            await t.use("report_limit", limit={"kind": "lost_thread", "evidence": "x"}, done="x", left="y", tried="")
            return MORE
    w.workers[ROOT] = work
    w.say |= {(ROOT, "judge split"): {"verdict": "approve", "reason": "fine"}, (ROOT, "weigh split"): STAY,
              (ROOT, "judge limit"): {"remedy": "fresh_worker", "reason": "x", "guidance": "start over"}}
    await w.start()
    await w.ready()
    assert SETTLED in w.turns(ROOT, "fresh worker")[0].prompt
