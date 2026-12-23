"""When even the minimums don't fit: S3 replans once, never hears the
budget, and never changes a structure the user set."""

from __future__ import annotations

import pytest

from sutra.core import events as ev
from sutra.core.documents import ContractDraft, QuickFixKind, UserStructure, UserUnit
from sutra.vsm.decisions import FirstStructure
from sutra.vsm.drivers.intake import S3IntakeDriver

from test_drivers_intake import AC, ANALYSIS, IDENTITY, base, driver, first_structure_split, intake_view
from vsm_helpers import ScriptedRunner, budget, estimate

BIG = first_structure_split()
BIG.structure.own_work = estimate(0.5)
for child in BIG.structure.children:
    child.estimate = estimate(60, 100)  # $30 each at least, of $43.21
VIEW = intake_view(identity=IDENTITY, allocated=budget(43.21, 787, 9180))


async def design(runner, view=VIEW, draft=None) -> ev.DesignProposed:
    seen = ev.AnalysisRecorded(**base(unit_id="u-root"), analysis=ANALYSIS, draft=draft)
    return (await driver(S3IntakeDriver).handle(seen, view, runner))[-1]


def warned(out: ev.DesignProposed):
    [w] = [w for w in out.warnings if w.code == "not_feasible"]
    return w


class Always(ScriptedRunner):
    """Gives the same first structure whatever it is told."""

    def __init__(self, answer: FirstStructure) -> None:
        super().__init__()
        for ending in ("", " (repair)", " (replan)", " (replan) (repair)", " (replan) (replan)"):
            self.add("first structure" + ending, answer)


async def test_a_plan_that_is_not_feasible_goes_back_once_without_the_budget():
    r = Always(BIG)
    out = await design(r)
    assert len(r.calls) == 3 and "isn't feasible" in r.calls[1].turn.prompt
    assert r.calls[1].turn.purpose.endswith("(replan)")  # its cost counts towards the share for replanning
    for number in ("43.21", "787", "60.50", "17."):  # what there is, and what is missing
        assert all(number not in c.system + c.turn.prompt for c in r.calls), number
    assert "no reason to switch between one worker and a split" in r.calls[1].turn.prompt  # the user decides about the money
    assert warned(out) and out.structure.children[0].estimate == estimate(60, 100)  # never cut to fit


async def test_a_structure_the_user_set_goes_to_the_user_as_it_is():
    us = UserStructure(stated=True, units=[UserUnit(title="Backend"), UserUnit(title="Frontend")])
    r = Always(BIG)
    out = await design(r, VIEW.model_copy(update={"identity": IDENTITY.model_copy(update={"user_structure": us})}))
    assert not any("isn't feasible" in c.turn.prompt for c in r.calls)
    assert [c.title for c in out.structure.children] == ["Backend", "Frontend"]
    assert {QuickFixKind.RAISE_BUDGET, QuickFixKind.SUTRA_DECIDES} <= {f.kind for f in warned(out).fixes}


@pytest.mark.parametrize("draft", [ContractDraft(goal="g", acceptance=AC, estimate=estimate(100, 100)), None])
async def test_a_job_for_one_unit_that_is_too_big_is_replanned_once_too(draft):
    alone = FirstStructure(root_goal="g", root_acceptance=AC, split=False, estimate=estimate(100, 100))
    r = Always(alone)
    out = await design(r, draft=draft)
    assert len(r.calls) == (1 if draft else 2)  # S4's draft comes back to S3, which then isn't asked again
    assert out.structure is None and warned(out)
