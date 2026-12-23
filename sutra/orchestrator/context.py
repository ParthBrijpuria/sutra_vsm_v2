"""Builds the read model handed to role drivers: `sutra.core.views.UnitView` (Q-E1).

A fresh view is built from the projection for every `RoleDriver.handle` call, so drivers are
pure functions of (event, view) plus the agent calls they make. The view is engine-side: it
holds sibling and author ids that drivers must not put into a unit's prompt (ADR 0002).
"""

from __future__ import annotations

from datetime import datetime

from sutra.core.domain import BudgetBundle, UnitBudget
from sutra.core.settings import Settings
from sutra.core.views import ChildDelivery, InterfaceView, UnitView
from sutra.orchestrator import funding
from sutra.store.projection import ProjectState


def unit_view(state: ProjectState, unit_id: str, settings: Settings, now: datetime | None = None) -> UnitView:
    unit = state.units[unit_id]
    budget = state.budgets.get(unit_id) or _zero_budget()
    contract = state.contracts.get(unit_id)
    kids = state.children.get(unit_id, [])

    def iface(iid: str) -> InterfaceView | None:
        v = state.interfaces.get(iid)
        if v is None:
            return None
        return InterfaceView(spec=v.spec, published=v.published, path=v.path, problems=list(v.problems))

    pending = state.pending_splits.get(unit_id)
    time = funding.seconds_left(state, now) if now is not None else None
    return UnitView(
        project=state.project,
        unit=unit,
        contract=contract,
        policy=state.policies[unit_id],
        policy_chain=state.policy_chain(unit_id),
        identity=state.identity,
        intake_answers=list(state.intake_answers or []),
        intake_notes=state.intake_notes,
        attachments=list(state.attachments),
        analysis=state.analyses.get(unit_id),
        budget=budget,
        budget_total=budget.allocated,
        seconds_left=None if time is None else max(0, int(time)),
        parent_id=unit.parent_id,
        board=list(state.boards.get(unit.parent_id, [])) if unit.parent_id else [],
        own_board=list(state.boards.get(unit_id, [])),
        children=[state.units[c] for c in kids],
        child_contracts={c: state.contracts[c] for c in kids if c in state.contracts},
        child_deliveries={c: ChildDelivery(summary=state.submissions[c].summary, paths=list(state.submissions[c].paths))
                          for c in kids if c in state.submissions},
        provides=[v for v in (iface(i) for i in (contract.provides if contract else [])) if v],
        consumes=[v for v in (iface(i) for i in (contract.consumes if contract else [])) if v],
        open_conflicts=[c.conflict for c in state.conflicts.values() if c.on_unit == unit_id and not c.resolved],
        pending_split=pending.proposal if pending else None,
        audit_failures_in_row=state.audit_failures_in_row.get(unit_id, 0),
        rework_reason=state.rework_reason.get(unit_id),
        settings=settings,
        recent_events=state.recent_events(unit_id),
        history=list(state.history),
    )


def _zero_budget() -> UnitBudget:
    z = BudgetBundle.zero()
    return UnitBudget(allocated=z, reserve=z, delegated=z, spent=z)
