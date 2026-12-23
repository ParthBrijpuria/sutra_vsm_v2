"""v0.2 planning through the real Engine and VSM drivers: a small clear goal starts after two planning calls, and
the root, finding the job too much for one worker, splits its own job instead of waiting on a parent it hasn't got."""

from __future__ import annotations

import asyncio

from sutra.core.documents import Policy, PolicyLayerKind
from sutra.core.domain import BudgetBundle, ProjectStatus, UnitKind
from sutra.core.settings import Settings
from sutra.mcp.handlers import SutraToolHandlers
from sutra.runner.fake import FakeRunner
from sutra.vsm.drivers import default_drivers

from .harness import ESTIMATE, LIMIT, ROOT_CRITERIA, audit, child_policy, criterion, identity, manifest, step, weighed, write_files

ROOT = "u-root"
AC = [criterion("a1", "The guide reads well", "open output/guide.md")]


def _analysis(chance: int, **extra) -> dict:
    return {"activities": [{"name": "Guide", "description": "Write it"}],
            "axes": [{"name": "audience", "evidence": "children and teachers read differently"}],
            "fit": {"chance": chance, "reason": "Two very different readers"}, **extra}


def _child(key: str) -> dict:
    return {"key": key, "title": key.title(), "goal": f"The part for {key}", "reader": key, "acceptance": AC,
            "estimate": ESTIMATE}


def _work(uid: str) -> list[dict]:
    return [step("leaf", uid, "start work", tools=[("submit_deliverable", {"summary": "done", "paths": ["output/p.md"]})],
                 structured={"status": "submitted"}),
            step("s3*", uid, "audit", structured=audit(uid, True, ["a1"]))]


SCRIPT = [
    step("s5", ROOT, "intake questions", structured={"questions": [], "identity": identity("notes", "A guide")}),
    step("s4", ROOT, "activities", structured=_analysis(85, draft={"goal": "A guide", "reader": "a class",
                                                                    "acceptance": AC, "estimate": ESTIMATE})),
    step("leaf", ROOT, "start work", structured={"status": "split_proposed"}, tools=[("propose_split", {
        "reason": "Two readers pull the text apart", "driver": "audience", "order": "both at once", "own_work": ESTIMATE,
        "limit": {"kind": "too_much_at_once", "evidence": "two readers' needs at once"},
        "children": [_child("pupils"), _child("teachers")]})]),
    step("s4", ROOT, "split analysis", structured=_analysis(50, limits=[LIMIT], remedy="split", alone=ESTIMATE)),
    step("s3", ROOT, "judge split", structured={"verdict": "approve", "reason": "Two readers, two voices"}), weighed(),
    step("s5", ROOT, "child identity", structured=child_policy(), repeat=True),
    *_work("u-pupils"), *_work("u-teachers"),
    step("s3", ROOT, "integrate", structured={"summary": "joined", "paths": ["output/guide.md"]}),
    step("s3*", ROOT, "audit", structured=audit(ROOT, True, ["a1", *ROOT_CRITERIA])),
]


async def test_two_planning_calls_then_the_root_splits_itself(make_engine, tmp_path):
    fake = FakeRunner(SCRIPT)
    engine = make_engine(drivers=default_drivers(), settings=Settings(), runner=fake)
    fake.tool_handlers = SutraToolHandlers(engine.hub)
    ws = tmp_path / "plan"
    orch = await engine.create_project(name="Guide", goal="A guide for pupils and teachers", workspace=str(ws),
                                       budget=BudgetBundle(cost_usd=10, turns=600, seconds=7200), project_id="p-plan",
                                       goal_brief=Policy(kind=PolicyLayerKind.GOAL_BRIEF))
    write_files(ws, {"units/root/output/guide.md": "# Guide", "units/root/u-pupils/output/p.md": "a",
                     "units/root/u-teachers/output/p.md": "b", "units/root/output/deliverable.json": manifest(
                         "A guide", {"name": "Guide", "type": "document", "entry_point": "output/guide.md"})})
    await orch.idle()
    s = orch.state
    assert [c.turn.purpose for c in fake.calls] == ["intake questions", "activities"]
    (design,) = [a for a in s.pending_approvals() if a.request.kind.value == "design"]  # the user still approves
    assert s.identity.statement == "A guide" and s.design.analysis.fit.chance == 85
    await orch.resolve_approval(design.id, approved=True)
    for _ in range(200):
        await asyncio.sleep(0.05)
        if s.project.status == ProjectStatus.READY or orch.errors:
            break
    assert orch.errors == []
    assert s.project.status == ProjectStatus.READY and s.root.kind == UnitKind.VIABLE
    assert set(s.children[ROOT]) == {"u-pupils", "u-teachers"}
    assert s.contracts["u-pupils"].reader == "pupils"
    assert s.split_verdicts[ROOT].fit.chance == 50 and s.split_verdicts[ROOT].axis == "audience"
    fake.assert_exhausted()
