"""A scripted project end to end on fake drivers and a fake runner: intake, design approval,
split, leaf work, audits, Final, Ready, a question and a change request."""

from __future__ import annotations

from sutra.core.documents import FollowUpKind
from sutra.core.domain import BudgetBundle, ProjectStatus, UnitKind, UnitState
from sutra.store.projection import ChangeRequestStatus

from .conftest import BUDGET
from .fakes import mini_vsm


def types(orch):
    return [ev.type for unit in orch.state.recent.values() for ev in unit]


async def test_project_creation_events(make_engine, new_project):
    engine = make_engine()
    orch = await new_project(engine)
    await orch.idle()
    s = orch.state
    assert s.project.status == ProjectStatus.INTAKE
    assert s.project.root_unit_id == "u-root" and s.root.depth == 0
    b = s.budgets["u-root"]
    assert b.allocated == BUDGET and b.reserve == BUDGET.scaled(0.15)
    assert s.policies["u-root"].narrows(s.goal_brief) and s.policies["u-root"].narrows(s.organisation_policy)


async def test_scripted_project_end_to_end(make_engine, new_project, runner, workspace):
    engine = make_engine(mini_vsm())
    orch = await new_project(engine)
    await orch.idle()
    s = orch.state
    assert s.intake_questions is not None
    await orch.answer_intake(["Students"])
    await orch.idle()
    assert s.identity is not None and s.design is not None
    design_ap = [a for a in s.pending_approvals() if a.request.kind.value == "design"]
    assert len(design_ap) == 1

    await orch.resolve_approval(design_ap[0].id, approved=True)
    await orch.idle()
    assert orch.errors == []
    assert s.project.status == ProjectStatus.READY
    assert s.root.kind == UnitKind.VIABLE and s.contracts["u-root"].id == "k-root"
    assert s.identity_written == {"u-a", "u-b"} and "stay in scope" in s.policies["u-a"].rules
    iface = s.interfaces["i-api"].spec
    assert iface.provider == "u-a" and iface.consumers == ["u-b"]  # proposal keys rewritten to unit ids
    assert set(s.units) == {"u-root", "u-a", "u-b"}
    assert all(u.state == UnitState.FINAL for u in s.units.values())
    assert workspace.labels == ["intake approved", "final"]

    # every call was charged to the unit whose role ran
    for uid in s.units:
        spent = s.budgets[uid].spent
        calls = [c for c in runner.calls if c[0].unit_id == uid]
        assert spent.turns == len(calls) and abs(spent.cost_usd - 0.01 * len(calls)) < 1e-9
    # children carved 2.0 each with a 15% reserve, then returned their leftovers when accepted
    a = s.budgets["u-a"]
    assert a.reserve == BudgetBundle(cost_usd=2.0, turns=100, seconds=1200).scaled(0.15)
    assert abs(a.allocated.cost_usd - a.spent.cost_usd) < 1e-9  # leftover returned
    assert (a.allocated.turns, a.allocated.seconds) == (a.spent.turns, a.spent.seconds)
    assert s.budgets["u-root"].delegated.cost_usd < 4.0

    # a question is answered at once; a change request is queued, approved and run
    fid = await orch.follow_up("Why two units?")
    await orch.idle()
    assert s.follow_ups[fid].kind == FollowUpKind.QUESTION and s.follow_ups[fid].answer == "Because."

    cid_fu = await orch.follow_up("Add dark mode", budget=BudgetBundle(cost_usd=3, turns=200, seconds=2400))
    await orch.idle()
    cr = next(c for c in s.change_requests.values() if c.follow_up_id == cid_fu)
    assert cr.status == ChangeRequestStatus.QUEUED
    ap = [a for a in s.pending_approvals() if a.request.kind.value == "change_request"]
    assert len(ap) == 1 and ap[0].request.detail == "Add dark mode"

    allocated_before = s.budgets["u-root"].allocated
    await orch.resolve_approval(ap[0].id, approved=True)
    await orch.idle()
    assert orch.errors == []
    assert cr.status == ChangeRequestStatus.COMPLETED
    grown = s.budgets["u-root"].allocated - allocated_before
    assert abs(grown.cost_usd - 3) < 1e-9 and (grown.turns, grown.seconds) == (200, 2400)
    assert s.project.status == ProjectStatus.READY
    assert workspace.labels[-2:] == [f"change request {cr.id} start", f"change request {cr.id} end"]
    # only the routed unit worked on the change
    leaf_calls_b = [c for c in runner.calls if c[0].unit_id == "u-b" and c[0].role.value == "leaf"]
    assert len(leaf_calls_b) == 1
