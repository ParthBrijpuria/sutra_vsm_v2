"""Feasibility of the structure the user stated (intake redesign, decision 11).

A user structure that can't be done as stated is never changed silently: each problem becomes a DesignWarning on
the design proposal, with quick fixes the approval screen offers (raise the budget, use N units, let Sutra decide).
Budget scaling still applies, but it is listed.
"""

from __future__ import annotations

import math

from sutra.core.documents import DesignWarning, QuickFix, QuickFixKind, SplitProposal, UserStructure
from sutra.core.domain import BudgetBundle

FLOOR_COST = 1.0  # USD per unit below which a unit can hardly do anything (the spec's example)
FLOOR_TURNS = 50


def _units(us: UserStructure) -> int:
    top = len(us.units) or us.count
    return top + sum(len(v) for v in us.sub_splits.values())


def _decide() -> QuickFix:
    return QuickFix(kind=QuickFixKind.SUTRA_DECIDES, label="Let Sutra decide the structure")


def _raise(total: BudgetBundle, factor: float) -> QuickFix:
    new = BudgetBundle(cost_usd=math.ceil(total.cost_usd * factor), turns=math.ceil(total.turns * factor),
                       seconds=math.ceil(total.seconds * factor))
    return QuickFix(kind=QuickFixKind.RAISE_BUDGET, label=f"Raise the budget to ${new.cost_usd:.0f}", budget=new)


def warnings(us: UserStructure | None, *, available: BudgetBundle, total: BudgetBundle, max_depth: int,
             fixes: list[str] | None = None, differs: list[str] | None = None,
             requested: BudgetBundle | None = None) -> list[DesignWarning]:
    """Warnings for the design approval. `available` is what the root can carve, `total` the project's budget (what
    a raise replaces), `fixes` what Sutra fixed in the structure (normalise_proposal), `differs` where S3's structure
    still departs from the user's after its repair turn, `requested` the children's budgets before scaling."""
    out: list[DesignWarning] = []
    stated = us is not None and us.stated
    if stated and us.split:
        top = len(us.units) or us.count
        if 0 < top < 2:
            out.append(DesignWarning(code="too_few_units", text="A split needs at least two units; you asked for one.",
                                     fixes=[QuickFix(kind=QuickFixKind.USE_UNITS, label="Use 2 units", units=2),
                                            _decide()]))
        if us.sub_splits and max_depth < 2:
            out.append(DesignWarning(code="too_deep", text=f"The deeper splits go past the depth cap ({max_depth}).",
                                     fixes=[_decide()]))
        n = _units(us)
        if n >= 2:
            usable = BudgetBundle(cost_usd=available.cost_usd * 0.85, turns=int(available.turns * 0.85),
                                  seconds=available.seconds)
            per_cost, per_turns = usable.cost_usd / n, usable.turns / n
            if per_cost < FLOOR_COST or per_turns < FLOOR_TURNS:
                factor = max(FLOOR_COST / max(per_cost, 1e-9), FLOOR_TURNS / max(per_turns, 1e-9))
                fits = int(min(usable.cost_usd / FLOOR_COST, usable.turns / FLOOR_TURNS))
                quick = [_raise(total, factor)]
                if 2 <= fits < n:
                    quick.append(QuickFix(kind=QuickFixKind.USE_UNITS, label=f"Use {fits} units", units=fits))
                quick.append(_decide())
                out.append(DesignWarning(
                    code="budget_per_unit",
                    text=f"{n} units leave about ${per_cost:.2f} and {per_turns:.0f} turns each; that's too little.",
                    fixes=quick))
    if stated and differs:
        out.append(DesignWarning(code="differs", text="Sutra's structure differs from yours: " + "; ".join(differs),
                                 fixes=[_decide()]))
    scaled = [f for f in (fixes or []) if "scaled" in f]
    if scaled:
        quick = []
        if requested is not None and available.cost_usd > 0:
            need = max(requested.cost_usd / max(available.cost_usd * 0.85, 1e-9),
                       requested.turns / max(available.turns * 0.85, 1e-9))
            if need > 1:
                quick.append(_raise(total, need))
        out.append(DesignWarning(code="scaled", text="Units' budgets were scaled down to fit the budget.", fixes=quick))
    return out


def requested_budget(proposal: SplitProposal | None) -> BudgetBundle | None:
    if proposal is None:
        return None
    total = BudgetBundle.zero()
    for c in proposal.children:
        total = total + c.budget
    return total


__all__ = ["FLOOR_COST", "FLOOR_TURNS", "requested_budget", "warnings"]
