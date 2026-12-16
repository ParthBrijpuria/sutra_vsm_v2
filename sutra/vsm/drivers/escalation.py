"""Shared by the stall watcher and the contract review: the leaf's turn-ended marker and the stuck
escalation to the human (whose answer comes back to the leaf as a guidance turn, see `stall.py`)."""

from __future__ import annotations

from sutra.core import events as ev
from sutra.core.events import ApprovalKind
from sutra.core.views import UnitView

STUCK_PREFIX = "ap-stuck-"
WORDS_PREFIX = "Leaf's report: "
OPTIONS = ["continue with my note", "stop this unit"]


def is_marker(event) -> bool:
    return isinstance(event, ev.ProgressReported) and event.text.startswith(WORDS_PREFIX)


def marker_words(marker_text: str) -> str:
    rest = marker_text.removeprefix(WORDS_PREFIX)
    return rest.split("] ", 1)[1] if rest.startswith("[") and "] " in rest else rest


def escalate(driver, view: UnitView, why: str, *, unit_id: str | None = None, title: str | None = None) -> list:
    """The stuck escalation for a unit (by default the view's own; the parent passes its child's id and title)."""
    me = unit_id or view.unit.id
    title = title or view.unit.title
    seq = view.history[-1].seq if view.history else 0
    return [ev.ApprovalRequested(
        **driver.base(view, me), approval_id=f"{STUCK_PREFIX}{me}-{seq}", kind=ApprovalKind.ESCALATION,
        title=f"{title} is stuck",
        detail=(f"The unit \"{title}\" hasn't delivered its work and can't go on by itself. {why}\n\n"
                "Add a note with what it should do (for example the missing information), then continue; "
                "or stop this unit."),
        options=list(OPTIONS))]
