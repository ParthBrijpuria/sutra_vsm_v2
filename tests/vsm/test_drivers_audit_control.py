import json

import pytest

from sutra.core import events as ev
from sutra.core.documents import (
    AcceptanceCriterion, AuditResult, BoardDecision, Conflict, Contract, CriterionResult, ProposedChild,
    RubricVerdict, S4Analysis, SplitProposal,
)
from sutra.core.domain import CheckLevel, Role, UnitKind, UnitState
from sutra.core.views import ChildDelivery
from sutra.vsm.decisions import IntegrationReport, ReworkAssignment, ReworkPlan, Ruling
from sutra.vsm.drivers.audit import AuditDriver
from sutra.vsm.drivers.control import ConflictDecisionDriver, IntegrationDriver, ReworkDriver
from sutra.vsm.drivers.intake import ROOT_REQUIREMENTS
from sutra.vsm.history import Tree
from sutra.vsm.lifecycle import CHANGE_NOTICE_TOPIC, ready_to_integrate
from sutra.vsm.manifest import MANIFEST_PATH
from sutra.vsm.report import REPORT_PATH

from vsm_helpers import FIXED_TS, FakeState, History, ScriptedRunner, budget, make_view, unit

ROOT = unit("u-root", title="Root", kind=UnitKind.VIABLE)
BE = unit("u-be", parent="u-root", depth=1, title="Backend")
FE = unit("u-fe", parent="u-root", depth=1, title="Frontend")
AC = [AcceptanceCriterion(id="c1", description="works", check="pytest")]


def d(cls):
    return cls(now=lambda: FIXED_TS)


def contract(uid, acceptance=AC):
    return Contract(id=f"k-{uid}", unit_id=uid, goal=f"{uid} goal", acceptance=acceptance, budget=budget(2, 100, 1000))


def org() -> History:
    h = History()
    h.unit(ROOT, kind=UnitKind.VIABLE)
    h.unit(BE)
    h.unit(FE)
    return h


def audit(uid, passed=True, level="unit", rework_for=(), ids=("c1",)):
    return AuditResult(unit_id=uid, level=level, passed=passed, summary="checked",
                       results=[CriterionResult(criterion_id=i, passed=passed, evidence="ran pytest") for i in ids],
                       rework_for=list(rework_for))


# ------------------------------------------------------------------ S3*
async def test_leaf_audit_pass_delivers(tmp_path):
    h = org()
    # paths relative to the unit's own folder (its working directory), or to the workspace
    sub = h.add(ev.DeliverableSubmitted, "u-be", summary="API ready", paths=["app.py", "units/root/u-be/app.py"])
    (tmp_path / "units/root/u-be").mkdir(parents=True)
    (tmp_path / "units/root/u-be/app.py").write_text("x")
    r = ScriptedRunner().add("audit", audit("u-be"))
    view = make_view(BE, contract=contract("u-be"), history=h.events, workspace=str(tmp_path))
    out = await d(AuditDriver).handle(sub, view, r)
    assert [type(e) for e in out] == [ev.AuditCompleted, ev.CheckRecorded, ev.UnitStateChanged]
    assert out[0].result.level == "unit" and out[2].state == UnitState.DELIVERED
    call = r.calls[0]
    assert call.role == Role.S3_STAR and "every submitted path exists" in call.turn.prompt
    assert "(check: pytest)" in call.turn.prompt and "leaf unit" in call.turn.prompt


async def test_a_unit_whose_input_changed_during_its_audit_is_still_at_work_so_its_parent_waits(tmp_path):
    h = org()
    h.state("u-fe", UnitState.DELIVERED)
    call = dict(role=Role.LEAF, session_id="s", model="m")
    h.add(ev.AgentCallStarted, "u-be", call_id="c1", purpose="start work", **call)
    sub = h.add(ev.DeliverableSubmitted, "u-be", summary="API ready", paths=["app.py"])
    (tmp_path / "units/root/u-be").mkdir(parents=True)
    (tmp_path / "units/root/u-be/app.py").write_text("x")
    before = make_view(BE, contract=contract("u-be"), history=list(h.events), workspace=str(tmp_path))
    h.add(ev.S2MessagePosted, "u-root", topic=CHANGE_NOTICE_TOPIC, text="It changed", delivered_to=["u-be"])

    async def ready_after_audit():
        r = ScriptedRunner().add("audit", audit("u-be"))
        r.view = lambda: make_view(BE, history=h.events)
        out = await d(AuditDriver).handle(sub, before, r)
        seen = [*h.events, *(e.model_copy(update={"seq": len(h.events) + i}) for i, e in enumerate(out, 1))]
        return ready_to_integrate(Tree.from_history(seen), "u-root")
    assert not await ready_after_audit()
    h.add(ev.AgentCallStarted, "u-be", call_id="c2", purpose="coordination notice", **call)  # it has looked
    assert await ready_after_audit()


async def test_a_failed_code_check_is_told_to_s3_star_and_fails_the_audit_whatever_it_says(tmp_path):
    h = org()
    sub = h.add(ev.DeliverableSubmitted, "u-be", summary="API ready", paths=["nope.txt"])
    r = ScriptedRunner().add("audit", audit("u-be"))  # the LLM says it passes
    view = make_view(BE, contract=contract("u-be"), history=h.events, workspace=str(tmp_path))
    (done,) = await d(AuditDriver).handle(sub, view, r)
    prompt = r.calls[0].turn.prompt
    assert "FAILED. These are facts from Sutra's code checks" in prompt and "nope.txt" in prompt
    assert not done.result.passed
    assert "Sutra's code checks failed: " in done.result.summary and "nope.txt" in done.result.summary


async def test_identical_files_after_a_failed_code_check_reuse_the_audit(tmp_path):
    h = org()
    sub = h.add(ev.DeliverableSubmitted, "u-be", summary="API ready", paths=["app.py", "nope.txt"])
    (tmp_path / "units/root/u-be").mkdir(parents=True)
    (tmp_path / "units/root/u-be/app.py").write_text("x")
    r = ScriptedRunner().add("audit", audit("u-be"))
    view = make_view(BE, contract=contract("u-be"), history=h.events, workspace=str(tmp_path))
    (first,) = await d(AuditDriver).handle(sub, view, r)
    h.events.append(first.model_copy(update={"seq": len(h.events) + 1}))
    again = h.add(ev.DeliverableSubmitted, "u-be", summary="same again", paths=["app.py", "nope.txt"])
    r2 = ScriptedRunner()  # no LLM call allowed
    (second,) = await d(AuditDriver).handle(again, make_view(BE, contract=contract("u-be"), history=h.events,
                                                             workspace=str(tmp_path)), r2)
    assert r2.calls == [] and not second.result.passed
    assert second.result.summary.startswith("Resubmitted unchanged") and "submitted paths not found" in second.result.summary
    # a changed file means a fresh audit
    h.events.append(second.model_copy(update={"seq": len(h.events) + 1}))
    (tmp_path / "units/root/u-be/app.py").write_text("y")
    third = h.add(ev.DeliverableSubmitted, "u-be", summary="changed", paths=["app.py", "nope.txt"])
    r3 = ScriptedRunner().add("audit", audit("u-be"))
    await d(AuditDriver).handle(third, make_view(BE, contract=contract("u-be"), history=h.events,
                                                 workspace=str(tmp_path)), r3)
    assert r3.purposes() == ["audit"]


async def test_root_output_lives_in_the_root_folder_and_is_published_on_pass(tmp_path):
    h = org()
    for u in ("u-be", "u-fe"):
        h.state(u, UnitState.DELIVERED)
    out_dir = tmp_path / "units/root/output"
    (out_dir / "site").mkdir(parents=True)
    (out_dir / "site/index.html").write_text("<h1>App</h1>")
    (out_dir / "deliverable.json").write_text(json.dumps({"summary": "An app", "items": [
        {"name": "App", "type": "static_site", "entry_point": "output/site/index.html"}]}))
    sub = h.add(ev.DeliverableSubmitted, "u-root", summary="App wired", paths=["output/site/index.html"])
    ids = ["c1", *[c.id for c in ROOT_REQUIREMENTS]]
    r = ScriptedRunner().add("audit", audit("u-root", ids=ids))
    view = make_view(ROOT, contract=contract("u-root", [*AC, *ROOT_REQUIREMENTS]), children=[BE, FE],
                     history=h.events, workspace=str(tmp_path))
    out = await d(AuditDriver).handle(sub, view, r)
    assert out[0].result.passed, out[0].result.summary
    # published: the same entry point now resolves from the workspace (Run button, manifest links)
    assert (tmp_path / "output/site/index.html").read_text() == "<h1>App</h1>"
    assert (tmp_path / "output/deliverable.json").is_file()
    man = next(e for e in out if isinstance(e, ev.DeliverableManifestWritten)).manifest
    assert (tmp_path / man.items[0].entry_point).is_file()


async def test_root_entry_points_must_be_inside_output(tmp_path):
    h = org()
    for u in ("u-be", "u-fe"):
        h.state(u, UnitState.DELIVERED)
    (tmp_path / "units/root/output").mkdir(parents=True)
    (tmp_path / "units/root/app.py").write_text("x")
    (tmp_path / "units/root/output/deliverable.json").write_text(json.dumps({"summary": "An app", "items": [
        {"name": "App", "type": "script", "entry_point": "app.py", "run_command": "python app.py"}]}))
    sub = h.add(ev.DeliverableSubmitted, "u-root", summary="done", paths=[])
    ids = ["c1", *[c.id for c in ROOT_REQUIREMENTS]]
    r = ScriptedRunner().add("audit", audit("u-root", ids=ids))
    view = make_view(ROOT, contract=contract("u-root", [*AC, *ROOT_REQUIREMENTS]), children=[BE, FE],
                     history=h.events, workspace=str(tmp_path))
    (done,) = await d(AuditDriver).handle(sub, view, r)
    assert not done.result.passed and "must be inside output/" in done.result.summary
    assert not (tmp_path / "output").exists()  # nothing published


async def test_audit_pass_flag_follows_the_results_and_missing_criteria_are_repaired(tmp_path):
    h = org()
    sub = h.add(ev.DeliverableSubmitted, "u-be", summary="s")
    lying = audit("u-be", passed=False).model_copy(update={"passed": True})
    r = ScriptedRunner().add("audit", audit("u-be", ids=())).add("audit (repair)", lying)
    view = make_view(BE, contract=contract("u-be"), history=h.events, workspace=str(tmp_path))
    out = await d(AuditDriver).handle(sub, view, r)
    assert "exactly one result for each criterion" in r.calls[1].turn.prompt
    assert out == [out[0]] and not out[0].result.passed


async def test_root_pass_records_manifest_writes_report_and_finalises(tmp_path):
    h = org()
    for u in ("u-be", "u-fe"):
        h.state(u, UnitState.DELIVERED)
    sub = h.add(ev.DeliverableSubmitted, "u-root", summary="App wired", paths=[])
    (tmp_path / "units/root/output/app").mkdir(parents=True)
    (tmp_path / "units/root" / MANIFEST_PATH).write_text(json.dumps({"summary": "An app", "items": [
        {"name": "App", "type": "web_app", "entry_point": "output/app", "serve_command": "npm run dev"}]}))
    ids = ["c1", *[c.id for c in ROOT_REQUIREMENTS]]
    root_contract = contract("u-root", [*AC, *ROOT_REQUIREMENTS])
    r = ScriptedRunner().add("audit", audit("u-root", level="unit", ids=ids))
    view = make_view(ROOT, contract=root_contract, children=[BE, FE], history=h.events, workspace=str(tmp_path))
    out = await d(AuditDriver).handle(sub, view, r)
    assert out[0].result.level == "root" and out[0].result.passed
    finals = [e.unit_id for e in out if isinstance(e, ev.UnitStateChanged) and e.state == UnitState.FINAL]
    assert set(finals) == {"u-root", "u-be", "u-fe"}
    assert isinstance(out[-2], ev.DeliverableManifestWritten) and out[-2].manifest.items[0].name == "App"
    assert isinstance(out[-1], ev.RunReportWritten) and out[-1].path == REPORT_PATH
    report = (tmp_path / REPORT_PATH).read_text(encoding="utf-8")
    assert "# Run report" in report and "**App** (web_app)" in report and "final" in report
    assert "**Status:** ready" in report  # the outcome, not "running" (the engine records Ready next)


async def test_root_without_manifest_fails_even_if_judged_passed(tmp_path):
    h = org()
    for u in ("u-be", "u-fe"):
        h.state(u, UnitState.DELIVERED)
    sub = h.add(ev.DeliverableSubmitted, "u-root", summary="done")
    ids = ["c1", *[c.id for c in ROOT_REQUIREMENTS]]
    r = ScriptedRunner().add("audit", audit("u-root", ids=ids))
    view = make_view(ROOT, contract=contract("u-root", [*AC, *ROOT_REQUIREMENTS]), children=[BE, FE],
                     history=h.events, workspace=str(tmp_path))
    (out,) = await d(AuditDriver).handle(sub, view, r)
    assert not out.result.passed
    manifest = next(x for x in out.result.results if x.criterion_id == "root-manifest")
    assert not manifest.passed and "does not exist" in manifest.evidence
    assert "does not exist" in r.calls[0].turn.prompt


async def test_rework_for_must_name_children(tmp_path):
    h = org()
    for u in ("u-be", "u-fe"):
        h.state(u, UnitState.DELIVERED)
    sub = h.add(ev.DeliverableSubmitted, "u-root", summary="s")
    r = ScriptedRunner().add("audit", audit("u-root", passed=False, rework_for=["u-elsewhere"])) \
        .add("audit (repair)", audit("u-root", passed=False, rework_for=["u-fe"]))
    view = make_view(ROOT, contract=contract("u-root"), children=[BE, FE], history=h.events, workspace=str(tmp_path))
    (out,) = await d(AuditDriver).handle(sub, view, r)
    assert out.result.rework_for == ["u-fe"]


# ------------------------------------------------------------------ integration
def root_view(h, **kw):
    return make_view(ROOT, contract=contract("u-root"), children=[BE, FE], history=h.events,
                     child_contracts={"u-be": contract("u-be"), "u-fe": contract("u-fe")},
                     child_deliveries={"u-be": ChildDelivery(summary="API ready", paths=["units/root/u-be/app.py"])},
                     **kw)


async def test_integration_waits_for_all_children_then_submits():
    h = org()
    first = h.state("u-be", UnitState.DELIVERED)
    r = ScriptedRunner().add("integrate", IntegrationReport(summary="Wired", paths=["units/root/app"]))
    assert await d(IntegrationDriver).handle(first, root_view(h), r) == []
    second = h.state("u-fe", UnitState.DELIVERED)
    out = await d(IntegrationDriver).handle(second, root_view(h), r)
    assert [type(e) for e in out] == [ev.IntegrationCompleted, ev.DeliverableSubmitted]
    assert out[1].unit_id == "u-root" and out[1].paths == ["units/root/app"]
    assert "API ready (units/root/u-be/app.py)" in r.calls[0].turn.prompt
    h.add(ev.DeliverableSubmitted, "u-root", summary="Wired")  # as the store would append it (with a seq)
    assert await d(IntegrationDriver).handle(second, root_view(h), ScriptedRunner()) == []  # idempotent


def test_integration_targets_the_parent_of_a_delivered_unit():
    state = FakeState([ROOT, BE, FE])
    e = ev.UnitStateChanged(ts=FIXED_TS, project_id="p1", unit_id="u-be", state=UnitState.DELIVERED)
    assert d(IntegrationDriver).target_unit(e, state) == "u-root"
    assert d(IntegrationDriver).target_unit(e.model_copy(update={"state": UnitState.ACCEPTED}), state) is None


# ------------------------------------------------------------------ rework
async def test_leaf_failure_reworks_itself():
    h = org()
    failed = h.add(ev.AuditCompleted, "u-be", result=audit("u-be", passed=False))
    out = await d(ReworkDriver).handle(failed, make_view(BE, history=h.events), ScriptedRunner())
    assert [(type(e), e.from_unit_id, e.to_unit_id) for e in out] == [(ev.ReworkRouted, "u-be", "u-be")]
    assert "ran pytest" in out[0].reason


async def test_viable_failure_routes_to_the_owning_child():
    h = org()
    for u in ("u-be", "u-fe"):
        h.state(u, UnitState.DELIVERED)
    failed = h.add(ev.AuditCompleted, "u-root", result=audit("u-root", passed=False, rework_for=["u-be"]))
    r = ScriptedRunner().add("route rework", ReworkPlan(fix_here=False, assignments=[
        ReworkAssignment(unit_id="u-be", reason="Totals are off by one paisa")]))
    out = await d(ReworkDriver).handle(failed, root_view(h), r)
    assert [type(e) for e in out] == [ev.CheckRecorded, ev.ReworkRouted, ev.UnitStateChanged]
    assert out[0].level == CheckLevel.PARENT and not out[0].passed and out[2].state == UnitState.WORKING
    assert out[1].to_unit_id == "u-be" and out[1].reason == "Totals are off by one paisa"
    assert "suggests these operational units own the problem: u-be" in r.calls[0].turn.prompt


async def test_repeated_failures_ask_s4_first_and_fix_here_reintegrates():
    h = org()
    failed = h.add(ev.AuditCompleted, "u-root", result=audit("u-root", passed=False))
    r = ScriptedRunner().add("audit failures advice", S4Analysis(activities=[], drivers=[], notes="The wiring is wrong")) \
        .add("route rework", ReworkPlan(fix_here=True, fix_here_reason="Routes are not mounted")) \
        .add("integrate", IntegrationReport(summary="Re-wired", paths=[]))
    out = await d(ReworkDriver).handle(failed, root_view(h, audit_failures_in_row=2), r)
    assert [c.role for c in r.calls] == [Role.S4, Role.S3, Role.S3]
    # the advice and the routing are self-contained (one-off sessions); the integration resumes S3's session
    assert r.calls[0].turn.ephemeral and r.calls[1].turn.ephemeral and not r.calls[2].turn.ephemeral
    assert "The wiring is wrong" in r.calls[1].turn.prompt and "Routes are not mounted" in r.calls[2].turn.prompt
    assert [type(e) for e in out] == [ev.AnalysisRecorded, ev.IntegrationCompleted, ev.DeliverableSubmitted]


async def test_rework_from_above_is_routed_further_down():
    mid = unit("u-be", parent="u-root", depth=1, title="Backend", kind=UnitKind.VIABLE)
    api = unit("u-api", parent="u-be", depth=2, title="API")
    h = History()
    h.unit(ROOT, kind=UnitKind.VIABLE)
    h.unit(mid, kind=UnitKind.VIABLE)
    h.unit(api)
    h.state("u-api", UnitState.ACCEPTED)
    routed = h.add(ev.ReworkRouted, "u-root", from_unit_id="u-root", to_unit_id="u-be", reason="Wrong totals")
    r = ScriptedRunner().add("route rework", ReworkPlan(fix_here=False, assignments=[
        ReworkAssignment(unit_id="u-api", reason="Return integer paise")]))
    out = await d(ReworkDriver).handle(routed, make_view(mid, children=[api], history=h.events), r)
    assert [type(e) for e in out] == [ev.CheckRecorded, ev.ReworkRouted, ev.UnitStateChanged]
    assert out[1].from_unit_id == "u-be" and out[1].to_unit_id == "u-api"
    assert "Wrong totals" in r.calls[0].turn.prompt


async def test_rework_plan_must_name_children():
    h = org()
    failed = h.add(ev.AuditCompleted, "u-root", result=audit("u-root", passed=False))
    r = ScriptedRunner().add("route rework", ReworkPlan(fix_here=False)) \
        .add("route rework (repair)", ReworkPlan(fix_here=False, assignments=[ReworkAssignment(unit_id="u-fe", reason="x")]))
    out = await d(ReworkDriver).handle(failed, root_view(h), r)
    assert "at least one operational unit" in r.calls[1].turn.prompt and out[1].to_unit_id == "u-fe"


async def test_the_turn_that_joins_the_parts_reads_how_they_were_meant_to_fit():
    h = org()
    h.add(ev.SplitProposed, "u-root", proposal=SplitProposal(unit_id="u-root", reason="r", driver="skill",
          join="The page reads the API's totals", children=[ProposedChild(
              title=k, goal=k, acceptance=AC) for k in ("be", "fe")]))
    h.add(ev.SplitDecided, "u-root", decided_by="u-root", verdict=RubricVerdict(verdict="approve", reason="ok"))
    h.state("u-be", UnitState.DELIVERED)
    done = h.state("u-fe", UnitState.DELIVERED)
    r = ScriptedRunner().add("integrate", IntegrationReport(summary="Wired", paths=[]))
    await d(IntegrationDriver).handle(done, root_view(h), r)
    assert "The page reads the API's totals" in r.calls[0].turn.prompt


async def test_when_the_parts_do_not_fit_every_assigned_unit_hears_the_same_agreement():
    h = org()
    failed = h.add(ev.AuditCompleted, "u-root", result=audit("u-root", passed=False, level="root"))
    plan = ReworkPlan(fix_here=False, agreed="The amount field is called `total`, in cents", assignments=[
        ReworkAssignment(unit_id="u-be", title="Rename it", reason="You send `amount`"),
        ReworkAssignment(unit_id="u-fe", reason="You read `sum`")])
    out = await d(ReworkDriver).handle(failed, root_view(h), ScriptedRunner().add("route rework", plan))
    reasons = {e.to_unit_id: e.reason for e in out if isinstance(e, ev.ReworkRouted)}
    assert set(reasons) == {"u-be", "u-fe"}
    assert all("The amount field is called `total`, in cents" in r for r in reasons.values())
    assert reasons["u-be"].startswith("Rename it\n\nYou send `amount`") and "sum" not in reasons["u-be"]


def stopped_backend() -> History:
    """The user stopped the backend; its criterion b1 is the only one that serves the root's c1."""
    h = org()
    for uid, cid, serves in (("u-be", "b1", ["c1"]), ("u-fe", "f1", ["c2"])):
        h.add(ev.ContractSigned, uid, contract=contract(uid, [AcceptanceCriterion(id=cid, description="d", serves=serves)]))
    h.add(ev.ContractSigned, "u-root", contract=contract("u-root", [AcceptanceCriterion(id=i, description="d") for i in ("c1", "c2")]))
    h.state("u-fe", UnitState.DELIVERED)
    h.add(ev.ProjectCancelled, "u-be")
    return h


def root_failed(h, ids, rework_for=()):
    return h.add(ev.AuditCompleted, "u-root", result=audit("u-root", passed=False, level="root", ids=ids, rework_for=rework_for))


async def test_the_parent_joins_without_a_stopped_unit_and_is_told_what_is_missing():
    h = stopped_backend()
    stop = h.events[-1]
    assert d(IntegrationDriver).target_unit(stop, FakeState([ROOT, BE, FE])) == "u-root"
    r = ScriptedRunner().add("integrate", IntegrationReport(summary="Wired", paths=[]))
    out = await d(IntegrationDriver).handle(stop, root_view(h), r)
    assert [type(e) for e in out] == [ev.IntegrationCompleted, ev.DeliverableSubmitted]
    assert "The user stopped Backend, so that work is missing" in r.calls[0].turn.prompt
    h.add(ev.DeliverableSubmitted, "u-root", summary="s")
    assert await d(IntegrationDriver).handle(stop, root_view(h), ScriptedRunner()) == []  # once


@pytest.mark.parametrize("ids, rework_for", [(("c1",), ()), (("c1", "c2"), ("u-be",))])
async def test_what_fails_only_because_of_a_stopped_unit_goes_to_the_user(ids, rework_for):
    h = stopped_backend()
    [ask] = await d(ReworkDriver).handle(root_failed(h, ids, rework_for), root_view(h), ScriptedRunner())
    assert isinstance(ask, ev.ApprovalRequested) and "You stopped Backend" in ask.detail
    assert ask.options == ["continue with my note", "deliver what exists", "stop this unit"]


async def test_other_failures_are_reworked_but_never_by_the_stopped_unit():
    h = stopped_backend()
    failed = root_failed(h, ("c1", "c2"), ("u-be", "u-fe"))
    fix = ReworkAssignment(unit_id="u-fe", reason="x")
    r = ScriptedRunner().add("route rework", ReworkPlan(fix_here=False, assignments=[fix.model_copy(update={"unit_id": "u-be"})])) \
        .add("route rework (repair)", ReworkPlan(fix_here=False, assignments=[fix]))
    out = await d(ReworkDriver).handle(failed, root_view(h), r)
    assert "u-be: Backend; the user stopped it" in r.calls[0].turn.prompt and "own the problem: u-fe" in r.calls[0].turn.prompt
    assert [e.to_unit_id for e in out if isinstance(e, ev.ReworkRouted)] == ["u-fe"]


def test_rework_targets():
    state = FakeState([ROOT, BE, FE])
    drv = d(ReworkDriver)
    passed = ev.AuditCompleted(ts=FIXED_TS, project_id="p1", unit_id="u-be", result=audit("u-be"))
    assert drv.target_unit(passed, state) is None
    assert drv.target_unit(passed.model_copy(update={"result": audit("u-be", passed=False)}), state) == "u-be"
    self_rw = ev.ReworkRouted(ts=FIXED_TS, project_id="p1", unit_id="u-be", from_unit_id="u-be", to_unit_id="u-be",
                              reason="x")
    assert drv.target_unit(self_rw, state) is None


# ------------------------------------------------------------------ escalated conflicts
async def test_s3_rules_on_escalated_conflict():
    h = org()
    cf = Conflict(id="cf1", description="Shape of i-api", unit_ids=["u-be", "u-fe"], proposed_fix="Add currency")
    h.add(ev.ConflictRaised, "u-root", conflict=cf, detected_by="agent")
    esc = h.add(ev.ConflictResolved, "u-root", conflict_id="cf1", resolution="Change i-api shape", escalated_to_s3=True)
    board = [BoardDecision(id="b1", text="No currency field", posted_by="u-be")]
    r = ScriptedRunner().add("decide conflict", Ruling(decision="Add a currency field to i-api",
                                                       replaces_decision_ids=["b1"]))
    out = await d(ConflictDecisionDriver).handle(esc, root_view(h, own_board=board), r)
    resolved, posted = out
    assert not resolved.escalated_to_s3 and resolved.replaces == ["b1"]
    assert posted.decision.tag == "resolution" and posted.board_of == "u-root"
    assert "Change i-api shape" in r.calls[0].turn.prompt
    assert await d(ConflictDecisionDriver).handle(resolved, root_view(h), ScriptedRunner()) == []


@pytest.mark.parametrize("found_by, named, told", [
    ("agent", ["u-be"], ["u-be", "u-fe"]),  # the one that raised it can't name the other side
    ("auto_check", ["u-fe"], ["u-fe"])])
async def test_a_ruling_reaches_the_units_that_have_already_worked(found_by, named, told):
    h = org()
    h.unit(unit("u-new", parent="u-root", depth=1, title="New"))  # not started: it reads the board when it does
    h.unit(unit("u-org", parent="u-root", depth=1, title="Org"), kind=UnitKind.VIABLE)
    h.unit(unit("u-sub", parent="u-org", depth=2, title="Sub"))  # another unit's board
    for n, u in enumerate(("u-be", "u-fe", "u-sub")):
        h.add(ev.AgentCallStarted, u, call_id=f"c{n}", role=Role.LEAF, model="m", purpose="start work", session_id="s")
    h.add(ev.ConflictRaised, "u-root", conflict=Conflict(id="cf1", description="Two names for one field", unit_ids=named),
          detected_by=found_by)
    ruled = h.add(ev.ConflictResolved, "u-root", conflict_id="cf1", resolution="Call it total", escalated_to_s3=False)
    [note] = await d(ConflictDecisionDriver).handle(ruled, root_view(h), ScriptedRunner())
    assert note.delivered_to == told and "Two names for one field" in note.text and "Call it total" in note.text


async def test_a_told_unit_that_was_done_works_again_and_a_stopped_one_is_left_alone():
    h = org()
    for n, u in enumerate(("u-be", "u-fe")):
        h.add(ev.AgentCallStarted, u, call_id=f"c{n}", role=Role.LEAF, model="m", purpose="start work", session_id="s")
        h.add(ev.DeliverableSubmitted, u, summary="s", paths=[])
        h.state(u, UnitState.DELIVERED)
    h.add(ev.ProjectCancelled, "u-fe")
    h.add(ev.ConflictRaised, "u-root", conflict=Conflict(id="cf1", description="d", unit_ids=["u-be", "u-fe"]), detected_by="agent")
    ruled = h.add(ev.ConflictResolved, "u-root", conflict_id="cf1", resolution="Call it total", escalated_to_s3=False)
    again, note = await d(ConflictDecisionDriver).handle(ruled, root_view(h), ScriptedRunner())
    assert (again.unit_id, again.state, note.delivered_to) == ("u-be", UnitState.WORKING, ["u-be"])


async def test_a_unit_with_units_of_its_own_passes_the_ruling_on():
    h = org()
    h.unit(unit("u-org", parent="u-root", depth=1, title="Org"), kind=UnitKind.VIABLE)
    h.unit(unit("u-sub", parent="u-org", depth=2, title="Sub"))
    h.add(ev.ConflictRaised, "u-root", conflict=Conflict(id="cf1", description="d", unit_ids=["u-org"]), detected_by="agent")
    ruled = h.add(ev.ConflictResolved, "u-root", conflict_id="cf1", resolution="Call it total", escalated_to_s3=False)
    out = await d(ConflictDecisionDriver).handle(ruled, root_view(h), ScriptedRunner())
    [rework] = [e for e in out if isinstance(e, ev.ReworkRouted)]
    assert rework.to_unit_id == "u-org" and "Call it total" in rework.reason


# ------------------------------------------------------------------ identical work (B9, B11)
async def test_a_passed_audit_stands_for_identical_work_until_someone_asks_for_a_change(tmp_path):
    h = org()
    put = tmp_path / "units/root/u-be/output/app.py"
    put.parent.mkdir(parents=True)
    put.write_text("x")

    def view():
        return make_view(BE, contract=contract("u-be"), history=h.events, workspace=str(tmp_path))

    def submit():
        return h.add(ev.DeliverableSubmitted, "u-be", summary="API", paths=["output/"])
    early, sub = submit(), submit()
    assert await d(AuditDriver).handle(early, view(), ScriptedRunner()) == []  # the newer submission is audited
    out = await d(AuditDriver).handle(sub, view(), ScriptedRunner().add("audit", audit("u-be")))
    for e in out:
        h.events.append(e.model_copy(update={"seq": len(h.events) + 1}))
    assert await d(AuditDriver).handle(submit(), view(), ScriptedRunner()) == []  # still delivered
    h.state("u-be", UnitState.WORKING)  # reopened because an input changed
    again = await d(AuditDriver).handle(submit(), view(), ScriptedRunner())
    assert [type(e) for e in again] == [ev.CheckRecorded, ev.UnitStateChanged] and "audit stands" in again[1].reason
    h.add(ev.ReworkRouted, "u-root", from_unit_id="u-root", to_unit_id="u-be", reason="Add a page")
    r = ScriptedRunner().add("audit", audit("u-be"))
    await d(AuditDriver).handle(submit(), view(), r)
    assert r.purposes() == ["audit"]


async def test_rework_goes_to_the_named_owners_before_assembling_again():
    h = org()
    for u in ("u-be", "u-fe"):
        h.state(u, UnitState.DELIVERED)
    failed = h.add(ev.AuditCompleted, "u-root", result=audit("u-root", passed=False, rework_for=["u-be"]))
    r = ScriptedRunner().add("route rework", ReworkPlan(fix_here=True, fix_here_reason="Join again")) \
        .add("route rework (repair)", ReworkPlan(fix_here=True, fix_here_reason="Mount the API", assignments=[
            ReworkAssignment(unit_id="u-be", reason="Totals are off")]))
    out = await d(ReworkDriver).handle(failed, root_view(h), r)
    assert "can't fix that" in r.calls[1].turn.prompt
    routed = next(e for e in out if isinstance(e, ev.ReworkRouted))
    assert routed.to_unit_id == "u-be" and routed.fix_here == "Mount the API"
    assert not any(isinstance(e, ev.DeliverableSubmitted) for e in out)
    for e in out:
        h.events.append(e.model_copy(update={"seq": len(h.events) + 1}))
    done = h.state("u-be", UnitState.DELIVERED)  # this level's own part comes back when the unit delivers again
    r = ScriptedRunner().add("integrate", IntegrationReport(summary="Wired", paths=["output/"]))
    await d(IntegrationDriver).handle(done, root_view(h), r)
    assert "Mount the API" in r.calls[0].turn.prompt


async def test_the_same_failed_work_joined_again_after_a_split_is_a_repeat_not_silence(tmp_path):
    """The unit's last worker turn was before the split, so it says nothing about what is joined now."""
    h = org()
    h.add(ev.AgentCallStarted, "u-root", call_id="c", role=Role.LEAF, model="m", purpose="start work", session_id="s")
    for u in ("u-be", "u-fe"):
        h.state(u, UnitState.DELIVERED)
    out = tmp_path / "units/root/output"
    out.mkdir(parents=True)
    (out / "a.txt").write_text("x")

    def view():
        return make_view(ROOT, contract=contract("u-root"), children=[BE, FE], history=h.events, workspace=str(tmp_path))

    def submit():
        return h.add(ev.DeliverableSubmitted, "u-root", summary="s", paths=["output/a.txt"])
    failed = audit("u-root", passed=False)
    for e in await d(AuditDriver).handle(submit(), view(), ScriptedRunner().add("audit", failed)):
        h.events.append(e.model_copy(update={"seq": len(h.events) + 1}))
    [again] = await d(AuditDriver).handle(submit(), view(), ScriptedRunner())
    assert isinstance(again, ev.AuditCompleted) and again.repeated
