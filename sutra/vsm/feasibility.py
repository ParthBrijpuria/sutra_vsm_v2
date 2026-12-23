"""Feasibility of the structure the user stated (intake redesign, decision 11).

A user structure that can't be done as stated is never changed silently: each problem becomes a DesignWarning on
the design proposal, with quick fixes the approval screen offers (raise the budget, use N units, let Sutra decide).
A plan the budget doesn't carry says so too, whoever made it, and so does one that doesn't fit in time.
"""

from __future__ import annotations

import math
from collections.abc import Sequence

from sutra.core.allocation import Allocation
from sutra.core.documents import DesignWarning, Limit, QuickFix, QuickFixKind, SplitProposal, UserStructure
from sutra.core.domain import BudgetBundle
from sutra.core.events import Case


def _decide() -> QuickFix:
    return QuickFix(kind=QuickFixKind.SUTRA_DECIDES, label="Let Sutra decide the structure")


def covers(have: BudgetBundle, asked: BudgetBundle) -> bool:
    """Whether `have` pays for `asked`: money and turns. Time is a deadline everyone shares (`time_problem`)."""
    return asked.cost_usd <= have.cost_usd + 1e-9 and asked.turns <= have.turns


def money(b: BudgetBundle) -> str:
    """Only what there is any of."""
    return ", ".join([f"${b.cost_usd:.2f}"] * (b.cost_usd > 0) + [f"{b.turns} turns"] * (b.turns > 0)) or "nothing"


def with_time(b: BudgetBundle, view) -> BudgetBundle:
    """`b` with the time until the project's deadline: no unit's own seconds limit it."""
    left = view.seconds_left if view.seconds_left is not None else view.budget.available.seconds
    return b.model_copy(update={"seconds": max(0, left)})


def _minutes(seconds: int) -> int:
    return math.ceil(seconds / 60)


def time_problem(plan: SplitProposal, seconds_left: int, places: int) -> str | None:
    """What to say when the plan's schedule is longer than the time left; None when it fits."""
    need = plan.need(places).seconds
    if need <= seconds_left:
        return None
    return (f"The plan needs about {_minutes(need)} min with {places} working at once, and {seconds_left // 60} min are "
            "left until the project's deadline.")


NOT_FEASIBLE = "The plan isn't feasible"  # starts the one problem that makes a repair turn a replan


def _names(plan: Allocation, case: Case) -> str:
    return " and ".join(n for d, n in (("cost_usd", "money"), ("turns", "turns")) if plan.cases[d] == case)


def more(short: BudgetBundle, have: BudgetBundle) -> str:
    """How far off, for a turn that estimates: shares only, so it can look for a cheaper way without seeing the budget."""
    return " and ".join(f"{max(1, round(100 * min(9.99, getattr(short, d) / max(getattr(have, d), 1e-9))))}% more {name}"
                        for d, name in (("cost_usd", "money"), ("turns", "turns")) if getattr(short, d) > 0)


def replan(plan: Allocation, have: BudgetBundle) -> list[str]:
    """What sends a plan back once: even its minimums don't fit `have`. It says how far off, never the budget itself."""
    if plan.feasible:
        return []
    return [f"{NOT_FEASIBLE}: even at its minimum it needs about {more(plan.short_minimum, have)} than there is. Find a "
            "cheaper way to do it, or fewer units. Less money doesn't change what stops one worker, so it's no reason to "
            "switch between one worker and a split. If nothing cheaper is sound, keep the plan: the user then decides about "
            "the money. An estimate may change only because the plan changed"]


def _budget_warning(plan: Allocation, total: BudgetBundle, units: int, have: BudgetBundle, stated: bool) -> DesignWarning | None:
    if not any(getattr(plan.short, d) > 0 for d in ("cost_usd", "turns")):
        return None
    need = total.model_copy(update={"cost_usd": math.ceil((total.cost_usd + plan.short.cost_usd) * 100 - 1e-6) / 100,
                                    "turns": total.turns + plan.short.turns})
    said = [f"${need.cost_usd:.2f}"] * (plan.short.cost_usd > 0) + [f"{need.turns} turns"] * (plan.short.turns > 0)
    fixes = [QuickFix(kind=QuickFixKind.RAISE_BUDGET, budget=need, label=f"Raise to {' and '.join(said)} (expected need)")]
    if plan.feasible:
        return DesignWarning(code="underfunded", fixes=fixes, text=f"The {_names(plan, Case.MINIMUM)} covers what every "
                             "unit needs at least, but not what is expected: some may run short.")
    share = min(getattr(have, d) / max(1e-9, getattr(have, d) + getattr(plan.short_minimum, d)) for d in ("cost_usd", "turns"))
    if (fits := int(units * share)) >= 2:
        fixes.append(QuickFix(kind=QuickFixKind.USE_UNITS, label=f"Use {fits} units", units=fits))
    if stated:
        fixes.append(_decide())
    return DesignWarning(code="not_feasible", fixes=fixes, text=f"The {_names(plan, Case.NOT_FEASIBLE)} doesn't cover even "
                         f"the least this needs: {money(plan.short_minimum)} short. Going on may leave the work unfinished.")


def warnings(us: UserStructure | None, *, seconds_left: int, total: BudgetBundle, max_depth: int,
             differs: list[str] | None = None, plan: SplitProposal | None = None, places: int = 1,
             limits: Sequence[Limit] = (), funded: Allocation | None = None, have: BudgetBundle | None = None
             ) -> list[DesignWarning]:
    """Warnings for the design approval. `seconds_left`: until the deadline, `total` the project's budget (what a raise
    replaces), `differs` where S3's structure still departs from the user's after its repair turn,
    `plan` the structure, `places` how many calls run at once, `limits` what S4 says may stop one worker when
    one worker does it all, `funded` what each unit would get of what the root `have`s."""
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
    if limits:
        out.append(DesignWarning(code="limit", text="One worker does it all, but something may stop it: "
                                 + "; ".join(x.evidence.strip().rstrip(".") for x in limits) + "."))
    if stated and differs:
        out.append(DesignWarning(code="differs", text="Sutra's structure differs from yours: " + "; ".join(differs),
                                 fixes=[_decide()]))
    if funded is not None and (w := _budget_warning(funded, total, len(plan.children) if plan else 1, have, stated)):
        out.append(w)
    if plan is not None:
        if late := time_problem(plan, seconds_left, places):
            new = total.model_copy(update={"seconds": total.seconds + plan.need(places).seconds - seconds_left})
            out.append(DesignWarning(code="time", text=late, fixes=[QuickFix(
                kind=QuickFixKind.RAISE_BUDGET, budget=new, label=f"Raise the budget to {_minutes(new.seconds)} minutes")]
                if total.seconds else []))
    return out


__all__ = ["NOT_FEASIBLE", "covers", "money", "more", "replan", "time_problem", "warnings", "with_time"]
