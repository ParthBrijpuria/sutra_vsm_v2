"""One rule at every depth: a unit that splits plans its budget like the one above it, and a margin is kept once."""

from __future__ import annotations

import pytest

from sutra.core import documents as d
from sutra.core import events as e
from sutra.core.domain import BudgetBundle

from .fakes import crit
from .test_split_budget import iface, planned


def b(cost: float) -> BudgetBundle:
    """Turns follow the money, 50 for a dollar."""
    return BudgetBundle(cost_usd=cost, turns=round(cost * 50), seconds=60)


def est(expected: float, high: float) -> d.ResourceEstimate:
    return d.ResourceEstimate(minimum=b(expected / 2), expected=b(expected), high=b(high), activities=[],
                              basis=d.EstimateBasis.BREAKDOWN)


def split(uid: str, kids: dict[str, tuple[float, float]], interfaces=()) -> d.SplitProposal:
    """`kids`: expected and high. The unit's own work takes $0.20."""
    return d.SplitProposal(unit_id=uid, reason="r", driver="skill", own_work=est(0.2, 0.2), interfaces=list(interfaces),
                           children=[d.ProposedChild(key=k, title=k, goal="g", acceptance=crit(), estimate=est(*x))
                                     for k, x in kids.items()])


async def approved(orch, proposal: d.SplitProposal) -> None:
    """Split as its judge agreed: its parent, or the unit itself when it has none."""
    uid = proposal.unit_id
    await orch.append(e.SplitProposed(ts=orch.now(), project_id="p-test", unit_id=uid, proposal=proposal))
    await orch.append(e.SplitDecided(ts=orch.now(), project_id="p-test", unit_id=uid, decided_by=orch.state.units[uid].parent_id or uid,
                                     verdict=d.RubricVerdict(verdict=d.Verdict.APPROVE, reason="ok")))
    await orch.idle()


# Each split takes exactly what its unit was expected to need; its largest gap is inside the gap above it
CHAIN = [("u-root", {"k1": (3.2, 5.2), "s1": (1, 1)}), ("u-k1", {"k2": (2, 3.5), "s2": (1, 1)}),
         ("u-k2", {"k3": (1, 2), "s3": (0.8, 0.8)})]


@pytest.mark.parametrize("levels", [1, 2, 3])
async def test_units_that_split_again_do_not_keep_the_same_margin_twice(make_engine, new_project, levels):
    orch = await new_project(make_engine())
    for uid, kids in CHAIN[:levels]:
        await approved(orch, split(uid, kids))
        plan = planned(orch, uid)
        assert set(plan.cases.values()) == {e.Case.EXPECTED}, uid
        assert [u.grant.cost_usd for u in plan.units] == pytest.approx([x for x, _ in kids.values()]), uid
        assert plan.pot.cost_usd == pytest.approx(2 if uid == "u-root" else 0, abs=1e-6), uid
    assert orch.errors == [] and not orch.state.pending_approvals()


async def test_units_that_wait_for_the_same_interface_share_a_margin(make_engine, new_project):
    orch = await new_project(make_engine())
    kids = {"api": (1, 1.2), "web": (1, 1.5), "app": (1, 1.5), "docs": (1, 1.8)}
    await approved(orch, split("u-root", kids, [iface("api", "web", "app")]))
    assert planned(orch, "u-root").pot == b(1).model_copy(update={"seconds": 0})  # web and app together, not docs' 0.8
