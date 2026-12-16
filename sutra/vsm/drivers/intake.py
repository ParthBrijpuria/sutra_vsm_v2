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
from sutra.vsm import render
from sutra.vsm.decisions import FirstStructure
from sutra.vsm.drivers.base import BaseDriver
from sutra.vsm.history import has_child_identity, intake_questions
from sutra.vsm.rubric import check_proposal, enforce_narrowing, joint_criteria_in, normalise_proposal

# ---------------------------------------------------------------- root contract requirements (Q45, Q50)
MANIFEST_CRITERION = AcceptanceCriterion(
    id="root-manifest",
    description=(
        "output/deliverable.json is a deliverable manifest listing every deliverable with its type, entry point "
        "(relative to the workspace), and how to open, serve or run it, with complete setup steps"
    ),
    check="Read output/deliverable.json, check it matches the deliverable manifest shape, and that every entry "
    "point exists and every run or serve command works from the workspace",
)
USAGE_CRITERION = AcceptanceCriterion(
    id="root-usage",
    description="Each deliverable can be opened or run by the user in one step from the manifest, with no "
    "unstated prerequisites",
)
ROOT_REQUIREMENTS: tuple[AcceptanceCriterion, ...] = (MANIFEST_CRITERION, USAGE_CRITERION)


def root_requirements_text() -> str:
    return "\n".join(f"- [{c.id}] {c.description}" for c in ROOT_REQUIREMENTS) + (
        "\nThese criteria are added to the root contract automatically; don't repeat them. The run report is "
        "written by Sutra from the event log."
    )


def root_contract(view: UnitView, structure: FirstStructure) -> Contract:
    own = [c for c in structure.root_acceptance if c.id not in {r.id for r in ROOT_REQUIREMENTS}]
    return Contract(
        id=f"k-{view.unit.id}",
        unit_id=view.unit.id,
        goal=structure.root_goal,
        acceptance=[*own, *ROOT_REQUIREMENTS],
        budget=view.budget.allocated,
    )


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
                return await self.form_identity(view, runner, answers=list(event.answers))
            case ev.DesignDecided(approved=False, edit_notes=notes) if intake and notes.strip():
                return await self.form_identity(view, runner, answers=list(view.intake_answers), edit_notes=notes)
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
                                      **self._policy_values(view))
        out: list = [ev.IntakeQuestionsAsked(**self.base(view, view.unit.id), questions=questions)]
        if not questions.questions:
            out += await self.form_identity(view, runner, answers=[], questions=questions)
        return out

    async def form_identity(self, view: UnitView, runner: UnitRunner, *, answers: list[str],
                            edit_notes: str = "", questions: IntakeQuestions | None = None) -> list:
        qs = questions if questions is not None else intake_questions(view.history)
        notes = f"\nThe user asked for a redesign with these notes; follow them:\n{edit_notes}" if edit_notes else ""
        identity = await self.decide(runner, view, "identity", IdentityStatement, purpose="identity",
                                     answers=render.qa(qs, answers), edit_notes=notes, **self._policy_values(view))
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

        def check(fs: FirstStructure) -> list[str]:
            if fs.split and fs.structure is None:
                return ["split is true but no structure was given"]
            if not fs.split:
                return []
            proposal = normalise_proposal(fs.structure, view.unit.id, view.unit.path)
            return check_proposal(proposal, available)

        def advise(fs: FirstStructure) -> list[str]:
            if not (fs.split and fs.structure):
                return []
            return joint_criteria_in(normalise_proposal(fs.structure, view.unit.id, view.unit.path))

        fs = await self.decide(runner, view, "first_structure", FirstStructure, purpose="first structure",
                               check=check, advise=advise, identity=render.identity(view.identity), analysis=render.doc(event.analysis),
                               budget=render.budget(available), max_depth=view.settings.max_depth,
                               root_requirements=root_requirements_text(), unit_id=view.unit.id)
        structure = normalise_proposal(fs.structure, view.unit.id, view.unit.path) if fs.split and fs.structure else None
        return [ev.DesignProposed(**self.base(view, view.unit.id), analysis=event.analysis,
                                  contract=root_contract(view, fs), structure=structure)]
