from datetime import datetime, timezone

import pytest

from sutra.core import events as ev
from sutra.core.documents import Policy, PolicyLayerKind, RubricVerdict, Verdict
from sutra.core.domain import Role
from sutra.core.tools import ROLE_TOOLS, TOOL_INPUTS
from sutra.mcp.handlers import SutraToolHandlers, ToolContext, ToolError
from sutra.runner.memory_store import InMemoryEventStore

T = datetime(2026, 12, 16, 10, 0, tzinfo=timezone.utc)
P = "p-1"


def ids():
    n = iter(range(1, 1000))
    return lambda prefix: f"{prefix}-{next(n)}"


@pytest.fixture
async def env():
    store = InMemoryEventStore()
    pol = Policy(kind=PolicyLayerKind.CHILD_IDENTITY)
    await store.append(ev.UnitCreated(ts=T, project_id=P, unit_id="u-root", parent_id=None, depth=0, title="Root", path="units/root", policy=pol))
    await store.append(ev.UnitCreated(ts=T, project_id=P, unit_id="u-a", parent_id="u-root", depth=1, title="A", path="units/root/a", policy=pol))
    return store, SutraToolHandlers(store, clock=lambda: T, new_id=ids())


def ctx(role=Role.LEAF, unit="u-a"):
    return ToolContext(project_id=P, unit_id=unit, role=role)


def test_every_role_tool_has_an_implementation():
    for role, tools in ROLE_TOOLS.items():
        for t in tools:
            assert t in TOOL_INPUTS and hasattr(SutraToolHandlers, f"_t_{t}"), (role, t)


async def test_report_progress_writes_event_attributed_to_session(env):
    store, h = env
    assert await h.call(ctx(), "report_progress", {"text": "half way"}) == {"ok": True}
    last = store.all(P)[-1]
    assert last.type == "progress_reported" and last.unit_id == "u-a" and last.text == "half way" and last.ts == T


async def test_role_gate(env):
    _, h = env
    with pytest.raises(ToolError, match="not available to the s4 role"):
        await h.call(ctx(Role.S4), "report_progress", {"text": "x"})
    with pytest.raises(ToolError, match="Unknown"):
        await h.call(ctx(), "rm_rf", {})
    with pytest.raises(ToolError, match="permission bridge"):
        await h.call(ctx(), "permission_prompt", {"tool_name": "Write", "input": {}})


async def test_invalid_input_is_explained(env):
    _, h = env
    with pytest.raises(ToolError, match="text"):
        await h.call(ctx(), "report_progress", {})
    with pytest.raises(ToolError, match="(?i)extra"):
        await h.call(ctx(), "report_progress", {"text": "x", "bogus": 1})
    with pytest.raises(ToolError, match="trigger"):
        await h.call(ctx(), "raise_signal", {"trigger": "bored", "detail": "x"})


async def test_read_contract(env):
    store, h = env
    out = await h.call(ctx(), "read_contract", {})
    assert out["contract"] is None and out["policy"]["kind"] == "child_identity"
    contract = {"id": "k-a", "unit_id": "u-a", "goal": "g", "acceptance": [], "budget": {"cost_usd": 1, "turns": 1, "seconds": 1}}
    await store.append(ev.ContractSigned(ts=T, project_id=P, unit_id="u-a", contract=contract))
    assert (await h.call(ctx(), "read_contract", {}))["contract"]["id"] == "k-a"


def child(title):
    return {"title": title, "goal": "g", "acceptance": [{"id": "a", "description": "d"}],
            "budget": {"cost_usd": 0.5, "turns": 10, "seconds": 60}}


LIMIT = {"kind": "too_much_work", "evidence": "two whole jobs"}


async def test_propose_split(env):
    store, h = env

    async def decided():
        await store.append(ev.SplitDecided(ts=T, project_id=P, unit_id="u-a", decided_by="u-root", verdict=RubricVerdict(
            verdict=Verdict.REJECT, reason="r")))

    await h.call(ctx(), "propose_split", {"limit": LIMIT, "reason": "big", "driver": "technology", "children": [child("x"), child("y")]})
    e = store.all(P)[-1]
    assert e.type == "split_proposed" and e.proposal.unit_id == "u-a" and not e.mid_work
    with pytest.raises(ToolError, match="Your split proposal isn't decided yet"):  # else both would be carried out
        await h.call(ctx(), "propose_split", {"limit": LIMIT, "reason": "big", "driver": "technology", "children": [child("x"), child("y")]})
    await decided()
    await h.call(ctx(), "report_progress", {"text": "started"})
    await h.call(ctx(), "propose_split", {"limit": LIMIT, "reason": "big", "driver": "market", "children": [child("x"), child("y")]})
    assert store.all(P)[-1].mid_work
    await decided()
    iface = {"id": "i-api", "name": "API", "description": "d", "path": "units/root/_interfaces/i-api/api.json",
             "provider": "be", "consumers": ["fe"]}
    if "interfaces" in TOOL_INPUTS["propose_split"].model_fields:
        await h.call(ctx(), "propose_split", {"limit": LIMIT, "reason": "big", "driver": "market",
                                              "children": [child("x"), child("y")], "interfaces": [iface]})
        assert store.all(P)[-1].proposal.interfaces[0].id == "i-api"
        await decided()
    # v0.2: the axis is an open name, not one of four
    await h.call(ctx(), "propose_split", {"limit": LIMIT, "reason": "big", "driver": "reading level", "order": "both at once",
                                          "children": [child("x"), child("y")]})
    assert store.all(P)[-1].proposal.driver == "reading level" and store.all(P)[-1].proposal.order == "both at once"
    await decided()
    with pytest.raises(ToolError):
        await h.call(ctx(), "propose_split", {"limit": LIMIT, "reason": "big", "driver": "market", "children": [child("x")]})


async def test_post_to_s2_with_decision_goes_to_parent_board(env):
    store, h = env
    out = await h.call(ctx(), "post_to_s2", {"topic": "api", "text": "using REST",
        "decision": {"id": "", "text": "REST with JSON", "posted_by": "someone-else"}})
    msg, dec = store.all(P)[-2:]
    assert msg.type == "s2_message_posted"
    assert dec.type == "board_decision_posted" and dec.board_of == "u-root"
    assert dec.decision.posted_by == "u-a" and dec.decision.id == out["decision_id"] == "d-1"


async def test_conflicts_signals_approvals(env):
    store, h = env
    out = await h.call(ctx(), "raise_conflict", {"description": "both write index.html"})
    e = store.all(P)[-1]
    assert e.conflict.id == out["conflict_id"] and e.conflict.unit_ids == ["u-a"] and e.detected_by == "agent"
    assert e.unit_id == "u-root"  # the board of the unit that coordinates it: only that unit's S2 looks at it
    await h.call(ctx(unit="u-root"), "raise_conflict", {"description": "the request contradicts itself"})
    assert store.all(P)[-1].unit_id == "u-root"  # nobody above it
    await h.call(ctx(Role.S2, "u-root"), "resolve_conflict", {"conflict_id": out["conflict_id"], "resolution": "a owns it", "needs_contract_change": True})
    assert store.all(P)[-1].escalated_to_s3
    sig = await h.call(ctx(), "raise_signal", {"trigger": "policy_violation", "detail": "10% left"})
    assert store.all(P)[-1].signal_id == sig["signal_id"]
    ap = await h.call(ctx(Role.S5, "u-root"), "request_approval", {"title": "Pick", "detail": "d", "options": ["a", "b"]})
    e = store.all(P)[-1]
    assert e.type == "approval_requested" and e.kind == "escalation" and e.approval_id == ap["approval_id"]


async def test_publish_interface_with_validator(env):
    store, _ = env

    async def validator(caller, interface_id, path):
        assert caller.unit_id == "u-a"
        return [] if path.endswith(".json") else ["not json"]

    h = SutraToolHandlers(store, clock=lambda: T, interface_validator=validator)
    assert (await h.call(ctx(), "publish_interface", {"interface_id": "i1", "path": "api.json"}))["ok"]
    out = await h.call(ctx(), "publish_interface", {"interface_id": "i1", "path": "api.txt"})
    e = store.all(P)[-1]
    assert not out["ok"] and not e.valid and e.problems == ["not json"]


# ------------------------------------------------------------ check_manifest (VSM Q16)
async def _with_workspace(store, ws) -> None:
    from sutra.core.domain import BudgetBundle

    await store.append(ev.ProjectCreated(
        ts=T, project_id=P, unit_id=None, name="n", goal="g", workspace=str(ws),
        budget=BudgetBundle(cost_usd=1, turns=1, seconds=1),
        goal_brief=Policy(kind=PolicyLayerKind.GOAL_BRIEF), organisation_policy=Policy(kind=PolicyLayerKind.ORGANISATION)))


async def test_check_manifest_valid(env, tmp_path):
    import json

    store, h = env
    await _with_workspace(store, tmp_path)
    out = tmp_path / "units" / "root" / "output"  # the root's folder holds its output (VSM 2ad1433)
    out.mkdir(parents=True)
    (out / "report.md").write_text("# r\n", encoding="utf-8")
    (out / "deliverable.json").write_text(json.dumps({"summary": "A report", "items": [
        {"name": "Report", "type": "document", "entry_point": "output/report.md"}]}), encoding="utf-8")
    before = len(store.all(P))
    for role, unit in ((Role.LEAF, "u-a"), (Role.S3, "u-root")):
        assert await h.call(ctx(role, unit), "check_manifest", {}) == {"ok": True, "problems": []}
    assert len(store.all(P)) == before  # read-only: no event


async def test_check_manifest_reports_problems(env, tmp_path):
    import json

    store, h = env
    await _with_workspace(store, tmp_path)
    missing = await h.call(ctx(), "check_manifest", {})
    assert missing["ok"] is False and "does not exist" in missing["problems"][0]

    out = tmp_path / "units" / "root" / "output"
    out.mkdir(parents=True)
    man = out / "deliverable.json"
    man.write_text("{not json", encoding="utf-8")
    bad = await h.call(ctx(), "check_manifest", {})
    assert bad["ok"] is False and "not valid JSON" in bad["problems"][0]

    man.write_text(json.dumps({"summary": "A report", "items": [
        {"name": "Report", "type": "document", "entry_point": "output/nowhere.md"}]}), encoding="utf-8")
    gone = await h.call(ctx(), "check_manifest", {})
    assert gone == {"ok": False, "problems": ["entry point of 'Report' not found: output/nowhere.md"]}

    (tmp_path / "units" / "root" / "notes.md").write_text("x", encoding="utf-8")
    man.write_text(json.dumps({"summary": "A report", "items": [
        {"name": "Report", "type": "document", "entry_point": "notes.md"}]}), encoding="utf-8")
    outside = await h.call(ctx(), "check_manifest", {})
    assert outside["ok"] is False and "must be inside output/" in outside["problems"][0]

    man.write_text(json.dumps({"items": "nope"}), encoding="utf-8")
    shape = await h.call(ctx(), "check_manifest", {})
    assert shape["ok"] is False and all("schema" in p for p in shape["problems"])


async def test_check_manifest_role_gate_and_no_workspace(env):
    _, h = env
    with pytest.raises(ToolError, match="not available to the s4 role"):
        await h.call(ctx(Role.S4, "u-root"), "check_manifest", {})
    assert await h.call(ctx(), "check_manifest", {}) == {
        "ok": False, "problems": ["the project has no workspace (no project_created event)"]}


# ------------------------------------------------------------ raise_signal declines repeats (VSM 187a635)
async def test_raise_signal_declined_while_the_same_signal_waits_for_the_human(env):
    store, h = env
    first = await h.call(ctx(), "raise_signal", {"trigger": "s3_s4_deadlock", "detail": "S4 and S3 disagree"})
    assert first["ok"] is True
    await store.append(ev.ApprovalRequested(ts=T, project_id=P, unit_id="u-a", approval_id="ap-1",
                                            kind=ev.ApprovalKind.SIGNAL, title="t", detail="d",
                                            signal_id=first["signal_id"]))
    before = len(store.all(P))
    again = await h.call(ctx(), "raise_signal", {"trigger": "s3_s4_deadlock", "detail": "still"})
    assert again["ok"] is False and "already waiting" in again["declined"]
    assert len(store.all(P)) == before  # nothing appended
    # another unit, or another trigger, is not a repeat
    other = await h.call(ctx(unit="u-root"), "raise_signal", {"trigger": "s3_s4_deadlock", "detail": "x"})
    assert other["ok"] is True and store.all(P)[-1].type == "algedonic_signal_raised"


async def test_raise_signal_repeated_audit_failure_goes_to_the_parent_first(env):
    """VSM's third rule: a child's repeated_audit_failure is for its parent's S3 to renegotiate first."""
    store, h = env
    before = len(store.all(P))
    out = await h.call(ctx(), "raise_signal", {"trigger": "repeated_audit_failure", "detail": "3 fails"})
    assert out["ok"] is False and out["declined"]
    assert len(store.all(P)) == before


# ------------------------------------------------------------ mid_work (real s3 run 2: files written, then split, same turn)
async def _project_with_workspace(store, ws):
    from sutra.core.domain import BudgetBundle

    await store.append(ev.ProjectCreated(
        ts=T, project_id=P, unit_id=None, name="n", goal="g", workspace=str(ws),
        budget=BudgetBundle(cost_usd=1, turns=1, seconds=1),
        goal_brief=Policy(kind=PolicyLayerKind.GOAL_BRIEF), organisation_policy=Policy(kind=PolicyLayerKind.ORGANISATION)))


SPLIT = {"limit": LIMIT, "reason": "big", "driver": "technology", "children": [child("x"), child("y")]}


@pytest.mark.parametrize("setup,expected", [
    ("nothing", False),
    ("only an empty output folder", False),
    ("only a published interface file", False),
    ("a file in output/ (real run 2)", True),
    ("a scratch file", True),
    ("keep_completed_work given", True),
    ("an interface published earlier", True),
    ("an S2 post earlier", True),
])
async def test_mid_work(env, tmp_path, setup, expected):
    store, h = env
    await _project_with_workspace(store, tmp_path)
    unit = tmp_path / "units" / "root" / "a"
    (unit / "output").mkdir(parents=True)
    split = dict(SPLIT)
    if setup == "only a published interface file":
        (unit / "_interfaces" / "i").mkdir(parents=True)
        (unit / "_interfaces" / "i" / "x.json").write_text("{}")
    elif setup == "a file in output/ (real run 2)":
        (unit / "output" / "practice").mkdir()
        (unit / "output" / "practice" / "flashcards.csv").write_text("verb,meaning\nhablar,to speak\n")
    elif setup == "a scratch file":
        (unit / "scratch").mkdir()
        (unit / "scratch" / "notes.txt").write_text("x")
    elif setup == "keep_completed_work given":
        split["keep_completed_work"] = "output/practice/flashcards.csv: 58 rows"
    elif setup == "an interface published earlier":
        await store.append(ev.InterfacePublished(ts=T, project_id=P, unit_id="u-a", interface_id="i", path="p",
                                                 valid=True, problems=[]))
    elif setup == "an S2 post earlier":
        await h.call(ctx(), "post_to_s2", {"topic": "t", "text": "x"})
    await h.call(ctx(), "propose_split", split)
    last = store.all(P)[-1]
    assert last.type == "split_proposed" and last.mid_work is expected


def b(cost, turns, seconds=600):
    return {"cost_usd": cost, "turns": turns, "seconds": seconds}


@pytest.mark.parametrize("low, expected, asked, least", [
    ((1, 40), (3, 100), (1, 40), (0, 0)),  # it was given $2 and 60 turns, and used $0.50 of it: what it used counts in
    ((2.5, 70), (3, 100), (1, 40), (0.5, 10)),
    ((1, 20), (1.5, 100), (0, 40), (0, 0)),  # short of turns only
    ((1, 20), (2, 60), None, None),  # it has enough: nothing is asked, nobody waits
])
async def test_a_budget_request_is_worked_out_from_the_new_estimate(env, low, expected, asked, least):
    store, h = env
    at = {"ts": T, "project_id": P, "unit_id": "u-a"}
    await store.append(ev.BudgetAllocated(**at, from_unit_id="u-root", amount=b(2, 60), reserve=b(0, 0, 0)))
    await store.append(ev.BudgetConsumed(**at, role=Role.LEAF, amount=b(0.5, 15)))
    said = {"done": "two of five", "left": "three", "reason": "the data set is bigger", "if_refused": "three are missing"}
    estimate = {"minimum": b(*low), "expected": b(*expected), "high": b(4, 200), "activities": [], "basis": "breakdown"}
    with pytest.raises(ToolError, match="minimum <= expected <= high"):
        await h.call(ctx(), "request_budget", {**said, "estimate": {**estimate, "high": b(0.1, 1)}})
    out = await h.call(ctx(), "request_budget", {**said, "estimate": estimate})
    recorded, *request = store.all(P)[4:]
    assert recorded.type == "estimate_recorded" and recorded.by_unit_id == "u-a" and recorded.estimate.expected.turns == expected[1]
    if asked is None:
        assert request == [] and "$1.50 and 45 turns left" in out["status"]
        return
    [e] = request
    assert (e.amount.cost_usd, e.amount.turns) == asked and (e.least.cost_usd, e.least.turns) == least
    assert e.done == "two of five" and e.if_refused == "three are missing" and e.estimate == recorded.estimate


async def test_a_reported_limit_gets_its_facts_from_the_log_and_is_answered_first(env, tmp_path):
    store, h = env
    await _project_with_workspace(store, tmp_path)
    out = tmp_path / "units" / "root" / "a" / "output"
    out.mkdir(parents=True)
    (out / "x.md").write_text("x")
    await store.append(ev.AgentCallFinished(ts=T, project_id=P, unit_id="u-a", call_id="c", role=Role.LEAF, ok=True, cost_usd=1,
                                            turns=7, duration_ms=1, context_tokens=150_000, context_window=200_000))
    said = {"limit": LIMIT, "done": "one", "left": "nine"}
    await h.call(ctx(), "report_limit", said)
    e = store.all(P)[-1]
    assert (e.type, e.unit_id, e.done, e.left, e.limit.kind) == ("limit_reported", "u-a", "one", "nine", "too_much_work")
    assert (e.facts.files, e.facts.turns, e.facts.context_used) == (1, 7, 150_000)
    with pytest.raises(ToolError, match="facts"):  # never what the worker says
        await h.call(ctx(), "report_limit", {**said, "facts": {"turns": 99}})
    for tool, args in (("report_limit", said), ("propose_split", SPLIT)):
        with pytest.raises(ToolError, match="End this turn"):
            await h.call(ctx(), tool, args)
    await store.append(ev.LimitDecided(ts=T, project_id=P, unit_id="u-a", report_id=e.report_id, remedy="split", reason="r", decided_by="u-root"))
    await h.call(ctx(), "propose_split", {**SPLIT, "settled": "tabs"})
    assert store.all(P)[-1].proposal.settled == "tabs"


@pytest.mark.parametrize("limit", [None, {"kind": "short_budget", "evidence": "$1 left"}])
async def test_a_split_without_a_reason_to_split_goes_back_once(env, limit):
    store, h = env
    with pytest.raises(ToolError, match="name what stops one worker"):
        await h.call(ctx(), "propose_split", {**SPLIT, "limit": limit})
    assert not store.all(P) or store.all(P)[-1].type != "split_proposed"
    await h.call(ctx(), "propose_split", {**SPLIT, "limit": limit})
    assert store.all(P)[-1].type == "split_proposed"


async def test_work_that_passed_its_check_reports_no_limit(env):
    """A notice can start a turn after the check: a report or a split then would open finished work again."""
    store, h = env
    at = {"ts": T, "project_id": P, "unit_id": "u-a"}
    await store.append(ev.UnitStateChanged(**at, state="delivered"))
    said = {"limit": LIMIT, "done": "all", "left": "nothing"}
    for tool, args in (("report_limit", said), ("propose_split", SPLIT)):
        with pytest.raises(ToolError, match="passed its check"):
            await h.call(ctx(), tool, args)
    await store.append(ev.UnitStateChanged(**at, state="working"))
    await h.call(ctx(), "report_limit", said)
