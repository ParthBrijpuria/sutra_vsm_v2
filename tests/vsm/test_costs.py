"""Where a run's money went: every call counted once, under what it was for."""

from datetime import UTC, datetime

from sutra.core import events as ev
from sutra.core.documents import AuditResult
from sutra.core.domain import Role
from sutra.vsm.costs import cost_lines, costs

B = {"ts": datetime(2026, 12, 23, tzinfo=UTC), "project_id": "p"}


def call(n: int, unit: str, role: Role, purpose: str, cost: float = 1.0) -> list:
    return [ev.AgentCallStarted(**B, unit_id=unit, call_id=f"c{n}", role=role, session_id="s", model="m", purpose=purpose),
            ev.AgentCallFinished(**B, unit_id=unit, call_id=f"c{n}", role=role, ok=True, cost_usd=cost, turns=1,
                                 duration_ms=60_000)]


def audit(unit: str, passed: bool) -> ev.AuditCompleted:
    return ev.AuditCompleted(**B, unit_id=unit, result=AuditResult(
        unit_id=unit, level="unit", passed=passed, results=[], summary=""))


def test_calls_are_sorted_by_what_they_were_for():
    log = [
        *call(1, "u-root", Role.S5, "intake questions"), *call(2, "u-root", Role.S4, "activities: Costs"),
        *call(3, "u-root", Role.S3, "first structure (replan)"), *call(4, "u-root", Role.S5, "child identity"),
        *call(5, "u-a", Role.LEAF, "start work"), *call(6, "u-a", Role.S3_STAR, "audit"), audit("u-a", False),
        *call(7, "u-a", Role.LEAF, "rework"), *call(8, "u-a", Role.S3_STAR, "audit"), audit("u-a", True),
        *call(9, "u-a", Role.LEAF, "coordination notice"),
        *call(10, "u-root", Role.S3, "integrate"), audit("u-root", False), *call(11, "u-root", Role.S3, "route rework"),
        ev.ReworkRouted(**B, unit_id="u-root", from_unit_id="u-root", to_unit_id="u-a", reason="r"),
        *call(12, "u-a", Role.LEAF, "coordination notice"), *call(13, "u-root", Role.S3, "integrate (repair)"),
        *call(14, "u-root", Role.S2, "something new", 0.5),
    ]
    c = costs(log)
    assert {k: s.calls for k, s in c.kinds.items()} == {
        "talking to the user": 1, "planning the split": 2, "forming units": 1, "work": 1, "checking": 2, "joining": 1,
        "rework": 3, "coordination": 2, "other": 1}
    assert sum(s.cost_usd for s in c.kinds.values()) == 13.5 == sum(s.cost_usd for s in c.functions.values())
    assert c.functions["s3"].calls == 4 and c.functions["leaf"].seconds == 240
    assert "| rework | 3 | $3.00 | 22% | 3 min |" in cost_lines(log) and cost_lines([]) == []
