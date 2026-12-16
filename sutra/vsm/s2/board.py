"""S2 decision board: the decisions in force within a unit (Q37, Q37b, Q41).

Announced only: S2 never enforces a board decision. Operational units see the text of
each decision but never its author (ADR 0002). Posts tagged ``decision`` are queued for
the automatic conflict check against the decisions already in force (Haiku, run by the
S2 driver; the board only decides what needs checking).
"""

from __future__ import annotations

from dataclasses import dataclass, field

from sutra.core.documents import BoardDecision

DECISION_TAG = "decision"


@dataclass(frozen=True)
class BoardEntry:
    """What an operational unit sees: no author."""

    id: str
    text: str
    tag: str


@dataclass(frozen=True)
class CheckRequest:
    """A new decision to compare against the decisions already in force."""

    new: BoardDecision
    existing: tuple[BoardDecision, ...]


@dataclass
class DecisionBoard:
    _decisions: list[BoardDecision] = field(default_factory=list)
    _withdrawn: set[str] = field(default_factory=set)

    def post(self, decision: BoardDecision) -> CheckRequest | None:
        """Add a decision. Returns a check request when it is tagged `decision` and others exist."""
        if any(d.id == decision.id for d in self._decisions):
            raise ValueError(f"board decision {decision.id!r} already posted")
        existing = tuple(d for d in self.in_force() if d.tag == DECISION_TAG)
        self._decisions.append(decision)
        if decision.tag == DECISION_TAG and existing:
            return CheckRequest(decision, existing)
        return None

    def withdraw(self, decision_id: str) -> None:
        """A decision superseded by a conflict resolution stops being in force."""
        self._withdrawn.add(decision_id)

    def in_force(self) -> list[BoardDecision]:
        return [d for d in self._decisions if d.id not in self._withdrawn]

    def get(self, decision_id: str) -> BoardDecision | None:
        return next((d for d in self._decisions if d.id == decision_id), None)

    def view(self) -> list[BoardEntry]:
        """The authorless board shown to operational units."""
        return [BoardEntry(d.id, d.text, d.tag) for d in self.in_force()]
