"""Intake (Q26, Q42, Q55): S5 questions and identity, S4 activities, root S3's first structure,
plus S5 writing the child identity of every new operational unit (Q11).

The chain is event-driven:
  root UnitCreated --S5--> IntakeQuestionsAsked (and IdentityProposed when no questions are needed)
  IntakeAnswered --S5--> IdentityProposed
  DesignDecided(edit) --S5--> IdentityProposed (redesign with the user's notes)
  IdentityProposed --S4--> AnalysisRecorded
  AnalysisRecorded (intake) --S3--> DesignProposed(analysis, root contract, structure | None)
  non-root ContractSigned --parent's S5--> ChildIdentityWritten
The engine requests the user's approval for DesignProposed and applies it.
"""

from __future__ import annotations

from sutra.core import events as ev
from sutra.core.documents import (
    AcceptanceCriterion,
    Contract,
    IdentityStatement,
    IntakeQuestions,
    Policy,
    S4Analysis,
)
from sutra.core.domain import ProjectStatus, Role
from sutra.core.views import UnitRunner, UnitView
from sutra.vsm import attachments, feasibility, render
from sutra.vsm.decisions import FirstStructure
from sutra.vsm.drivers.base import BaseDriver
from sutra.vsm.history import has_child_identity, intake_questions
from sutra.vsm.manifest import MANIFEST_RULE
from sutra.vsm.rubric import (
    check_proposal, cross_reference_conflicts, enforce_narrowing, joint_criteria_in, manifest_field_problems,
    known_inputs, normalise_proposal, own_share_problems, process_criteria, process_criteria_in, slug, titled, titled_proposal,
    user_structure_problems,
)

# ---------------------------------------------------------------- root contract requirements (Q45, Q50)
MANIFEST_CRITERION = AcceptanceCriterion(
    id="root-manifest",
    title="A valid deliverable manifest lists every output",
    description=(
        "output/deliverable.json in the root unit's folder (units/root) is a valid deliverable manifest listing every "
        "deliverable with its type, its entry point (relative to the root unit's folder, inside output/) and how to "
        "open, serve or run it, with complete setup steps"
    ),
    check="Sutra's manifest checks (the same as check_manifest) are authoritative on the schema and the path form; "
    "don't re-judge them. Check that every entry point exists under units/root/output/ and that every run or serve "
    "command works when run from the root unit's folder (the folder that contains output/)",
)
USAGE_CRITERION = AcceptanceCriterion(
    id="root-usage",
    title="Each deliverable opens or runs in one step",
    description="Each deliverable can be opened or run by the user in one step from the manifest, run from the folder "
    "that contains output/ (the root unit's folder; Sutra copies output/ to the workspace once the root passes), "
    "with no unstated prerequisites",
)
ROOT_REQUIREMENTS: tuple[AcceptanceCriterion, ...] = (MANIFEST_CRITERION, USAGE_CRITERION)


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
    """The raw intake for root S3 (the goal, the brief, the Q&A, the notes, the redesign notes, the user's
    structure), plus "us": the UserStructure S3 is bound by (None when there is none, or Sutra decides)."""
    brief = next((p for p in view.policy_chain if p.kind.value == "goal_brief"), None)
    redesign = next((e.edit_notes for e in reversed(view.history) if isinstance(e, ev.DesignDecided)
                     and not e.approved and e.edit_notes.strip()), "")
    us = view.identity.user_structure if view.identity else None
    bound = not sutra_decides(view.history)
    return {
        "goal": view.project.goal,
        "goal_brief": render.policy(brief) if brief else "(none)",
        "answers": render.qa(intake_questions(view.history), list(view.intake_answers)),
        "notes": intake_notes(view).strip() or "(none)",
        "edit_notes": f"\nThe user asked for a redesign with these notes; follow them:\n{redesign}" if redesign else "",
        "user_structure": render.user_structure(us, bound),
        "attachments": attachments.assignable(view),
        "us": us if bound else None,
    }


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
        questions = await self.decide(runner, view, "intake_questions", IntakeQuestions, purpose="intake questions",
                                      attached=attachments.from_view(view), **self._policy_values(view))
        out: list = [ev.IntakeQuestionsAsked(**self.base(view, view.unit.id), questions=questions)]
        if not questions.questions:
            out += await self.form_identity(view, runner, answers=[], questions=questions)
        return out

    async def form_identity(self, view: UnitView, runner: UnitRunner, *, answers: list[str],
                            edit_notes: str = "", questions: IntakeQuestions | None = None, notes: str = "") -> list:
        qs = questions if questions is not None else intake_questions(view.history)
        redesign = f"\nThe user asked for a redesign with these notes; follow them:\n{edit_notes}" if edit_notes else ""
        identity = await self.decide(runner, view, "identity", IdentityStatement, purpose="identity",
                                     attached=attachments.from_view(view),
                                     answers=render.qa(qs, answers), notes=notes.strip() or "(none)",
                                     edit_notes=redesign, **self._policy_values(view))
        if not identity.summary.strip():
            identity = identity.model_copy(update={"summary": render.first_sentence(identity.statement)})
        return [ev.IdentityProposed(**self.base(view, view.unit.id), identity=identity)]

    async def write_child_identity(self, view: UnitView, runner: UnitRunner, child_id: str,
                                   contract: Contract) -> list:
        # Kept small (the s2 real run spent $0.23 on two of these): the parent's identity statement and the
        # child's contract only. Parent rules and prohibitions are inherited in code (enforce_narrowing).
        p = view.policy
        inherited = (f"{len(p.rules)} rules and {len(p.forbidden)} prohibitions of this unit; connectors: "
                     f"{', '.join(p.allowed_connectors) or 'none'}; outbound or irreversible actions "
                     + ("need the human's approval" if p.outbound_requires_approval else "allowed"))
        proposed = await self.decide(runner, view, "child_identity", Policy, purpose="child identity", ephemeral=True,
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
class S4IntakeDriver(BaseDriver):
    role = Role.S4
    trigger_types = ("identity_proposed",)

    async def handle(self, event, view: UnitView, runner: UnitRunner) -> list:
        if view.project.status != ProjectStatus.INTAKE or not isinstance(event, ev.IdentityProposed):
            return []
        analysis = await self.decide(runner, view, "activities", S4Analysis, purpose="activities",
                                     identity=render.identity(event.identity), goal=view.project.goal,
                                     budget=render.unit_budget(view.budget))
        analysis = analysis.model_copy(update={"affected_unit_ids": []})
        return [ev.AnalysisRecorded(**self.base(view, view.unit.id), analysis=analysis)]


# ---------------------------------------------------------------- S3
class S3IntakeDriver(BaseDriver):
    role = Role.S3
    trigger_types = ("analysis_recorded",)

    async def handle(self, event, view: UnitView, runner: UnitRunner) -> list:
        if (view.project.status != ProjectStatus.INTAKE or not isinstance(event, ev.AnalysisRecorded)
                or view.unit.parent_id is not None):
            return []
        available = view.budget.available
        values = intake_inputs(view)
        us = values.pop("us")

        def check(fs: FirstStructure) -> list[str]:
            problems = manifest_field_problems(fs.root_acceptance) + process_criteria("root", fs.root_acceptance)
            if fs.split and fs.structure is None:
                return problems + ["split is true but no structure was given"]
            if not fs.split:
                return problems
            proposal = normalise_proposal(fs.structure, view.unit.id, view.unit.path, available=available)
            return problems + check_proposal(proposal, available) + process_criteria_in(proposal)

        def advise(fs: FirstStructure) -> list[str]:
            if not (fs.split and fs.structure):
                return []
            proposal = normalise_proposal(fs.structure, view.unit.id, view.unit.path, available=available)
            return (joint_criteria_in(proposal) + cross_reference_conflicts(fs.root_acceptance, proposal)
                    + own_share_problems(proposal, available))

        def advise_all(fs: FirstStructure) -> list[str]:
            proposal = (normalise_proposal(fs.structure, view.unit.id, view.unit.path, available=available)
                        if fs.split and fs.structure else None)
            return user_structure_problems(us, fs.split, proposal) + advise(fs)

        fs = await self.decide(runner, view, "first_structure", FirstStructure, purpose="first structure",
                               check=check, advise=advise_all, identity=render.identity(view.identity), analysis=render.doc(event.analysis),
                               budget=render.budget(available), max_depth=view.settings.max_depth,
                               root_requirements=root_requirements_text(), unit_id=view.unit.id, **values)
        fixes: list[str] = []
        structure = (known_inputs(titled_proposal(normalise_proposal(fs.structure, view.unit.id, view.unit.path,
                                                                     available=available, fixes=fixes)),
                                  attached_paths(view), fixes)
                     if fs.split and fs.structure else None)
        analysis = event.analysis
        if fixes:  # what Sutra fixed itself, shown with the design
            analysis = analysis.model_copy(update={"notes": (analysis.notes + "\n\nSutra fixed in the structure: "
                                                             + "; ".join(fixes) + ".").strip()})
        warnings = feasibility.warnings(
            us, available=available, total=view.budget.allocated, max_depth=view.settings.max_depth, fixes=fixes,
            differs=user_structure_problems(us, fs.split, structure),
            requested=feasibility.requested_budget(fs.structure if fs.split else None))
        return [ev.DesignProposed(**self.base(view, view.unit.id), analysis=analysis,
                                  contract=root_contract(view, fs), structure=structure, warnings=warnings)]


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
        available = view.budget.available
        values = intake_inputs(view)
        values.pop("us")
        units = "\n".join(f"- {u.title}" + (f": {u.goal}" if u.goal else "") for u in edit.units)

        def check(fs: FirstStructure) -> list[str]:
            problems = manifest_field_problems(fs.root_acceptance) + process_criteria("root", fs.root_acceptance)
            if not fs.split or fs.structure is None:
                return problems + ["the user approved a split: set split to true and give the structure"]
            if len(fs.structure.children) != len(edit.units):
                problems.append(f"give exactly {len(edit.units)} operational units, one per unit the user set")
            proposal = _apply_edit(normalise_proposal(fs.structure, view.unit.id, view.unit.path,
                                                      available=available), edit)
            return problems + check_proposal(proposal, available) + process_criteria_in(proposal)

        fs = await self.decide(runner, view, "write_structure", FirstStructure, purpose="write structure",
                               check=check, units=units,
                               design=render.contract(design.contract) if design else "(none)",
                               identity=render.identity(view.identity), budget=render.budget(available),
                               max_depth=view.settings.max_depth, root_requirements=root_requirements_text(),
                               unit_id=view.unit.id, **values)
        structure = known_inputs(titled_proposal(_apply_edit(normalise_proposal(
            fs.structure, view.unit.id, view.unit.path, available=available), edit)), attached_paths(view))
        return [ev.StructureWritten(**self.base(view, view.unit.id), structure=structure,
                                    contract=root_contract(view, fs))]
