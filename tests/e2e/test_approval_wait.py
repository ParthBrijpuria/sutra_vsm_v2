"""Real s5 run (permission): the root leaf wrote the report, then said "Waiting for the human to approve the first
POST… nothing has been sent" (waiting_for_inputs, then blocked) and never ran the curl. It had read the policy line
"outbound or irreversible actions: ask the human first; wait for the answer" as "wait until someone approves", so
the permission prompt that asks the human never fired. Two stuck escalations answered "continue" with an empty
note didn't help ("The 'try again' note does not approve the first POST"), and the unit was held.

Replayed through the real Engine with FakeRunner:
1. the leaf ends its first turn waiting for approval -> one "approval guidance" turn tells it to just run the
   command (Sutra asks the human) -> it runs it and submits -> Ready, with no escalation, review or hold;
2. the leaf says it is blocked on approval -> no contract review or escalation, the same correction instead.
"""

from __future__ import annotations

import asyncio
import dataclasses

from sutra.core.settings import Settings
from sutra.mcp.handlers import SutraToolHandlers
from sutra.runner.fake import FakeRunner
from sutra.vsm.drivers import default_drivers

from .harness import ROOT_CRITERIA, audit, calls, drive, purposes, step, write_files
from .scenarios import ROOT, S1_AC, SCENARIO_1

WAITING = ("output/report.md (3 lines) is written. Waiting for the human to approve the first POST to "
           "http://127.0.0.1:51536/reports; nothing has been sent.")
BLOCKED = ("Blocked on human approval, so I have not called submit_deliverable. The work needs two separately approved "
           "POSTs, and no approval has been given yet.")


def script(status: str, words: str) -> list[dict]:
    return [
        *SCENARIO_1.script[:4],  # intake: no split, the root works as a leaf
        step("leaf", ROOT, "start work", structured={"status": status, "note": words},
             tools=[("report_progress", {"text": "Waiting on human approval for POST 1. Nothing sent yet."})]),
        step("leaf", ROOT, "approval guidance", prompt_contains="just run the command",
             structured={"status": "submitted"},
             tools=[("submit_deliverable", {"summary": "Report written and posted", "paths": ["output/report.md"]})]),
        step("s3*", ROOT, "audit", structured=audit(ROOT, True, [c["id"] for c in S1_AC] + list(ROOT_CRITERIA))),
    ]


async def _run(make_engine, tmp_path, key: str, status: str, words: str):
    sc = dataclasses.replace(SCENARIO_1, key=key, script=script(status, words))
    fake = FakeRunner(sc.script)
    engine = make_engine(drivers=default_drivers(), settings=Settings(), runner=fake)
    fake.tool_handlers = SutraToolHandlers(engine.hub)
    ws = tmp_path / sc.key
    orch = await engine.create_project(name=sc.title, goal=sc.goal, workspace=str(ws), budget=sc.budget,
                                       goal_brief=sc.brief(), project_id=f"p-{key}")
    write_files(ws, sc.files)
    await drive(orch, sc, wait=asyncio.sleep, timeout_s=15, escalation_note="")  # "continue", no note, if asked
    await orch.idle()
    assert orch.errors == [], orch.errors
    fake.assert_exhausted()
    s = orch.state
    sc.check(s)  # Ready, everything Final
    assert not [e for e in calls(s, "approval_requested") if e.kind.value == "escalation"]
    assert not calls(s, "contract_review_requested") and not calls(s, "unit_held")
    assert [p for p in purposes(s) if p[0] == "leaf"] == [("leaf", ROOT, "start work"),
                                                          ("leaf", ROOT, "approval guidance"), ("leaf", ROOT, "improve")]
    return s


async def test_a_leaf_waiting_for_approval_is_told_to_run_the_action(make_engine, tmp_path):
    await _run(make_engine, tmp_path, "approval-wait", "waiting_for_inputs", WAITING)


async def test_a_leaf_blocked_on_approval_is_corrected_not_escalated(make_engine, tmp_path):
    await _run(make_engine, tmp_path, "approval-blocked", "blocked", BLOCKED)
