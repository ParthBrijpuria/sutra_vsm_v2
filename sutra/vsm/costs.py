"""Where a run's money went, from its event log: the agent calls sorted by what they were for.

Forming a unit is what creates its functions (its identity); every later call of a function is that function at work
and counts for what it does. Repairs, and the parts of a decision a role split, count with the call they belong to.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field

from sutra.core import events as ev
from sutra.core.domain import Role

WORK, REWORK, JOINING, OTHER = "work", "rework", "joining", "other"
KINDS = {
    "planning the split": ("activities", "first structure", "write structure", "split analysis", "judge split",
                           "weigh split",
                           "split or do it", "change impact", "route change"),
    "forming units": ("identity", "child identity"),
    WORK: (),  # the worker's own calls, except those named below
    "coordination": ("coordination notice", "decision check", "resolve conflict", "decide conflict", "judge budget request"),
    "checking": ("audit",),
    JOINING: ("integrate",),
    REWORK: ("route rework", "audit failures advice", "contract review", "criteria amendment"),
    "talking to the user": ("intake questions", "revise identity", "classify follow-up", "answer question",
                            "failure analysis"),
    OTHER: (),  # a purpose this table doesn't know yet
}
_KIND = {purpose: kind for kind, purposes in KINDS.items() for purpose in purposes}


@dataclass
class Spent:
    calls: int = 0
    cost_usd: float = 0.0
    seconds: float = 0.0

    def add(self, call: ev.AgentCallFinished) -> None:
        self.calls += 1
        self.cost_usd += call.cost_usd
        self.seconds += call.duration_ms / 1000


@dataclass
class Costs:
    kinds: dict[str, Spent] = field(default_factory=lambda: {k: Spent() for k in KINDS})
    functions: dict[str, Spent] = field(default_factory=lambda: defaultdict(Spent))


def costs(history: Iterable[ev.EventBase]) -> Costs:
    out, kind_of, failed = Costs(), {}, set()  # failed: units whose work failed a check and hasn't passed one since
    for e in history:
        match e:
            case ev.AuditCompleted(result=r):
                (failed.discard if r.passed else failed.add)(r.unit_id)
            case ev.ReworkRouted(to_unit_id=uid):
                failed.add(uid)
            case ev.AgentCallStarted():
                purpose = e.purpose.split(" (")[0].split(": ")[0]  # without "(repair)" or a part's title
                kind = WORK if e.role == Role.LEAF and purpose not in _KIND else _KIND.get(purpose, OTHER)
                kind_of[e.call_id] = REWORK if kind in (WORK, JOINING) and e.unit_id in failed else kind
            case ev.AgentCallFinished():
                out.kinds[kind_of.get(e.call_id, OTHER)].add(e)
                out.functions[str(e.role)].add(e)
    return out


def cost_lines(history: Iterable[ev.EventBase]) -> list[str]:
    """The run report's table; empty without calls."""
    c = costs(history)
    total = sum(s.cost_usd for s in c.kinds.values())
    if not c.functions:
        return []
    return ["| For | Calls | Cost | Share | Agent time |", "|---|---|---|---|---|",
            *(f"| {kind} | {s.calls} | ${s.cost_usd:.2f} | {s.cost_usd / total if total else 0:.0%} | {s.seconds / 60:.0f} min |"
              for kind, s in c.kinds.items() if s.calls), "",
            "Calls per function: " + ", ".join(f"{role} {s.calls} (${s.cost_usd:.2f})" for role, s in c.functions.items()) + "."]
