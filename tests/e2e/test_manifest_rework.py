"""From the first real s1 run: the root leaf guessed the manifest's fields, and the rework reason only
said how many validation errors there were, so it kept guessing.

Now the root leaf's turns carry the exact DeliverableManifest schema and an example, and a failed
manifest check sends back every error with its field path. Here a scripted root leaf writes a wrong
manifest; the rework reason must name each error; the leaf fixes it during its rework turn; Ready.
"""

from __future__ import annotations

import asyncio
import dataclasses
import json

from sutra.core.domain import ProjectStatus
from sutra.core.settings import Settings
from sutra.mcp.handlers import SutraToolHandlers
from sutra.runner.fake import FakeRunner
from sutra.vsm.drivers import default_drivers

from .harness import drive, step, write_files
from .scenarios import S1_FILES, SCENARIO_1

WRONG = json.dumps({"items": [{"name": "Report", "type": "pdf", "path": "output/report.md"}]})


async def test_wrong_manifest_comes_back_with_every_error(make_engine, tmp_path):
    script = list(SCENARIO_1.script)
    rework = step("leaf", "u-root", "rework", delay_ms=300, tools=[
        ("submit_deliverable", {"summary": "Manifest fixed", "paths": ["output/deliverable.json"]})])
    script.insert(-1, rework)  # before the (repeating) audit step
    scenario = dataclasses.replace(SCENARIO_1, key="s1-bad-manifest", script=script,
                                   files={**S1_FILES, "output/deliverable.json": WRONG})
    fake = FakeRunner(script)
    engine = make_engine(drivers=default_drivers(), settings=Settings(), runner=fake)
    fake.tool_handlers = SutraToolHandlers(engine.hub)
    ws = tmp_path / scenario.key
    orch = await engine.create_project(name=scenario.title, goal=scenario.goal, workspace=str(ws),
                                       budget=scenario.budget, goal_brief=scenario.brief(), project_id="p-bad")
    write_files(ws, scenario.files)

    def fix_when_sent_back(s) -> None:  # what the leaf would do in its rework turn
        if any(e.type == "rework_routed" for e in s.history):
            write_files(ws, {"output/deliverable.json": S1_FILES["output/deliverable.json"]})

    await drive(orch, scenario, wait=asyncio.sleep, timeout_s=20, on_tick=fix_when_sent_back)
    await orch.idle()
    assert orch.errors == [], orch.errors
    fake.assert_exhausted()
    s = orch.state
    assert s.project.status == ProjectStatus.READY

    (routed,) = [e for e in s.history if e.type == "rework_routed"]
    reason = routed.reason
    for expected in ("[root-manifest]", "summary: Field required", "items.0.type: Input should be",
                     '(got "pdf")', "items.0.entry_point: Field required", "items.0.path: Extra inputs"):
        assert expected in reason, (expected, reason)

    calls = {c.turn.purpose: c.turn.prompt for c in fake.calls if c.spec.role.value == "leaf"}
    for purpose in ("start work", "rework"):  # the schema and example are in every root leaf turn
        assert '"entry_point"' in calls[purpose] and "A minimal valid example" in calls[purpose]
    assert "items.0.type" in calls["rework"]
