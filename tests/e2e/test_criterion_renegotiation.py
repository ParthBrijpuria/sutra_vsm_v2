"""The real s2-webapp failure, replayed with FakeRunner through the real Engine and VSM drivers: it now
ends Ready with a revised criterion.

The real run: root S3 gave the frontend a criterion that needed a live browser run against the backend.
No frontend can check that alone, so its audit failed on it nine times on unchanged files. Each round the
leaf said so, a human was asked, answered "continue" with no note, and the same thing ran again until the
budget ran out.

Now:
- root S3 hears that the criterion isn't checkable inside the frontend (one repair turn) and, like the
  real S3, keeps it;
- `identical`: the audit fails on it; the rework resubmits byte-identical files, which Sutra fails again
  without another S3* audit; the same criterion failing twice goes to the root's S3 (contract review),
  which rewrites the frontend's criterion and moves the live check into the root's own criteria; the
  frontend's submission is audited again under the new contract and passes;
- `blocked`: the rework turn reports blocked, so the root's S3 reviews and escalates; the human answers
  "continue" with an empty note, which goes back to the root's S3 ("parent, decide"), which revises.
Then integration, the root audit (now including the moved check) and Ready.
"""

from __future__ import annotations

import asyncio
import copy
import dataclasses

import pytest

from sutra.core.domain import ProjectStatus
from sutra.core.settings import Settings
from sutra.mcp.handlers import SutraToolHandlers
from sutra.runner.fake import FakeRunner
from sutra.vsm.drivers import default_drivers

from .harness import ROOT_CRITERIA, audit, calls, criterion, drive, step, weighed, write_files
from .scenarios import BACKEND, FRONTEND, ROOT, S2_AC, S2_STRUCTURE, SCENARIO_2

LIVE = criterion("f-live", "Submitting the form in a live browser against the backend on port 8000 shows the "
                 "new expense without a reload", "")
OWN = criterion("f-live", "index.html posts {who, amount} to POST /api/expenses as the API contract says and "
                "re-renders the list from the response", "read the page's script against the contract")
E2E = criterion("root-e2e", "End to end: with the server running, submitting the form shows the new expense "
                "without a reload", "start the server, post through the page, reload the list")
PAGE = ("submit_deliverable", {"summary": "Page done", "paths": ["output/index.html"]})


def structure() -> dict:
    s = copy.deepcopy(S2_STRUCTURE)
    s["structure"]["children"][1]["acceptance"] = [LIVE]  # the frontend's criterion needs the backend live
    return s


def revise(why: str) -> dict:
    return {"decision": "revise", "criterion_id": "f-live", "revised_criterion": OWN, "parent_criterion": E2E,
            "reason": why}


def script(branch: str) -> list[dict]:
    intake = SCENARIO_2.script[:3]
    first = [step("s3", ROOT, "first structure", structured=structure()),
             step("s3", ROOT, "first structure (repair)", structured=structure()), weighed()]  # S3 keeps it
    backend = [s for s in SCENARIO_2.script[5:11] if s["match"].get("unit_id") != FRONTEND
               or s["match"].get("purpose") == "start work"]
    frontend = [step("leaf", FRONTEND, "inputs available", tools=[PAGE]),
                step("s3*", FRONTEND, "audit", structured=audit(FRONTEND, False, ["f-live"],
                                                                summary="f-live needs a live browser run"))]
    if branch == "identical":
        loop = [step("leaf", FRONTEND, "rework", tools=[PAGE], structured={"status": "submitted",
                                                                           "note": "Nothing to change; resubmitted"}),
                step("s3", ROOT, "contract review", structured=revise("a frontend can't run the backend"),
                     prompt_contains="f-live")]
    else:
        loop = [step("leaf", FRONTEND, "rework", structured={
                    "status": "blocked", "note": "f-live needs a live browser against the backend; I can't run it"}),
                step("s3", ROOT, "contract review", structured={
                    "decision": "escalate", "guidance": "Should the frontend run the backend?", "reason": "unsure"}),
                step("s3", ROOT, "contract review", structured=revise("the human left it to me"),
                     prompt_contains="without a note")]
    after = [step("s3*", FRONTEND, "audit", structured=audit(FRONTEND, True, ["f-live"]),
                  prompt_contains="as the API contract says"),
             step("s3", ROOT, "integrate", structured={"summary": "Backend serves the page and the API",
                                                       "paths": ["output/deliverable.json", "output/server.py",
                                                                 "output/index.html"]}),
             step("s3*", ROOT, "audit", structured=audit(ROOT, True, [c["id"] for c in S2_AC] + list(ROOT_CRITERIA)
                                                       + ["root-e2e"]), prompt_contains="End to end")]
    return [*intake, *first, *backend, *frontend, *loop, *after]


@pytest.mark.parametrize("branch", ["identical", "blocked"])
async def test_an_uncheckable_child_criterion_is_renegotiated_by_the_parent(branch, make_engine, tmp_path):
    sc = dataclasses.replace(SCENARIO_2, key=f"renegotiate-{branch}", script=script(branch))
    fake = FakeRunner(sc.script)
    engine = make_engine(drivers=default_drivers(), settings=Settings(), runner=fake)
    fake.tool_handlers = SutraToolHandlers(engine.hub)
    ws = tmp_path / sc.key
    orch = await engine.create_project(name=sc.title, goal=sc.goal, workspace=str(ws), budget=sc.budget,
                                       goal_brief=sc.brief(), project_id=f"p-{branch}")
    write_files(ws, sc.files)

    await drive(orch, sc, wait=asyncio.sleep, timeout_s=20, escalation_note="")  # "continue", no note
    await orch.idle()
    assert orch.errors == [], orch.errors
    fake.assert_exhausted()
    s = orch.state
    sc.check(s)  # Ready, everything Final, the web app manifest
    assert s.project.status == ProjectStatus.READY

    repair = next(c for c in fake.calls if c.turn.purpose == "first structure (repair)")
    assert "'frontend' criterion 'f-live'" in repair.turn.prompt and "checkable inside that unit" in repair.turn.prompt
    # the frontend's criterion was rewritten; the live check moved into the root's own criteria
    assert [a.description for a in s.contracts[FRONTEND].acceptance] == [OWN["description"]]
    assert "root-e2e" in [a.id for a in s.contracts[ROOT].acceptance]
    fe_audits = [c for c in fake.calls if c.spec.unit_id == FRONTEND and c.turn.purpose == "audit"]
    assert len(fe_audits) == 2, "one failed audit, one under the revised contract; never the same thing twice"
    reviews = [(e.type, getattr(e, "trigger", None) or getattr(e, "decision", None))
               for e in s.history if e.type in ("contract_review_requested", "contract_reviewed")]
    for e in s.history:
        if e.type == "contract_reviewed":  # each decision answers the request before it
            req = next(x for x in s.history if x.seq == e.request_seq)
            assert req.type == "contract_review_requested" and req.unit_id == e.unit_id and e.parent_unit_id == ROOT
    escalations = [e for e in calls(s, "approval_requested") if e.kind.value == "escalation"]
    if branch == "identical":
        assert reviews == [("contract_review_requested", "repeated_failure"), ("contract_reviewed", "revise")]
        assert next(e for e in s.history if e.type == "contract_review_requested").criterion_id == "f-live"
        assert not escalations
        reused = [e for e in calls(s, "audit_completed") if e.result.unit_id == FRONTEND
                  and e.result.summary.startswith("Resubmitted unchanged")]
        assert len(reused) == 1
    else:
        assert reviews == [("contract_review_requested", "leaf_blocked"), ("contract_reviewed", "escalate"),
                           ("contract_review_requested", "empty_note"), ("contract_reviewed", "revise")]
        assert len(escalations) == 1 and escalations[0].unit_id == FRONTEND
        leaf_turns = [c.turn.purpose for c in fake.calls if c.spec.unit_id == FRONTEND and c.spec.role.value == "leaf"]
        assert "human guidance" not in leaf_turns, "an empty 'continue' never reruns the leaf unchanged"
    assert BACKEND in s.units
