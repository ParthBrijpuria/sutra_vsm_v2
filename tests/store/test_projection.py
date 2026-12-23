"""Projections over the shared fixtures, replay after reopen, and replay determinism."""

from __future__ import annotations

from pathlib import Path

import pytest

from sutra.core.documents import FollowUpKind
from sutra.core.domain import BudgetBundle, CheckLevel, ProjectStatus, UnitKind, UnitState
from sutra.core.events import ApprovalScope, parse_event
from sutra.store import ProjectLog, ProjectState, SqliteEventStore
from sutra.store.projection import ChangeRequestStatus

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "fixtures" / "events"
ALL = sorted(FIXTURES.glob("*.jsonl"))


def load(name: str):
    return [parse_event(line) for line in (FIXTURES / name).read_text(encoding="utf-8").splitlines()]


def approx_bundle(b: BudgetBundle, cost: float, turns: int, seconds: int) -> None:
    assert b.cost_usd == pytest.approx(cost)
    assert (b.turns, b.seconds) == (turns, seconds)


def spent_of(events, unit_id: str) -> BudgetBundle:
    total = BudgetBundle.zero()
    for ev in events:
        if ev.type == "budget_consumed" and ev.unit_id == unit_id:
            total = total + ev.amount
    return total


async def stored_state(tmp_path, events) -> ProjectState:
    """Append the fixture through the real store, close, reopen and replay."""
    path = tmp_path / ".sutra" / "sutra.db"
    store = await SqliteEventStore.open(path)
    await store.append_many(events)
    await store.close()
    store = await SqliteEventStore.open(path)
    log = await ProjectLog.open(store, events[0].project_id)
    await store.close()
    return log.state


@pytest.mark.parametrize("path", ALL, ids=lambda p: p.name)
async def test_store_round_trips_fixture(tmp_path, path):
    events = load(path.name)
    store = await SqliteEventStore.open(tmp_path / "db.sqlite")
    stored = await store.append_many(events)
    assert [ev.seq for ev in stored] == [ev.seq for ev in events]  # fixtures are numbered from 1
    assert await store.read(events[0].project_id) == events
    await store.close()


@pytest.mark.parametrize("path", ALL, ids=lambda p: p.name)
def test_replay_is_deterministic_at_every_prefix(path):
    """Folding the same events twice gives the same state, at every point (the replay scrubber)."""
    events = load(path.name)
    live = ProjectState()
    for i, ev in enumerate(events, 1):
        live.apply(ev)
        if i % 7 == 0 or i == len(events):
            replayed = ProjectState.from_events(events[:i])
            assert snapshot(replayed) == snapshot(live)


def snapshot(s: ProjectState) -> dict:
    return {
        "project": s.project.model_dump() if s.project else None,
        "units": {k: v.model_dump() for k, v in s.units.items()},
        "budgets": {k: v.model_dump() for k, v in s.budgets.items()},
        "approvals": {k: (v.request.seq, v.resolution.seq if v.resolution else None) for k, v in s.approvals.items()},
        "crs": {k: v.model_dump() for k, v in s.change_requests.items()},
        "last_seq": s.last_seq,
    }


def test_out_of_order_events_are_rejected():
    events = load("small.jsonl")
    s = ProjectState.from_events(events[:5])
    with pytest.raises(ValueError):
        s.apply(events[2])


async def test_small_project(tmp_path):
    events = load("small.jsonl")
    s = await stored_state(tmp_path, events)
    assert s.project.status == ProjectStatus.READY
    assert s.project.root_unit_id == "u-root"
    root = s.root
    assert root.state == UnitState.FINAL and root.kind == UnitKind.LEAF
    assert root.checks == {CheckLevel.UNIT: True, CheckLevel.ROOT: True}
    assert list(s.units) == ["u-root"]
    assert s.contracts["u-root"].id == "k-root" and root.contract_id == "k-root"
    b = s.budgets["u-root"]
    approx_bundle(b.allocated, 2.0, 150, 1800)
    approx_bundle(b.reserve, 0.3, 22, 270)
    assert b.delegated == BudgetBundle.zero()
    assert b.spent == spent_of(events, "u-root")
    assert list(s.approvals) == ["ap-design"] and s.pending_approvals() == [] and s.signals == {}
    assert s.design.structure is None and s.design_decision.approved
    assert s.identity is not None and s.intake_answers == ["University students in India"]
    assert s.manifest.items[0].entry_point == "output/report.md"
    assert [x.label for x in s.snapshots] == ["intake approved", "final"]
    assert s.calls_in_flight == {}


async def test_split_project(tmp_path):
    events = load("split.jsonl")
    s = await stored_state(tmp_path, events)
    assert s.project.status == ProjectStatus.READY

    # tree
    assert s.children["u-root"] == ["u-be", "u-fe", "u-csv"]
    assert s.children["u-be"] == ["u-api", "u-settle"]
    assert {u: s.units[u].depth for u in s.units} == {
        "u-root": 0, "u-be": 1, "u-fe": 1, "u-api": 2, "u-settle": 2, "u-csv": 1}
    assert s.units["u-root"].kind == UnitKind.VIABLE and s.units["u-be"].kind == UnitKind.VIABLE
    assert s.units["u-fe"].kind == UnitKind.LEAF
    assert s.ancestors("u-settle") == ["u-be", "u-root"]
    assert s.subtree("u-be") == ["u-be", "u-api", "u-settle"]
    assert all(u.state == UnitState.FINAL for u in s.units.values())
    # u-fe was reworked for the change request: its earlier checks were cleared, then re-earned
    assert s.units["u-fe"].checks == {CheckLevel.UNIT: True, CheckLevel.PARENT: True, CheckLevel.ROOT: True}
    assert s.units["u-api"].checks == {CheckLevel.UNIT: True, CheckLevel.PARENT: True, CheckLevel.ROOT: True}

    # policy chain: organisation, goal brief, root's identity, u-be's, u-settle's
    assert [p.kind.value for p in s.policy_chain("u-settle")] == [
        "organisation", "goal_brief", "child_identity", "child_identity", "child_identity"]

    # budgets: carve, reserve draws (rework and signal), top-up
    root, be, settle, fe = (s.budgets[u] for u in ("u-root", "u-be", "u-settle", "u-fe"))
    approx_bundle(root.allocated, 13.0, 800, 9600)  # 10 + change request top-up 3
    approx_bundle(root.reserve, 1.1, 40, 480)  # 1.5 minus 0.4 drawn for u-fe's low-budget signal
    approx_bundle(root.delegated, 6.4, 410, 5100)  # be 2.5 + fe 2.5 + csv 1.0 + drawn 0.4
    approx_bundle(be.delegated, 1.9, 108, 1320)  # two 0.9 children + 0.1 drawn for rework
    approx_bundle(be.reserve, 0.275, 14, 150)
    approx_bundle(settle.allocated, 1.0, 58, 720)
    approx_bundle(fe.allocated, 2.9, 200, 2400)
    for uid in s.units:
        assert s.budgets[uid].spent == spent_of(events, uid)

    # coordination
    assert s.interfaces["i-api"].published and s.interfaces["i-api"].registered_by == "u-root"
    assert s.blocked == {}
    assert [d.id for d in s.boards["u-be"]] == ["b1", "b2"]
    assert s.conflicts["cf1"].resolved and s.conflicts["cf1"].on_unit == "u-be"
    assert s.split_verdicts["u-be"].verdict.value == "approve" and s.pending_splits == {}
    assert s.audit_failures_in_row["u-be"] == 0 and len(s.audits["u-be"]) == 2

    # approvals and grants
    assert set(s.approvals) == {"ap-design", "ap-perm", "ap-sig", "ap-cr1"}
    assert s.pending_approvals() == []
    assert s.has_grant("Bash", "u-csv")  # "allow for this run" covers every unit
    assert not s.has_grant("Write", "u-fe")
    assert s.grants[0].scope == ApprovalScope.RUN
    assert s.signals["sig1"].trigger.value == "low_budget"

    # follow-ups
    assert s.follow_ups["f1"].kind == FollowUpKind.QUESTION and "rounding" in s.follow_ups["f1"].answer
    assert s.follow_ups["f2"].kind == FollowUpKind.CHANGE_REQUEST
    cr = s.change_requests["cr1"]
    assert cr.status == ChangeRequestStatus.COMPLETED and len(cr.routes) == 2
    approx_bundle(cr.top_up, 3.0, 200, 2400)
    assert s.queued_change_requests() == []
    assert len(s.manifest.items) == 2 and s.run_report_path == "output/run-report.md"


async def test_split_project_mid_way(tmp_path):
    """State at the moment the backend split was proposed: pending split, frontend blocked."""
    events = load("split.jsonl")
    i = next(i for i, ev in enumerate(events) if ev.type == "split_proposed")
    s = ProjectState.from_events(events[: i + 1])
    assert s.project.status == ProjectStatus.RUNNING
    assert "u-be" in s.pending_splits and s.pending_splits["u-be"].mid_work
    assert s.blocked == {"u-fe": ["i-api"]}
    assert not s.interfaces["i-api"].published
    assert set(s.units) == {"u-root", "u-be", "u-fe"}

    j = next(i for i, ev in enumerate(events) if ev.type == "approval_requested" and ev.approval_id == "ap-perm")
    s = ProjectState.from_events(events[: j + 1])
    assert [a.id for a in s.pending_approvals()] == ["ap-perm"]
    assert [a.id for a in s.pending_approvals("u-fe")] == ["ap-perm"]
    assert s.pending_approvals("u-be") == []

    k = next(i for i, ev in enumerate(events) if ev.type == "change_request_queued")
    s = ProjectState.from_events(events[: k + 1])
    assert [c.id for c in s.queued_change_requests()] == ["cr1"]

    # u-be's integrated audit failed once before passing
    m = next(i for i, ev in enumerate(events) if ev.type == "rework_routed")
    s = ProjectState.from_events(events[: m + 1])
    assert s.audit_failures_in_row["u-be"] == 1
    assert s.rework_reason["u-settle"] == "Rounding error in 3-way split"
    assert s.units["u-settle"].checks == {CheckLevel.UNIT: True, CheckLevel.PARENT: False}


async def test_failed_project(tmp_path):
    events = load("failed.jsonl")
    s = await stored_state(tmp_path, events)
    assert s.project.status == ProjectStatus.FAILED
    assert s.root.state == UnitState.WORKING
    assert "u-root" in s.pending_splits
    ap = s.approvals["ap-sig"]
    assert not ap.pending and not ap.resolution.approved and ap.resolution.choice == "stop"
    assert s.failure.failed_unit_ids == ["u-root"] and len(s.failure.suggestions) == 2
    assert s.budgets["u-root"].spent == spent_of(events, "u-root")
    assert s.signals["sig1"].trigger.value == "limit_exceeded"


def test_pause_and_cancel_projection():
    from datetime import datetime, timezone

    from sutra.core import events as e

    events = load("split.jsonl")[:60]
    s = ProjectState.from_events(events)
    ts = datetime(2026, 12, 16, 11, tzinfo=timezone.utc)
    n = s.last_seq
    s.apply(e.ProjectPaused(seq=n + 1, ts=ts, project_id="p-split", unit_id="u-be"))
    assert s.is_paused("u-api") and s.is_paused("u-be") and not s.is_paused("u-fe") and not s.is_paused()
    s.apply(e.ProjectPaused(seq=n + 2, ts=ts, project_id="p-split"))
    assert s.is_paused("u-fe") and s.is_paused()
    s.apply(e.ProjectResumed(seq=n + 3, ts=ts, project_id="p-split"))
    assert not s.is_paused("u-fe") and s.is_paused("u-settle")
    s.apply(e.ProjectResumed(seq=n + 4, ts=ts, project_id="p-split", unit_id="u-be"))
    assert not s.is_paused("u-settle")
    s.apply(e.ProjectCancelled(seq=n + 5, ts=ts, project_id="p-split", unit_id="u-fe"))
    assert s.is_cancelled("u-fe") and not s.is_cancelled("u-be") and not s.is_cancelled()


def test_a_repeated_failure_on_identical_work_is_not_counted_again():
    events = load("split.jsonl")
    m = next(i for i, ev in enumerate(events) if ev.type == "audit_completed" and not ev.result.passed)
    failed = events[m]
    s = ProjectState.from_events(events[: m + 1])
    before = s.audit_failures_in_row[failed.result.unit_id]
    s.apply(failed.model_copy(update={"seq": s.last_seq + 1, "repeated": True}))
    assert s.audit_failures_in_row[failed.result.unit_id] == before
