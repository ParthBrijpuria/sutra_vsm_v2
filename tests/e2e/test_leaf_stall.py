"""No leaf turn ends in silence, through the real Engine with FakeRunner (the real s1 stall: a rework
turn ended without submit_deliverable and the project sat Running forever).

Each branch: the root leaf's first turn is silent (no submission). Then:
- continue: the first continue turn submits -> audited -> Ready;
- escalate: every continue turn is silent too -> after LEAF_CONTINUES a human is asked (escalation
  approval with the leaf's words) -> the human's note comes back as a guidance turn that submits -> Ready;
- blocked: the leaf reports "blocked" -> a human is asked at once -> guidance submits -> Ready.
"""

from __future__ import annotations

import asyncio
import dataclasses

import pytest

from sutra.core.domain import ProjectStatus
from sutra.core.settings import Settings
from sutra.mcp.handlers import SutraToolHandlers
from sutra.runner.fake import FakeRunner
from sutra.vsm.drivers import default_drivers
from sutra.vsm.drivers.stall import LEAF_CONTINUES

from .harness import drive, step, write_files
from .scenarios import SCENARIO_1

SUBMIT = ("submit_deliverable", {"summary": "Report written", "paths": ["output/report.md"]})
MORE = {"status": "needs_more_turns", "note": "I can't tell which manifest fields to use"}
NOTE = "Use the manifest example in your situation and submit."


def script(branch: str) -> list[dict]:
    intake = SCENARIO_1.script[:4]
    audit = SCENARIO_1.script[-1]
    if branch == "continue":
        work = [step("leaf", "u-root", "start work", structured=MORE),
                step("leaf", "u-root", "continue work", tools=[SUBMIT],
                     structured={"status": "submitted"})]
    elif branch == "escalate":
        work = [step("leaf", "u-root", "start work", text="I gave up."),  # no outcome, no submission
                *[step("leaf", "u-root", "continue work", structured=MORE) for _ in range(LEAF_CONTINUES)],
                step("leaf", "u-root", "human guidance", tools=[SUBMIT], prompt_contains=NOTE)]
    else:
        work = [step("leaf", "u-root", "start work",
                     structured={"status": "blocked", "note": "I need to know the audience"}),
                step("leaf", "u-root", "human guidance", tools=[SUBMIT], prompt_contains=NOTE)]
    return [*intake, *work, audit]


@pytest.mark.parametrize("branch", ["continue", "escalate", "blocked"])
async def test_a_silent_leaf_never_stalls_the_project(branch, make_engine, tmp_path):
    sc = dataclasses.replace(SCENARIO_1, key=f"stall-{branch}", script=script(branch))
    fake = FakeRunner(sc.script)
    engine = make_engine(drivers=default_drivers(), settings=Settings(), runner=fake)
    fake.tool_handlers = SutraToolHandlers(engine.hub)
    ws = tmp_path / sc.key
    orch = await engine.create_project(name=sc.title, goal=sc.goal, workspace=str(ws), budget=sc.budget,
                                       goal_brief=sc.brief(), project_id=f"p-{branch}")
    write_files(ws, sc.files)

    await drive(orch, sc, wait=asyncio.sleep, timeout_s=20, escalation_note=NOTE)
    await orch.idle()
    assert orch.errors == [], orch.errors
    fake.assert_exhausted()
    s = orch.state
    assert s.project.status == ProjectStatus.READY

    purposes = [c.turn.purpose for c in fake.calls if c.spec.role.value == "leaf"]
    asked = [e for e in s.history if e.type == "approval_requested" and e.kind.value == "escalation"]
    if branch == "continue":
        assert purposes == ["start work", "continue work", "improve"] and not asked
    elif branch == "escalate":
        assert purposes == ["start work", *["continue work"] * LEAF_CONTINUES, "human guidance", "improve"]
        assert len(asked) == 1 and "can't tell which manifest fields" in asked[0].detail
    else:
        assert purposes == ["start work", "human guidance", "improve"]
        assert len(asked) == 1 and "I need to know the audience" in asked[0].detail
