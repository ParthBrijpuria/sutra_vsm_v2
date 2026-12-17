"""Wall-clock deadlines count running time only, and a grant always lands in the future (real p-d444fced)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sutra.core import events as e
from sutra.core.documents import Policy, PolicyLayerKind
from sutra.core.domain import BudgetBundle, ProjectStatus
from sutra.orchestrator import ledger
from sutra.store.projection import ProjectState

T0 = datetime(2026, 12, 17, 9, 0, tzinfo=UTC)
POLICY = Policy(kind=PolicyLayerKind.GOAL_BRIEF, scope="chess")


def secs(n: int) -> BudgetBundle:
    return BudgetBundle(cost_usd=5.0 if n else 0.0, turns=100 if n else 0, seconds=n)


class Log:
    def __init__(self) -> None:
        self.state, self.seq = ProjectState(), 0

    def add(self, cls, at: timedelta, **kw) -> None:
        self.seq += 1
        self.state.apply(cls(seq=self.seq, ts=T0 + at, project_id="p", **kw))

    def status(self, status: ProjectStatus, at: timedelta) -> None:
        self.add(e.ProjectStatusChanged, at, status=status)


def project(seconds: int = 1800) -> Log:
    log = Log()
    log.add(e.ProjectCreated, timedelta(0), name="Chess", goal="g", workspace="ws", budget=secs(seconds),
            goal_brief=POLICY, organisation_policy=POLICY)
    log.add(e.UnitCreated, timedelta(0), unit_id="u-root", parent_id=None, depth=0, title="Root", path="units/root",
            policy=POLICY)
    log.add(e.BudgetAllocated, timedelta(0), unit_id="u-root", from_unit_id=None, amount=secs(seconds),
            reserve=BudgetBundle.zero())
    return log


def test_intake_and_ready_time_do_not_count_against_the_deadline():
    log = project(1800)
    m = timedelta(minutes=1)
    log.status(ProjectStatus.RUNNING, 20 * m)  # 20 min of intake: not counted
    log.status(ProjectStatus.READY, 30 * m)  # 10 min of work: 20 min left
    assert ledger.exhausted(log.state, "u-root", T0 + 11 * 60 * m) is None  # 11 h idle while Ready
    # a change request 11 h later: its top-up while Ready, then Running again
    log.add(e.BudgetToppedUp, 11 * 60 * m, unit_id="u-root", amount=secs(1800), change_request_id="cr-1")
    log.status(ProjectStatus.RUNNING, 11 * 60 * m)
    now = T0 + 11 * 60 * m
    assert ledger.deadline(log.state, "u-root") == now + 50 * m  # 20 min left + the 30-minute top-up
    assert ledger.exhausted(log.state, "u-root", now + 49 * m) is None
    assert ledger.exhausted(log.state, "u-root", now + 50 * m) == "the deadline has passed"
    # paused time doesn't count either
    log.add(e.ProjectPaused, 60 * m + 11 * 60 * m)
    log.add(e.ProjectResumed, 3 * 60 * m + 11 * 60 * m)
    assert ledger.deadline(log.state, "u-root") == now + 50 * m + 2 * 60 * m


def test_a_grant_after_the_deadline_always_lands_in_the_future():
    log = project(600)
    log.status(ProjectStatus.RUNNING, timedelta(0))
    late = timedelta(hours=3)
    assert ledger.exhausted(log.state, "u-root", T0 + late) == "the deadline has passed"
    for n in range(1, 4):  # each grant gives a fresh 10 minutes from now, never a deadline still in the past
        at = late + timedelta(minutes=30 * n)
        log.add(e.BudgetToppedUp, at, unit_id="u-root", amount=secs(600), reason="root low on turns or time: granted")
        assert ledger.exhausted(log.state, "u-root", T0 + at + timedelta(seconds=2)) is None
        assert ledger.deadline(log.state, "u-root") == T0 + at + timedelta(minutes=10)
