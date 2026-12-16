"""Shared helpers for VSM tests (imported as a plain module; tests/vsm is on sys.path)."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from sutra.core.events import parse_event

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "events"
FIXED_TS = datetime(2026, 12, 16, 12, 0, tzinfo=UTC)


def load_events(name: str) -> list:
    with open(FIXTURES / name, encoding="utf-8") as f:
        return [parse_event(line) for line in f if line.strip()]


class Ids:
    """Deterministic id factory for tests."""

    def __init__(self) -> None:
        self.n = 0

    def __call__(self, prefix: str) -> str:
        self.n += 1
        return f"{prefix}{self.n}"
