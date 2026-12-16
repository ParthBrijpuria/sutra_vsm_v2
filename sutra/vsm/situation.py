"""A leaf unit's situation: the only description of the world a leaf prompt contains (Q41, ADR 0002).

Built from the unit's own contract, policy chain and budget, and from its parent's S2
`ChildView` (inputs and outputs without provider or consumers, authorless decisions).
Nothing about any other unit goes in.
"""

from __future__ import annotations

from pathlib import Path

from sutra.core.views import UnitView
from sutra.vsm import render
from sutra.vsm.s2 import ChildView, Coordinator


def child_view(view: UnitView) -> ChildView | None:
    """S2's view of this unit, rebuilt from the history (None for the root)."""
    if view.parent_id is None:
        return None
    s2 = Coordinator.from_events(view.project.id, view.parent_id, view.history)
    if view.unit.id not in s2.children:
        return None
    return s2.view_for(view.unit.id)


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


def situation(view: UnitView, cv: ChildView | None = None) -> str:
    cv = cv if cv is not None else child_view(view)
    parts = [
        _folder(view),
        "Your contract:\n" + render.contract(view.contract),
        "Your policy (every layer applies):\n" + render.policy_chain(view.policy_chain),
        "Your budget: " + render.unit_budget(view.budget),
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
