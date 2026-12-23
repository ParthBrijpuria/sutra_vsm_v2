"""The engine's side of a role splitting its own decision (`sutra.vsm.recursion` has the rule).

The role decides whether to split; this module only holds the limits (depth, number of parts, what the unit can
still pay) and keeps the money right while parts of one unit run side by side. The global cap on CLI processes
still applies to every part.
"""

from __future__ import annotations

import contextlib
from collections.abc import AsyncIterator
from typing import TYPE_CHECKING

from sutra.core import events as e
from sutra.core.documents import JobSplit
from sutra.core.domain import Role
from sutra.orchestrator import ledger

if TYPE_CHECKING:
    from sutra.orchestrator.metered import EngineUnitRunner

MAX_PART_DEPTH = 2  # a decision's parts may split once more
MAX_PARTS = 5
TURNS_PER_PART = 10  # a split must leave each part at least this many of the unit's turns


class Purse:
    """What the parts running on one unit may still use. A call can't spend more than its ceiling, so the ceilings of
    the calls running now (`held`) are taken off what is left, and the rest is shared with the parts not yet begun."""

    def __init__(self) -> None:
        self.waiting = 0
        self.held: dict[Share, float] = {}

    def free(self, left: float) -> float:
        return left - sum(self.held.values())


class Share:
    """One part's access to its unit's purse."""

    def __init__(self, purse: Purse) -> None:
        self.purse = purse
        self.begun = False
        purse.waiting += 1

    def begin(self) -> None:
        if not self.begun:
            self.begun = True
            self.purse.waiting -= 1

    def take(self, left: float) -> float:
        """The ceiling of this part's next call."""
        self.begin()
        self.release()
        self.purse.held[self] = max(0.0, self.purse.free(left)) / (self.purse.waiting + 1)
        return self.purse.held[self]

    def release(self) -> None:
        self.purse.held.pop(self, None)


def max_parts(runner: EngineUnitRunner) -> int:
    """How many parts a decision of this unit may split into now; 0: not at all."""
    o, uid = runner.orch, runner.unit_id
    if (runner.depth >= MAX_PART_DEPTH or runner.metered.any_time or uid not in o.state.budgets
            or ledger.low_budget(o.state, uid, o.settings.thresholds.low_budget_fraction) is not None):
        return 0
    left = ledger.own_remaining(o.state, uid)
    n = min(MAX_PARTS, left.turns // TURNS_PER_PART)
    # A part that runs into its ceiling is lost: its session isn't resumed. So each must get what the biggest one cost
    parts = {x.call_id for x in o.state.history if isinstance(x, e.AgentCallStarted) and x.unit_id == uid and x.parent_call_id}
    if most := max((x.cost_usd for x in o.state.history if isinstance(x, e.AgentCallFinished) and x.call_id in parts), default=0):
        n = min(n, int(left.cost_usd / most))
    return n if n > 1 else 0


@contextlib.asynccontextmanager
async def run_parts(runner: EngineUnitRunner, role: Role, call_id: str, purpose: str,
                    split: JobSplit) -> AsyncIterator[list[EngineUnitRunner]]:
    """Record the split and hand out one runner per part. The parts share the unit's one call slot: they run side by
    side, and nothing else of the unit runs meanwhile. A part's own parts run under the slot it already shares."""
    o, uid, job = runner.orch, runner.unit_id, runner.metered.job
    async with o.unit_call_slot(uid, any_time=runner.depth > 0, job=job):
        await o.append(e.RoleSplit(ts=o.now(), project_id=o.project_id, unit_id=uid, call_id=call_id, role=role,
                                   purpose=purpose, split=split))
        purse = o.purses.setdefault(uid, Purse())
        parts = [runner.for_part(Share(purse), job.part() if job is not None else None) for _ in split.parts]
        try:
            yield parts
        finally:
            for p in parts:
                p.metered.share.begin()
                p.metered.share.release()
            if job is not None:
                job.parts.clear()
            await o.notify()
