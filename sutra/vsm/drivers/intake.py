"""Intake (Q26, Q42, Q55): S5 questions and identity, S4 activities, axes and fit, root S3's first structure,
plus S5 writing the child identity of every new operational unit (Q11).

A small clear goal takes two calls: S5 with no questions returns the identity in the same answer, and when S4
finds nothing that calls for a split, its answer holds a draft contract that S3 signs by code. A split S3 designs is
weighed once more against one worker (`division.py`) before the user sees it.

The chain is event-driven:
  root UnitCreated --S5--> IntakeQuestionsAsked (and IdentityProposed, from the same call, when there are none)
  IntakeAnswered --S5--> IdentityProposed
  DesignDecided(edit) --S5--> IdentityProposed (redesign with the user's notes)
  IdentityProposed --S4--> AnalysisRecorded (with a draft contract when one worker does it)
  AnalysisRecorded (intake) --S3--> DesignProposed(analysis, root contract, structure | None)
      (no call when the draft passes the checks; SplitWeighed before it when S3 designed a split)
  non-root ContractSigned --parent's S5--> ChildIdentityWritten
The engine requests the user's approval for DesignProposed and applies it.
"""

from __future__ import annotations

from sutra.core import allocation
from sutra.core import events as ev
from sutra.core.allocation import REPLAN, Allocation, may_replan, why
from sutra.core.documents import (
    Contract,
    ContractDraft,
    IdentityStatement,
    IntakeQuestions,
    Policy,
    Remedy,
    ResourceEstimate,
    SplitProposal,
)
from sutra.core.domain import ProjectStatus, Role
from sutra.core.views import UnitRunner, UnitView
from sutra.library.offer import offer, taken_paths
from sutra.vsm import attachments, division, feasibility, render
from sutra.vsm.decisions import FirstStructure, IntakeAnalysis, IntakeStart
from sutra.vsm.drivers.base import BaseDriver
from sutra.vsm.history import has_child_identity, intake_questions
from sutra.vsm.manifest import MANIFEST_RULE
from sutra.vsm.requirements import ROOT_REQUIREMENTS, coverage_problems
from sutra.vsm.rubric import (
    budget_in_fit, check_proposal, cross_reference_conflicts, enforce_narrowing, joint_criteria_in,
    manifest_field_problems, known_inputs, normalise_proposal, process_criteria,
    process_criteria_in, queue_problems, slug, titled, titled_proposal, user_structure_problems,
)
from sutra.vsm.situation import user_words


def root_requirements_text() -> str:
    return "\n".join(f"- [{c.id}] {c.description}" for c in ROOT_REQUIREMENTS) + (
        "\nThese criteria are added to the root contract automatically; don't repeat them. The run report is "
        "written by Sutra from the event log.\n" + MANIFEST_RULE
    )


def root_contract(view: UnitView, structure: FirstStructure) -> Contract:
    own = titled([c for c in structure.root_acceptance if c.id not in {r.id for r in ROOT_REQUIREMENTS}])
    return Contract(
        id=f"k-{view.unit.id}",
        unit_id=view.unit.id,
        goal=structure.root_goal,
        reader=structure.root_reader,
        acceptance=[*own, *ROOT_REQUIREMENTS],
        budget=view.budget.allocated,
    )


def intake_notes(view: UnitView) -> str:
    """The user's free "Anything else?" notes with their intake answers (the view's, else IntakeAnswered.notes)."""
    return (getattr(view, "intake_notes", "") or next(
        (getattr(e, "notes", "") or "" for e in reversed(view.history) if isinstance(e, ev.IntakeAnswered)), ""))


def attached_paths(view: UnitView) -> set[str]:
    """Every attached file's workspace path, conversions included: what a child's inputs may name."""
    return {p for f in attachments.from_view(view) for p in (f.path, *f.converted)}


def sutra_decides(history) -> bool:
    """The user's latest redesign asked Sutra to decide the structure (DesignDecided.sutra_decides): S3 isn't bound."""
    last = next((e for e in reversed(history) if isinstance(e, ev.DesignDecided)), None)
    return bool(last is not None and last.sutra_decides)


USER_SPLIT = "The user asked for this split"


def user_sub_split(history, title: str) -> list | None:
    """The units the user said the unit titled `title` must split into (decision 9), from the project identity's
    user_structure; None when they said nothing about it, or asked Sutra to decide."""
    if sutra_decides(history):
        return None
    identity = next((e.identity for e in reversed(history) if isinstance(e, ev.IdentityProposed)), None)
    us = identity.user_structure if identity else None
    if us is None or not us.stated:
        return None
    return next((kids for name, kids in us.sub_splits.items() if slug(name) == slug(title)
                 or slug(name) in slug(title) or slug(title) in slug(name)), None) or None


def intake_inputs(view: UnitView) -> dict:
    """The raw intake for root S3 (the user's words, the brief, the user's structure), plus "us": the
    UserStructure S3 is bound by (None when there is none, or Sutra decides)."""
    brief = next((p for p in view.policy_chain if p.kind.value == "goal_brief"), None)
    us = view.identity.user_structure if view.identity else None
    bound = not sutra_decides(view.history)
    return {
        "request": user_words(view, whole=True),
        "goal_brief": render.policy(brief) if brief else "(none)",
        "user_structure": render.user_structure(us, bound),
        "attachments": attachments.assignable(view),
        "us": us if bound else None,
    }


def intake_words(view: UnitView) -> str:
    """What the user said, their goal brief included."""
    return "\n".join([user_words(view, whole=True), *(render.policy(p) for p in view.policy_chain if p.kind.value == "goal_brief")])


def _parent_of(event, state) -> str | None:
    unit = state.units.get(event.unit_id) if event.unit_id else None
    return unit.parent_id if unit else None


# ---------------------------------------------------------------- S5
class S5Driver(BaseDriver):
    role = Role.S5
    trigger_types = ("unit_created", "intake_answered", "design_decided", "contract_signed")

    def target_unit(self, event, state) -> str | None:
        if isinstance(event, ev.ContractSigned):
            return _parent_of(event, state)  # the parent's S5 writes the child identity
        return event.unit_id or state.project.root_unit_id

    async def handle(self, event, view: UnitView, runner: UnitRunner) -> list:
        intake = view.project.status == ProjectStatus.INTAKE
        match event:
            case ev.UnitCreated(parent_id=None) if intake and event.unit_id == view.unit.id:
                return await self.ask_questions(view, runner)
            case ev.IntakeAnswered() if intake:
                return await self.form_identity(view, runner, answers=list(event.answers),
                                                notes=getattr(event, "notes", "") or "")
            case ev.DesignDecided(approved=False, edit_notes=notes) if intake and notes.strip():
                return await self.form_identity(view, runner, answers=list(view.intake_answers), edit_notes=notes,
                                                notes=intake_notes(view))
            case ev.ContractSigned(contract=contract) if event.unit_id != view.unit.id:
                if any(c.id == event.unit_id for c in view.children) and not has_child_identity(
                        view.history, event.unit_id):
                    return await self.write_child_identity(view, runner, event.unit_id, contract)
        return []

    def _policy_values(self, view: UnitView) -> dict:
        chain = view.policy_chain
        org = next((p for p in chain if p.kind.value == "organisation"), None)
        brief = next((p for p in chain if p.kind.value == "goal_brief"), None)
        return {
            "goal": view.project.goal,
            "goal_brief": render.policy(brief) if brief else "(none)",
            "organisation_policy": render.policy(org) if org else "(none)",
        }

    async def ask_questions(self, view: UnitView, runner: UnitRunner) -> list:
        start = await self.decide(runner, view, "intake_questions", IntakeStart, purpose="intake questions",
                                  attached=attachments.from_view(view), **self._policy_values(view))
        questions = IntakeQuestions(questions=start.questions)
        out: list = [ev.IntakeQuestionsAsked(**self.base(view, view.unit.id), questions=questions)]
        if not questions.questions:  # the identity normally comes in the same answer
            out += ([self._identity(view, start.identity)] if start.identity is not None
                    else await self.form_identity(view, runner, answers=[], questions=questions))
        return out

    def _identity(self, view: UnitView, identity: IdentityStatement):
        if not identity.summary.strip():
            identity = identity.model_copy(update={"summary": render.first_sentence(identity.statement)})
        return ev.IdentityProposed(**self.base(view, view.unit.id), identity=identity)

    async def form_identity(self, view: UnitView, runner: UnitRunner, *, answers: list[str],
                            edit_notes: str = "", questions: IntakeQuestions | None = None, notes: str = "") -> list:
        qs = questions if questions is not None else intake_questions(view.history)
        redesign = f"\nThe user asked for a redesign with these notes; follow them:\n{edit_notes}" if edit_notes else ""
        identity = await self.decide(runner, view, "identity", IdentityStatement, purpose="identity",
                                     attached=attachments.from_view(view),
                                     answers=render.qa(qs, answers), notes=notes.strip() or "(none)",
                                     edit_notes=redesign, **self._policy_values(view))
        return [self._identity(view, identity)]

    async def write_child_identity(self, view: UnitView, runner: UnitRunner, child_id: str,
                                   contract: Contract) -> list:
        # Kept small (the s2 real run spent $0.23 on two of these): the parent's identity statement and the
        # child's contract only. Parent rules and prohibitions are inherited in code (enforce_narrowing).
        p = view.policy
        inherited = (f"{len(p.rules)} rules and {len(p.forbidden)} prohibitions of this unit; connectors: "
                     f"{', '.join(p.allowed_connectors) or 'none'}; outbound or irreversible actions "
                     + ("need the human's approval" if p.outbound_requires_approval else "allowed"))
        proposed = await self.decide(runner, view, "child_identity", Policy, purpose="child identity", ephemeral=True,
                                     about_unit=child_id,
                                     identity=view.identity.statement if view.identity else "(not formed yet)",
                                     inherited=inherited, contract=render.contract(contract))
        policy = enforce_narrowing(proposed, view.policy, scope=contract.goal)
        title = next((c.title for c in view.children if c.id == child_id), "")
        sub = user_sub_split(view.history, title) if title else None
        if sub:  # decision 9: it splits as the user said, at its start; its parent approves that automatically
            parts = "; ".join(u.title + (f" ({u.goal})" if u.goal else "") for u in sub)
            policy = policy.model_copy(update={"rules": [
                f"{USER_SPLIT}: before any other work, call propose_split with exactly these {len(sub)} child units, "
                f"named so: {parts}.", *policy.rules]})
        return [ev.ChildIdentityWritten(**self.base(view, child_id), policy=policy, written_by=view.unit.id)]


# ---------------------------------------------------------------- S4
def limit_advice(analysis, words: str) -> list[str]:
    """Advice on S4's view of what stops one worker: a reason that leans on the budget, a split nothing calls for, an
    estimate nobody can use. `words`: what the user said."""
    wants = analysis.remedy == Remedy.SPLIT or division.calls_for_split(analysis)
    return ((budget_in_fit(analysis.fit.reason, "S4's fit") if analysis.fit is not None else [])
            + (division.split_problems(analysis.limits, words) if wants else [])
            + ([f"alone: {p}" for p in analysis.alone.problems()] if analysis.alone is not None else []))


def job_estimate_problems(job: ContractDraft | FirstStructure | None) -> list[str]:
    """Advice on the estimate of a job one unit does alone."""
    if job is None:
        return []
    return [f"estimate: {p}" for p in job.estimate.problems()] if job.estimate else ["estimate: none was given"]


class S4IntakeDriver(BaseDriver):
    role = Role.S4
    trigger_types = ("identity_proposed",)
    library = None  # sutra.library.Library, set by it; None offers nothing

    async def handle(self, event, view: UnitView, runner: UnitRunner) -> list:
        if view.project.status != ProjectStatus.INTAKE or not isinstance(event, ev.IdentityProposed):
            return []
        have = offer(self.library, view, event.identity.summary)
        words = intake_words(view)
        found = await self.decide(runner, view, "activities", IntakeAnalysis, purpose="activities",
                                  advise=lambda a: have.advise(a) + limit_advice(a, words) + job_estimate_problems(a.draft),
                                  already_have=have.text,
                                  identity=render.identity(event.identity), request=user_words(view, whole=True),
                                  root_requirements=root_requirements_text(),
                                  estimating=self.estimating(view))
        analysis = have.settle(found.plain().model_copy(update={"affected_unit_ids": []}))
        draft = None if division.calls_for_split(analysis) else found.draft
        return [*await have.attach(analysis, view, self.base(view, None)),
                ev.AnalysisRecorded(**self.base(view, view.unit.id), analysis=analysis, draft=draft)]


# ---------------------------------------------------------------- S3
def funding_of(view: UnitView, structure: SplitProposal | None, alone: ResourceEstimate | None) -> Allocation | None:
    """What the engine will grant for this first structure, or how the job fits one unit that does it `alone`."""
    if structure is None and alone is None:
        return None
    return allocation.plan(view.history, view.unit.id, view.budget.remaining,
                           {c.key: c for c in structure.children} if structure else {},
                           structure.own_work if structure else alone,
                           fallback=view.settings.reserve_fraction if structure else 0)


class S3IntakeDriver(BaseDriver):
    role = Role.S3
    trigger_types = ("analysis_recorded",)

    async def handle(self, event, view: UnitView, runner: UnitRunner) -> list:
        if (view.project.status != ProjectStatus.INTAKE or not isinstance(event, ev.AnalysisRecorded)
                or view.unit.parent_id is not None):
            return []
        available = feasibility.with_time(view.budget.available, view)
        values = intake_inputs(view)
        us = values.pop("us")
        stated = us is not None and us.stated
        words = intake_words(view)

        def check(fs: FirstStructure) -> list[str]:
            problems = manifest_field_problems(fs.root_acceptance) + process_criteria("root", fs.root_acceptance)
            if fs.split and fs.structure is None:
                return problems + ["split is true but no structure was given"]
            if not fs.split:
                return problems
            proposal = normalise_proposal(fs.structure, view.unit.id, view.unit.path)
            return problems + check_proposal(proposal) + process_criteria_in(proposal)

        have = view.budget.remaining
        user_split = stated and us.split

        def funded(fs: FirstStructure) -> Allocation | None:
            """What each unit would get; None when a job one unit does alone has no estimate to compare."""
            return funding_of(view, normalise_proposal(fs.structure, view.unit.id, view.unit.path)
                              if fs.split and fs.structure else None, fs.estimate)

        def too_big(fs: FirstStructure) -> list[str]:  # the one replan. The user's own structure goes to the user instead
            if user_split or (fs.split and not fs.structure) or not may_replan(view.history, view.settings.replan_share):
                return []
            return feasibility.replan(plan, have) if (plan := funded(fs)) else []

        def advise(fs: FirstStructure) -> list[str]:  # it estimates: nothing here may tell it the budget
            if not (fs.split and fs.structure):
                return job_estimate_problems(fs)
            proposal = normalise_proposal(fs.structure, view.unit.id, view.unit.path)
            return (joint_criteria_in(proposal) + cross_reference_conflicts(fs.root_acceptance, proposal)
                    + coverage_problems(fs.root_acceptance, proposal)
                    + queue_problems(proposal) + fs.structure.estimate_problems())

        def advise_all(fs: FirstStructure) -> list[str]:
            proposal = (normalise_proposal(fs.structure, view.unit.id, view.unit.path)
                        if fs.split and fs.structure else None)
            return (user_structure_problems(us, fs.split, proposal) + advise(fs)
                    + ([] if stated or proposal is None else division.split_problems(
                        [proposal.limit, *event.analysis.limits], words))
                    + ([] if replanned else too_big(fs)))

        fs, by, replanned = None, Role.S4, []
        if event.draft is not None and not (stated and us.split):  # one worker does it: sign S4's draft if it's sound
            fs = FirstStructure(root_goal=event.draft.goal, root_reader=event.draft.reader,
                                root_acceptance=event.draft.acceptance, split=False, estimate=event.draft.estimate)
            fs = None if check(fs) or (replanned := too_big(fs)) else fs
        if fs is None:
            by = Role.S3
            fs = await self.decide(runner, view, "first_structure", FirstStructure,
                                   purpose=f"first structure {REPLAN}" if replanned else "first structure",
                                   check=check, advise=advise_all, identity=render.identity(view.identity),
                                   analysis="\n\n".join([render.doc(event.analysis), *(
                                       f"As one unit's job, from S4's draft: {p}." for p in replanned)]), max_depth=view.settings.max_depth,
                                   root_requirements=root_requirements_text(), unit_id=view.unit.id, **values)
        weighed, settled = [], ""
        fixes: list[str] = []
        if fs.split and fs.structure and not stated:
            sound = normalise_proposal(fs.structure, view.unit.id, view.unit.path)
            if (limit := division.reason_to_split(sound, event.analysis)) is None:
                fixes.append(division.NO_REASON)
            else:
                weighed = [await division.weigh(self, runner, view, sound, event.analysis, limit, fs.root_acceptance,
                                                view.unit.id)]
            if weighed and weighed[0].weighing.divide:
                fs.structure = fs.structure.model_copy(update={"limit": limit})
            else:  # one worker, by S3's root contract and S4's estimate, with what the plan settled
                by, settled = Role.S4, sound.handed_on()
                fs = fs.model_copy(update={"split": False, "structure": None, "estimate": event.analysis.alone})
        estimated = []
        if not fs.split:
            if wrong := job_estimate_problems(fs):
                fixes.append("no usable estimate for the job: " + "; ".join(wrong))
            else:
                estimated = [ev.EstimateRecorded(
                    **self.base(view, view.unit.id), estimate=fs.estimate, by_unit_id=view.unit.id, by_role=by,
                    reason="One unit does the whole job", revises=ev.last_estimate(view.history, view.unit.id))]
        structure = (known_inputs(titled_proposal(normalise_proposal(fs.structure, view.unit.id, view.unit.path,
                                                                     fixes=fixes)), attached_paths(view), fixes)
                     if fs.split and fs.structure else None)
        plan = funding_of(view, structure, estimated[0].estimate if estimated else None)
        units = []
        if structure is not None:  # the design shows what each unit gets; its estimate stays
            units = [ev.DesignUnit(key=c.key, grant=plan.grants[c.key], reason=why(c.estimate, plan.grants[c.key]))
                     for c in structure.children]
            structure.children = [c.model_copy(update={"budget": u.grant.model_copy(update={"seconds": c.budget.seconds})})
                                  for c, u in zip(structure.children, units, strict=True)]
        analysis = event.analysis
        if fixes:  # what Sutra fixed itself, shown with the design
            analysis = analysis.model_copy(update={"notes": (analysis.notes + "\n\nSutra fixed in the structure: "
                                                             + "; ".join(fixes) + ".").strip()})
        contract = root_contract(view, fs)
        if structure is None:  # the root does the work itself: what it reuses is its own input
            contract.inputs, contract.notes = taken_paths(analysis), settled
        warnings = feasibility.warnings(
            us, seconds_left=available.seconds, total=view.budget.allocated, max_depth=view.settings.max_depth,
            differs=user_structure_problems(us, fs.split, structure),
            plan=structure, funded=plan, have=have, places=view.settings.max_concurrent_calls,
            limits=[] if structure is not None or stated else analysis.limits)
        return [*weighed, *estimated,
                ev.DesignProposed(**self.base(view, view.unit.id), analysis=analysis,
                                  contract=contract, structure=structure, warnings=warnings,
                                  plan=plan and ev.DesignPlan(**plan.amounts, units=units))]


# ---------------------------------------------------------------- the user's edited structure (decision 10)
def _apply_edit(proposal, edit) -> object:
    """The user's units win: the children take the edit's titles and goals (matched by title, else in order)."""
    kids = list(proposal.children)
    used: set[int] = set()
    out = []
    for i, u in enumerate(edit.units):
        j = next((k for k, c in enumerate(kids) if k not in used and slug(c.title) == slug(u.title)), None)
        if j is None:
            j = next((k for k in range(len(kids)) if k not in used), None)
        if j is None:
            break
        used.add(j)
        c = kids[j]
        out.append(c.model_copy(update={"title": u.title, "goal": u.goal or c.goal}))
    return proposal.model_copy(update={"children": out})


class StructureDriver(BaseDriver):
    """Approval with an edited split structure: root S3 writes the contracts for exactly the user's units
    (StructureWritten). The engine then signs the root contract and applies the split; no second approval."""

    role = Role.S3
    trigger_types = ("design_decided",)

    async def handle(self, event, view: UnitView, runner: UnitRunner) -> list:
        if not (isinstance(event, ev.DesignDecided) and event.approved and event.structure is not None
                and event.structure.split and event.structure.units) or view.unit.parent_id is not None:
            return []
        if any(isinstance(e, ev.StructureWritten) and e.seq > event.seq for e in view.history):
            return []
        edit = event.structure
        design = next((e for e in reversed(view.history) if isinstance(e, ev.DesignProposed)), None)
        available = feasibility.with_time(view.budget.available, view)
        values = intake_inputs(view)
        values.pop("us")
        units = "\n".join(f"- {u.title}" + (f": {u.goal}" if u.goal else "") for u in edit.units)

        def check(fs: FirstStructure) -> list[str]:
            problems = manifest_field_problems(fs.root_acceptance) + process_criteria("root", fs.root_acceptance)
            if not fs.split or fs.structure is None:
                return problems + ["the user approved a split: set split to true and give the structure"]
            if len(fs.structure.children) != len(edit.units):
                problems.append(f"give exactly {len(edit.units)} operational units, one per unit the user set")
            proposal = _apply_edit(normalise_proposal(fs.structure, view.unit.id, view.unit.path), edit)
            return problems + check_proposal(proposal) + process_criteria_in(proposal)

        def advise(fs: FirstStructure) -> list[str]:
            if fs.structure is None:
                return []
            proposal = _apply_edit(normalise_proposal(fs.structure, view.unit.id, view.unit.path), edit)
            return coverage_problems(fs.root_acceptance, proposal) + fs.structure.estimate_problems()

        fs = await self.decide(runner, view, "write_structure", FirstStructure, purpose="write structure",
                               check=check, advise=advise, units=units,
                               design=render.contract(design.contract) if design else "(none)",
                               identity=render.identity(view.identity),
                               max_depth=view.settings.max_depth, root_requirements=root_requirements_text(),
                               unit_id=view.unit.id, **values)
        fixes: list[str] = []
        structure = known_inputs(titled_proposal(_apply_edit(normalise_proposal(
            fs.structure, view.unit.id, view.unit.path, fixes=fixes), edit)), attached_paths(view))
        late = feasibility.time_problem(structure, available.seconds, view.settings.max_concurrent_calls)
        contract = root_contract(view, fs)  # no second approval, so the contract says what was fixed or is late
        contract.notes = "\n".join([*(f"Sutra fixed: {f}." for f in fixes), *filter(None, [late])])
        return [ev.StructureWritten(**self.base(view, view.unit.id), structure=structure, contract=contract)]
