"""Split judgement (Q5, Q8, Q20, Q25): the parent's S4 analyses a proposal and estimates how likely the unit
does its job well alone; the parent's S3 decides approve, reject or counter. The root has no parent: its own
S4 and S3 judge.

Applying an approved (or countered) split is mechanical and done by the engine
(UnitKindChanged, child units, budgets, contracts, interfaces); the parent's S5 then writes
each child identity (S5Driver).

A split that would exceed the depth cap is refused without an agent call. The engine raises the
limit_exceeded algedonic signal for it (Q21.5) and normally vetoes the dispatch altogether.
"""

from __future__ import annotations

from functools import partial

from sutra.core import allocation
from sutra.core import events as ev
from sutra.core.allocation import Allocation, may_replan
from sutra.core.documents import (
    RubricVerdict,
    SplitProposal,
    Verdict,
)
from sutra.core.domain import BudgetBundle, Role
from sutra.core.views import UnitRunner, UnitView
from sutra.vsm import feasibility, render
from sutra.vsm.decisions import FitAnalysis
from sutra.vsm.drivers.base import BaseDriver
from sutra.vsm.drivers.intake import USER_SPLIT, fit_budget, sutra_decides, user_sub_split
from sutra.vsm.history import Tree, unit_budget
from sutra.vsm.requirements import above_text, coverage_problems
from sutra.vsm.rubric import (
    budget_in_fit, check_proposal, check_verdict, cross_reference_conflicts, fit_problems, joint_criteria_in,
    normalise_proposal, process_criteria_in, queue_problems, slug,
)
from sutra.vsm.situation import user_words


def _matches(proposal, sub) -> bool:
    """The proposal's children are the user's units: the same number, each user title among the children's."""
    def same(a: str, b: str) -> bool:
        x, y = slug(a), slug(b)
        return x == y or x in y or y in x
    kids = proposal.children
    return len(kids) == len(sub) and all(any(same(u.title, c.title) for c in kids) for u in sub)


class SplitJudgeDriver(BaseDriver):
    """Runs on the parent of the proposing unit (S4 then S3 of that parent), or on the root for its own proposal."""

    role = Role.S3
    trigger_types = ("split_proposed",)

    def target_unit(self, event, state) -> str | None:
        unit = state.units.get(event.unit_id) if event.unit_id else None
        return (unit.parent_id or unit.id) if unit else None

    async def handle(self, event, view: UnitView, runner: UnitRunner) -> list:
        if not isinstance(event, ev.SplitProposed):
            return []
        proposer_id = event.unit_id
        own = proposer_id == view.unit.id  # the root splits its own job
        proposer = view.unit if own else next((c for c in view.children if c.id == proposer_id), None)
        if proposer is None:
            return []
        proposer_path = proposer.path
        fixes: list[str] = []
        proposal = normalise_proposal(event.proposal, proposer_id, proposer_path, fixes=fixes)
        child_depth = proposer.depth + 1
        cap = view.settings.max_depth

        if child_depth > cap:
            return self._refuse(view, proposer_id, "Sutra's safety limit on depth stops this split: the child units would "
                                f"sit at depth {child_depth} and the cap is {cap}. Keep working as one unit.")
        us = view.identity.user_structure if own and view.identity else None
        if us is not None and us.stated and not us.split and not sutra_decides(view.history):
            return self._refuse(view, proposer_id, "The user asked for one unit doing all the work. Keep working as one.")

        have = unit_budget(view.history, proposer_id).remaining
        seconds_left = feasibility.with_time(have, view).seconds
        can_give = BudgetBundle.zero() if own else above(view)

        def funded(p: SplitProposal) -> tuple[Allocation, BudgetBundle]:
            """What the engine will grant, and what the units above add for it: what they don't need, up to the shortage."""
            work_out = partial(allocation.plan, view.history, proposer_id, children={c.key: c for c in p.children},
                               own_work=p.own_work, fallback=view.settings.reserve_fraction)
            short = work_out(have=have).short
            give = BudgetBundle(cost_usd=min(short.cost_usd, can_give.cost_usd), turns=min(short.turns, can_give.turns),
                                seconds=0)
            return work_out(have=have + give), give

        def too_big(p: SplitProposal) -> list[str]:  # the one replan. The user's own split goes to the user instead
            plan, give = funded(p)
            return [] if sub or not may_replan(view.history, view.settings.replan_share) else feasibility.replan(plan, have + give)

        def late(p: SplitProposal) -> str | None:
            return feasibility.time_problem(p, seconds_left, view.settings.max_concurrent_calls)

        shortfall = " ".join(filter(None, [_shortfall(*funded(proposal), have), late(proposal)]))
        contract = view.contract if own else view.child_contracts.get(proposer_id)
        criteria = contract.acceptance if contract is not None else []
        contract_text = render.contract(contract) + above_text(view.history, proposer_id)
        sub = None if own else user_sub_split(view.history, proposer.title)
        if sub and _matches(proposal, sub) and not check_proposal(proposal):
            verdict = RubricVerdict(  # decision 9: the user's own split, approved without a model call
                verdict=Verdict.APPROVE, reason=" ".join(filter(None, [
                    f"{USER_SPLIT}; approved automatically.", late(proposal)])))
            return [ev.SplitDecided(**self.base(view, proposer_id), verdict=verdict, decided_by=view.unit.id)]

        found = await self.decide(runner, view, "split_analysis", FitAnalysis, role=Role.S4, about_unit=proposer_id,
                                  purpose="split analysis", advise=fit_budget, proposal=render.doc(proposal),
                                  contract=contract_text, shortfall=shortfall)
        analysis = found.plain().model_copy(update={"affected_unit_ids": [proposer_id]})
        axis = analysis.axes[0].name if analysis.axes else ""

        def check(v: RubricVerdict) -> list[str]:
            if v.counter is not None:
                v = v.model_copy(update={"counter": normalise_proposal(v.counter, proposer_id, proposer_path)})
                return check_verdict(v) + [f"counter-proposal: {p}" for p in process_criteria_in(v.counter)]
            return check_verdict(v)

        def advise(v: RubricVerdict) -> list[str]:
            # a split the user asked for isn't weighed against the fit, and a reject may have other reasons
            against = ([] if sub or v.verdict == Verdict.REJECT else fit_problems(analysis.fit, True))
            if v.verdict == Verdict.APPROVE:
                against += too_big(proposal)
            if v.counter is None:
                return against
            against += [f"counter-proposal: {p}" for p in v.counter.estimate_problems()]
            counter = normalise_proposal(v.counter, proposer_id, proposer_path)
            return against + [f"counter-proposal: {p}" for p in joint_criteria_in(counter) + queue_problems(counter)
                              + list(filter(None, [late(counter)])) + too_big(counter)
                              + cross_reference_conflicts(criteria, counter) + coverage_problems(criteria, counter)]

        problems = check_proposal(proposal)
        joint = (joint_criteria_in(proposal) + process_criteria_in(proposal)
                 + cross_reference_conflicts(criteria, proposal))
        if joint:
            notes_joint = ("\n\nCriteria that may not be checkable inside one child (if you approve, the children "
                           "can't verify them; counter with them rewritten instead):\n" + "\n".join(f"- {p}" for p in joint))
        else:
            notes_joint = ""
        if gaps := coverage_problems(criteria, proposal):
            notes_joint += ("\n\nAbout its own criteria (if you approve, it answers itself for each one no child serves):\n"
                            + "\n".join(f"- {p}" for p in gaps))
        if queue := queue_problems(proposal):
            notes_joint += "\n\nAbout its shape: " + queue[0] + "."
        if leaned := budget_in_fit(proposal.reason, "The worker's split"):
            notes_joint += "\n\nAbout its reason: " + leaned[0] + "."
        if unknown := [f'"{c.title}"' for c in proposal.children if c.estimate is None]:
            notes_joint += (f"\n\nNo usable estimate for {', '.join(unknown)}: what their work needs is unknown, "
                            "whatever their budget says.")
        if fixes:
            notes_joint += "\n\nSutra tidied the proposal: " + "; ".join(fixes) + "."
        notes = ("\n\nProblems Sutra found in the proposal (a proposal with these can't be approved as it "
                 "stands):\n" + "\n".join(f"- {p}" for p in problems)) if problems else ""
        verdict = await self.decide(
            runner, view, "judge_split", RubricVerdict, purpose="judge split", check=check, advise=advise,
            about_unit=proposer_id,
            request=user_words(view, whole=True), proposal=render.doc(proposal) + notes + notes_joint, contract=contract_text, analysis=render.doc(analysis),
            shortfall=shortfall, child_depth=child_depth, max_depth=cap,
            mid_work=("yes: " + (proposal.keep_completed_work or "work already done is kept"))
            if event.mid_work else "no",
        )
        verdict = verdict.model_copy(update={"fit": analysis.fit, "axis": axis})
        if verdict.counter is not None:
            said: list[str] = []
            counter = normalise_proposal(verdict.counter, proposer_id, proposer_path, fixes=said)
            verdict = verdict.model_copy(update={"counter": counter, "reason": verdict.reason + "".join(
                f"\n\nSutra: {s}." for s in said if s.startswith("no usable estimate"))})
        if verdict.verdict == Verdict.APPROVE and problems:
            verdict = verdict.model_copy(update={
                "verdict": Verdict.REJECT,
                "reason": f"{verdict.reason}\n\nRejected by Sutra: the proposal is not usable as it stands: "
                          + "; ".join(problems),
            })
        return [
            ev.AnalysisRecorded(**self.base(view, view.unit.id), analysis=analysis),
            ev.SplitDecided(**self.base(view, proposer_id), verdict=verdict, decided_by=view.unit.id),
        ]

    def _refuse(self, view: UnitView, proposer_id: str, reason: str) -> list:
        verdict = RubricVerdict(verdict=Verdict.REJECT, reason=reason)
        return [ev.SplitDecided(**self.base(view, proposer_id), verdict=verdict, decided_by=view.unit.id)]


def _shortfall(plan: Allocation, give: BudgetBundle, have: BudgetBundle) -> str:
    """What the judging turns are told about the split's budget. They may estimate, so no amounts."""
    helped = "What the units above don't need is counted in. " if give != BudgetBundle.zero() else ""
    if plan.short == BudgetBundle.zero():
        return f"none. {helped}Every child gets what its work is expected to need."
    if plan.feasible:
        return (f"{helped}What is expected takes about {feasibility.more(plan.short, have + give)} than there is: every child "
                "gets what it needs at least and part of the way to what is expected.")
    return (f"not feasible. {helped}Even the least the children need takes about "
            f"{feasibility.more(plan.short_minimum, have + give)} than there is. Counter with a cheaper way or fewer children, "
            "or reject and say it is the budget.")


def above(view: UnitView, *, agreed: bool = False) -> BudgetBundle:
    """The money and turns the judging unit and the units above it can give together (the engine's
    `ledger.split_top_up`), with the time until the project's deadline: that is shared, so it doesn't add up.
    `agreed`: also what the judging unit keeps for itself, which only its own S3 may give."""
    tree, total = Tree.from_history(view.history), view.budget.remaining if agreed else view.budget.available
    uid = view.unit.parent_id
    while uid is not None:
        total = total + unit_budget(view.history, uid).available
        uid = tree.units[uid].parent_id if uid in tree.units else None
    return feasibility.with_time(total, view)


__all__ = ["SplitJudgeDriver", "SplitProposal"]
