"""Split judgement (Q5, Q8, Q20, Q25): the parent's S4 says what stops the unit from finishing alone; the parent's S3
approves it, rejects it or sends its plan back to be corrected, and weighs a split it would allow against one worker (`division.py`). The root has
no parent: its own S4 and S3 judge.

Applying an approved (or countered) split is mechanical and done by the engine
(UnitKindChanged, child units, budgets, contracts, interfaces); the parent's S5 then writes
each child identity (S5Driver).

A split for a limit that was refused before, with nothing new since, is refused without an agent call. So is one that would
exceed the depth cap: the engine raises the limit_exceeded algedonic signal for it (Q21.5) and normally vetoes the
dispatch altogether.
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
from sutra.vsm import division, feasibility, render
from sutra.vsm.decisions import FitAnalysis
from sutra.vsm.drivers.base import BaseDriver
from sutra.vsm.drivers.intake import USER_SPLIT, intake_words, limit_advice, sutra_decides, user_sub_split
from sutra.vsm.history import Tree, unit_budget
from sutra.vsm.requirements import above_text, coverage_problems
from sutra.vsm.rubric import (
    budget_in_fit, check_proposal, check_verdict, cross_reference_conflicts, joint_criteria_in,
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

        if not sub and division.refused_before(view.history, proposer_id, proposal.limit):
            return self._refuse(view, proposer_id, "A split for the same reason was refused before, and nothing is new since "
                                "then: no check, no submission, no change to the contract or budget, no word from the user. "
                                "That decision stands. Keep working "
                                "as one unit.")

        words = intake_words(view)
        found = await self.decide(runner, view, "split_analysis", FitAnalysis, role=Role.S4, about_unit=proposer_id,
                                  purpose="split analysis", advise=lambda a: limit_advice(a, words),
                                  proposal=render.doc(proposal), contract=contract_text, shortfall=shortfall,
                                  estimating=self.estimating(view))
        analysis = found.plain().model_copy(update={"affected_unit_ids": [proposer_id]})
        axis = analysis.axes[0].name if analysis.axes else ""

        def advise(v: RubricVerdict) -> list[str]:
            if v.verdict == Verdict.REJECT:
                return []
            return ([] if sub else division.split_problems(  # the user's own split needs no reason
                [proposal.limit, *analysis.limits], words)) + too_big(proposal)

        problems = check_proposal(proposal)
        joint = (joint_criteria_in(proposal) + process_criteria_in(proposal)
                 + cross_reference_conflicts(criteria, proposal))
        if joint:
            notes_joint = ("\n\nCriteria that may not be checkable inside one child (if you approve, the children "
                           "can't verify them; send it back to have them rewritten instead):\n" + "\n".join(f"- {p}" for p in joint))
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
        if last := division.sent_back(view.history, proposer_id) >= division.SENT_BACK:
            notes_joint += (f"\n\nIts plan was sent back {division.SENT_BACK} times before. Don't send it back again: approve it if "
                            "it can work, or reject it.")
        notes = ("\n\nProblems Sutra found in the proposal (a proposal with these can't be approved as it "
                 "stands):\n" + "\n".join(f"- {p}" for p in problems)) if problems else ""
        verdict = await self.decide(
            runner, view, "judge_split", RubricVerdict, purpose="judge split", check=check_verdict, advise=advise,
            about_unit=proposer_id,
            request=user_words(view, whole=True), proposal=render.doc(proposal) + notes + notes_joint, contract=contract_text, analysis=render.doc(analysis),
            shortfall=shortfall, child_depth=child_depth, max_depth=cap,
            mid_work=("yes: " + (proposal.keep_completed_work or "work already done is kept"))
            if event.mid_work else "no",
        )
        verdict = verdict.model_copy(update={"fit": analysis.fit, "axis": axis,
                                              "again": verdict.again and verdict.verdict == Verdict.REJECT})
        if verdict.verdict == Verdict.APPROVE and problems:
            verdict = verdict.model_copy(update={
                "verdict": Verdict.REJECT, "again": True,
                "reason": f"{verdict.reason}\n\nSutra: the plan is not usable as it stands: " + "; ".join(problems),
            })
        if verdict.again and last:  # a split is needed, so a plan that can be used is better than none
            verdict = verdict.model_copy(update={"again": False, "verdict": Verdict.REJECT if problems else Verdict.APPROVE,
                                                 "reason": f"{verdict.reason}\n\nSutra: it was sent back {division.SENT_BACK} times "
                                                 + ("before, so the unit goes on alone." if problems else "before, so it is taken as it is.")})
        weighed = []
        if verdict.verdict != Verdict.REJECT and not sub:
            against = division.NO_REASON + "."
            if (limit := division.reason_to_split(proposal, analysis)) is not None:
                weighed = [await division.weigh(self, runner, view, proposal, analysis, limit, criteria, proposer_id)]
                against = "" if weighed[0].weighing.divide else weighed[0].weighing.reason
            if against:
                verdict = verdict.model_copy(update={"verdict": Verdict.REJECT, "reason": "\n\n".join(
                    filter(None, [against, proposal.handed_on()]))})
        return [
            ev.AnalysisRecorded(**self.base(view, view.unit.id), analysis=analysis), *weighed,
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
            f"{feasibility.more(plan.short_minimum, have + give)} than there is. Send it back for a cheaper way or fewer children, "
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
