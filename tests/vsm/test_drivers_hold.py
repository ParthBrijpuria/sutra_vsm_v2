"""Real s2 attempt 3: the root failed its audit seven times on the manifest with unchanged bytes.

1. the built-in root criteria and the root audit prompt follow manifest.py (root folder, check_manifest is
   authoritative on form); 2. root criteria can't require manifest fields that don't exist; 3. identical work
   at the root is held, not re-audited or reworked; 4. a human-approved amendment is applied.
"""

from sutra.core import events as ev
from sutra.core.documents import AcceptanceCriterion, AuditResult, Contract, CriterionResult
from sutra.core.domain import ProjectStatus, Role, UnitKind, UnitState
from sutra.core.events import ApprovalKind
from sutra.vsm.decisions import CriterionReview, FirstStructure
from sutra.vsm.drivers.audit import UNCHANGED, AuditDriver
from sutra.vsm.drivers.control import ReworkDriver
from sutra.vsm.drivers.hold import AMEND_OPTIONS, AMEND_PREFIX, HoldDriver
from sutra.vsm.drivers.intake import S3IntakeDriver
from sutra.vsm.requirements import MANIFEST_CRITERION, ROOT_REQUIREMENTS, USAGE_CRITERION
from sutra.vsm.drivers.stall import STUCK_PREFIX
from sutra.vsm.manifest import MANIFEST_PATH, manifest_help
from sutra.vsm.rubric import manifest_field_problems

from vsm_helpers import FIXED_TS, FakeState, History, ScriptedRunner, budget, estimate, make_view, unit

ROOT = unit("u-root", title="Root", kind=UnitKind.VIABLE)
BE = unit("u-be", parent="u-root", depth=1, title="Backend")
R8 = AcceptanceCriterion(id="R8", description="The manifest's serve_command is `python output/app/server.py`")


def d(cls):
    return cls(now=lambda: FIXED_TS)


def c(cid, text, check=""):
    return AcceptanceCriterion(id=cid, description=text, check=check)


def root_contract(acceptance=(R8, *ROOT_REQUIREMENTS)):
    return Contract(id="k-u-root", unit_id="u-root", goal="the app", acceptance=list(acceptance), budget=budget())


def org() -> History:
    h = History()
    h.unit(ROOT, kind=UnitKind.VIABLE)
    h.unit(BE)
    return h


def view(h, **kw):
    return make_view(ROOT, contract=root_contract(), history=h.events, children=[BE], **kw)


def failed(ids=("R8",), summary="R8: the command form differs"):
    return AuditResult(unit_id="u-root", level="root", passed=False, summary=summary,
                       results=[CriterionResult(criterion_id=i, passed=False, evidence="no") for i in ids])


# ------------------------------------------------------------------ 1. the criteria and the auditor
def test_built_in_root_criteria_follow_the_root_folder_layout():
    text = " ".join(f"{a.description} {a.check}" for a in (MANIFEST_CRITERION, USAGE_CRITERION))
    assert "relative to the workspace" not in text and "works from the workspace" not in text
    assert "relative to the root unit's folder" in MANIFEST_CRITERION.description
    assert "authoritative" in MANIFEST_CRITERION.check and "folder that contains output/" in USAGE_CRITERION.description
    help_text = manifest_help("C:/w/units/root")
    assert "Path relative to the workspace" not in help_text and "Path relative to the root unit's folder" in help_text


async def test_the_root_auditor_gets_the_path_rule_and_the_code_checks_are_authoritative(tmp_path):
    import json

    h = org()
    h.state("u-be", UnitState.DELIVERED)
    (tmp_path / "units/root/output").mkdir(parents=True)
    (tmp_path / "units/root/output/app.py").write_text("x")
    (tmp_path / "units/root" / MANIFEST_PATH).write_text(json.dumps({"summary": "s", "items": [
        {"name": "App", "type": "web_app", "entry_point": "output/app.py", "serve_command": "python output/app.py"}]}))
    sub = h.add(ev.DeliverableSubmitted, "u-root", summary="app", paths=["output/app.py"])
    ok = AuditResult(unit_id="u-root", level="root", passed=True, summary="ok",
                     results=[CriterionResult(criterion_id=a.id, passed=True, evidence="ok")
                              for a in root_contract().acceptance])
    r = ScriptedRunner().add("audit", ok)
    await d(AuditDriver).handle(sub, view(h, workspace=str(tmp_path)), r)
    prompt = r.calls[0].turn.prompt
    assert "authoritative on the manifest's schema and path form" in prompt and "no cwd" in prompt
    assert "<workspace>/output/ not existing yet is expected" in prompt
    # a child's audit isn't told about the manifest
    hb = org()
    sub = hb.add(ev.DeliverableSubmitted, "u-be", summary="api", paths=[])
    rb = ScriptedRunner().add("audit", AuditResult(unit_id="u-be", level="unit", passed=True, summary="ok",
                                                   results=[CriterionResult(criterion_id="c1", passed=True,
                                                                            evidence="ok")]))
    await d(AuditDriver).handle(sub, make_view(BE, contract=Contract(
        id="k", unit_id="u-be", goal="g", acceptance=[c("c1", "works")], budget=budget()), history=hb.events,
        workspace=str(tmp_path)), rb)
    assert "authoritative on the manifest's schema" not in rb.calls[0].turn.prompt


# ------------------------------------------------------------------ 2. no manifest fields outside the schema
def test_root_criteria_requiring_a_missing_manifest_field_are_rejected():
    bad = c("R8", "The manifest lists one web_app item whose serve_command is `python server.py` with cwd "
                  "units/root/output/app")
    (problem,) = manifest_field_problems([bad])
    assert "'R8'" in problem and "cwd" in problem and "serve_command" in problem
    assert manifest_field_problems([c("R9", "The manifest has an app_dir field")])
    assert manifest_field_problems([R8, c("R2", "POST accepts paid_by and amount")]) == []


async def test_first_structure_repairs_a_criterion_with_a_missing_manifest_field():
    bad = c("R8", "The manifest serve_command runs `python server.py` with cwd units/root/output/app")

    def fs(ac):
        return FirstStructure(root_goal="app", root_acceptance=[ac], split=False, estimate=estimate())

    r = ScriptedRunner().add("first structure", fs(bad)).add("first structure (repair)", fs(R8))
    (_, out) = await d(S3IntakeDriver).handle(
        ev.AnalysisRecorded(ts=FIXED_TS, project_id="p1", unit_id="u-root", analysis={"activities": [], "drivers": []}),
        make_view(unit("u-root", title="Root"), status=ProjectStatus.INTAKE), r)
    assert "can't express (cwd)" in r.calls[1].turn.prompt
    assert "no cwd or working-directory field" in r.calls[0].turn.prompt  # the rule is in the design turn
    assert out.contract.acceptance[0].model_copy(update={"title": ""}) == R8 and out.contract.acceptance[0].title


# ------------------------------------------------------------------ 3. hold instead of looping
def reused(h):
    return h.add(ev.AuditCompleted, "u-root", result=failed(summary=UNCHANGED + "R8: the command form differs"))


AMEND = CriterionReview(decision="revise", criterion_id="R8",
                        revised_criterion=c("R8", "The manifest lists one web_app item whose serve_command starts "
                                                  "the server on port 8000"),
                        reason="the manifest has no cwd; the form the criterion asks for can't be written")


async def test_identical_work_at_the_root_asks_the_human_to_approve_a_concrete_amendment():
    h = org()
    h.add(ev.AuditCompleted, "u-root", result=failed())
    again = reused(h)
    r = ScriptedRunner().add("criteria amendment", AMEND)
    (ask,) = await d(ReworkDriver).handle(again, view(h), r)
    assert r.purposes() == ["criteria amendment"]  # no S4 advice, no route rework, no integration
    assert r.calls[0].role == Role.S3 and "no cwd" in r.calls[0].turn.prompt
    assert isinstance(ask, ev.ApprovalRequested) and ask.kind == ApprovalKind.ESCALATION
    assert ask.approval_id.startswith(f"{AMEND_PREFIX}u-root-") and ask.options == AMEND_OPTIONS
    assert "Now: [R8]" in ask.detail and "starts the server on port 8000" in ask.detail
    assert ask.tool_input["amendment"]["criterion_id"] == "R8"
    # while it is pending, identical work just waits
    h.events.append(ask.model_copy(update={"seq": len(h.events) + 1}))
    assert await d(ReworkDriver).handle(reused(h), view(h), ScriptedRunner()) == []


async def test_after_an_amendment_or_when_s3_finds_no_wrong_criterion_the_human_is_asked():
    h = org()
    again = reused(h)
    r = ScriptedRunner().add("criteria amendment", CriterionReview(decision="guide", guidance="fix the page",
                                                                   reason="the criteria are right"))
    (ask,) = await d(ReworkDriver).handle(again, view(h), r)
    assert ask.approval_id.startswith(f"{STUCK_PREFIX}u-root-") and "fix the page" in ask.detail
    # an amendment already tried under this contract: straight to the human, no S3 turn
    h.add(ev.ApprovalRequested, "u-root", approval_id=f"{AMEND_PREFIX}u-root-1", kind=ApprovalKind.ESCALATION,
          title="t", detail="d", options=AMEND_OPTIONS, tool_input={"amendment": AMEND.model_dump(mode="json")})
    h.add(ev.ApprovalResolved, None, approval_id=f"{AMEND_PREFIX}u-root-1", approved=False,
          choice=AMEND_OPTIONS[1])
    (ask,) = await d(ReworkDriver).handle(reused(h), view(h), ScriptedRunner())
    assert ask.approval_id.startswith(STUCK_PREFIX)


# ------------------------------------------------------------------ 4. the human's answer is applied
def asked(h):
    return h.add(ev.ApprovalRequested, "u-root", approval_id=f"{AMEND_PREFIX}u-root-7", kind=ApprovalKind.ESCALATION,
                 title="Amend criterion R8 of Root?", detail="d", options=AMEND_OPTIONS,
                 tool_input={"amendment": AMEND.model_dump(mode="json")})


async def test_an_approved_amendment_re_signs_the_contract_and_audits_once_more():
    h = org()
    h.add(ev.DeliverableSubmitted, "u-root", summary="integrated", paths=["output/app.py"])
    req = asked(h)
    yes = h.add(ev.ApprovalResolved, None, approval_id=req.approval_id, approved=True, choice="")  # empty choice
    state = FakeState([ROOT, BE])
    state.approvals = {req.approval_id: type("Ap", (), {"request": req})()}
    assert d(HoldDriver).target_unit(yes, state) == "u-root"
    out = await d(HoldDriver).handle(yes, view(h), ScriptedRunner())
    assert [type(e) for e in out] == [ev.ContractReviewed, ev.ContractSigned, ev.DeliverableSubmitted]
    assert out[0].decision == "revise" and out[0].request_seq == req.seq and out[0].parent_unit_id == "u-root"
    signed = out[1].contract
    assert signed.unit_id == "u-root" and signed.id != "k-u-root"
    assert [a.description for a in signed.acceptance if a.id == "R8"] == [AMEND.revised_criterion.description]
    assert [a.id for a in signed.acceptance] == ["R8", "root-manifest", "root-usage"]
    assert out[2].paths == ["output/app.py"]


async def test_a_rejected_amendment_keeps_the_criterion_and_reworks_with_the_note():
    h = org()
    req = asked(h)
    no = h.add(ev.ApprovalResolved, None, approval_id=req.approval_id, approved=True, choice=AMEND_OPTIONS[1],
               note="Use python output/app/server.py exactly")
    r = ScriptedRunner().add("integrate", {"summary": "re-integrated", "paths": ["output/app.py"]})
    out = await d(HoldDriver).handle(no, view(h), r)
    assert [type(e) for e in out] == [ev.ContractReviewed, ev.IntegrationCompleted, ev.DeliverableSubmitted]
    assert out[0].decision == "guide" and "kept criterion R8" in out[0].notes
    assert "Use python output/app/server.py exactly" in r.calls[0].turn.prompt
    # a root leaf reworks itself instead
    leaf = unit("u-root", title="Root")
    hl = History()
    hl.unit(leaf)
    req = asked(hl)
    no = hl.add(ev.ApprovalResolved, None, approval_id=req.approval_id, approved=False, choice=AMEND_OPTIONS[1])
    out = await d(HoldDriver).handle(no, make_view(leaf, contract=root_contract(), history=hl.events), ScriptedRunner())
    assert [type(e) for e in out] == [ev.ContractReviewed, ev.ReworkRouted]


async def test_a_stuck_escalation_on_a_viable_root_integrates_again_with_the_note():
    h = org()
    h.add(ev.ApprovalRequested, "u-root", approval_id=f"{STUCK_PREFIX}u-root-3", kind=ApprovalKind.ESCALATION,
          title="Root is stuck", detail="d", options=["continue with my note", "stop this unit"])
    yes = h.add(ev.ApprovalResolved, None, approval_id=f"{STUCK_PREFIX}u-root-3", approved=True,
                choice="continue with my note", note="Name the folder in setup_steps")
    r = ScriptedRunner().add("integrate", {"summary": "s", "paths": []})
    out = await d(HoldDriver).handle(yes, view(h), r)
    assert isinstance(out[-1], ev.DeliverableSubmitted) and "Name the folder" in r.calls[0].turn.prompt
    stop = h.add(ev.ApprovalResolved, None, approval_id=f"{STUCK_PREFIX}u-root-3", approved=False, choice="stop this unit")
    assert await d(HoldDriver).handle(stop, view(h), ScriptedRunner()) == []
