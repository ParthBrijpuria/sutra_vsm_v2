"""A leaf unit's situation: the only description of the world a leaf prompt contains (Q41, ADR 0002).

Built from the unit's own contract, policy chain and budget, from its parent's S2 `ChildView` (inputs and
outputs without provider or consumers, authorless decisions), and from the user's own words, which every
unit and auditor gets as background. Nothing Sutra knows about any other unit goes in.
"""

from __future__ import annotations

from pathlib import Path

from sutra.core.views import UnitView
from sutra.core import events as ev
from sutra.vsm import render
from sutra.vsm.feasibility import money
from sutra.vsm.history import Tree, intake_questions
from sutra.vsm.report import write_atomic
from sutra.vsm.requirements import above_text
from sutra.vsm.s2 import ChildView, Coordinator


def child_view(view: UnitView) -> ChildView | None:
    """S2's view of this unit, rebuilt from the history (None for the root)."""
    if view.parent_id is None:
        return None
    s2 = Coordinator.from_events(view.project.id, view.parent_id, view.history)
    if view.unit.id not in s2.children:
        return None
    return s2.view_for(view.unit.id)


REQUEST_PATH = "inputs/request.md"  # the user's words in full, when they are too long for every prompt
REQUEST_MAX, REQUEST_START = 8000, 3000  # characters


def user_words(view: UnitView, *, whole: bool = False) -> str:
    """What the user said, in their words: the request, their intake answers and notes, what they answered to this unit,
    to one above it (which gave it its job) or to one below it (whose work it checks), and every change since.
    A very long text goes to a file in the workspace; the prompt then has its start and the path (`whole`: never)."""
    qs, notes = intake_questions(view.history), view.intake_notes
    changes, asked, answers, asker, me, tree = [], {}, [], {}, view.unit.id, Tree.from_history(view.history)
    for e in view.history:
        match e:
            case ev.ApprovalRequested(kind=ev.ApprovalKind.ESCALATION):
                asker[e.approval_id] = e.unit_id
            case ev.ApprovalResolved(approved=True) if e.note.strip() and (who := asker.get(e.approval_id)):
                if who in tree.ancestry(me) or me in tree.ancestry(who):
                    answers.append(e.note)
            case ev.IntakeAnswered() if not notes:
                notes = e.notes
            case ev.DesignDecided(approved=False) if e.edit_notes.strip():
                changes.append(e.edit_notes)
            case ev.ChangeRequestQueued() | ev.ChangeRequestEdited():
                asked[e.change_request_id] = e.text
            case ev.ChangeRequestStarted() if e.change_request_id in asked:
                changes.append(asked[e.change_request_id])
    parts = [view.project.goal.strip()]
    if view.intake_answers:
        parts.append("Sutra's questions and the user's answers:\n" + render.qa(qs, list(view.intake_answers)))
    if notes.strip():
        parts.append("The user's other notes:\n" + notes.strip())
    if answers:
        parts.append("What the user answered when the work couldn't go on:\n" + "\n".join(f"- {a.strip()}" for a in answers))
    if changes:
        parts.append("What the user changed later (the last one wins):\n" + "\n".join(f"- {c.strip()}" for c in changes))
    text = "\n\n".join(parts)
    if whole or len(text) <= REQUEST_MAX:
        return text
    path = Path(view.project.workspace) / REQUEST_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    write_atomic(path, text + "\n")
    return f"(The start only. Read all of it first: {path})\n\n{text[:REQUEST_START].rstrip()}…"


def _interfaces(items, empty: str) -> str:
    if not items:
        return empty
    lines = []
    for i in items:
        state = "available" if i.published else "not available yet"
        shape = f"\n  shape: {i.shape}" if i.shape else ""
        lines.append(f"- {i.name} [{i.id}] at {i.path} ({state}): {i.description}{shape}")
    return "\n".join(lines)


def _folder(view: UnitView) -> str:
    absolute = Path(view.project.workspace) / view.unit.path
    return (f"Your folder: {view.unit.path} (absolute: {absolute}). It is your working directory: paths you "
            "write and submit are relative to it, and your output goes in output/ inside it. Interface paths "
            "are relative to the workspace root, " + str(Path(view.project.workspace)) + ".")


def proposed_inputs(view: UnitView) -> list[str]:
    """The inputs S3 gave this unit in the proposal that created it, for a contract signed without them."""
    kids = []
    for e in view.history:
        if isinstance(e, ev.DesignProposed | ev.StructureWritten) and e.structure is not None:
            kids += e.structure.children
        elif isinstance(e, ev.SplitProposed):
            kids += e.proposal.children
        elif isinstance(e, ev.SplitDecided) and e.verdict.counter is not None:
            kids += e.verdict.counter.children
        elif isinstance(e, ev.ChangeRouted) and e.route.new_child is not None:
            kids += [e.route.new_child]
    return next((list(c.inputs) for c in reversed(kids) if c.title == view.unit.title and c.inputs), [])


def _files(view: UnitView) -> list[str]:
    """The attached files this unit's contract assigns it, by absolute path (its cwd is its own folder)."""
    inputs = (view.contract.inputs if view.contract is not None else []) or proposed_inputs(view)
    if not inputs:
        return []
    return ["Files the user attached for your work (read-only; open them first): "
            + ", ".join(str(Path(view.project.workspace) / p) for p in inputs)]


def situation(view: UnitView, cv: ChildView | None = None) -> str:
    cv = cv if cv is not None else child_view(view)
    parts = [
        _folder(view),
        "The user's request, in their own words (background; your part is the contract below):\n" + user_words(view),
        "Your contract:\n" + render.contract(view.contract) + above_text(view.history, view.unit.id),
        *_files(view),
        "Your policy (every layer applies):\n" + render.policy_chain(view.policy_chain),
        f"Your budget: {render.unit_budget(view.budget)}. Used before this turn: {money(view.budget.spent)}",
    ]
    if cv is not None:
        parts.append("Inputs provided to you:\n" + _interfaces(cv.inputs, "(none)"))
        parts.append("Outputs you must publish with publish_interface:\n" + _interfaces(cv.outputs, "(none)"))
        if cv.waiting_for:
            parts.append("Still waiting for: " + ", ".join(cv.waiting_for))
        decisions = "\n".join(f"- [{d.id}] {d.text}" for d in cv.decisions) or "(none)"
        parts.append("Decisions in force:\n" + decisions)
        others = [p for p in cv.owned_paths if p != view.unit.path]
        if others:
            parts.append("You may also write: " + ", ".join(others))
    if view.identity is not None and view.parent_id is None:
        parts.append("Project identity:\n" + render.identity(view.identity))
    return "\n\n".join(parts)
