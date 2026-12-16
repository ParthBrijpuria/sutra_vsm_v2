"""Split judgement (Q5, Q8, Q20, Q25): the parent's S4 analyses a proposal, the parent's S3
scores it against the fixed rubric and decides approve, reject or counter.

Applying an approved (or countered) split is mechanical and done by the engine
(UnitKindChanged, child units, budgets, contracts, interfaces); the parent's S5 then writes
each child identity (S5Driver).

A split that would exceed the depth cap is refused without an agent call. The engine raises the
limit_exceeded algedonic signal for it (Q21.5) and normally vetoes the dispatch altogether.
"""

from __future__ import annotations

from sutra.core import events as ev
from sutra.core.documents import (
    FactorScore,
    RubricFactor,
    RubricVerdict,
    S4Analysis,
    SplitProposal,
    Verdict,
)
from sutra.core.domain import Role
from sutra.core.views import UnitRunner, UnitView
from sutra.vsm import render
from sutra.vsm.drivers.base import BaseDriver
from sutra.vsm.drivers.intake import USER_SPLIT, user_sub_split
from sutra.vsm.history import unit_budget
from sutra.vsm.rubric import (
    check_proposal, check_verdict, cross_reference_conflicts, joint_criteria_in, normalise_proposal, process_criteria_in,
    slug,
)


def _matches(proposal, sub) -> bool:
    """The proposal's children are the user's units: the same number, each user title among the children's."""
    def same(a: str, b: str) -> bool:
        x, y = slug(a), slug(b)
        return x == y or x in y or y in x
    kids = proposal.children
    return len(kids) == len(sub) and all(any(same(u.title, c.title) for c in kids) for u in sub)


class SplitJudgeDriver(BaseDriver):
    """Runs on the parent of the proposing unit (S4 then S3 of that parent)."""

    role = Role.S3
    trigger_types = ("split_proposed",)

    def target_unit(self, event, state) -> str | None:
        unit = state.units.get(event.unit_id) if event.unit_id else None
        return unit.parent_id if unit else None

    async def handle(self, event, view: UnitView, runner: UnitRunner) -> list:
        if not isinstance(event, ev.SplitProposed):
            return []
        proposer_id = event.unit_id
        proposer = next((c for c in view.children if c.id == proposer_id), None)
        if proposer is None:
            return []
        proposer_path = proposer.path
        fixes: list[str] = []  # budgets aren't scaled here: an approval applies the proposal as the leaf sent it
        proposal = normalise_proposal(event.proposal, proposer_id, proposer_path, fixes=fixes)
        child_depth = proposer.depth + 1
        cap = view.settings.max_depth

        if child_depth > cap:
            return self._refuse_depth(view, event, proposer_id, child_depth, cap)

        available = unit_budget(view.history, proposer_id).available
        contract = view.child_contracts.get(proposer_id)
        sub = user_sub_split(view.history, proposer.title)
        if sub and _matches(proposal, sub) and not check_proposal(proposal, available):
            verdict = RubricVerdict(  # decision 9: the user's own split, approved without a model call
                scores=[FactorScore(factor=f, score=5, note="the user asked for this split") for f in RubricFactor],
                verdict=Verdict.APPROVE, reason=f"{USER_SPLIT}; approved automatically.")
            return [ev.SplitDecided(**self.base(view, proposer_id), verdict=verdict, decided_by=view.unit.id)]

        analysis = await self.decide(runner, view, "split_analysis", S4Analysis, role=Role.S4,
                                     purpose="split analysis", proposal=render.doc(proposal),
                                     contract=render.contract(contract))
        analysis = analysis.model_copy(update={"affected_unit_ids": [proposer_id]})

        def check(v: RubricVerdict) -> list[str]:
            if v.counter is not None:
                v = v.model_copy(update={"counter": normalise_proposal(v.counter, proposer_id, proposer_path)})
                return check_verdict(v, available) + [f"counter-proposal: {p}" for p in process_criteria_in(v.counter)]
            return check_verdict(v, available)

        def advise(v: RubricVerdict) -> list[str]:
            if v.counter is None:
                return []
            counter = normalise_proposal(v.counter, proposer_id, proposer_path)
            return [f"counter-proposal: {p}" for p in joint_criteria_in(counter) + cross_reference_conflicts(
                contract.acceptance if contract is not None else [], counter)]

        problems = check_proposal(proposal, available)
        joint = (joint_criteria_in(proposal) + process_criteria_in(proposal)
                 + cross_reference_conflicts(contract.acceptance if contract is not None else [], proposal))
        if joint:
            notes_joint = ("\n\nCriteria that may not be checkable inside one child (if you approve, the children "
                           "can't verify them; counter with them rewritten instead):\n" + "\n".join(f"- {p}" for p in joint))
        else:
            notes_joint = ""
        if fixes:
            notes_joint += "\n\nSutra tidied the proposal: " + "; ".join(fixes) + "."
        notes = ("\n\nProblems Sutra found in the proposal (a proposal with these can't be approved as it "
                 "stands):\n" + "\n".join(f"- {p}" for p in problems)) if problems else ""
        verdict = await self.decide(
            runner, view, "judge_split", RubricVerdict, purpose="judge split", check=check, advise=advise,
            proposal=render.doc(proposal) + notes + notes_joint, contract=render.contract(contract), analysis=render.doc(analysis),
            available=render.budget(available), child_depth=child_depth, max_depth=cap,
            mid_work=("yes: " + (proposal.keep_completed_work or "work already done is kept"))
            if event.mid_work else "no",
        )
        if verdict.counter is not None:
            verdict = verdict.model_copy(update={"counter": normalise_proposal(verdict.counter, proposer_id,
                                                                               proposer_path)})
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

    def _refuse_depth(self, view: UnitView, event: ev.SplitProposed, proposer_id: str, child_depth: int,
                      cap: int) -> list:
        reason = (f"The child units would sit at depth {child_depth}, beyond the depth cap of {cap}. "
                  "Keep working as one unit, or ask for the cap to be raised.")
        verdict = RubricVerdict(
            scores=[FactorScore(factor=f, score=1, note="not scored: depth cap") for f in RubricFactor],
            verdict=Verdict.REJECT,
            reason=reason,
        )
        return [ev.SplitDecided(**self.base(view, proposer_id), verdict=verdict, decided_by=view.unit.id)]


__all__ = ["SplitJudgeDriver", "SplitProposal"]
