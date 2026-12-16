"""The design approval (docs/intake-redesign.md): intake defaults, the user's edited structure, and the quick fixes
on feasibility warnings as ready-to-send decision requests."""

from __future__ import annotations

from sutra.core import events as e
from sutra.core.api import DesignDecisionRequest, DesignView, QuickFixAction, WarningView
from sutra.core.documents import IntakeQuestions, QuickFix, QuickFixKind, StructureEdit, UnitEdit
from sutra.core.domain import BudgetBundle
from sutra.store.projection import ProjectState

NO_PREFERENCE = "(no preference; use your judgement)"
SUTRA_DECIDES_NOTE = "Let Sutra decide how to divide the work."


def fill_defaults(questions: IntakeQuestions | None, answers: list[str]) -> list[str]:
    """One answer per question; a blank (or missing) one becomes the question's default."""
    qs = questions.questions if questions is not None else []
    out = [a.strip() for a in answers]
    out += [""] * (len(qs) - len(out))
    return [a or ((getattr(qs[i], "default", "") or NO_PREFERENCE) if i < len(qs) else "") for i, a in enumerate(out)]


def structure_edit_of(design: e.DesignProposed) -> StructureEdit:
    """The proposed structure in the editable shape."""
    if design.structure is None:
        return StructureEdit(split=False)
    return StructureEdit(split=True, units=[UnitEdit(title=c.title, goal=c.goal) for c in design.structure.children])


def _norm(edit: StructureEdit) -> tuple:
    return (edit.split, tuple((u.title.strip(), u.goal.strip()) for u in edit.units) if edit.split else ())


def same_structure(edit: StructureEdit, design: e.DesignProposed) -> bool:
    return _norm(edit) == _norm(structure_edit_of(design))


def structure_problems(edit: StructureEdit) -> list[str]:
    if not edit.split:
        return []
    problems = []
    titles = [u.title.strip() for u in edit.units]
    if len(titles) < 2:
        problems.append("a split needs at least two units")
    if any(not t for t in titles):
        problems.append("every unit needs a title")
    if len({t.lower() for t in titles}) != len(titles):
        problems.append("unit titles must be different")
    return problems


def fix_request(fix: QuickFix, design: e.DesignProposed) -> DesignDecisionRequest:
    """A quick fix as the decision request that applies it."""
    match fix.kind:
        case QuickFixKind.RAISE_BUDGET:
            return DesignDecisionRequest(approved=True, budget=fix.budget)
        case QuickFixKind.USE_UNITS:
            n = fix.units or 2
            return DesignDecisionRequest(approved=False, edit_notes=f"Divide the work into {n} units.")
        case _:
            return DesignDecisionRequest(approved=False, edit_notes=SUTRA_DECIDES_NOTE, sutra_decides=True)


def design_view(state: ProjectState) -> DesignView | None:
    design = state.design
    if design is None:
        return None
    pending = next((a.id for a in state.approvals.values()
                    if a.pending and a.request.kind == e.ApprovalKind.DESIGN), None)
    root = state.project.root_unit_id
    budget = state.budgets[root].allocated if root in state.budgets else (state.initial_budget or BudgetBundle.zero())
    return DesignView(
        approval_id=pending, design=design, structure=structure_edit_of(design), budget=budget,
        warnings=[WarningView(warning=w, actions=[QuickFixAction(fix=f, request=fix_request(f, design))
                                                  for f in w.fixes]) for w in design.warnings])
