"""The MCP server's tool functions (sutra.mcp.server), in process.

Regression for the real s3-midsplit run: every `propose_split` from u-practice returned only
"Error executing tool propose_split". The tool function dumped top-level pydantic models only, so
`children` (a list of ProposedChild) reached json.dumps as objects and raised TypeError, which the
MCP SDK hides from the model. The fixture holds the 8 distinct inputs from that transcript."""

import json
from datetime import datetime, timezone
from pathlib import Path

import pytest
from mcp.server.mcpserver.exceptions import ToolError as McpToolError

from sutra.core import events as ev
from sutra.core.documents import Policy, PolicyLayerKind, RubricVerdict, Verdict
from sutra.core.domain import Role
from sutra.mcp.handlers import SutraToolHandlers, ToolContext, ToolError
from sutra.mcp.server import build_server
from sutra.runner.memory_store import InMemoryEventStore

REAL = json.loads((Path(__file__).parent / "fixtures" / "propose_split_real_s3_midsplit.json").read_text(encoding="utf-8"))
T = datetime(2026, 12, 16, tzinfo=timezone.utc)
P = "p-s3"


class Capture:
    """Stands in for RelayClient: checks the args are JSON, as the socket needs, then answers."""

    def __init__(self, handler=None):
        self.sent: list[dict] = []
        self.handler = handler

    async def request(self, kind, args, tool=None):
        self.sent.append(json.loads(json.dumps(args)))
        if self.handler is not None:
            return await self.handler(tool, args)
        return {"ok": True, "result": {"ok": True}}


async def call(server, name, args):
    return await server.call_tool(name, args)


@pytest.mark.parametrize("i", range(len(REAL)))
async def test_real_propose_split_inputs_reach_sutra_as_json(i):
    client = Capture()
    server = build_server(["propose_split"], client)
    await call(server, "propose_split", REAL[i])
    sent = client.sent[-1]
    assert [c["key"] for c in sent["children"]] == [c["key"] for c in REAL[i]["children"]]
    assert sent["children"][0]["budget"] == REAL[i]["children"][0]["budget"]
    assert [x["id"] for x in sent.get("interfaces", [])] == [x["id"] for x in REAL[i].get("interfaces", [])]


async def test_real_inputs_end_to_end_through_the_handlers():
    """The same inputs, through the server function and the real handlers, for u-practice mid-work."""
    store = InMemoryEventStore()
    pol = Policy(kind=PolicyLayerKind.CHILD_IDENTITY)
    await store.append(ev.UnitCreated(ts=T, project_id=P, unit_id="u-root", parent_id=None, depth=0, title="Root",
                                      path="units/root", policy=pol))
    await store.append(ev.UnitCreated(ts=T, project_id=P, unit_id="u-practice", parent_id="u-root", depth=1,
                                      title="Practice", path="units/root/u-practice", policy=pol))
    await store.append(ev.ProgressReported(ts=T, project_id=P, unit_id="u-practice", text="deck done"))
    handlers = SutraToolHandlers(store, clock=lambda: T)
    ctx = ToolContext(project_id=P, unit_id="u-practice", role=Role.LEAF)

    async def relay(tool, args):
        try:
            return {"ok": True, "result": await handlers.call(ctx, tool, args)}
        except ToolError as exc:
            return {"ok": False, "error": str(exc)}

    server = build_server(["propose_split"], Capture(relay))
    for inp in REAL:
        await call(server, "propose_split", {**inp, "limit": {"kind": "too_much_work", "evidence": "two whole jobs"}})
        await store.append(ev.SplitDecided(ts=T, project_id=P, unit_id="u-practice", decided_by="u-root", verdict=RubricVerdict(
            verdict=Verdict.REJECT, reason="r")))  # one at a time
    proposed = [e for e in store.all(P) if e.type == "split_proposed"]
    assert len(proposed) == len(REAL) and all(e.mid_work for e in proposed)
    assert [c.key for c in proposed[-1].proposal.children] == [c["key"] for c in REAL[-1]["children"]]
    assert proposed[0].proposal.interfaces[0].provider == "quiz"


async def test_every_failure_reaches_the_model_with_its_message(caplog):
    async def boom(tool, args):
        raise ValueError("boom: something specific")

    server = build_server(["report_progress"], Capture(boom))
    with pytest.raises(McpToolError) as info, caplog.at_level("ERROR", logger="sutra.mcp.server"):
        await call(server, "report_progress", {"text": "x"})
    assert "ValueError: boom: something specific" in str(info.value)
    assert str(info.value) != "Error executing tool report_progress"
    assert any("tool report_progress failed" in r.getMessage() and r.exc_info for r in caplog.records)


async def test_a_rejected_call_keeps_sutras_message():
    async def reject(tool, args):
        return {"ok": False, "error": "Invalid split proposal: children: at least 2"}

    server = build_server(["propose_split"], Capture(reject))
    with pytest.raises(McpToolError, match="Invalid split proposal: children: at least 2"):
        await call(server, "propose_split", REAL[-1])
