"""What each unit of a finished run was estimated, given and used, and how it ended.
Derived from the run's event log every time; nothing is stored.

A run that isn't over gives nothing, and neither does one that only plans. Only VERIFIED units say what
work costs. The other outcomes are kept apart: a unit that failed or was cut off used less, or more, than its job takes.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from enum import StrEnum
from statistics import median

from sutra.core import events as ev
from sutra.core.accounts import Accounts
from sutra.core.domain import BudgetBundle, ProjectStatus, Role, UnitKind, UnitState
from sutra.library.match import CLOSE, HEAD_CHARS, similarity
from sutra.vsm.history import Tree


class Outcome(StrEnum):
    VERIFIED = "verified"  # its parent's check passed its work too
    FAILED = "failed"  # its last audit failed
    OUT_OF_BUDGET = "out_of_budget"
    INTERRUPTED = "interrupted"  # stopped, or its work never checked by its parent


class Use(StrEnum):
    WORK = "work"
    MANAGING = "managing"
    JOINING = "joining"
    CHECKING = "checking"


@dataclass
class UnitOutcome:
    project_id: str
    unit_id: str
    goal: str
    project_goal: str
    outcome: Outcome
    split: bool
    ended: str  # why the project ended; empty when it was ready
    estimates: list[ev.EstimateRecorded] = field(default_factory=list)  # the first, then each revision
    granted: BudgetBundle | None = None  # at the start; money and turns that came or went later are below
    moved_in: BudgetBundle = field(default_factory=BudgetBundle.zero)
    moved_out: BudgetBundle = field(default_factory=BudgetBundle.zero)
    use: dict[Use, BudgetBundle] = field(default_factory=dict)
    models: dict[Role, str] = field(default_factory=dict)
    reworks: int = 0
    changes: int = 0
    calls: list[str] = field(default_factory=list)

    @property
    def used(self) -> BudgetBundle:
        return sum(self.use.values(), BudgetBundle.zero())


def _use(call: ev.AgentCallStarted) -> Use:
    if call.role == Role.LEAF:
        return Use.WORK
    if call.role == Role.S3_STAR:
        return Use.CHECKING
    return Use.JOINING if call.purpose.startswith("integrate") else Use.MANAGING


def outcomes(history: list[ev.EventBase]) -> list[UnitOutcome]:
    """Every unit of a run that is over; empty while it isn't."""
    created = next((e for e in history if isinstance(e, ev.ProjectCreated)), None)
    end = next((e for e in reversed(history) if isinstance(e, ev.ProjectStatusChanged)), None)
    if (created is None or end is None or end.status not in (ProjectStatus.READY, ProjectStatus.FAILED)
            or getattr(created, "playground", None) is not None):
        return []
    tree, budgets = Tree.from_history(history), Accounts.of(history).budgets
    ended = end.reason if end.status == ProjectStatus.FAILED else ""
    out = {u.id: UnitOutcome(created.project_id, u.id, u.goal, created.goal, Outcome.INTERRUPTED,
                             u.kind == UnitKind.VIABLE, ended) for u in tree.units.values()}
    calls: dict[str, ev.AgentCallStarted] = {}
    audits: dict[str, bool] = {}
    for e in history:
        giver = out.get(getattr(e, "from_unit_id", None) or "")
        me = out.get(e.unit_id or tree.root_id or "")
        if isinstance(e, ev.AuditCompleted):
            audits[e.result.unit_id] = e.result.passed
        elif isinstance(e, ev.ChangeRouted):
            for uid in {e.route.at_unit_id, e.route.to_existing_child} & out.keys():
                out[uid].changes += 1
        elif isinstance(e, ev.ReworkRouted):
            if to := out.get(e.to_unit_id):
                to.reworks += 1
        if me is None:
            continue
        match e:
            case ev.EstimateRecorded():
                me.estimates.append(e)
            case ev.BudgetAllocated() if me.granted is None:
                me.granted = e.amount
            case ev.BudgetAllocated() | ev.ReserveDrawn() | ev.BudgetToppedUp():
                me.moved_in += e.amount.money()
            case ev.BudgetReturned():
                me.moved_out += e.amount.money()
            case ev.AgentCallStarted():
                calls[e.call_id] = e
                me.models[e.role] = e.model
            case ev.AgentCallFinished() if e.call_id in calls:
                kind = _use(calls[e.call_id])
                me.calls.append(e.call_id)
                me.use[kind] = me.use.get(kind, BudgetBundle.zero()) + BudgetBundle(
                    cost_usd=e.cost_usd, turns=e.turns, seconds=round(e.duration_ms / 1000))
        if giver is not None and isinstance(e, ev.BudgetAllocated | ev.ReserveDrawn):
            giver.moved_out += e.amount.money()
    for uid, o in out.items():
        left = budgets[uid].available if uid in budgets else None
        if tree.units[uid].state in (UnitState.ACCEPTED, UnitState.FINAL):
            o.outcome = Outcome.VERIFIED
        elif ended.startswith("Out of budget") or (left is not None and (left.cost_usd <= 0 or left.turns <= 0)):
            o.outcome = Outcome.OUT_OF_BUDGET
        elif audits.get(uid) is False:
            o.outcome = Outcome.FAILED
    return list(out.values())


# ---------------------------------------------------------------- as evidence for an estimate
NOTHING = "- Past work: nothing comparable has finished yet."


def _closeness(goal: str, o: UnitOutcome) -> float:
    return max(similarity(a, b)[0] for past in (o.goal, o.project_goal)
               for a, b in ((goal, past), (goal[:HEAD_CHARS], past[:HEAD_CHARS])))


def _span(values: Iterable[float], show: str) -> str:
    v = sorted(values)
    low, mid, high = (show.format(x) for x in (v[0], median(v), v[-1]))
    return low if len(v) == 1 else f"{low} to {high} (middle {mid})"


def past_work(known: Iterable[UnitOutcome], goal: str, model: str) -> str:
    """One prompt line: what verified units on similar work used. Workers on the same model are preferred: when there
    are any, the others are left out. A unit whose job was changed did two jobs, and a demo's calls take no time:
    neither counts."""
    by_first_call: dict[str, UnitOutcome] = {}  # a copied project has the same calls: it counts once
    for o in known:
        if o.outcome == Outcome.VERIFIED and not o.changes and o.used.seconds and _closeness(goal, o) >= CLOSE:
            had = by_first_call.get(o.calls[0])
            if had is None or len(o.calls) > len(had.calls):
                by_first_call[o.calls[0]] = o
    similar = list(by_first_call.values())
    workers = [o for o in similar if not o.split]
    same = [o for o in workers if o.models.get(Role.LEAF) == model]
    if not (workers := same or workers):
        return NOTHING
    n, used = len(workers), [o.used for o in workers]
    line = (f"- Past work (weak evidence, {n} finished unit{'s' * (n > 1)} on similar work, "
            f"{'same' if same else 'another'} model; weigh it, don't copy it): "
            f"{_span((b.cost_usd for b in used), '${:.2f}')}, {_span((b.turns for b in used), '{:.0f}')} turns, "
            f"{_span((b.seconds / 60 for b in used), '{:.0f}')} minutes.")
    if own := [o.used.cost_usd for o in similar if o.split]:
        line += f" Units that split used {_span(own, '${:.2f}')} themselves."
    return line
