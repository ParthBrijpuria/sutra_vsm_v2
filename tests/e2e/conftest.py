from __future__ import annotations

import pytest

from sutra.orchestrator import Engine, FakeClock


class FakeWorkspace:
    """Snapshots without git (the fake runs edit nothing; the scenario writes its files directly)."""

    def __init__(self) -> None:
        self.labels: list[str] = []

    async def ensure_layout(self) -> None:
        pass

    async def snapshot(self, label: str) -> str:
        self.labels.append(label)
        return f"commit{len(self.labels)}"


@pytest.fixture
async def make_engine():
    engines: list[Engine] = []

    def make(*, drivers, settings, runner) -> Engine:
        ws = FakeWorkspace()
        eng = Engine(settings=settings, runner=runner, drivers=drivers, clock=FakeClock(),
                     workspace_factory=lambda path, pid: ws)
        engines.append(eng)
        return eng

    yield make
    for eng in engines:
        await eng.close()
