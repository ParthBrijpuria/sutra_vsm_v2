"""Money where the work is, and one question when the whole project runs out (v0.2, "adapt, never restart").

A unit's budget is a plan, not a wall. When a unit runs low, `fund` moves budget to it from wherever the project has
some to spare: what the units above haven't given out, what finished units have left, the contingency of the units
above, then what working units hold above their own need (`surplus`). Nobody is asked, and nobody is brought below its
need. Only when the project as a whole is nearly out (`project_low`) is the human asked, once, for the whole project
(`ask`): add budget, deliver what exists, or stop. Until then a unit that has nothing left waits; a run never fails for
lack of budget.

One unit can't drain the project unseen. When it used a top-up with nothing to show for it (`stuck`), its parent's S3
looks at it before it gets more (`diagnose`). Past twice its high estimate it gets nothing more by itself
(`over`), and the human is asked. Each top-up of the project allows it as much again.

Pure functions from the projection to events; the engine appends them (`ProjectOrchestrator.ensure_budget`).
"""

from __future__ import annotations

import math
from collections.abc import Collection
from datetime import datetime

from sutra.core import events as e
from sutra.core.allocation import FLOOR_COST_SHARE
from sutra.core.domain import BudgetBundle, Role, UnitState
from sutra.orchestrator import ledger
from sutra.store.projection import ProjectState

DIMS = ("cost_usd", "turns")  # time isn't moved: every unit may work until the project's deadline
TOP_UP_SHARE = 0.5  # what "add budget" adds, of the budget the project was approved with
MIN_TOP_UP_SECONDS = 600
DONE = (UnitState.DELIVERED, UnitState.ACCEPTED, UnitState.FINAL)
MOVED = "free budget"  # the reason on a ReserveDrawn made here

ADD = "add budget"
DELIVER = "deliver what exists"
TITLE = "The project is running out of budget"
MOST, MOST_CONTRACTS = 2, 3  # times its high estimate (it counts the bad case already), or its contract without one. Real
# units that did good work stayed under 2 contracts
PROGRESS = (e.ProgressReported, e.DeliverableSubmitted, e.AuditCompleted, e.IntegrationCompleted, e.CheckRecorded,
            e.InterfacePublished)


def left(state: ProjectState, uid: str, dim: str) -> float:
    """What a unit has for its own work."""
    return getattr(state.budgets[uid].remaining, dim)


def total(state: ProjectState, dim: str) -> float:
    return getattr(state.budgets[state.project.root_unit_id].allocated, dim)


def spent(state: ProjectState, dim: str) -> float:
    return sum(getattr(b.spent, dim) for b in state.budgets.values())


def _peak(state: ProjectState, uid: str, dim: str) -> float:
    return max((getattr(x.amount, dim) for x in state.history if isinstance(x, e.BudgetConsumed)
                and x.unit_id == uid), default=0)


def _estimate(state: ProjectState, uid: str) -> e.EstimateRecorded | None:
    """The unit's estimate in force. One for the whole job says nothing about what a unit that has split still does."""
    last = next((x for x in reversed(state.history) if isinstance(x, e.EstimateRecorded) and x.unit_id == uid), None)
    return last if last is None or last.own_work or not state.children.get(uid) else None


def surplus(state: ProjectState, uid: str, dim: str) -> float:
    """What the unit has left above what it still needs. Only this moves to another unit."""
    have, last = max(0, left(state, uid, dim)), _estimate(state, uid)
    if state.units[uid].state in DONE or state.is_cancelled(uid):
        return have
    if last is not None and last.own_work:  # its margin is the pot, which is there to be given
        need = getattr(state.budgets[uid].own, dim)
    elif last is not None:
        need = getattr(last.estimate.high, dim) - getattr(state.budgets[uid].spent, dim)
    elif state.children.get(uid):
        need = have / 2  # it has split and nobody said what its own work takes
    else:
        need = getattr(state.contracts[uid].budget, dim) if uid in state.contracts else have
    return max(0, have - max(0, need))


def _agreed_high(state: ProjectState, uid: str) -> BudgetBundle | None:
    """The unit's high estimate as others made it, or its own once a request with it was granted: a unit can't lift its
    own limit. None: nobody estimated its whole job, or it has split since."""
    high, asked = None, {}
    for x in state.history if not state.children.get(uid) else ():
        if x.unit_id != uid:
            continue
        if isinstance(x, e.EstimateRecorded) and x.by_unit_id != uid and not x.own_work:
            high = x.estimate.high
        elif isinstance(x, e.BudgetRequested) and x.estimate is not None:
            asked[x.request_id] = x.estimate.high
        elif isinstance(x, e.BudgetRequestDecided) and x.granted is not None:
            high = asked.get(x.request_id, high)
    return high


def over(state: ProjectState, uid: str) -> bool:
    """Whether a unit has used so much more than planned that only the human may give it more."""
    contract = state.contracts.get(uid)
    if contract is None or uid == state.project.root_unit_id:
        return False
    high = _agreed_high(state, uid)
    plan, most = (high, MOST) if high is not None else (contract.budget, MOST_CONTRACTS)
    times = most * (1 + sum(isinstance(x, e.BudgetToppedUp) for x in state.history))
    return any(getattr(state.budgets[uid].spent, d) >= times * getattr(plan, d) > 0 for d in DIMS)


def stuck(state: ProjectState, uid: str) -> bool:
    """Whether the unit has spent since its last top-up while nothing new was delivered, checked or reported, by it or
    a unit below. A yes from its parent's S3 or from the human counts as a new start. A check that ran as it should
    isn't its spending; one that broke off is, or it could use up the project without ever ending."""
    spending = False
    for x in reversed(state.history):
        if isinstance(x, e.BudgetToppedUp) or (isinstance(x, e.BudgetRequestDecided) and x.unit_id == uid
                                               and x.granted is not None):
            return False
        if isinstance(x, PROGRESS) and x.unit_id and uid in (x.unit_id, *state.ancestors(x.unit_id)):
            return False
        if isinstance(x, e.ReserveDrawn) and x.unit_id == uid:
            return spending
        if isinstance(x, e.BudgetAllocated) and x.unit_id == uid:  # its first budget is no top-up
            return spending and any(isinstance(y, e.BudgetAllocated) and y.unit_id == uid and y.seq < x.seq
                                    for y in state.history)
        if x.unit_id == uid:
            spending = spending or (isinstance(x, e.BudgetConsumed) and x.role != Role.S3_STAR) or (
                isinstance(x, e.AgentCallFinished) and x.role == Role.S3_STAR and not x.ok and x.cost_usd > 0)
    return False


def diagnose(state: ProjectState, uid: str, now: datetime) -> e.BudgetRequested | None:
    """For a `stuck` unit: the request its parent's S3 judges. None when it was asked already: then it is the human's."""
    parent = state.units[uid].parent_id
    if parent is None or over(state, uid) or not stuck(state, uid):
        return None
    last = next((x for x in reversed(state.history) if isinstance(x, (e.BudgetAllocated, e.ReserveDrawn,
                 e.BudgetRequestDecided)) and x.unit_id == uid), None)
    if isinstance(last, e.BudgetRequestDecided):
        return None
    amount = {d: min(_want(state, uid, d), getattr(ledger.can_give(state, uid), d)) for d in DIMS}
    return e.BudgetRequested(ts=now, project_id=state.project.id, unit_id=uid, request_id=f"stuck-{last.seq}",
                             amount=_bundle(amount), reason="Sutra asks, not the unit: it used its last top-up and "
                             "nothing new was delivered, checked or reported since. Find out why before you give it more.")


def _want(state: ProjectState, uid: str, dim: str) -> float:
    """What a unit should have to go on: a quarter of its contract, or a bit more than its biggest call."""
    contract, b = state.contracts.get(uid), state.budgets[uid]
    share = getattr(contract.budget if contract and not state.children.get(uid) else b.allocated - b.delegated, dim)
    floor = ledger.TURNS_FLOOR if dim == "turns" else FLOOR_COST_SHARE * total(state, dim)
    return max(share / 4, min(1.25 * _peak(state, uid, dim), share / 2), floor)


def fund(state: ProjectState, uid: str, now: datetime, calling: Collection[str] = ()) -> list[e.EventBase] | None:
    """Events that move budget to `uid` so it can go on. None when the others haven't enough to spare, or the unit is
    `over` or `stuck`. Units in `calling` give nothing: their running call may spend all they had when it began. The
    units above still do, beyond what they keep for their own work, or every unit would wait for its parent's calls."""
    if over(state, uid) or stuck(state, uid):
        return None
    chain = state.ancestors(uid)
    others = [u for u in state.budgets if u != uid and u not in calling and u not in chain and u in state.units]
    done = [u for u in others if state.units[u].state in DONE]
    working = [u for u in others if u not in done]
    taken: dict[str, dict[str, float]] = {}
    for dim in DIMS:
        want = _want(state, uid, dim)
        need = want - left(state, uid, dim)
        spare = {u: surplus(state, u, dim) for u in (*chain, *others)}
        for units, contingency in ((chain, False), (done, True), (chain, True), (working, True)):
            for u in units:
                got = taken.setdefault(u, dict.fromkeys(DIMS, 0))
                most = spare[u] if contingency else min(spare[u], getattr(state.budgets[u].available, dim))
                amount = min(need, most - got[dim])
                if dim == "turns":  # whole turns, never more than it can spare
                    amount = min(math.ceil(amount), int(most - got[dim]))
                if amount > 1e-9:
                    got[dim] += amount
                    need -= amount
        if want <= 0 or need > want / 2 or ledger.for_work(state, dim) < want / 2:
            return None
    return _moves(state, uid, chain, taken, now)


def _moves(state: ProjectState, uid: str, chain: list[str], taken: dict[str, dict[str, float]],
           now: datetime) -> list[e.EventBase]:
    """What each unit gives, as one event per step in the tree: up to the first unit above both, then down."""
    up: dict[str, dict[str, float]] = {}  # unit -> what passes from it to its parent
    down: dict[str, dict[str, float]] = {}  # unit on the way to uid -> what it gets from its parent
    way = [uid, *chain]
    for giver, amounts in taken.items():
        path = [giver, *state.ancestors(giver)]
        meet = next(u for u in path if u in way)
        for steps, flow in ((path[:path.index(meet)], up), (way[:way.index(meet)], down)):
            for u in steps:
                here = flow.setdefault(u, dict.fromkeys(DIMS, 0))
                for dim in DIMS:
                    here[dim] += amounts[dim]
    out: list[e.EventBase] = []
    at = {"ts": now, "project_id": state.project.id}
    for u in sorted(up, key=lambda x: -state.units[x].depth):
        if any(up[u].values()):
            out.append(e.BudgetReturned(**at, unit_id=u, to_unit_id=state.units[u].parent_id, amount=_bundle(up[u])))
    for u in sorted(down, key=lambda x: state.units[x].depth):
        parent = state.units[u].parent_id
        # from what the parent could hand out first, then from the reserve it keeps for this
        keeps = state.budgets[parent].reserve + state.budgets[parent].own
        came = [up.get(c, {}) for c in state.children.get(parent, [])] + [down.get(parent, {})]
        if u == uid:  # and what it overspent, which its parent has already paid
            came.append({d: getattr(state.budgets[uid].overrun, d) for d in DIMS})
            down[u] = {d: down[u][d] + came[-1][d] for d in DIMS}
        free = {d: max(0, left(state, parent, d) + sum(x.get(d, 0) for x in came) - getattr(keeps, d)) for d in DIMS}
        plain = {d: min(down[u][d], free[d]) for d in DIMS}
        rest = {d: down[u][d] - plain[d] for d in DIMS}
        if any(x > 1e-9 for x in plain.values()):
            out.append(e.BudgetAllocated(**at, unit_id=u, from_unit_id=parent, amount=_bundle(plain),
                                         reserve=BudgetBundle.zero()))
        if any(x > 1e-9 for x in rest.values()):
            out.append(e.ReserveDrawn(**at, unit_id=u, from_unit_id=parent, amount=_bundle(rest), reason=MOVED))
    return out


def _bundle(amounts: dict[str, float]) -> BudgetBundle:
    return BudgetBundle(cost_usd=amounts["cost_usd"], turns=int(amounts["turns"]), seconds=0)


# ---------------------------------------------------------------- the whole project
def seconds_left(state: ProjectState, now: datetime) -> float | None:
    end = ledger.deadline(state, state.project.root_unit_id)
    return None if end is None else (end - state.clock_now(now)).total_seconds()


def project_low(state: ProjectState, threshold: float, now: datetime) -> list[str]:
    """What the whole project is nearly out of: "cost_usd", "turns", "seconds"."""
    low = []
    for dim in DIMS:
        have = total(state, dim)
        rest = ledger.project_left(state, dim)
        biggest = max((getattr(x.amount, dim) for x in state.history if isinstance(x, e.BudgetConsumed)), default=0)
        if ledger.for_work(state, dim) <= 0 or rest < threshold * have or rest < min(biggest, have / 4):
            low.append(dim)
    time = seconds_left(state, now)
    if time is not None and time < threshold * total(state, "seconds"):
        low.append("seconds")
    return low


def gone(state: ProjectState, now: datetime) -> list[str]:
    """What the whole project has nothing left of."""
    time = seconds_left(state, now)
    return [d for d in DIMS if ledger.for_work(state, d) <= 0] + ["seconds"] * (time is not None and time <= 0)


def top_up(state: ProjectState, low: list[str], now: datetime) -> BudgetBundle:
    """What "add budget" adds: half of the approved budget in what is running out, and what was overspent."""
    root = state.project.root_unit_id
    contract = state.contracts.get(root)
    base = contract.budget if contract and contract.budget.turns else state.budgets[root].allocated
    add = {d: TOP_UP_SHARE * getattr(base, d) + max(0, -ledger.project_left(state, d)) if d in low else 0
           for d in DIMS}
    seconds = max(MIN_TOP_UP_SECONDS, int(TOP_UP_SHARE * base.seconds)) if "seconds" in low else 0
    return BudgetBundle(cost_usd=round(add["cost_usd"], 2), turns=int(add["turns"] + 0.5), seconds=seconds)


def ask(state: ProjectState, low: list[str], now: datetime) -> tuple[str, str, BudgetBundle]:
    """The one question: its title, its text, and what "add budget" would add. Nothing is `low` when the project has
    budget but a unit is `over`; then the top-up is that unit's contract again."""
    add, title, why = top_up(state, low, now), TITLE, []
    for u in (x for x in state.units if not low and state.units[x].state not in DONE and over(state, x)):
        name, b, had = state.units[u].title, state.budgets[u].spent, state.contracts[u].budget
        title = f"{name} keeps using budget"
        why.append(f"{name} has used ${b.cost_usd:.2f} and {b.turns} turns. It was planned at ${had.cost_usd:.2f} "
                   f"and {had.turns} turns. It may be stuck, so it gets no more without your word.")
        add += BudgetBundle(cost_usd=had.cost_usd, turns=had.turns, seconds=0)
    units = [u for u in state.units.values() if u.parent_id is not None] or list(state.units.values())
    finished = [u.title for u in units if u.state in DONE]
    open_ = [u for u in units if u.state not in DONE]
    time = seconds_left(state, now)
    all_time = total(state, "seconds")
    lines = [*why, f"Spent: ${spent(state, 'cost_usd'):.2f} of ${total(state, 'cost_usd'):.2f}, "
             f"{spent(state, 'turns')} of {total(state, 'turns')} turns"
             + (f", {_minutes(min(all_time, all_time - time))} of {_minutes(all_time)}." if time is not None else "."),
             f"Done: {', '.join(finished) or 'nothing yet'}.",
             f"Left: {', '.join(u.title for u in open_) or 'the final check'}."]
    for u in open_ + ([state.root] if state.root not in units else []):
        last = next((a.result for a in reversed(state.audits.get(u.id, []))), None)
        if last is not None and not last.passed:
            failed = "; ".join(f"{r.criterion_id}: {r.evidence[:120]}" for r in last.results if not r.passed)
            lines.append(f"Last failed check of {u.title}: {failed or last.summary[:120]}.")
    added = [x.amount for x in state.history if isinstance(x, e.BudgetToppedUp)]
    if added:
        lines.append(f"Added so far: {said(sum(added, BudgetBundle.zero()))}.")
    lines += ["", f"\"{ADD}\" adds {said(add)} and the work goes on.",
              f"\"{DELIVER}\" hands over the files as they are, marked unfinished.",
              "\"stop\" ends the project. Its files are kept, marked unfinished."]
    return title, "\n".join(lines), add


def _minutes(seconds: float) -> str:
    return f"{round(seconds / 60)} min"


def said(b: BudgetBundle) -> str:
    parts = [f"${b.cost_usd:.2f}" if b.cost_usd else "", f"{b.turns} turns" if b.turns else "",
             _minutes(b.seconds) if b.seconds else ""]
    return ", ".join(p for p in parts if p) or "nothing"
