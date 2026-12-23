"""Past outcomes as evidence for estimates: what would go unnoticed if it broke."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from sutra.core import events as ev
from sutra.core.documents import AuditResult, Contract, Policy, PolicyLayerKind
from sutra.core.domain import BudgetBundle, ProjectStatus, Role, UnitKind, UnitState
from sutra.library.outcomes import NOTHING, Outcome, Use, outcomes, past_work

GOAL = "Compare heat pumps for old brick houses"
POLICY = Policy(kind=PolicyLayerKind.CHILD_IDENTITY)


def b(cost: float, turns: int = 100) -> BudgetBundle:
    return BudgetBundle(cost_usd=cost, turns=turns, seconds=600)


def run(end=ProjectStatus.READY, reason="", *, pid="p", cost=1.0, model="sonnet", state=UnitState.FINAL, audit=True,
        allocated=5.0, copy_of=None, change=False) -> list:
    """A parent `u-a` two levels down whose worker `u-w` did a job."""
    out: list = []

    def add(cls, uid=None, **kw):
        out.append(cls(ts=datetime(2026, 12, 20, tzinfo=UTC), project_id=pid, unit_id=uid, seq=len(out) + 1, **kw))

    add(ev.ProjectCreated, name="n", goal=GOAL, workspace="w", budget=b(20), goal_brief=POLICY, organisation_policy=POLICY)
    for n, (uid, up, give) in enumerate([("u-root", None, 20), ("u-a", "u-root", 10), ("u-w", "u-a", allocated)]):
        add(ev.UnitCreated, uid, parent_id=up, depth=n, title=uid, path=uid, policy=POLICY)
        add(ev.BudgetAllocated, uid, from_unit_id=up, amount=b(give), reserve=b(0, 0))
        add(ev.ContractSigned, uid, contract=Contract(id=uid, unit_id=uid, goal=GOAL, acceptance=[], budget=b(give)))
    for uid in ("u-root", "u-a"):
        add(ev.UnitKindChanged, uid, kind=UnitKind.VIABLE)
    if change:
        add(ev.ChangeRouted, change_request_id="c", route={"at_unit_id": "u-a", "to_existing_child": "u-w", "reason": "r"})
    for uid, role, purpose, spent in [("u-w", Role.LEAF, "start work", cost), ("u-w", Role.S3_STAR, "audit", 0.5),
                                      ("u-a", Role.S3, "integrate", 0.25), ("u-a", Role.S4, "split analysis", 0.75)]:
        call = f"{copy_of or pid}-{len(out)}"
        add(ev.AgentCallStarted, uid, call_id=call, role=role, session_id="s", model=model, purpose=purpose)
        add(ev.AgentCallFinished, uid, call_id=call, role=role, ok=True, cost_usd=spent, turns=10, duration_ms=60_000)
        add(ev.BudgetConsumed, uid, role=role, amount=BudgetBundle(cost_usd=spent, turns=10, seconds=60))
    add(ev.AuditCompleted, "u-w", result=AuditResult(unit_id="u-w", level="unit", passed=audit, results=[], summary=""))
    for uid in ("u-w", "u-a", "u-root"):
        add(ev.UnitStateChanged, uid, state=state)
    add(ev.ProjectStatusChanged, status=end, reason=reason)
    return out


def of(history, uid="u-w"):
    return next(o for o in outcomes(history) if o.unit_id == uid)


@pytest.mark.parametrize("kw,expected", [
    ({}, Outcome.VERIFIED),
    ({"end": ProjectStatus.FAILED, "state": UnitState.ACCEPTED}, Outcome.VERIFIED),
    ({"end": ProjectStatus.FAILED, "state": UnitState.DELIVERED}, Outcome.INTERRUPTED),  # its parent never checked it
    ({"end": ProjectStatus.FAILED, "state": UnitState.WORKING, "audit": False}, Outcome.FAILED),
    ({"end": ProjectStatus.FAILED, "state": UnitState.WORKING, "allocated": 1.5}, Outcome.OUT_OF_BUDGET),
    ({"end": ProjectStatus.FAILED, "state": UnitState.WORKING, "reason": "Out of budget: stopped by the user"},
     Outcome.OUT_OF_BUDGET),
])
def test_outcomes_are_kept_apart_and_only_verified_ones_are_evidence(kw, expected):
    history = run(**kw)
    assert of(history).outcome == expected
    assert (past_work(outcomes(history), GOAL, "sonnet") != NOTHING) == (expected == Outcome.VERIFIED)


def test_a_run_that_goes_on_gives_nothing():
    assert outcomes(run(end=ProjectStatus.RUNNING)) == []


def test_what_was_used_is_told_apart_by_its_purpose():
    history = run()
    assert {k: v.cost_usd for k, v in of(history).use.items()} == {Use.WORK: 1.0, Use.CHECKING: 0.5}
    parent = of(history, "u-a")
    assert {k: v.cost_usd for k, v in parent.use.items()} == {Use.JOINING: 0.25, Use.MANAGING: 0.75}
    assert parent.granted == b(10) and parent.moved_out.cost_usd == 5 and parent.split


def test_a_copy_counts_once_and_the_same_model_comes_first():
    known = [o for h in (run(), run(pid="p-copy", copy_of="p"), run(pid="p2", cost=2), run(pid="p3", cost=90, model="opus"),
                         run(pid="p4", cost=70, change=True)) for o in outcomes(h)]
    line = past_work(known, GOAL, "sonnet")
    assert "2 finished units" in line and "same model" in line and "$1.50 to $2.50" in line
    assert "1 finished unit " in past_work(known, GOAL, "opus")
    assert "4 finished units" not in past_work(known, GOAL, "haiku") and "another model" in past_work(known, GOAL, "haiku")
    assert past_work(known, "Write a detective novel", "sonnet") == NOTHING
