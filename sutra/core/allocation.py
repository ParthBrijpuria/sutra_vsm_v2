"""Who gets what when a unit splits. Arithmetic only: S3 judges, this adds up.

Money and turns are worked out separately, so a shortage in one never lowers the other. Time isn't granted (it is a
schedule against the project's deadline), so every amount here has 0 seconds.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field

from sutra.core import events as e
from sutra.core.accounts import Accounts
from sutra.core.documents import ProposedChild, ResourceEstimate
from sutra.core.domain import BudgetBundle, UnitBudget
from sutra.core.events import Case

DIMS = ("cost_usd", "turns")
OWN = ""  # the splitting unit's own work, beside its children's keys
TURNS_FLOOR = 8  # fewer turns left than this is low, whatever the share (one integrate turn can take 13)
FLOOR_COST_SHARE = 0.02  # of the project's total: less than this isn't worth starting a call with
ONE_CALL = BudgetBundle(cost_usd=0.1, turns=TURNS_FLOOR, seconds=0)
REPLAN = "(replan)"  # ends the purpose of a call made only because a plan isn't feasible


@dataclass(frozen=True)
class Need:
    """An estimate: minimum <= expected <= high. `shares`: the named risks and the waited-for interfaces that would
    make it and other units run over together."""

    minimum: BudgetBundle
    expected: BudgetBundle
    high: BudgetBundle
    shares: frozenset[str] = frozenset()


@dataclass
class Allocation:
    grants: dict[str, BudgetBundle]
    own: BudgetBundle  # protected for the unit's own remaining work
    pot: BudgetBundle  # protected for whichever unit runs over
    unallocated: BudgetBundle
    cases: dict[str, Case] = field(default_factory=dict)
    short: BudgetBundle = field(default_factory=BudgetBundle.zero)  # missing for everyone's expected amount and the pot
    short_minimum: BudgetBundle = field(default_factory=BudgetBundle.zero)  # missing for everyone's minimum

    @property
    def feasible(self) -> bool:
        return Case.NOT_FEASIBLE not in self.cases.values()

    @property
    def amounts(self) -> dict:
        """The fields of `PlanAmounts`."""
        return {k: getattr(self, k) for k in e.PlanAmounts.model_fields}


def why(estimate: ResourceEstimate | None, grant: BudgetBundle) -> str:
    """Why a grant isn't the expected amount; empty when it is."""
    if estimate is None:
        return "no estimate: an even share of what isn't kept"
    said = []
    for dim, name in (("cost_usd", "money"), ("turns", "turns")):
        got = getattr(grant, dim)
        if got < getattr(estimate.minimum, dim) - 1e-9:
            said.append(f"{name}: under its minimum")
        elif got < getattr(estimate.expected, dim) - 1e-9:
            said.append(f"{name}: between its minimum and what is expected")
    return "; ".join(said)


def allocate(have: BudgetBundle, own: Need | None, children: dict[str, Need | None], *, fallback: float,
             counted: BudgetBundle | None = None, one_call: BudgetBundle = ONE_CALL) -> Allocation:
    """`have`: all the unit can still use or hand on. None: no estimate. `counted`: the part of this unit's own gap
    that its parent's pot already holds. `fallback`: the share protected at least when an estimate is missing.
    `one_call`: what a unit without an estimate needs at least."""
    by_dim, cases = {}, {}
    for dim in DIMS:
        cases[dim], by_dim[dim] = _one(dim, have, own, children, fallback, counted or BudgetBundle.zero(), one_call)

    def bundle(i: int, key: str | None = None) -> BudgetBundle:
        return BudgetBundle(seconds=0, **{d: by_dim[d][i] if key is None else by_dim[d][i][key] for d in DIMS})

    return Allocation({k: bundle(0, k) for k in children}, bundle(1), bundle(2), bundle(3), cases, bundle(4), bundle(5))


def _one(dim: str, have_all: BudgetBundle, own: Need | None, children: dict[str, Need | None], fallback: float,
         counted: BudgetBundle, one_call: BudgetBundle):
    have = getattr(have_all, dim)
    groups: dict[object, float] = {}
    for key, n in children.items():
        for group in (n.shares or {(key,)}) if n else ():  # a child that shares nothing is its own group
            groups[group] = groups.get(group, 0) + getattr(n.high, dim) - getattr(n.expected, dim)
    pot = max(0, max(groups.values(), default=0) - getattr(counted, dim))
    own_expected = getattr(own.expected, dim) if own else 0
    floor = 0 if own and all(children.values()) else getattr(have_all.scaled(fallback), dim)
    # a child without an estimate counts as an even share of what isn't protected, or at least of what the known minimums
    # leave. Its minimum is one call: a unit that can't start isn't funded
    least = sum(getattr(n.minimum, dim) for n in (own, *children.values()) if n)
    even = _part(max(0, have - min(max(floor, own_expected + pot), max(floor, least))), 1, max(1, len(children)))
    call = getattr(one_call, dim)
    needs = {k: (getattr(n.minimum, dim), getattr(n.expected, dim)) if n else (call, max(call, even)) for k, n in children.items()}
    own_need = (getattr(own.minimum, dim), own_expected) if own else (0, 0)

    case, got, got_pot = _share_out(have, {OWN: own_need, **needs}, pot)
    got_own = got.pop(OWN)
    if got_own + got_pot < floor:  # the children share what is left beside the fallback
        case, got, _ = _share_out(have - floor, needs, 0)
        got_own = min(own_expected, floor)
        got_pot = floor - got_own
    expected = sum(x for _, x in needs.values())
    want = max(own_expected + pot + expected, floor + expected, expected / (1 - fallback) if floor else 0)
    short = 0 if case == Case.EXPECTED else max(0, want - have)
    least = max(0, max(own_need[0], floor) + sum(m for m, _ in needs.values()) - have) if case == Case.NOT_FEASIBLE else 0
    return case, (got, got_own, got_pot, max(0, have - got_own - got_pot - sum(got.values())),
                  math.ceil(short) if dim == "turns" else short, least)


def _share_out(have, needs: dict[str, tuple], pot):
    low, expected = sum(m for m, _ in needs.values()), sum(x for _, x in needs.values()) + pot
    if expected <= have + 1e-9:
        return Case.EXPECTED, {k: x for k, (_, x) in needs.items()}, pot
    if low <= have + 1e-9:
        spare, gaps = max(0, have - low), expected - low
        return (Case.MINIMUM, {k: m + _part(x - m, spare, gaps) for k, (m, x) in needs.items()},
                _part(pot, spare, gaps))
    return Case.NOT_FEASIBLE, {k: _part(m, have, low) for k, (m, _) in needs.items()}, 0


def _part(x, of, whole):
    """x * of / whole; whole turns, rounded down."""
    return x * of // whole if all(isinstance(v, int) for v in (x, of, whole)) else x * of / whole


@dataclass(frozen=True)
class Terms:
    """What a unit that asks for more budget needs, from its own estimate of the whole job."""

    spent: BudgetBundle
    has: BudgetBundle  # what it can still use
    to_finish: BudgetBundle
    amount: BudgetBundle  # what it lacks of that; zero: it has enough
    least: BudgetBundle  # less than this doesn't help


def request_terms(budget: UnitBudget, estimate: ResourceEstimate) -> Terms:
    spent, has = budget.spent.money(), budget.remaining.money()
    to_finish = estimate.expected.money() - spent
    return Terms(spent, has, to_finish, to_finish - has, estimate.minimum.money() - spent - has)


# ---------------------------------------------------------------- from the log
def job_estimate(history: Sequence[e.EventBase], uid: str) -> ResourceEstimate | None:
    """The latest estimate of the unit's whole job."""
    return next((x.estimate for x in reversed(history) if isinstance(x, e.EstimateRecorded) and x.unit_id == uid
                 and not x.own_work), None)


def _need(est: ResourceEstimate | None, waits_for: Iterable[str] = (), used: BudgetBundle | None = None) -> Need | None:
    used = used or BudgetBundle.zero()
    return est and Need(est.minimum - used, est.expected - used, est.high - used, frozenset(
        [*(r.strip().lower() for r in est.shared_risks), *(f"interface {i}" for i in waits_for)]))


def _covered(history: Sequence[e.EventBase], uid: str) -> BudgetBundle:
    """How much of the unit's own gap the pots above it hold already. A pot is smaller by what the ones above it cover."""
    accounts, chain, got = Accounts.of(history), [uid], BudgetBundle.zero()
    while chain[-1] in accounts.parents:
        chain.append(accounts.parents[chain[-1]])
    for above, u in reversed([*zip(chain[1:], chain)]):
        job = job_estimate(history, u)
        gap, got = job.high - job.expected if job else BudgetBundle.zero(), got + accounts.budgets[above].reserve
        got = BudgetBundle(cost_usd=min(gap.cost_usd, got.cost_usd), turns=min(gap.turns, got.turns), seconds=0)
    return got


def _total(history: Sequence[e.EventBase]) -> float:
    """The project's budget in dollars."""
    return sum(x.budget.cost_usd if isinstance(x, e.ProjectCreated) else x.amount.cost_usd for x in history
               if isinstance(x, (e.ProjectCreated, e.BudgetToppedUp)))


def plan(history: Sequence[e.EventBase], uid: str, have: BudgetBundle, children: dict[str, ProposedChild],
         own_work: ResourceEstimate | None = None, *, fallback: float, running: Iterable[str] = ()) -> Allocation:
    """`allocate` for the new `children` of unit `uid`. The only place grants come from: the drivers look at what the
    engine will do. `have`: what the unit has left, and what it gets for this. `running`: its units still at work;
    they have their budget already, and the pot covers them too."""
    used = BudgetBundle.zero()
    if own_work is None:  # another unit for one that has split before: what is left of its own work then
        for x in history:
            if x.unit_id == uid and isinstance(x, e.EstimateRecorded) and x.own_work:
                own_work = x.estimate
            elif x.unit_id == uid and isinstance(x, e.BudgetConsumed) and own_work is not None:
                used += x.amount
    needs = {k: _need(c.estimate, c.consumes) for k, c in children.items()}
    zero = BudgetBundle.zero()
    for k in running:
        if (n := _need(job_estimate(history, k))) is not None:
            needs[f"running {k}"] = Need(zero, zero, n.high - n.expected, n.shares)
    out = allocate(have.money(), _need(own_work, used=used), needs, fallback=fallback, counted=_covered(history, uid),
                   one_call=ONE_CALL.model_copy(update={"cost_usd": FLOOR_COST_SHARE * _total(history)}))
    out.grants = {k: out.grants[k] for k in children}
    return out


def may_replan(history: Sequence[e.EventBase], share: float) -> bool:
    """Whether the calls made only to replan have cost less than their share of the project's budget."""
    calls = {x.call_id for x in history if isinstance(x, e.AgentCallStarted) and x.purpose.endswith(REPLAN)}
    spent = sum(x.cost_usd for x in history if isinstance(x, e.AgentCallFinished) and x.call_id in calls)
    return spent == 0 or spent < share * _total(history)
