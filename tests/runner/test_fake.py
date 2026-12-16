import asyncio
import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from sutra.core import documents as d
from sutra.core import events as ev
from sutra.core.domain import Role
from sutra.core.protocols import AgentRunner, AgentTurn, RunErrorKind
from sutra.mcp.handlers import SutraToolHandlers
from sutra.runner.fake import FakeRunner, NoScriptedStep, ScriptError, load_script
from sutra.runner.memory_store import InMemoryEventStore

from runtime_helpers import make_spec

ROOT = Path(__file__).resolve().parents[2]
SMALL_EVENTS = ROOT / "fixtures" / "events" / "small.jsonl"
T = datetime(2026, 12, 16, 10, 0, tzinfo=timezone.utc)


def fixed_clock():
    return T


async def seed_small(store):
    """The events before any agent call in small.jsonl (project, unit, budget) plus the contract."""
    for line in SMALL_EVENTS.read_text(encoding="utf-8").splitlines():
        e = ev.parse_event(line)
        if e.type in ("project_created", "unit_created", "budget_allocated", "contract_signed"):
            await store.append(e)


def test_is_an_agent_runner():
    assert isinstance(FakeRunner([]), AgentRunner)


def test_all_scripts_load():
    for path in (ROOT / "fixtures" / "fake_cli" / "scripts").glob("*.json"):
        assert load_script(path), path


async def test_small_script_reproduces_small_fixture():
    store = InMemoryEventStore()
    await seed_small(store)
    runner = FakeRunner("small", tool_handlers=SutraToolHandlers(store, clock=fixed_clock))
    s5, s4, s3, leaf, s3s = (make_spec(r) for r in (Role.S5, Role.S4, Role.S3, Role.LEAF, Role.S3_STAR))
    schema = {"type": "object"}

    r1 = await runner.run_turn(s5, AgentTurn(prompt="Ask the intake questions for this goal.", json_schema=schema), resume=False)
    d.IntakeQuestions.model_validate(r1.structured)
    r2 = await runner.run_turn(s5, AgentTurn(prompt="Write the identity statement.", json_schema=schema), resume=True)
    d.IdentityStatement.model_validate(r2.structured)
    r3 = await runner.run_turn(s4, AgentTurn(prompt="List activities and complexity drivers.", json_schema=schema), resume=False)
    d.S4Analysis.model_validate(r3.structured)
    rs3 = await runner.run_turn(s3, AgentTurn(prompt="Propose the first structure.", purpose="first structure", json_schema=schema), resume=False)
    from sutra.vsm.decisions import FirstStructure

    fs = FirstStructure.model_validate(rs3.structured)
    assert not fs.split and fs.structure is None and [c.id for c in fs.root_acceptance] == ["a1", "a2"]
    r4 = await runner.run_turn(leaf, AgentTurn(prompt="Do the work in your contract."), resume=False)
    r5 = await runner.run_turn(leaf, AgentTurn(prompt="Continue the work."), resume=True)
    r6 = await runner.run_turn(s3s, AgentTurn(prompt="Audit the deliverable.", json_schema=schema), resume=False)
    audit = d.AuditResult.model_validate(r6.structured)
    runner.assert_exhausted()

    # Costs and turns match the agent_call_finished events of the fixture, in order.
    fixture = [ev.parse_event(l) for l in SMALL_EVENTS.read_text(encoding="utf-8").splitlines()]
    finished = [e for e in fixture if e.type == "agent_call_finished"]
    results = [r1, r2, r3, rs3, r4, r5, r6]
    assert [(r.cost_usd, r.turns) for r in results] == [(e.cost_usd, e.turns) for e in finished]
    assert all(r.ok for r in results)
    assert r4.session_id == leaf.session_id
    assert audit.passed

    # Tool calls produced the same tool-made events as the fixture.
    made = [e for e in store.all("p-small") if e.type in ("progress_reported", "deliverable_submitted")]
    expected = [e for e in fixture if e.type in ("progress_reported", "deliverable_submitted")]
    strip = lambda e: e.model_dump(exclude={"seq", "ts"})
    assert [strip(e) for e in made] == [strip(e) for e in expected]
    # read_contract returned the signed contract.
    assert runner.calls[4].tool_results[0]["contract"]["id"] == "k-root"


async def test_unmatched_turn_raises_clearly():
    runner = FakeRunner([{"match": {"role": "s5"}, "result": {"text": "x"}}])
    with pytest.raises(NoScriptedStep, match="role=leaf"):
        await runner.run_turn(make_spec(Role.LEAF), AgentTurn(prompt="hi"), resume=False)


async def test_steps_are_used_once_in_order_and_repeat_works():
    runner = FakeRunner([
        {"match": {"role": "leaf"}, "result": {"text": "first"}},
        {"match": {"role": "leaf"}, "result": {"text": "again"}, "repeat": True},
    ], check_sessions=False)
    spec = make_spec()
    texts = [(await runner.run_turn(spec, AgentTurn(prompt="p"), resume=False)).text for _ in range(3)]
    assert texts == ["first", "again", "again"]
    runner.assert_exhausted()


async def test_match_keys():
    runner = FakeRunner([
        {"match": {"has_schema": True}, "result": {"text": "schema"}},
        {"match": {"prompt_contains": ["alpha", "BETA"]}, "result": {"text": "both"}},
        {"match": {"unit_id": "u-2", "project_id": "p-x"}, "result": {"text": "unit"}},
    ], check_sessions=False)
    assert (await runner.run_turn(make_spec(unit_id="u-2", project_id="p-x"), AgentTurn(prompt="z"), resume=False)).text == "unit"
    assert (await runner.run_turn(make_spec(), AgentTurn(prompt="Alpha and beta"), resume=False)).text == "both"
    assert (await runner.run_turn(make_spec(), AgentTurn(prompt="q", json_schema={}), resume=False)).text == "schema"


async def test_session_checks():
    runner = FakeRunner([{"match": {}, "result": {}, "repeat": True}])
    spec = make_spec()
    bad = await runner.run_turn(spec, AgentTurn(prompt="p"), resume=True)
    assert not bad.ok and bad.error_kind is RunErrorKind.CRASH
    assert (await runner.run_turn(spec, AgentTurn(prompt="p"), resume=False)).ok
    dup = await runner.run_turn(spec, AgentTurn(prompt="p"), resume=False)
    assert not dup.ok and "already in use" in dup.error
    assert (await runner.run_turn(spec, AgentTurn(prompt="p"), resume=True)).ok


async def test_scripted_errors_come_back_as_results():
    runner = FakeRunner([{"match": {}, "result": {"ok": False, "error_kind": "rate_limit", "retry_after_seconds": 60, "error": "429"}}])
    r = await runner.run_turn(make_spec(), AgentTurn(prompt="p"), resume=False)
    assert not r.ok and r.error_kind is RunErrorKind.RATE_LIMIT and r.retry_after_seconds == 60


async def test_cancel_stops_only_the_unit():
    runner = FakeRunner([{"match": {}, "result": {"text": "done"}, "delay_ms": 2000, "repeat": True}])
    a = asyncio.create_task(runner.run_turn(make_spec(unit_id="u-a"), AgentTurn(prompt="p"), resume=False))
    b = asyncio.create_task(runner.run_turn(make_spec(unit_id="u-b"), AgentTurn(prompt="p"), resume=False))
    await asyncio.sleep(0.05)
    await runner.cancel("p-small", "u-a")
    ra = await asyncio.wait_for(a, 1)
    assert not ra.ok and ra.error == "cancelled"
    assert not b.done()
    await runner.cancel("p-small")
    rb = await asyncio.wait_for(b, 1)
    assert rb.error == "cancelled"


async def test_tool_calls_need_handlers():
    runner = FakeRunner([{"match": {}, "result": {}, "tool_calls": [{"tool": "report_progress", "input": {"text": "x"}}]}])
    with pytest.raises(ScriptError, match="tool_handlers"):
        await runner.run_turn(make_spec(), AgentTurn(prompt="p"), resume=False)


async def test_tool_errors_are_reported():
    store = InMemoryEventStore()
    runner = FakeRunner(
        [{"match": {}, "result": {}, "tool_calls": [{"tool": "resolve_conflict", "input": {}}]}],
        tool_handlers=SutraToolHandlers(store),
    )
    with pytest.raises(ScriptError, match="not available to the leaf role"):
        await runner.run_turn(make_spec(), AgentTurn(prompt="p"), resume=False)


async def test_discover_connectors():
    assert await FakeRunner([], connectors=["claude.ai Gmail"]).discover_connectors() == ["claude.ai Gmail"]


@pytest.mark.parametrize("bad", [
    {"match": {"rolee": "s5"}, "result": {}},
    {"match": {}, "result": {"cost": 1}},
    {"match": {}, "result": {}, "tool_calls": [{"input": {}}]},
    {"match": {}, "result": {}, "extra": 1},
])
def test_bad_scripts_fail_at_load(bad):
    with pytest.raises(ScriptError):
        load_script([bad])


async def test_purpose_matches_turn_purpose_exactly_when_set():
    if "purpose" not in AgentTurn.model_fields:
        pytest.skip("AgentTurn.purpose not in the contract yet")
    runner = FakeRunner([
        {"match": {"purpose": "identity"}, "result": {"text": "id"}},
        {"match": {"purpose": "judge split"}, "result": {"text": "judge"}},
    ], check_sessions=False)
    # The prompt mentions "identity", but the declared purpose wins.
    r = await runner.run_turn(make_spec(), AgentTurn(prompt="check identity fit", purpose="judge split"), resume=False)
    assert r.text == "judge"


async def test_permission_prompt_steps_go_through_the_bridge():
    from sutra.core.events import ApprovalResolved

    store = InMemoryEventStore()
    send = {"tool_name": "mcp__claude_ai_Gmail__send_message", "input": {"to": "a@b.c"}, "tool_use_id": "t1"}
    runner = FakeRunner([
        {"match": {"unit_id": "u-a"}, "result": {"text": "sent"}, "tool_calls": [{"tool": "permission_prompt", "input": send}]},
        {"match": {"unit_id": "u-b"}, "result": {"text": "sent"}, "tool_calls": [{"tool": "permission_prompt", "input": send}]},
        {"match": {"unit_id": "u-c"}, "result": {"text": "x"}, "tool_calls": [{"tool": "permission_prompt", "input": send}]},
    ], tool_handlers=SutraToolHandlers(store, clock=fixed_clock))
    a = asyncio.create_task(runner.run_turn(make_spec(unit_id="u-a"), AgentTurn(prompt="p"), resume=False))
    for _ in range(100):
        asked = [e for e in store.all("p-small") if e.type == "approval_requested"]
        if asked:
            break
        await asyncio.sleep(0.01)
    assert not a.done()  # only this unit waits
    await store.append(ApprovalResolved(ts=T, project_id="p-small", unit_id="u-a", approval_id=asked[0].approval_id,
                                        approved=True, scope="run"))
    ra = await asyncio.wait_for(a, 5)
    assert ra.ok and ra.permission_denials == [] and runner.calls[0].tool_results[0]["behavior"] == "allow"
    # Run scope: another unit isn't asked again.
    rb = await asyncio.wait_for(runner.run_turn(make_spec(unit_id="u-b"), AgentTurn(prompt="p"), resume=False), 5)
    assert rb.permission_denials == []
    assert len([e for e in store.all("p-small") if e.type == "approval_requested"]) == 1
    # A waiting permission prompt is cancellable.
    store2 = InMemoryEventStore()
    r2 = FakeRunner([{"match": {}, "result": {}, "tool_calls": [{"tool": "permission_prompt", "input": send}]}],
                    tool_handlers=SutraToolHandlers(store2, clock=fixed_clock))
    c = asyncio.create_task(r2.run_turn(make_spec(unit_id="u-c"), AgentTurn(prompt="p"), resume=False))
    await asyncio.sleep(0.1)
    await r2.cancel("p-small", "u-c")
    assert (await asyncio.wait_for(c, 5)).error == "cancelled"


async def test_denied_permission_lands_in_permission_denials():
    from sutra.core.events import ApprovalResolved

    store = InMemoryEventStore()
    send = {"tool_name": "Bash", "input": {"command": "git push origin main"}, "tool_use_id": "t9"}
    runner = FakeRunner([{"match": {}, "result": {"text": "x"}, "tool_calls": [{"tool": "permission_prompt", "input": send}]}],
                        tool_handlers=SutraToolHandlers(store, clock=fixed_clock))
    task = asyncio.create_task(runner.run_turn(make_spec(), AgentTurn(prompt="p"), resume=False))
    while not [e for e in store.all("p-small") if e.type == "approval_requested"]:
        await asyncio.sleep(0.01)
    req = [e for e in store.all("p-small") if e.type == "approval_requested"][0]
    await store.append(ApprovalResolved(ts=T, project_id="p-small", unit_id="u-root", approval_id=req.approval_id, approved=False))
    r = await asyncio.wait_for(task, 5)
    assert r.permission_denials == [{"tool_name": "Bash", "tool_use_id": "t9", "tool_input": {"command": "git push origin main"}}]
