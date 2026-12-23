"""The process dies while something about a limit, a split or a check is waited for, and is started again from its log: the
work goes on where it was, nothing is decided or made twice, and nothing waits for ever. For a worker with no unit above it,
and for one inside another unit."""

from __future__ import annotations

from collections import Counter

import pytest

from sutra.core import events as e
from sutra.core.domain import UnitKind

from .split_world import MORE, PACK, PROPOSED, ROOT, Call, World, child, limited, plan

LEVELS = pytest.mark.parametrize("who", [ROOT, PACK])


def splitting(tmp_path, who: str) -> World:
    """`who` reports too much work, is told to split, and its plan is approved and worth it."""
    w = World(tmp_path)
    if who == PACK:
        w.splits_at_once()
    own = ("r1", "r2", "r3") if who == ROOT else ("p1", "p2")
    w.workers[who] = limited(plan(child("Memo", own[0]), child("Data", *own[1:])))
    w.say |= {(ROOT, "judge limit"): {"remedy": "split", "reason": "Two jobs"}, (ROOT, "judge split"): {"verdict": "approve", "reason": "fine"}}
    return w


def kind(c: Call) -> tuple[str, str, str]:
    return c.unit, c.purpose, c.about


def split_once(w: World, who: str) -> None:
    [reported], [decided], [proposed], [agreed] = (
        w.of(t, who) for t in (e.LimitReported, e.LimitDecided, e.SplitProposed, e.SplitDecided))
    assert reported.seq < decided.seq < proposed.seq < agreed.seq and decided.decided_by == agreed.decided_by == ROOT
    assert len(w.of(e.SplitWeighed, who)) == 1 and w.s.units[who].kind == UnitKind.VIABLE
    assert w.s.children[who] == ["u-memo", "u-data"]


@LEVELS
@pytest.mark.parametrize("unit, purpose, again", [
    (ROOT, "judge limit", {"judge limit"}),  # the worker waits for the decision on its report
    ("who", "limit decided", {"limit decided"}),  # it was decided, and the worker is about to plan
    (ROOT, "weigh split", {"split analysis", "judge split", "weigh split"}),  # one job, which starts over
    ("u-memo", "start work", {"start work"}),  # the parts are at work
    ("who", "audit", {"audit"}),  # the check of the whole
])
async def test_each_wait_goes_on_after_a_crash(tmp_path, who, unit, purpose, again):
    w, unit = splitting(tmp_path, who), who if unit == "who" else unit
    await w.start(approve=False)
    w.hold(unit, purpose)
    await w.orch.decide_design(True)
    await w.held(unit, purpose)
    before = Counter(map(kind, w.calls))
    await w.restart()
    await w.ready()
    split_once(w, who)
    after = Counter(map(kind, w.calls))
    assert {k: after[k] - n for k, n in before.items() if after[k] > n} == {
        (unit, p, who if unit == ROOT else unit): 1 for p in again}


PARTS, STEP = 6, 3  # every third write, in six tests; STEP = 1 tries them all


@LEVELS
@pytest.mark.parametrize("part", range(PARTS))
async def test_a_crash_after_a_write_changes_nothing_in_the_result(tmp_path, who, part):
    """The process dies right after its nth write, wherever that is in the run, from the approved design to the end."""
    n, died = 15 + part * STEP, True
    while died:
        w = splitting(tmp_path / str(n), who)
        w.writes_left = n
        await w.create()
        if died := not await w.run_on():
            await w.restart()
            assert await w.run_on(), n
        try:
            await w.ready()
            split_once(w, who)
        except AssertionError as problem:
            raise AssertionError(f"killed after write {n}: {problem}") from problem
        finally:
            await w.engine.close()
        n += PARTS * STEP
    assert n > 50


@LEVELS
async def test_a_split_proposed_twice_in_one_turn_is_carried_out_once(tmp_path, who):
    """A turn cut off after its tool call runs again, and the agent does again what it is told."""
    w = splitting(tmp_path, who)
    work = w.workers[who]

    async def twice(t):
        answer = await work(t)
        return await work(t) if answer == PROPOSED else answer
    w.workers[who] = twice
    await w.start()
    await w.ready()
    split_once(w, who)
    assert [tool for unit, tool, why in w.refused if "isn't decided yet" in why] == ["propose_split"]


@LEVELS
@pytest.mark.parametrize("first", ["report_limit", "propose_split", "submit_deliverable"])
async def test_work_is_not_handed_in_while_its_limit_or_split_is_decided(tmp_path, who, first):
    """An agent does both in one turn: only the first counts, so no check ends a project that is about to split."""
    w = splitting(tmp_path, who)
    work, done = w.workers[who], {"summary": "done", "paths": []}

    async def both(t):
        if first == "submit_deliverable":
            if await t.did(e.AuditCompleted):
                return None  # does what the check asks for
            await t.use("submit_deliverable", **done)
            await work(t)  # the report comes too late
            return {"status": "submitted", "note": ""}
        answer = await work(t)
        if answer == (MORE if first == "report_limit" else PROPOSED):
            await t.use("submit_deliverable", **done)
        return answer
    w.workers[who] = both
    await w.start()
    await w.ready()
    refused = {tool for unit, tool, _ in w.refused if unit == who}
    if first == "submit_deliverable":  # handed in: nothing is left to decide
        assert refused == {"report_limit"} and not w.of(e.LimitReported) and not w.of(e.SplitProposed)
    else:
        split_once(w, who)
        assert refused == {"submit_deliverable"}
