"""Real s3 run 1: a blocked unit's escalation, answered "continue" with no note, led to a contract review
that escalated again, answered the same way, and so on: 580 approval pairs in 3 minutes with no LLM call.

Replayed through the real Engine with FakeRunner (the approver always answers "continue" with an empty note):
the frontend is blocked -> its parent's review escalates (1) -> empty "continue" -> one more review, which
escalates again (2) -> empty "continue" -> the unit is held (`UnitHeld`, once) and the project goes quiet.
Then the human sends a note (`UnitReleased(by="note")`, what the note route appends): one guidance turn, the
page is fixed and the project goes on to Ready.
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
from sutra.core import events as ev

from .harness import audit, calls, drive, step, write_files
from .scenarios import FRONTEND, ROOT, S2_AC, SCENARIO_2
from .harness import ROOT_CRITERIA

NOTE = "On a server error show the message from the response above the form."
ESCALATE = {"decision": "escalate", "guidance": "Only a human can say how to verify this", "reason": "unsure"}


def script() -> list[dict]:
    head = [s for s in SCENARIO_2.script[:11] if not (s["match"].get("unit_id") == FRONTEND
                                                      and s["match"].get("purpose") == "audit")]
    return [*head,
            step("s3*", FRONTEND, "audit", structured=audit(FRONTEND, False, ["f-page"])),
            step("leaf", FRONTEND, "rework", structured={"status": "blocked", "note": "I can't tell what the page "
                                                                                       "must do on a server error"}),
            step("s3", ROOT, "contract review", structured=ESCALATE, prompt_contains="It reports it is blocked"),
            step("s3", ROOT, "contract review", structured=ESCALATE, prompt_contains="without a note"),
            # after the human's note
            step("leaf", FRONTEND, "human guidance", prompt_contains=NOTE, structured={"status": "submitted"},
                 tools=[("submit_deliverable", {"summary": "Page shows server errors", "paths": ["output/index.html"]})]),
            step("s3*", FRONTEND, "audit", structured=audit(FRONTEND, True, ["f-page"])),
            *SCENARIO_2.script[-2:]]  # root integration and audit


async def test_empty_continues_raise_at_most_one_more_escalation_then_hold(make_engine, tmp_path):
    sc = dataclasses.replace(SCENARIO_2, key="no-loop", script=script())
    fake = FakeRunner(sc.script)
    engine = make_engine(drivers=default_drivers(), settings=Settings(), runner=fake)
    fake.tool_handlers = SutraToolHandlers(engine.hub)
    ws = tmp_path / sc.key
    orch = await engine.create_project(name=sc.title, goal=sc.goal, workspace=str(ws), budget=sc.budget,
                                       goal_brief=sc.brief(), project_id="p-no-loop")
    write_files(ws, sc.files)

    with pytest.raises(TimeoutError):  # it never gets Ready: held for a human note
        await drive(orch, sc, wait=asyncio.sleep, timeout_s=3, escalation_note="")  # always "continue", no note
    await orch.idle()
    assert orch.errors == [], orch.errors
    s = orch.state
    assert s.project.status == ProjectStatus.RUNNING  # held, not failed and not looping
    asks = [e for e in calls(s, "approval_requested") if e.kind.value == "escalation"]
    answers = [e for e in calls(s, "approval_resolved") if e.approval_id in {a.approval_id for a in asks}]
    assert len(asks) == 2 and all(a.unit_id == FRONTEND for a in asks), [a.title for a in asks]
    assert len(answers) == 2 and all(not a.note for a in answers)
    assert [e.trigger for e in calls(s, "contract_review_requested")] == ["leaf_blocked", "empty_note"]
    held = calls(s, "unit_held")
    assert len(held) == 1 and held[0].unit_id == FRONTEND and held[0].seq > answers[-1].seq
    assert "server error" in held[0].reason and held[0].needs == "note_or_stop"
    assert s.history[-1].seq - held[0].seq < 10, "quiet after the hold"
    assert not s.pending_approvals()

    # the human answers with a note (what POST .../units/{uid}/note appends); the page gets fixed
    write_files(ws, {"units/root/u-frontend/output/index.html": "<h1>Expenses</h1><p id=err></p>\n"})
    await orch.append(ev.UnitReleased(ts=held[0].ts, project_id=s.project.id, unit_id=FRONTEND, by="note", note=NOTE))
    for _ in range(200):  # drive() would answer intake again; nothing here needs a human
        await orch.idle()
        if orch.state.project.status == ProjectStatus.READY:
            break
        await asyncio.sleep(0.05)
    assert orch.errors == [], orch.errors
    fake.assert_exhausted()
    sc.check(orch.state)  # Ready, everything Final
    assert len(calls(orch.state, "unit_held")) == 1
