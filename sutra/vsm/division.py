"""When to divide work: one rule for a project's first structure and for a split proposed while working, at every level.

One worker is the default. A split is considered only for a limit a split can solve (`SPLITTABLE`), needs a sound plan
(`rubric.py`, `requirements.py`), and is weighed once more when that plan exists: S3 sees one worker and the plan side by
side, as counted here, and decides. S4's fit decides nothing. What the user asked for is binding and never comes here.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass

from sutra.core import events as ev
from sutra.core.documents import (
    SPLITTABLE, AcceptanceCriterion, Limit, LimitKind, Remedy, ResourceEstimate, S4Analysis, SplitProposal, SplitWeighing,
    Verdict,
)
from sutra.core.domain import BudgetBundle
from sutra.core.limits import is_new
from sutra.core.views import UnitRunner, UnitView
from sutra.vsm.requirements import ALWAYS_KEPT


# ---------------------------------------------------------------- what stops one worker
def splittable(limits: Iterable[Limit]) -> Limit | None:
    """The first limit that a split can solve."""
    return next((x for x in limits if x.kind in SPLITTABLE), None)


def calls_for_split(analysis: S4Analysis) -> bool:
    """Whether S4 sees a reason to design a split. An old answer names no remedy: then a splittable limit is enough."""
    return analysis.remedy in (None, Remedy.SPLIT) and splittable(analysis.limits) is not None


def reason_to_split(plan: SplitProposal, analysis: S4Analysis) -> Limit | None:
    """The limit a plan answers: the one it names if a split can solve it, else the one S4 found. When neither can be
    solved by a split there is nothing to weigh: one worker does the job, unless the user asked for the split."""
    return splittable([*filter(None, [plan.limit]), *analysis.limits])


NO_REASON = ("One worker does the whole job: the plan names nothing that stops one worker and that a split can solve ("
             + ", ".join(k.value for k in LimitKind if k in SPLITTABLE) + ")")


def _quotes(evidence: str, words: str) -> bool:
    """Whether the evidence quotes something out of `words`, in any language."""
    said = " ".join(words.split()).casefold()
    return any(" ".join(q.split()).casefold().strip(" .,") in said
               for q in re.findall(r"""(?=["'“”„‘’«»「」]([^"“”„«»「」]{3,}?)["'“”„‘’«»「」])""", evidence))


def split_problems(limits: Iterable[Limit | None], words: str) -> list[str]:
    """What to send back once about the reason to split: the plan's own limit first, then those S4 found. `words`: what
    the user said."""
    found = [x for x in limits if x is not None]
    limit = splittable(found)
    if limit is None:
        return ["a split needs a limit that a split can solve (" + ", ".join(k.value for k in LimitKind if k in SPLITTABLE)
                + "), with evidence from the job; anything else has a simpler remedy. Without one, one worker does it"]
    if limit.kind == LimitKind.TOO_SLOW and not any(_quotes(x.evidence, words) for x in found if x.kind == limit.kind):
        return ["too_slow counts only when the user stated a deadline or a wish for speed: quote their exact words for it, in "
                "quotation marks, in the evidence. If they said nothing of the kind, name another limit, or let one worker do it"]
    return []


# ---------------------------------------------------------------- one worker and the plan side by side
@dataclass
class Comparison:
    alone: BudgetBundle | None  # None: S4 gave no usable number
    divided: BudgetBundle
    extra_calls: int
    facts: str  # for S3


def _amount(b: BudgetBundle) -> str:
    return f"${b.cost_usd:.2f}, {b.turns} turns, {round(b.seconds / 60)} min"


def compare(plan: SplitProposal, alone: ResourceEstimate | None, criteria: Iterable[AcceptanceCriterion], places: int
            ) -> Comparison:
    """What both ways take, by the estimates: never what there is to spend. No number here decides."""
    one = alone.expected if alone is not None and not alone.problems() else None
    divided = plan.need(places)  # its time counts the splitting unit's own work, its money and turns don't
    if plan.own_work is not None:
        own = plan.own_work.expected
        divided = divided + BudgetBundle(cost_usd=own.cost_usd, turns=own.turns, seconds=0)
    n, join = len(plan.children), int(bool(plan.interfaces))
    extra = 2 * n + join
    lines = [f"- One worker: {_amount(one) if one else 'no usable estimate'}.",
             f"- The plan: {_amount(divided)}, with at most {places} working at once and the splitting unit's own work included.",
             f"- Management calls the split adds from here on: {extra} (each of the {n} units is formed and checked"
             + (", and you join the parts" if join else "") + "). Not counted: planning, the check of the whole, which one "
             "worker needs too, notices and rework."]
    ids = {c.id for c in criteria} - ALWAYS_KEPT
    for c in plan.children:
        if ids and ids <= {s for a in c.acceptance for s in a.serves}:
            lines.append(f'- "{c.title}" alone serves every criterion of the whole.')
    if guessed := plan.not_estimated():
        lines.append("- Not estimated, so what they take is a guess and the plan's numbers say little: " + "; ".join(guessed) + ".")
    elif one and one.cost_usd:
        big = max(plan.children, key=lambda c: c.budget.cost_usd)
        lines.append(f'- The biggest unit, "{big.title}", is {round(100 * big.budget.cost_usd / one.cost_usd)}% of what one '
                     "worker needs for everything.")
    return Comparison(one, divided, extra, "\n".join(lines))


async def weigh(driver, runner: UnitRunner, view: UnitView, plan: SplitProposal, analysis: S4Analysis,
                limit: Limit, criteria: Iterable[AcceptanceCriterion], unit_id: str) -> ev.SplitWeighed:
    """S3's last look at a sound plan with its `reason_to_split` (`driver` is an S3 driver): is it still worth dividing?
    `unit_id` would split."""
    c = compare(plan, analysis.alone, criteria, view.settings.max_concurrent_calls)
    w = await driver.decide(
        runner, view, "weigh_split", SplitWeighing, purpose="weigh split", whole=True,
        about_unit="" if unit_id == view.unit.id else unit_id, facts=c.facts, settled=plan.settled.strip() or "(nothing)",
        limit=f"{limit.kind.value}: {limit.evidence}")
    return ev.SplitWeighed(**driver.base(view, unit_id), decided_by=view.unit.id, limit=limit, weighing=w.model_copy(update={
        "alone": c.alone, "divided": c.divided, "extra_calls": c.extra_calls}))


# ---------------------------------------------------------------- when it stops
SENT_BACK = 2  # how often in a row a plan goes back to be corrected; after that it is taken if it can be used


def sent_back(history: Iterable[ev.EventBase], unit_id: str) -> int:
    """How often in a row this unit's plan was sent back to be corrected."""
    n = 0
    for e in history:
        if isinstance(e, ev.SplitDecided) and e.unit_id == unit_id:
            n = n + 1 if e.verdict.again else 0
    return n


def refused_before(history: Iterable[ev.EventBase], unit_id: str, limit: Limit | None) -> bool:
    """Whether this unit's last split for the same limit was refused and nothing `is_new` since, nor did its parent
    answer a reported limit with a split."""
    kind = limit.kind if limit else None
    proposed, refused = None, False
    for e in history:
        match e:
            case ev.SplitProposed() if e.unit_id == unit_id:
                proposed = e.proposal
            case ev.SplitDecided() if e.unit_id == unit_id and proposed is not None:
                refused = (e.verdict.verdict == Verdict.REJECT and not e.verdict.again
                           and (proposed.limit.kind if proposed.limit else None) == kind)
            case ev.LimitDecided(remedy=Remedy.SPLIT) if e.unit_id == unit_id:
                refused = False
            case _ if is_new(e, unit_id):
                refused = False
    return refused


__all__ = ["Comparison", "NO_REASON", "SENT_BACK", "calls_for_split", "compare", "reason_to_split", "refused_before", "sent_back",
           "split_problems", "splittable", "weigh"]
