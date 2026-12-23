"""A worker's budget request.

The fit judges the job only. A worker whose job is fine for one agent but whose budget is short calls `request_budget`
(`BudgetRequested`) instead of splitting. It gives a new estimate of its whole job; code works out the amount. Its
parent's S3 (by parent link, at any depth) decides in one turn, `judge_budget_request`: grant it all, grant part, or
refuse, with a reason. The engine moves what is granted from the parent, and on up the parent links for what the parent
lacks; a unit with no parent has nobody to ask, and the engine answers for it.
"""

from __future__ import annotations

from sutra.core import events as ev
from sutra.core.allocation import REPLAN, request_terms
from sutra.core.domain import ProjectStatus, Role
from sutra.core.views import UnitRunner, UnitView
from sutra.vsm import render
from sutra.vsm.decisions import BudgetDecision, BudgetGrant
from sutra.vsm.drivers.base import BaseDriver
from sutra.vsm.drivers.splits import above
from sutra.vsm.feasibility import covers, money
from sutra.vsm.history import unit_budget


def pending(history, unit_id: str, request_id: str) -> bool:
    return not any(isinstance(e, ev.BudgetRequestDecided) and e.unit_id == unit_id and e.request_id == request_id
                   for e in history)


class BudgetRequestDriver(BaseDriver):
    role = Role.S3
    trigger_types = ("budget_requested",)

    def target_unit(self, event, state) -> str | None:
        unit = state.units.get(event.unit_id) if event.unit_id else None
        return unit.parent_id if unit else None

    async def handle(self, event, view: UnitView, runner: UnitRunner) -> list:
        if view.project.status != ProjectStatus.RUNNING or not isinstance(event, ev.BudgetRequested):
            return []
        child = event.unit_id
        kids = {c.id: c for c in view.children}
        if child not in kids or not pending(view.history, child, event.request_id):
            return []  # not this unit's worker, or the engine already answered (nobody above could pay)
        can_give, asked = above(view, agreed=True), event.amount

        def check(d: BudgetDecision) -> list[str]:
            if d.decision == BudgetGrant.REFUSE:
                return []
            give = asked if d.decision == BudgetGrant.ALL else d.amount
            if give is None:
                return ["grant_part needs amount: what you give"]
            problems = []
            if d.decision == BudgetGrant.PART and not covers(asked, give):
                problems.append(f"grant_part gives less than asked ({render.budget(asked)}); to give it all, grant_all")
            if event.least is not None and not covers(give, event.least):
                problems.append(f"less than {money(event.least)} doesn't get it to the end: give at least that, or refuse")
            if not covers(can_give, give):
                problems.append(f"this unit and the units above can give only {render.budget(can_give)}: grant part "
                                "or refuse")
            return problems

        d = await self.decide(runner, view, "judge_budget_request", BudgetDecision,
                              purpose="judge budget request" + f" {REPLAN}" * event.request_id.startswith("plan-"),
                              check=check, about_unit=child, whole=True, child=kids[child].title,
                              child_contract=render.contract(view.child_contracts.get(child)),
                              child_budget=render.unit_budget(unit_budget(view.history, child)),
                              amount=money(asked), reason=event.reason,
                              details=self._details(event, view), can_give=render.budget(can_give))
        granted = None if d.decision == BudgetGrant.REFUSE else asked if d.decision == BudgetGrant.ALL else d.amount
        return [ev.BudgetRequestDecided(**self.base(view, child), request_id=event.request_id, granted=granted,
                                        reason=d.reason, decided_by=view.unit.id)]

    @staticmethod
    def _details(event: ev.BudgetRequested, view: UnitView) -> str:
        """What the unit said and what follows from it. Empty when Sutra asks, and in old logs."""
        if event.estimate is None:
            return ""
        terms = request_terms(unit_budget(view.history, event.unit_id), event.estimate)
        return "\n".join([
            f"Done: {event.done}", f"Left to do: {event.left}", f"Without it: {event.if_refused}",
            f"Used so far: {money(terms.spent)}. To finish, by its new estimate: {money(terms.to_finish)}.",
            f"Less than {money(event.least)} more doesn't get it to the end." if event.least.cost_usd or event.least.turns
            else "It can finish with what it has only if everything goes right."])


__all__ = ["BudgetRequestDriver"]
