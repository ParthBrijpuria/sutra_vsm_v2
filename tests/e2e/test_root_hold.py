"""Real s2 attempt 3, replayed with FakeRunner through the real Engine: the root failed its audit on a criterion
no manifest could meet, re-integrated identical files and was audited again seven times. Now:

the root audit fails -> root S3 fixes the integration itself -> the same bytes come back with nothing new from
its children -> Sutra reuses the failed audit (no S3* call), routes nothing, and holds the root -> root S3
proposes a concrete amendment -> the human approves it (the harness takes the first option) -> the root contract
is re-signed (ContractReviewed revise + ContractSigned) -> the work is audited once more and passes -> Ready.
"""

from __future__ import annotations

import asyncio
import dataclasses

from sutra.core.domain import ProjectStatus
from sutra.core.settings import Settings
from sutra.mcp.handlers import SutraToolHandlers
from sutra.runner.fake import FakeRunner
from sutra.vsm.drivers import default_drivers
from sutra.vsm.drivers.hold import AMEND_PREFIX

from .harness import ROOT_CRITERIA, audit, calls, criterion, drive, step, write_files
from .scenarios import ROOT, S2_AC, SCENARIO_2

IDS = [c["id"] for c in S2_AC] + list(ROOT_CRITERIA)
AMENDED = criterion("w-start", "The manifest's serve_command starts the server on http://localhost:8000 when run "
                    "from the folder that contains output/", "run the serve command from units/root")


def fail_on_start() -> dict:
    r = audit(ROOT, True, IDS)
    r.update(passed=False, summary="w-start: the server isn't started by `python output/server.py` from the workspace")
    r["results"][0].update(passed=False, evidence="no output/ in the workspace")
    return r


def script() -> list[dict]:
    head = SCENARIO_2.script[:-1]  # everything up to the root audit (integration repeats)
    return [*head,
            step("s3*", ROOT, "audit", structured=fail_on_start()),
            step("s3", ROOT, "route rework", structured={"fix_here": True, "fix_here_reason": "say where to run it",
                                                          "assignments": []}),
            step("s3", ROOT, "criteria amendment", structured={
                "decision": "revise", "criterion_id": "w-start", "revised_criterion": AMENDED,
                "reason": "commands run from the folder that contains output/; the workspace copy comes after"}),
            step("s3*", ROOT, "audit", structured=audit(ROOT, True, IDS), prompt_contains="when run from the folder that contains output/")]


async def test_identical_root_work_is_held_and_a_human_approved_amendment_is_applied(make_engine, tmp_path):
    sc = dataclasses.replace(SCENARIO_2, key="root-hold", script=script())
    fake = FakeRunner(sc.script)
    engine = make_engine(drivers=default_drivers(), settings=Settings(), runner=fake)
    fake.tool_handlers = SutraToolHandlers(engine.hub)
    ws = tmp_path / sc.key
    orch = await engine.create_project(name=sc.title, goal=sc.goal, workspace=str(ws), budget=sc.budget,
                                       goal_brief=sc.brief(), project_id="p-root-hold")
    write_files(ws, sc.files)

    await drive(orch, sc, wait=asyncio.sleep, timeout_s=20, escalation_note="")
    await orch.idle()
    assert orch.errors == [], orch.errors
    fake.assert_exhausted()
    s = orch.state
    sc.check(s)
    assert s.project.status == ProjectStatus.READY

    seen = [(c.spec.role.value, c.spec.unit_id, c.turn.purpose) for c in fake.calls]
    assert seen.count(("s3*", ROOT, "audit")) == 2, "the identical re-integration was never audited"
    assert seen.count(("s3", ROOT, "route rework")) == 1 and ("s4", ROOT, "audit failures advice") not in seen
    root_audits = [e.result for e in calls(s, "audit_completed") if e.result.unit_id == ROOT]
    assert [r.passed for r in root_audits] == [False, False, True]
    assert root_audits[1].summary.startswith("Resubmitted unchanged")
    asks = [e for e in calls(s, "approval_requested") if e.approval_id.startswith(AMEND_PREFIX)]
    assert len(asks) == 1 and "Now: [w-start]" in asks[0].detail
    (reviewed,) = calls(s, "contract_reviewed")
    assert reviewed.decision == "revise" and reviewed.unit_id == ROOT and reviewed.request_seq == asks[0].seq
    assert [a.description for a in s.contracts[ROOT].acceptance if a.id == "w-start"] == [AMENDED["description"]]
