"""Checks on the events a role driver proposes, before the engine appends them.

Drivers decide; the engine enforces the hard limits: the depth cap, budgets carved only
from what the parent doesn't keep, and child policies that only narrow. A refused event is dropped and replaced by
an algedonic signal, so nothing past a limit ever enters the log.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from sutra.core import events as e
from sutra.core.domain import BudgetBundle, ProjectStatus
from sutra.core.settings import Settings
from sutra.orchestrator.signals import SignalSpec
from sutra.store.projection import ProjectState


@dataclass
class GuardResult:
    accepted: list[e.EventBase] = field(default_factory=list)
    signals: list[SignalSpec] = field(default_factory=list)
    refused: list[tuple[e.EventBase, str]] = field(default_factory=list)


def check(state: ProjectState, events: list[e.EventBase], settings: Settings) -> GuardResult:
    """Validate a driver's events in order, tracking units and budgets they create along the way."""
    out = GuardResult()
    depth = {uid: u.depth for uid, u in state.units.items()}
    parents = {uid: u.parent_id for uid, u in state.units.items()}
    policies = dict(state.policies)
    has = {uid: b.remaining for uid, b in state.budgets.items()}
    keeps = {uid: b.reserve + b.own for uid, b in state.budgets.items()}
    overrun = {uid: b.overrun for uid, b in state.budgets.items()}  # already taken from what the parent `has`
    refused_units: set[str] = set()

    def refuse(ev: e.EventBase, why: str, signal: SignalSpec | None) -> None:
        out.refused.append((ev, why))
        if signal is not None:
            out.signals.append(signal)

    for ev in events:
        if ev.project_id != state.project.id:
            refuse(ev, "event for another project", None)
            continue
        if ev.unit_id in refused_units:
            refuse(ev, f"unit {ev.unit_id} was refused", None)
            continue
        match ev:
            case e.UnitCreated(unit_id=uid, parent_id=pid, policy=policy):
                if uid in depth:
                    refuse(ev, f"unit {uid} already exists", None)
                    refused_units.add(uid)
                    continue
                if pid is None or pid not in depth:
                    refuse(ev, "a child unit needs an existing parent", None)
                    refused_units.add(uid)
                    continue
                if depth[pid] + 1 > settings.max_depth:
                    refuse(ev, "depth cap", SignalSpec(pid, e.AlgedonicTrigger.LIMIT_EXCEEDED,
                                                      f"A child of {state.units.get(pid).title if pid in state.units else pid} "
                                                      f"would exceed the depth cap of {settings.max_depth}",
                                                      "A split would exceed the depth cap"))
                    refused_units.add(uid)
                    continue
                if pid in policies and not policy.narrows(policies[pid]):
                    refuse(ev, "child identity widens its parent's policy", SignalSpec(
                        pid, e.AlgedonicTrigger.POLICY_VIOLATION,
                        f"The child identity proposed for {ev.title} grants more than its parent's policy",
                        "A child identity widens the policy"))
                    refused_units.add(uid)
                    continue
                ev = ev.model_copy(update={"depth": depth[pid] + 1})
                depth[uid] = depth[pid] + 1
                parents[uid] = pid
                policies[uid] = policy
            case e.ChildIdentityWritten(unit_id=uid, policy=policy, written_by=writer):
                pid = parents.get(uid)
                if uid not in depth or pid is None:
                    refuse(ev, "a child identity needs an existing child unit", None)
                    continue
                if writer != pid:
                    refuse(ev, f"only {pid}'s S5 writes {uid}'s identity", None)
                    continue
                if not policy.narrows(policies[pid]):
                    refuse(ev, "child identity widens its parent's policy", SignalSpec(
                        pid, e.AlgedonicTrigger.POLICY_VIOLATION,
                        f"The identity written for {state.units[uid].title if uid in state.units else uid} "
                        "grants more than its parent's policy", "A child identity widens the policy"))
                    continue
                policies[uid] = policy
            case e.BudgetPlanned(unit_id=uid, own=own, pot=pot):
                keeps[uid] = own + pot
            case e.BudgetAllocated(unit_id=uid, from_unit_id=pid, amount=amount):
                if pid is None:
                    refuse(ev, "only the engine allocates the project's top-level budget", None)
                    continue
                if parents.get(uid) != pid:
                    refuse(ev, f"{pid} is not the parent of {uid}", None)
                    continue
                over = overrun.pop(uid, BudgetBundle.zero())
                # time is never refused: a unit's seconds are an estimate, and handing them on takes nothing
                zero = BudgetBundle.zero()
                if not (amount - over).money().fits_within(has.get(pid, zero) - keeps.get(pid, zero)):
                    refuse(ev, "budget", SignalSpec(pid, e.AlgedonicTrigger.LIMIT_EXCEEDED,
                                                    f"Carving {uid}'s budget would exceed what its parent has left",
                                                    "Not enough budget for a new unit"))
                    refused_units.add(uid)
                    continue
                ev = ev.model_copy(update={"reserve": zero})  # a unit keeps something back only once it splits
                has[pid] -= (amount - over).money()
                has[uid] = has.get(uid, zero) + (amount - over)
            case e.ReserveDrawn() | e.BudgetReturned() | e.BudgetConsumed() | e.BudgetToppedUp():
                refuse(ev, "budget movements are the engine's (ledger)", None)
                continue
            case e.ProjectStatusChanged(status=status) if status != ProjectStatus.FAILED:
                refuse(ev, "only the engine moves a project to Running or Ready", None)
                continue
            case e.ProjectCreated() | e.ProjectPaused() | e.ProjectResumed() \
                    | e.ProjectCancelled() | e.RateLimitPaused() | e.RateLimitResumed() \
                    | e.AgentCallStarted() | e.RoleSplit() | e.AgentCallFinished() | e.ApprovalResolved():
                refuse(ev, f"{ev.type} is written by the engine", None)
                continue
        out.accepted.append(ev)
    if refused_units:  # all or nothing per unit: drop what was accepted before the refusal
        out.accepted = [ev for ev in out.accepted if ev.unit_id not in refused_units]
    return out


