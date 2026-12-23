"""Reports, splits and splits below splits end: the same question isn't asked twice, the number of reports has a limit, and
what the user said about the structure stands."""

from __future__ import annotations

import pytest

from sutra.core import events as e
from sutra.core.documents import IdentityStatement, Remedy, Tascoi, UserStructure, UserUnit, Verdict
from sutra.core.domain import UnitKind

from .split_world import ANY, MORE, PACK, PROPOSED, ROOT, STAY, TOO_MUCH, World, child, first_split, limited, one_worker, plan

LEVELS = pytest.mark.parametrize("who", [ROOT, PACK])
YES = {"verdict": "approve", "reason": "fine"}


def world(tmp_path, who: str, **settings) -> World:
    w = World(tmp_path, **settings)
    if who == PACK:
        w.splits_at_once()
    return w


def parts(who: str) -> dict:
    own = ("r1", "r2", "r3") if who == ROOT else ("p1", "p2")
    return plan(child("Memo", own[0]), child("Data", *own[1:]))


# ---------------------------------------------------------------- the same again
@LEVELS
async def test_the_same_limit_with_the_same_facts_is_refused_without_a_call(tmp_path, who):
    w = world(tmp_path, who)
    w.workers[who] = limited(times=2)
    w.say[ROOT, "judge limit"] = {"remedy": "go_on", "reason": "It is less than it seems"}
    await w.start()
    await w.ready()
    assert [(d.remedy, d.decided_by) for d in w.of(e.LimitDecided, who)] == [(Remedy.GO_ON, ROOT), (Remedy.GO_ON, "sutra")]
    assert len(w.turns(ROOT, "judge limit")) == 1


@LEVELS
async def test_a_worker_that_never_stops_reporting_ends_at_the_user(tmp_path, who):
    w = world(tmp_path, who, limit_reports=2)
    w.workers[who] = limited(times=3)
    w.say[ROOT, "judge limit"] = {"remedy": "guide", "reason": "Group them", "guidance": "Group the sources by year"}
    await w.start()
    await w.quiet()
    w.ends_or_asks()
    [ask] = w.s.pending_approvals()
    assert ask.request.unit_id == who and len(w.turns(ROOT, "judge limit")) == 2
    assert w.of(e.LimitDecided, who)[-1].remedy == Remedy.ASK_USER
    await w.answer("continue with my note", "Take the 40 biggest")
    await w.ready()


@LEVELS
async def test_the_same_split_again_is_refused_without_a_call(tmp_path, who):
    w = world(tmp_path, who)

    async def work(t):
        if len(await t.did(e.SplitProposed)) < 2:
            await t.use("propose_split", **parts(who))
            return PROPOSED
    w.workers[who] = work
    w.say |= {(ROOT, "judge split"): YES, (ROOT, "weigh split"): lambda t: STAY if w.of(e.SplitProposed) else None}
    await w.start()
    await w.ready()
    assert [d.verdict.verdict for d in w.of(e.SplitDecided, who)] == [Verdict.REJECT] * 2
    assert len(w.turns(ROOT, "split analysis")) == len(w.turns(ROOT, "judge split")) == len(w.of(e.SplitWeighed, who)) == 1
    assert "was refused before" in w.of(e.SplitDecided, who)[1].verdict.reason and w.s.units[who].kind == UnitKind.LEAF


@LEVELS
async def test_a_limit_whose_split_was_refused_gets_another_remedy(tmp_path, who):
    w = world(tmp_path, who)

    async def work(t):
        if "Call propose_split for this limit" in t.prompt:
            await t.use("propose_split", **parts(who))
            return PROPOSED
        if len(await t.did(e.LimitReported)) < 2:
            await t.use("report_limit", limit=TOO_MUCH, done="x", left="y", tried="")
            return MORE
    w.workers[who] = work

    def judge(t):
        return {"remedy": "guide", "reason": "r", "guidance": "Do it in two halves"} if STAY["reason"] in t.prompt else {
            "remedy": "split", "reason": "too much"}
    w.say |= {(ROOT, "judge limit"): judge, (ROOT, "judge split"): YES,
              (ROOT, "weigh split"): lambda t: STAY if w.of(e.SplitProposed) else None}
    await w.start()
    await w.ready()
    assert [d.remedy for d in w.of(e.LimitDecided, who)] == [Remedy.SPLIT, Remedy.GUIDE]
    assert len(w.of(e.SplitProposed, who)) == len(w.turns(ROOT, "judge split")) == 1


# ---------------------------------------------------------------- one level down, and the end of it
@LEVELS
@pytest.mark.parametrize("reports", [True, False])
async def test_a_chain_of_splits_ends(tmp_path, who, reports):
    """Every worker wants to split, at every level, and every S3 agrees. The same rule decides at each, up to the cap."""
    w = world(tmp_path, who, max_depth=2, budget=200, turns=4000)

    async def work(t):
        if not reports or "Call propose_split for this limit" in t.prompt:
            if await t.did(e.SplitDecided):
                return None
            own = [c.id for c in (await t.did(e.ContractSigned))[-1].contract.acceptance]
            cost = 9 / 3 ** w.s.units[t.unit].depth
            await t.use("propose_split", **plan(child("Alpha", *own, cost=cost), child("Beta", *own, cost=cost)))
            return PROPOSED
        if not await t.did(e.LimitReported):
            await t.use("report_limit", limit=TOO_MUCH, done="", left="all of it", tried="")
            return MORE
    w.workers[ANY] = work
    w.say |= {(ANY, "judge limit"): lambda t: {"remedy": "go_on" if "allows no split" in t.prompt else "split", "reason": "Two jobs"},
              (ANY, "judge split"): YES}
    await w.start()
    await w.ready()
    units = w.s.units.values()
    assert max(u.depth for u in units) == 2 and all((u.kind == UnitKind.LEAF) == (u.depth == 2) for u in units)
    for u in units:
        above = u.parent_id or u.id  # who decides on a unit: the one above it, or itself when there is none
        assert all(d.decided_by == above for d in [*w.of(e.LimitDecided, u.id), *w.of(e.SplitWeighed, u.id)])
        if u.depth < 2 and not (who == PACK and u.id == ROOT):
            assert len(w.of(e.SplitWeighed, u.id)) == 1


# ---------------------------------------------------------------- what the user said about the structure
def said(w: World, **structure) -> None:
    us = UserStructure(stated=True, quote="as I said", **structure)
    w.say[ROOT, "identity"] = IdentityStatement(
        tascoi=Tascoi(transformation="t", actors=["a"], suppliers=["s"], customers=["c"], owners=["o"], interveners=["i"]),
        statement="s", user_structure=us).model_dump(mode="json")


async def test_the_structure_the_user_asked_for_is_not_weighed_away(tmp_path):
    w = World(tmp_path)
    said(w, split=True, count=2, units=[UserUnit(title="Pack"), UserUnit(title="Site")],
         sub_splits={"Pack": [UserUnit(title="Memo"), UserUnit(title="Data")]})
    w.say |= {(ROOT, "activities"): one_worker(), (ROOT, "first structure"): first_split(), (ROOT, "weigh split"): STAY}

    async def work(t):
        if not await t.did(e.SplitProposed):
            await t.use("propose_split", **parts(PACK))
            return PROPOSED
    w.workers[PACK] = work
    await w.start()
    await w.ready()
    assert {"u-pack", "u-site", "u-memo", "u-data"} < set(w.s.units)
    assert not w.of(e.SplitWeighed) and not w.turns(ROOT, "weigh split") and not w.turns(ROOT, "judge split")


async def test_one_unit_stays_one_unit_when_the_user_asked_for_it(tmp_path):
    w = World(tmp_path)
    said(w, split=False)
    w.workers[ROOT] = limited(parts(ROOT))
    w.say[ROOT, "judge limit"] = {"remedy": "split", "reason": "Two jobs"}
    await w.start()
    await w.ready()
    [decided] = w.of(e.SplitDecided)
    assert decided.verdict.verdict == Verdict.REJECT and "asked for one unit" in decided.verdict.reason
    assert set(w.s.units) == {ROOT} and not w.of(e.SplitWeighed) and not w.turns(ROOT, "judge split")
