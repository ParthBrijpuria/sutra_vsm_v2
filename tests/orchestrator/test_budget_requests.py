"""Budget requests: a worker whose job is fine for one agent asks its parent for
more budget without splitting. It waits until the parent's S3 decides; a grant is moved from the parent and, for what
the parent lacks, on up the parent links. Two depths: a worker inside a viable unit inside the viable top unit."""

from __future__ import annotations

import pytest

from sutra.core import documents as d
from sutra.core import events as e
from sutra.core.domain import BudgetBundle, ProjectStatus, Role, UnitKind
from sutra.orchestrator import funding, signals
from sutra.orchestrator.context import unit_view

from .fakes import create_children, crit
from .test_budget_depth import approved, split
from .test_split_budget import propose_and_approve, too_big


def b(cost: float, turns: int, seconds: int) -> BudgetBundle:
    return BudgetBundle(cost_usd=cost, turns=turns, seconds=seconds)


async def make(orch, parent: str, uid: str, budget: BudgetBundle) -> None:
    view = unit_view(orch.state, parent, orch.settings)
    await orch.submit(create_children(view, [(uid, d.ProposedChild(key=uid, title=uid, goal="g", acceptance=crit(),
                                                                     budget=budget))]))
    await orch.idle()


async def two_levels(orch) -> None:
    await make(orch, "u-root", "u-k", b(2.0, 200, 1200))
    await make(orch, "u-k", "u-w", b(1.5, 150, 900))
    assert orch.state.units["u-k"].kind == UnitKind.VIABLE and orch.state.units["u-w"].kind == UnitKind.LEAF


async def ask(orch, amount: BudgetBundle, uid: str = "u-w") -> None:
    await orch.append(e.BudgetRequested(ts=orch.now(), project_id="p-test", unit_id=uid, request_id="br-1",
                                        amount=amount, reason="more data than planned"))
    await orch.idle()


async def decide(orch, granted: BudgetBundle | None, uid: str = "u-w") -> None:
    await orch.append(e.BudgetRequestDecided(ts=orch.now(), project_id="p-test", unit_id=uid, request_id="br-1",
                                             granted=granted, reason="r", decided_by=orch.state.units[uid].parent_id))
    await orch.idle()


def moves(orch) -> list[tuple[str, str, BudgetBundle]]:
    return [(x.from_unit_id, x.unit_id, x.amount) for x in orch.state.history if isinstance(x, e.BudgetAllocated)
            and x.reserve == BudgetBundle.zero() and x.from_unit_id is not None]


async def test_a_grant_climbs_the_parent_links_and_the_worker_goes_on(make_engine, new_project):
    orch = await new_project(make_engine())
    await two_levels(orch)
    s = orch.state
    k_spare = s.budgets["u-k"].available
    want = b(1.0, 60, 300)
    assert not want.fits_within(k_spare)
    await ask(orch, want)
    assert orch.blocked_reason("u-w") == "waiting for a budget decision"
    assert orch.blocked_reason("u-k") is None  # its parent can work: it judges the request
    assert not s.signals
    before = s.budgets["u-w"].allocated
    await decide(orch, want)
    assert moves(orch)[-2:] == [("u-root", "u-k", want - k_spare), ("u-k", "u-w", want)]
    assert s.budgets["u-w"].allocated == before + want
    assert orch.blocked_reason("u-w") is None and orch.errors == []


async def test_a_refusal_moves_nothing_and_ends_the_wait(make_engine, new_project):
    orch = await new_project(make_engine())
    await two_levels(orch)
    await ask(orch, b(0.5, 10, 0))
    n = len(moves(orch))
    await decide(orch, None)
    assert len(moves(orch)) == n and orch.blocked_reason("u-w") is None


async def test_nobody_above_can_pay(make_engine, new_project):
    orch = await new_project(make_engine())
    await two_levels(orch)
    await ask(orch, b(50.0, 10, 0))
    s = orch.state
    [sig] = s.signals.values()
    assert sig.trigger == e.AlgedonicTrigger.LIMIT_EXCEEDED and "request of u-w" in sig.detail
    assert "u-w" in s.budget_requests and not any(isinstance(x, e.BudgetRequestDecided) for x in s.history)


@pytest.mark.parametrize("uid, above", [("u-k", 8), ("u-w", 8.5)])  # asked one and two levels under the top unit
@pytest.mark.parametrize("choice", [funding.ADD, signals.WITHOUT, signals.STOP])
async def test_the_user_can_pay_what_nobody_above_can(make_engine, new_project, uid, above, choice):
    orch = await new_project(make_engine())  # $10
    await two_levels(orch)
    s, amount = orch.state, b(50.0, 10, 0)
    before = s.budgets[uid].allocated
    await ask(orch, amount, uid)
    [ap] = s.pending_approvals(uid)
    assert ap.request.options == [funding.ADD, signals.WITHOUT, signals.STOP]
    assert ap.request.tool_input["top_up"]["cost_usd"] == pytest.approx(50 - above) and ap.request.tool_input["top_up"]["turns"] == 0
    await orch.resolve_approval(ap.id, approved=choice != signals.STOP, choice=choice)
    await orch.idle()
    answers = [x for x in s.history if isinstance(x, e.BudgetRequestDecided)]
    assert (s.project.status == ProjectStatus.FAILED) == (choice == signals.STOP) and orch.errors == []
    if choice != signals.STOP:
        [answer] = answers
        added = choice == funding.ADD
        assert (answer.granted, answer.decided_by) == (amount if added else None, "user") and uid not in s.budget_requests
        assert s.budgets[uid].allocated == (before + amount if added else before) and orch.blocked_reason(uid) is None
        assert s.budgets["u-root"].allocated.cost_usd == pytest.approx(10 + 50 - above if added else 10)
        assert not s.pending_approvals()


async def test_a_grant_that_can_no_longer_be_paid_goes_to_the_user(make_engine, new_project):
    orch = await new_project(make_engine())
    await two_levels(orch)
    await ask(orch, b(6, 10, 0))
    await orch.append(e.BudgetConsumed(ts=orch.now(), project_id="p-test", unit_id="u-root", role=Role.S3, amount=b(7, 10, 0)))
    await decide(orch, b(6, 10, 0))  # $1.50 is left above it
    [ap] = orch.state.pending_approvals("u-w")
    await orch.resolve_approval(ap.id, approved=True, choice=funding.ADD)
    await orch.idle()
    assert orch.state.budgets["u-w"].allocated.cost_usd == 7.5 and orch.state.budgets["u-root"].allocated.cost_usd == 14.5
    assert not orch.state.pending_approvals() and orch.errors == []


async def test_the_top_unit_gets_what_the_user_adds(make_engine, new_project):
    orch = await new_project(make_engine())
    await ask(orch, b(5, 10, 0), "u-root")
    [ap] = orch.state.pending_approvals("u-root")
    await orch.resolve_approval(ap.id, approved=True, choice=funding.ADD)
    await orch.idle()
    got = orch.state.budgets["u-root"].allocated
    assert got.cost_usd == 15 and not orch.state.pending_approvals() and orch.errors == []


def added(orch) -> list[BudgetBundle]:
    return [x.amount for x in orch.state.history if isinstance(x, e.BudgetToppedUp)]


async def answer_after_spending(orch, cost: float):
    """"Add budget" on the open card, after more was used than when it was asked: what it added, and the next card."""
    [ap] = orch.state.pending_approvals()
    await orch.append(e.BudgetConsumed(ts=orch.now(), project_id="p-test", unit_id="u-root", role=Role.S3, amount=b(cost, 0, 0)))
    await orch.idle()
    await orch.resolve_approval(ap.id, approved=True, choice=funding.ADD)
    await orch.idle()
    shown = BudgetBundle.model_validate(ap.request.tool_input["top_up"])
    assert added(orch) == [shown]  # what the user agreed to, to the cent
    [again] = [x for x in orch.state.pending_approvals() if x.request.title == ap.request.title]
    assert again.id != ap.id and again.request.detail.startswith(f"You added {funding.said(shown)}.")
    return shown, again


@pytest.mark.parametrize("uid", ["u-root", "u-k", "u-w"])
async def test_a_request_card_adds_what_it_showed_and_asks_again_for_the_rest(make_engine, new_project, uid):
    orch = await new_project(make_engine())
    await two_levels(orch)
    before = orch.state.budgets[uid].allocated.cost_usd
    await ask(orch, b(50, 10, 0), uid)
    rest = 1
    shown, again = await answer_after_spending(orch, rest + (orch.state.budgets[uid].remaining.cost_usd if uid == "u-root" else 0))
    assert again.request.tool_input["top_up"]["cost_usd"] == pytest.approx(rest)
    assert uid in orch.state.budget_requests  # it still waits
    await orch.resolve_approval(again.id, approved=True, choice=funding.ADD)
    await orch.idle()
    assert uid not in orch.state.budget_requests and orch.errors == []
    assert [x.granted for x in orch.state.history if isinstance(x, e.BudgetRequestDecided)] == [b(50, 10, 0)]
    assert orch.state.budgets[uid].allocated.cost_usd == pytest.approx(before + (shown.cost_usd + rest if uid == "u-root" else 50))


async def test_a_plan_card_adds_what_it_showed_and_asks_again_for_the_rest(make_engine, new_project):
    orch = await new_project(make_engine())
    await make(orch, "u-root", "u-k", b(1.0, 50, 600))
    await propose_and_approve(orch, "u-k", too_big())
    _, again = await answer_after_spending(orch, 1)  # its minimum fits by now, what is expected doesn't
    assert again.request.tool_input["top_up"]["cost_usd"] == pytest.approx(1) and not orch.state.children.get("u-k")
    assert "has the least it needs" in again.request.detail
    await orch.resolve_approval(again.id, approved=True, choice=funding.ADD)
    await orch.idle()
    assert [orch.state.budgets[u].allocated.cost_usd for u in orch.state.children["u-k"]] == [12, 12]
    assert not orch.state.pending_approvals() and orch.errors == []


async def test_a_plan_card_of_an_overspent_top_unit_is_enough_the_first_time(make_engine, new_project):
    orch = await new_project(make_engine())
    await orch.append(e.BudgetConsumed(ts=orch.now(), project_id="p-test", unit_id="u-root", role=Role.S3, amount=b(12, 10, 0)))
    await approved(orch, split("u-root", {"x": (3, 3), "y": (3, 3)}))
    [ap] = [x for x in orch.state.pending_approvals() if "plan_seq" in x.request.tool_input]
    assert ap.request.tool_input["top_up"]["cost_usd"] == pytest.approx(2 + 6.2)
    await orch.resolve_approval(ap.id, approved=True, choice=funding.ADD)
    await orch.idle()
    assert len(orch.state.children["u-root"]) == 2 and orch.errors == []


async def test_the_low_budget_card_adds_what_it_showed_and_asks_again_when_that_is_gone(make_engine, new_project):
    orch = await new_project(make_engine())
    await orch.append(e.ContractSigned(ts=orch.now(), project_id="p-test", unit_id="u-root", contract=d.Contract(
        id="k", unit_id="u-root", goal="g", acceptance=crit(), budget=b(10, 600, 7200))))
    await orch.append(e.ProjectStatusChanged(ts=orch.now(), project_id="p-test", status=ProjectStatus.RUNNING),
                      e.BudgetConsumed(ts=orch.now(), project_id="p-test", unit_id="u-root", role=Role.S3, amount=b(9.5, 10, 0)))
    await orch.idle()
    shown, again = await answer_after_spending(orch, 7)
    assert shown.cost_usd == 5 and again.request.tool_input["top_up"]["cost_usd"] == pytest.approx(5 + 1.5)  # $1.50 over


@pytest.mark.parametrize("spent", [0, 1])
async def test_a_raise_at_the_approval_gives_that_total_and_asks_when_it_no_longer_covers_the_plan(make_engine, new_project, spent):
    orch = await new_project(make_engine())
    before = orch.state.budgets["u-root"].allocated
    fix = d.QuickFix(kind=d.QuickFixKind.RAISE_BUDGET, label="Raise to $16.20", budget=before + b(6.2, 220, 0))
    at = {"ts": orch.now(), "project_id": "p-test", "unit_id": "u-root"}
    await orch.append(e.DesignProposed(**at, analysis=d.S4Analysis(activities=[], drivers=[]), structure=split("u-root", {
        "x": (8, 8), "y": (8, 8)}), contract=d.Contract(id="k", unit_id="u-root", goal="g", acceptance=crit(), budget=before),
        warnings=[d.DesignWarning(code="underfunded", text="t", fixes=[fix])]))
    await orch.append(e.BudgetConsumed(**at, role=Role.S3, amount=b(spent, 0, 0)))
    await orch.idle()
    await orch.decide_design(True, budget=fix.budget)
    await orch.idle()
    s = orch.state
    assert s.budgets["u-root"].allocated == fix.budget and len(added(orch)) == 1
    if spent:
        [ap] = s.pending_approvals()
        assert not s.children.get("u-root") and ap.request.detail.startswith("You added $6.20")
        assert ap.request.tool_input["top_up"]["cost_usd"] == pytest.approx(1)
        await orch.resolve_approval(ap.id, approved=True, choice=funding.ADD)
        await orch.idle()
    assert [s.budgets[u].allocated.cost_usd for u in s.children["u-root"]] == [8, 8]
    assert not s.pending_approvals() and orch.errors == []
