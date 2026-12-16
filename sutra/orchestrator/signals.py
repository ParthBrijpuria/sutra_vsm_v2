"""The five algedonic triggers (Q21), detected from events and the projection.

Detection is pure: it returns `SignalSpec`s. The engine turns each into an
`AlgedonicSignalRaised` plus a signal `ApprovalRequested`, and the unit's work (and its
subtree's) waits until the human decides. S3-S4 deadlock is detected by the VSM drivers
(S5 raises it); every other trigger is detected here.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from sutra.core import events as e
from sutra.core.domain import BudgetBundle
from sutra.core.settings import Settings
from sutra.orchestrator import ledger
from sutra.store.projection import ProjectState

GRANT = "grant"
DENY = "deny"
CONTINUE = "continue"
STOP = "stop"


@dataclass
class SignalSpec:
    unit_id: str | None
    trigger: e.AlgedonicTrigger
    detail: str
    title: str
    options: list[str] = field(default_factory=lambda: [CONTINUE, STOP])
    veto_dispatch: bool = False  # don't wake the drivers for the triggering event


def low_budget(state: ProjectState, unit_id: str, settings: Settings, reason: str = "") -> SignalSpec | None:
    if unit_id in state.low_budget_signalled or unit_id not in state.budgets:
        return None
    frac = ledger.remaining_fraction(state, unit_id)
    if not reason and frac >= settings.thresholds.low_budget_fraction:
        return None
    unit = state.units[unit_id]
    can_grant = unit.parent_id is not None and not ledger.is_zero(state.budgets[unit.parent_id].reserve)
    detail = reason or f"{unit.title} has {frac:.0%} of its budget left"
    if can_grant:
        detail += f". Grant more from {state.units[unit.parent_id].title}'s reserve?"
    return SignalSpec(unit_id=unit_id, trigger=e.AlgedonicTrigger.LOW_BUDGET, detail=detail,
                      title=f"{unit.title} is low on budget",
                      options=[GRANT, DENY] if can_grant else [CONTINUE, STOP])


def detect(state: ProjectState, ev: e.EventBase, settings: Settings) -> list[SignalSpec]:
    """Signals caused by `ev`, given the state with `ev` already applied."""
    out: list[SignalSpec] = []
    match ev:
        case e.BudgetConsumed(unit_id=uid) if uid:
            if (s := low_budget(state, uid, settings)) is not None:
                out.append(s)
        case e.PolicyViolationBlocked(unit_id=uid, tool_name=tool, detail=detail):
            title = state.units[uid].title if uid in state.units else "A unit"
            out.append(SignalSpec(uid, e.AlgedonicTrigger.POLICY_VIOLATION, f"{tool}: {detail}",
                                  f"{title} tried to act outside the policy"))
        case e.AuditCompleted(result=result) if not result.passed:
            n = state.audit_failures_in_row.get(result.unit_id, 0)
            if n == settings.thresholds.repeated_audit_failures and result.unit_id in state.units:
                title = state.units[result.unit_id].title
                out.append(SignalSpec(result.unit_id, e.AlgedonicTrigger.REPEATED_AUDIT_FAILURE,
                                      f"Audit failed {n} times in a row: {result.summary}",
                                      f"{title} keeps failing its audit"))
        case e.SplitProposed(unit_id=uid, proposal=proposal) if uid in state.units:
            unit = state.units[uid]
            if unit.depth + 1 > settings.max_depth:
                out.append(SignalSpec(uid, e.AlgedonicTrigger.LIMIT_EXCEEDED,
                                      f"Splitting {unit.title} would go below the depth cap of {settings.max_depth}",
                                      "A split would exceed the depth cap", veto_dispatch=True))
            else:
                total = sum((c.budget for c in proposal.children), BudgetBundle.zero())
                if not ledger.split_fits(state, uid, total):
                    out.append(SignalSpec(uid, e.AlgedonicTrigger.LIMIT_EXCEEDED,
                                          f"The split of {unit.title} needs more budget than it has left",
                                          "Not enough budget to split", veto_dispatch=True))
    return out
