from __future__ import annotations

import pytest

from sutra.core.documents import Policy, PolicyLayerKind
from sutra.core.domain import BudgetBundle
from sutra.core.settings import Settings
from sutra.orchestrator import Engine, FakeClock

from .fakes import ScriptedRunner

BUDGET = BudgetBundle(cost_usd=10.0, turns=600, seconds=7200)


class FakeWorkspace:
    def __init__(self) -> None:
        self.labels: list[str] = []

    async def ensure_layout(self) -> None:
        self.layout = True

    async def snapshot(self, label: str) -> str:
        self.labels.append(label)
        return f"commit{len(self.labels)}"


@pytest.fixture
def clock():
    return FakeClock()


@pytest.fixture
def runner():
    return ScriptedRunner()


@pytest.fixture
def workspace():
    return FakeWorkspace()


@pytest.fixture
async def make_engine(runner, clock, workspace):
    engines: list[Engine] = []

    def make(drivers=(), settings: Settings | None = None, runner_=None) -> Engine:
        eng = Engine(settings=settings or Settings(), runner=runner_ or runner, drivers=drivers, clock=clock,
                     workspace_factory=lambda path, pid: workspace)
        engines.append(eng)
        return eng

    yield make
    for eng in engines:
        await eng.close()


@pytest.fixture
def new_project(tmp_path):
    async def create(engine: Engine, name: str = "demo", budget: BudgetBundle = BUDGET, project_id: str = "p-test"):
        return await engine.create_project(
            name=name, goal="Build a demo", workspace=str(tmp_path / project_id), budget=budget,
            goal_brief=Policy(kind=PolicyLayerKind.GOAL_BRIEF, scope="Build a demo"), project_id=project_id)

    return create
