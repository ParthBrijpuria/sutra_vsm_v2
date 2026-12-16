"""`sutra --fake`'s DemoRunner completes any goal through the real engine and VSM's real drivers."""

from __future__ import annotations

import pytest

from sutra.core.documents import FollowUpKind, Policy, PolicyLayerKind
from sutra.core.domain import BudgetBundle, ProjectStatus, UnitState
from sutra.core.settings import Settings
from sutra.orchestrator.demo import DemoRunner, minimal_from_schema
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
    assert goal in (tmp_path / "ws" / "output" / "result.md").read_text(encoding="utf-8")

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
