"""The Phase 2 scenarios through the real Engine and VSM drivers with Runtime's scripted FakeRunner.

Each run takes the scenario's intended path; the scenario's own `check` asserts it (the same check the
real-CLI run uses). See `scenarios.py` for the specs and goal texts.
"""

from __future__ import annotations

import asyncio

import pytest

from sutra.core.settings import Settings
from sutra.mcp.handlers import SutraToolHandlers
from sutra.runner.fake import FakeRunner
from sutra.vsm.drivers import default_drivers

from .harness import Scenario, drive, write_files
from .scenarios import SCENARIOS


PARAMS = [pytest.param(s, id=s.key) for s in SCENARIOS]


@pytest.mark.parametrize("scenario", PARAMS)
async def test_scenario_fake(scenario: Scenario, make_engine, tmp_path):
    fake = FakeRunner(scenario.script)
    engine = make_engine(drivers=default_drivers(), settings=Settings(max_depth=scenario.max_depth), runner=fake)
    fake.tool_handlers = SutraToolHandlers(engine.hub)
    ws = tmp_path / scenario.key
    orch = await engine.create_project(name=scenario.title, goal=scenario.goal, workspace=str(ws),
                                       budget=scenario.budget, goal_brief=scenario.brief(),
                                       project_id=f"p-{scenario.key}")
    write_files(ws, scenario.files)

    await drive(orch, scenario, wait=asyncio.sleep, timeout_s=20)
    await orch.idle()
    assert orch.errors == [], orch.errors
    fake.assert_exhausted()
    scenario.check(orch.state)
    # every call was metered to the unit whose role ran, within the project's budget
    s = orch.state
    assert sum(s.budgets[u].spent.turns for u in s.units) == len(fake.calls)
