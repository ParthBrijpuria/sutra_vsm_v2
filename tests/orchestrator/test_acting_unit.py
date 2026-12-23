"""Who made a call: `AgentCallStarted.acting_unit_id` is the unit whose
function ran, `about_unit_id` the unit a parent's call is about. Decided from kind and parent links only, so the
tests cover two depths: a viable unit inside a viable unit, with worker leaves."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime

from sutra.core import events as e
from sutra.core.documents import Policy, PolicyLayerKind
from sutra.core.domain import BudgetBundle, Role, UnitKind
from sutra.core.settings import Settings
from sutra.mcp.handlers import SutraToolHandlers
from sutra.runner.fake import FakeRunner
from sutra.store.projection import ProjectState
from sutra.vsm.drivers import default_drivers

from e2e.harness import drive, write_files
from e2e.scenarios import GUIDE, KEY, PRACTICE, QUIZ, ROOT, SCENARIO_3

TS = datetime(2026, 12, 22, tzinfo=UTC)


def tree(kinds: dict[str, UnitKind]) -> ProjectState:
    """root > a > (a1, a2), root > b; a is viable inside the viable root."""
    s = ProjectState()
    pol = Policy(kind=PolicyLayerKind.CHILD_IDENTITY)
    s.apply(e.ProjectCreated(seq=1, ts=TS, project_id="p", name="n", goal="g", workspace="w",
                             budget=BudgetBundle(cost_usd=1, turns=1, seconds=1), goal_brief=pol,
                             organisation_policy=pol))
    seq = 2
    for uid, parent, depth in [("r", None, 0), ("a", "r", 1), ("b", "r", 1), ("a1", "a", 2), ("a2", "a", 2)]:
        s.apply(e.UnitCreated(seq=seq, ts=TS, project_id="p", unit_id=uid, parent_id=parent, depth=depth, title=uid,
                              path=uid, policy=pol))
        seq += 1
    for uid, kind in kinds.items():
        s.apply(e.UnitKindChanged(seq=seq, ts=TS, project_id="p", unit_id=uid, kind=kind))
        seq += 1
    return s


def test_rule_at_two_depths():
    s = tree({"r": UnitKind.VIABLE, "a": UnitKind.VIABLE})
    for role in (Role.S2, Role.S3, Role.S3_STAR, Role.S4, Role.S5):
        assert s.acting_unit("a1", role) == "a" and s.acting_unit("a2", role) == "a"  # workers inside a viable unit
        assert s.acting_unit("b", role) == "r"  # a worker of the top unit: the same rule one level up
        assert s.acting_unit("a", role) == "a" and s.acting_unit("r", role) == "r"  # viable units run their own
    for uid in ("r", "a", "b", "a1", "a2"):
        assert s.acting_unit(uid, Role.LEAF) == uid  # the work is always the unit's own


def test_rule_follows_kind_not_position():
    s = tree({"r": UnitKind.VIABLE})  # a has children on record but hasn't become viable: still a worker
    assert s.acting_unit("a", Role.S3_STAR) == "r"
    assert s.acting_unit("a1", Role.S3_STAR) == "a"  # its parent's functions, whatever that parent's state
    lone = tree({})
    assert lone.acting_unit("r", Role.S5) == "r"  # a unit with no parent runs its own, worker or not


def test_old_logs_load():
    old = e.parse_event({"type": "agent_call_started", "seq": 5, "ts": "2026-12-01T00:00:00Z", "project_id": "p",
                         "unit_id": "u-a", "call_id": "c1", "role": "s3*", "session_id": "s", "model": "m",
                         "purpose": "audit"})
    assert old.acting_unit_id is None and old.about_unit_id is None  # the UI's fallback applies


async def test_calls_record_who_acted_two_levels_deep(make_engine, tmp_path):
    sc = SCENARIO_3  # root > Guide, Practice; Practice splits into Quiz and Answer key (viable inside viable)
    fake = FakeRunner(sc.script)
    engine = make_engine(drivers=default_drivers(), settings=Settings(max_depth=sc.max_depth), runner_=fake)
    fake.tool_handlers = SutraToolHandlers(engine.hub)
    ws = tmp_path / sc.key
    orch = await engine.create_project(name=sc.title, goal=sc.goal, workspace=str(ws), budget=sc.budget,
                                       goal_brief=sc.brief(), project_id=f"p-{sc.key}")
    write_files(ws, sc.files)
    await drive(orch, sc, wait=asyncio.sleep, timeout_s=20)
    await orch.idle()
    assert orch.errors == [], orch.errors
    s = orch.state
    assert s.units[PRACTICE].kind == UnitKind.VIABLE and s.units[PRACTICE].parent_id == ROOT

    calls = [ev for ev in s.history if isinstance(ev, e.AgentCallStarted)]
    assert calls and all(c.acting_unit_id for c in calls)

    def acted(role: Role, unit: str, purpose: str) -> set[tuple[str, str | None]]:
        return {(c.acting_unit_id, c.about_unit_id) for c in calls
                if c.role == role and c.unit_id == unit and c.purpose.startswith(purpose)}

    # audits of workers are their parent's S3*, at both depths; a viable unit audits itself
    assert acted(Role.S3_STAR, QUIZ, "audit") == {(PRACTICE, None)}
    assert acted(Role.S3_STAR, KEY, "audit") == {(PRACTICE, None)}
    assert acted(Role.S3_STAR, GUIDE, "audit") == {(ROOT, None)}
    assert acted(Role.S3_STAR, PRACTICE, "audit") == {(PRACTICE, None)}
    # child identities: the parent's S5, about each child, at both depths
    assert acted(Role.S5, ROOT, "child identity") == {(ROOT, GUIDE), (ROOT, PRACTICE)}
    assert acted(Role.S5, PRACTICE, "child identity") == {(PRACTICE, QUIZ), (PRACTICE, KEY)}
    # the worker's split is judged by its parent, about it
    assert acted(Role.S4, ROOT, "split analysis") == {(ROOT, PRACTICE)}
    assert acted(Role.S3, ROOT, "judge split") == {(ROOT, PRACTICE)}
    # Practice's work before its split was its own; after it, its S3 integrates its units
    assert acted(Role.LEAF, PRACTICE, "start work") == {(PRACTICE, None)}
    assert acted(Role.S3, PRACTICE, "integrate") == {(PRACTICE, None)}
    # intake: the unit with no parent runs its own functions, though it is still a worker then
    assert acted(Role.S5, ROOT, "intake questions") == {(ROOT, None)}
    assert all(c.acting_unit_id == c.unit_id for c in calls if c.role == Role.LEAF)
