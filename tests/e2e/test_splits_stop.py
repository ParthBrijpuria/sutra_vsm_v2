"""The user stops a part of a split that came from a reported limit: the unit that split goes on with what is left or asks,
the result says what is missing, and nothing waits for the part that is gone."""

from __future__ import annotations

import pytest

from sutra.core import events as e
from sutra.core.domain import ProjectStatus
from sutra.vsm.drivers.hold import DELIVER

from .split_world import PACK, ROOT, World, child, limited, passed, plan, until

LEVELS = pytest.mark.parametrize("who", [ROOT, PACK])


def world(tmp_path, who: str) -> World:
    """`who` reports a limit and splits into Memo and Data. Its auditor sees what a stopped part leaves out."""
    w = World(tmp_path)
    if who == PACK:
        w.splits_at_once()
    own = ("r1", "r2", "r3") if who == ROOT else ("p1", "p2")
    w.workers[who] = limited(plan(child("Memo", own[0]), child("Data", *own[1:])))

    async def judge(t):
        does = {"u-memo": own[0], "u-data": own[1]}
        return await passed(but={i: "nothing there" for u, i in does.items() if u in w.s.cancelled_units})(t)
    w.say |= {(ROOT, "judge limit"): {"remedy": "split", "reason": "Two jobs"}, (ROOT, "judge split"): {"verdict": "approve", "reason": "fine"},
              (who, "audit"): judge}
    return w


@LEVELS
@pytest.mark.parametrize("moment", ["working", "checked", "delivered"])
@pytest.mark.parametrize("stopped", [["u-data"], ["u-data", "u-memo"]])
async def test_stopping_parts_ends_with_a_question_or_an_honest_end(tmp_path, who, moment, stopped):
    w = world(tmp_path, who)
    at = {"working": ("u-data", "start work"), "checked": ("u-data", "audit"), "delivered": (who, "audit")}[moment]
    w.hold(*at)
    if moment != "delivered":
        w.hold("u-memo", "start work")
    await w.start()
    await until(lambda: any(key == at for key, _ in w.engine.runner.live))
    for uid in stopped:
        await w.orch.control("cancel", uid)
    for unit, purpose in list(w.holds):
        w.go(unit, purpose)
    await w.quiet()
    w.ends_or_asks()
    assert w.s.project.status == ProjectStatus.RUNNING, w.where()  # never Ready without a word about what is missing
    [ask] = w.s.pending_approvals()
    assert ask.request.unit_id == who and "misses the work you stopped" in ask.request.title
    await w.answer(DELIVER)
    await w.quiet()
    assert w.s.project.status == ProjectStatus.FAILED and not w.s.calls_in_flight
    assert w.orch.errors == []
