"""The budget runs out while a limit is decided, or right after a split was found worth it: the user is asked or the project
ends honestly, nothing waits for ever, and no more is spent than there is."""

from __future__ import annotations

import pytest

from sutra.core import events as e
from sutra.core.documents import Verdict
from sutra.core.domain import ProjectStatus, UnitKind
from sutra.orchestrator import signals
from sutra.orchestrator.funding import ADD, DELIVER

from .split_world import PACK, ROOT, World, child, limited, plan

LEVELS = pytest.mark.parametrize("who", [ROOT, PACK])


def world(tmp_path, who: str, cost: float = 0.2) -> World:
    w = World(tmp_path, budget=1)
    if who == PACK:
        w.splits_at_once()
    own = ("r1", "r2", "r3") if who == ROOT else ("p1", "p2")
    w.workers[who] = limited(plan(child("Memo", own[0], cost=cost), child("Data", *own[1:], cost=cost)))
    w.say |= {(ROOT, "judge limit"): {"remedy": "split", "reason": "Two jobs"}, (ROOT, "judge split"): {"verdict": "approve", "reason": "fine"}}
    return w


async def until_over(w: World, choice: str, most: int = 6) -> None:
    """The user gives the same answer to each question about the budget."""
    await w.quiet()
    for _ in range(most):
        w.ends_or_asks()
        if w.s.project.status in (ProjectStatus.READY, ProjectStatus.FAILED):
            return
        [ask] = w.s.pending_approvals()
        await w.answer(choice if choice in ask.request.options else ADD)
        await w.quiet()
    raise AssertionError(w.where())


@LEVELS
@pytest.mark.parametrize("choice", [ADD, DELIVER, signals.STOP])
@pytest.mark.parametrize("spent_by", ["report", "decision"])
async def test_the_budget_ends_while_a_limit_is_decided(tmp_path, who, spent_by, choice):
    w = world(tmp_path, who)
    if spent_by == "report":  # nothing is left for the turn that decides
        w.cost[who, "start work"] = 0.93 if who == ROOT else 0.5
        w.cost["u-site", "start work"] = 0.4
    else:  # it takes more than there is, every time
        w.cost[ROOT, "judge limit"] = 2
    await w.start()
    await w.quiet()
    w.ends_or_asks()
    assert w.s.pending_approvals() and w.s.project.status == ProjectStatus.RUNNING, w.where()
    assert not w.of(e.LimitDecided)  # nobody decided it for want of money
    w.cost.clear()
    await until_over(w, choice)
    if choice == ADD:
        await w.ready()
        assert w.s.units[who].kind == UnitKind.VIABLE and len(w.of(e.LimitDecided)) == 1
    else:
        assert w.s.project.status == ProjectStatus.FAILED and not w.s.calls_in_flight


@LEVELS
@pytest.mark.parametrize("choice", [ADD, signals.GO_ON, signals.ONE_UNIT, signals.STOP])
async def test_the_budget_ends_right_after_a_split_was_approved(tmp_path, who, choice):
    w = world(tmp_path, who, cost=1.5)
    await w.start(approve=False)
    w.cost[ROOT, "weigh split"] = 0.05
    await w.orch.decide_design(True)
    await w.quiet()
    [ask] = w.s.pending_approvals()  # its parts can't be paid, so none was made
    assert ask.request.title == "The budget is too small for the plan", w.where()
    assert "u-memo" not in w.s.units and len(w.of(e.SplitWeighed, who)) == 1
    w.within_budget()
    await w.answer(choice)
    await w.quiet()
    await until_over(w, signals.STOP if choice == signals.STOP else ADD)
    if choice == signals.STOP:
        assert w.s.project.status == ProjectStatus.FAILED
        return
    assert w.s.project.status == ProjectStatus.READY, w.where()
    assert ("u-memo" in w.s.units) == (choice != signals.ONE_UNIT)
    if choice == signals.ONE_UNIT:
        assert w.of(e.SplitDecided, who)[-1].verdict.verdict == Verdict.REJECT and w.s.units[who].kind == UnitKind.LEAF
