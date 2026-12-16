"""`sutra --fake`'s DemoRunner completes any goal through the real engine and VSM's real drivers."""

from __future__ import annotations

import asyncio

import pytest

from sutra.core.documents import FollowUpKind, Policy, PolicyLayerKind
from sutra.core.domain import BudgetBundle, ProjectStatus, UnitState
from sutra.core.settings import Settings
from sutra.orchestrator.demo import DemoRunner, minimal_from_schema, ticker_command
from sutra.vsm.drivers import default_drivers

from .conftest import BUDGET


async def drive_to(orch, status: ProjectStatus, rounds: int = 40) -> None:
    """Answer intake and approve everything, the way the UI's user would, until `status`."""
    for _ in range(rounds):
        await orch.idle(timeout=10)
        s = orch.state
        if s.project.status == status and not s.pending_approvals():
            return
        if s.project.status == ProjectStatus.INTAKE and s.intake_questions is not None and not s.intake_answers:
            await orch.answer_intake(["Me"] * len(s.intake_questions.questions))
            continue
        for ap in s.pending_approvals():
            await orch.resolve_approval(ap.id, approved=True)
    reasons = [x.reason for x in orch.state.history if x.type == "project_status_changed"]
    raise AssertionError(f"stuck at {orch.state.project.status}; errors: {orch.errors}; reasons: {reasons}")


@pytest.mark.parametrize("goal", ["Write a haiku about tea", "Build a tiny to-do web app with a REST API"])
async def test_any_goal_runs_to_ready(make_engine, tmp_path, goal):
    engine = make_engine(default_drivers(), settings=Settings())
    engine.runner = DemoRunner(engine.hub, delay_s=0)
    orch = await engine.create_project(name="demo", goal=goal, workspace=str(tmp_path / "ws"), budget=BUDGET,
                                       goal_brief=Policy(kind=PolicyLayerKind.GOAL_BRIEF, scope=goal))
    await drive_to(orch, ProjectStatus.READY)
    s = orch.state
    assert orch.errors == []
    assert all(u.state == UnitState.FINAL for u in s.units.values())
    assert len(s.units) == 3 and s.manifest is not None and s.run_report_path
    assert s.interfaces["i-notes"].spec.provider == "u-groundwork"
    assert (tmp_path / "ws" / "units" / "root" / "output" / "deliverable.json").is_file()  # the root's own output
    assert goal in (tmp_path / "ws" / "output" / "result.md").read_text(encoding="utf-8")  # published on Final
    ticker = next(i for i in s.manifest.items if i.run_command)  # so sutra --fake exercises Run/Stop/log
    assert ticker.run_command == ticker_command() and (tmp_path / "ws" / ticker.entry_point).is_file()

    qid = await orch.follow_up("What did you make?")
    await orch.idle()
    assert s.follow_ups[qid].kind == FollowUpKind.QUESTION and "demo" in s.follow_ups[qid].answer

    cid = await orch.follow_up("Make it longer", budget=BudgetBundle(cost_usd=1, turns=50, seconds=600))
    await drive_to(orch, ProjectStatus.READY)
    assert not [x for x in s.history if x.type == "algedonic_signal_raised"]  # the change came with its budget
    assert s.change_requests[f"cr-{cid}"].status.value == "completed"
    assert orch.errors == []


def test_minimal_instance_follows_the_schema():
    schema = {"$defs": {"K": {"enum": ["a", "b"]}}, "type": "object", "required": ["k", "n", "xs", "o"],
              "properties": {"k": {"$ref": "#/$defs/K"}, "n": {"type": "integer", "minimum": 2},
                             "xs": {"type": "array", "minItems": 1, "items": {"type": "string"}},
                             "o": {"anyOf": [{"type": "null"}, {"type": "boolean"}]}, "skip": {"type": "string"}}}
    assert minimal_from_schema(schema) == {"k": "a", "n": 2, "xs": ["demo"], "o": False}


async def test_the_demo_ticker_runs_through_the_shell_and_can_be_stopped(tmp_path):
    from sutra.core.documents import DeliverableItem, DeliverableType
    from sutra.workspace.deliverables import DeliverableRunner

    chunks: list[str] = []
    runner = DeliverableRunner(on_output=lambda out: chunks.append(out.text))
    item = DeliverableItem(name="Ticker", type=DeliverableType.SCRIPT, entry_point="t.py",
                           run_command=ticker_command())
    assert "\n" not in item.run_command
    handle = await runner.start(tmp_path, item, user_initiated=True)
    for _ in range(200):
        if any(c.startswith("tick 2") for c in chunks):
            break
        await asyncio.sleep(0.05)
    assert [c for c in chunks if c.startswith("tick")][:3] == ["tick 0\n", "tick 1\n", "tick 2\n"]
    assert not handle.done  # still ticking: a run the user can stop
    await runner.stop(handle.run_id)
    assert "[stopped]" in DeliverableRunner.read_log(tmp_path, handle.run_id)


async def test_the_demo_emits_live_steps_named_with_the_engines_call_id(make_engine, new_project):
    from sutra.orchestrator.metered import EngineUnitRunner
    from sutra.core.protocols import AgentTurn
    from sutra.core.domain import Role

    engine = make_engine()
    demo = engine.runner = DemoRunner(engine.hub, delay_s=0)
    got = []

    async def sink(step):
        got.append(step)

    demo.step_sink = sink
    orch = await new_project(engine)
    await EngineUnitRunner(orch, "u-root").call(Role.S4, "You are S4.", AgentTurn(prompt="Look ahead.",
                                                                                   purpose="scan"))
    [started] = [x for x in orch.state.history if x.type == "agent_call_started"]
    assert [(s.index, s.kind, s.call_id) for s in got] == [(0, "text", started.call_id),
                                                           (1, "tool", started.call_id),
                                                           (2, "result", started.call_id)]
    assert got[0].summary == "Demo: working on scan." and got[2].ok is True
