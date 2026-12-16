import json

from sutra.core import events as ev
from sutra.core.documents import (
    AcceptanceCriterion, ChangeRoute, FailureAnalysis, FollowUpClassification, FollowUpKind, IdentityStatement,
    InterfaceSpec, ProposedChild, S4Analysis, SuggestedFix, Tascoi,
)
from sutra.core.domain import ProjectStatus, Role, UnitKind, UnitState
from sutra.vsm.decisions import ChangePlan, RouteStep
from sutra.vsm.drivers.followups import ChangeDriver, FailureDriver, FollowUpDriver
from sutra.vsm.drivers.leaf import LeafDriver
from sutra.vsm.interfaces import check_interface
from sutra.vsm.report import REPORT_PATH, run_report
from sutra.vsm.summary import project_summary

from vsm_helpers import FIXED_TS, FakeState, History, ScriptedRunner, budget, make_view, unit

ROOT = unit("u-root", title="Root", kind=UnitKind.VIABLE)
BE = unit("u-be", parent="u-root", depth=1, title="Backend")
FE = unit("u-fe", parent="u-root", depth=1, title="Frontend")
AC = [AcceptanceCriterion(id="c1", description="works")]
IDENTITY = IdentityStatement(tascoi=Tascoi(transformation="t", actors=[], suppliers=[], customers=[], owners=[],
                                           interveners=[]), statement="Transforms expenses into settlements")


def d(cls):
    return cls(now=lambda: FIXED_TS)


def org() -> History:
    h = History()
    h.add(ev.ProjectCreated, None, name="p", goal="Expense app", workspace="C:/w", budget=budget(),
          goal_brief={"kind": "goal_brief"}, organisation_policy={"kind": "organisation"})
    h.unit(ROOT, kind=UnitKind.VIABLE, goal="A working app")
    h.unit(BE, goal="API")
    h.unit(FE, goal="React UI")
    for u in ("u-root", "u-be", "u-fe"):
        h.state(u, UnitState.FINAL)
    return h


def root_view(h, **kw):
    from sutra.core.documents import Contract

    cc = {u: Contract(id=f"k-{u}", unit_id=u, goal=g, acceptance=AC, budget=budget(2, 100, 1000))
          for u, g in (("u-be", "API"), ("u-fe", "React UI"))}
    kw.setdefault("status", ProjectStatus.READY)
    return make_view(ROOT, children=[BE, FE], child_contracts=cc, history=h.events, identity=IDENTITY, **kw)


# ------------------------------------------------------------------ follow-ups
async def test_question_is_classified_and_answered():
    h = org()
    f = h.add(ev.FollowUpReceived, None, follow_up_id="f1", text="Why integer paise?")
    r = ScriptedRunner().add("classify follow-up", FollowUpClassification(kind=FollowUpKind.QUESTION, reason="asks")) \
        .add("answer question", "To avoid rounding errors.")
    out = await d(FollowUpDriver).handle(f, root_view(h), r)
    assert [type(e) for e in out] == [ev.FollowUpClassified, ev.QuestionAnswered]
    assert out[1].answer == "To avoid rounding errors."
    assert r.calls[1].turn.json_schema is None and "Frontend [u-fe]" in r.calls[1].turn.prompt


async def test_change_request_is_only_classified():
    h = org()
    f = h.add(ev.FollowUpReceived, None, follow_up_id="f2", text="Add dark mode")
    r = ScriptedRunner().add("classify follow-up", FollowUpClassification(kind=FollowUpKind.CHANGE_REQUEST, reason="new"))
    out = await d(FollowUpDriver).handle(f, root_view(h), r)
    assert [type(e) for e in out] == [ev.FollowUpClassified]


async def test_user_override_to_question_is_answered_once():
    h = org()
    h.add(ev.FollowUpReceived, None, follow_up_id="f3", text="What did you build?")
    over = h.add(ev.FollowUpClassified, None, follow_up_id="f3", overridden_by_user=True,
                 classification=FollowUpClassification(kind=FollowUpKind.QUESTION, reason="user"))
    r = ScriptedRunner().add("answer question", "An expense app.")
    (out,) = await d(FollowUpDriver).handle(over, root_view(h), r)
    assert out.answer == "An expense app."
    h.add(ev.QuestionAnswered, None, follow_up_id="f3", answer="An expense app.")
    assert await d(FollowUpDriver).handle(over, root_view(h), ScriptedRunner()) == []


# ------------------------------------------------------------------ change routing
def queued(h, identity_change=False):
    h.add(ev.FollowUpReceived, None, follow_up_id="f2", text="Add dark mode and CSV export")
    h.add(ev.FollowUpClassified, None, follow_up_id="f2", classification=FollowUpClassification(
        kind=FollowUpKind.CHANGE_REQUEST, reason="new work", identity_change=identity_change))
    h.add(ev.ChangeRequestQueued, None, change_request_id="cr1", follow_up_id="f2",
          text="Add dark mode and CSV export", position=1)
    return h.add(ev.ChangeRequestStarted, None, change_request_id="cr1")


IMPACT = S4Analysis(activities=[], drivers=[], affected_unit_ids=["u-fe"], notes="UI change plus new export")
PLAN = ChangePlan(routes=[
    RouteStep(at_unit_id="junk", to_existing_child="u-fe", reason="Add a dark mode toggle",
              extra_budget=budget(0.5, 30, 300)),
    RouteStep(at_unit_id="u-root", new_child=ProposedChild(title="CSV export", goal="Export expenses as CSV",
                                                           acceptance=AC, budget=budget(1, 60, 900)),
              reason="Export a group's expenses as CSV"),
])


async def test_change_is_routed_to_existing_and_new_children():
    h = org()
    started = queued(h)
    r = ScriptedRunner().add("change impact", IMPACT).add("route change", PLAN)
    out = await d(ChangeDriver).handle(started, root_view(h, status=ProjectStatus.RUNNING), r)
    assert [c.role for c in r.calls] == [Role.S4, Role.S3]
    kinds = [(type(e).__name__, e.unit_id) for e in out]
    assert kinds == [("AnalysisRecorded", "u-root"), ("UnitStateChanged", "u-root"), ("UnitStateChanged", "u-fe"),
                     ("BudgetAllocated", "u-fe"), ("ChangeRouted", None), ("ChangeRouted", None)]
    routes = [e.route for e in out if isinstance(e, ev.ChangeRouted)]
    assert routes[0].at_unit_id == "u-root" and routes[0].to_existing_child == "u-fe"
    assert routes[1].new_child.title == "CSV export"
    assert "React UI" in r.calls[0].turn.prompt


async def test_routes_to_accepted_or_final_children_always_carry_budget():
    """Their leftover went back to the parent, so a route without extra_budget gets a share, in code."""
    h = org()  # every unit is Final
    started = queued(h)
    plan = ChangePlan(routes=[
        RouteStep(at_unit_id="u-root", to_existing_child="u-fe", reason="Add a dark mode toggle"),
        RouteStep(at_unit_id="u-root", to_existing_child="u-be", reason="Add a CSV route",
                  extra_budget=budget(0, 0, 0)),  # empty counts as missing
        RouteStep(at_unit_id="u-root", new_child=ProposedChild(title="Docs", goal="Document it", acceptance=AC,
                                                               budget=budget(1, 60, 900)), reason="Write docs"),
    ])
    view = root_view(h, status=ProjectStatus.RUNNING)
    r = ScriptedRunner().add("change impact", IMPACT).add("route change", plan)
    out = await d(ChangeDriver).handle(started, view, r)
    grants = {e.unit_id: e.amount for e in out if isinstance(e, ev.BudgetAllocated)}
    assert set(grants) == {"u-fe", "u-be"}
    cap = budget(2, 100, 1000)  # the children's contract budgets
    for amount in grants.values():
        assert amount.cost_usd > 0 and amount.turns > 0 and amount.seconds > 0 and amount.fits_within(cap)
    total = grants["u-fe"] + grants["u-be"] + budget(1, 60, 900)
    assert total.fits_within(view.budget.available)
    assert "state: final" in r.calls[1].turn.prompt and "needs extra_budget" in r.calls[1].turn.prompt


async def test_a_working_child_with_budget_left_gets_no_automatic_grant():
    h = org()
    h.state("u-fe", UnitState.WORKING)
    h.add(ev.BudgetAllocated, "u-fe", from_unit_id="u-root", amount=budget(2, 100, 1000), reserve=budget(0, 0, 0))
    started = queued(h)
    plan = ChangePlan(routes=[RouteStep(at_unit_id="u-root", to_existing_child="u-fe", reason="Dark mode")])
    r = ScriptedRunner().add("change impact", IMPACT).add("route change", plan)
    out = await d(ChangeDriver).handle(started, root_view(h, status=ProjectStatus.RUNNING), r)
    assert not [e for e in out if isinstance(e, ev.BudgetAllocated)]


async def test_invalid_route_is_repaired():
    h = org()
    started = queued(h)
    bad = ChangePlan(routes=[RouteStep(at_unit_id="u-root", to_existing_child="u-nope", reason="x")])
    r = ScriptedRunner().add("change impact", IMPACT).add("route change", bad).add("route change (repair)", PLAN)
    await d(ChangeDriver).handle(started, root_view(h, status=ProjectStatus.RUNNING), r)
    assert "'u-nope' is not an operational unit" in r.calls[2].turn.prompt


async def test_identity_change_is_revised_first():
    h = org()
    started = queued(h, identity_change=True)
    r = ScriptedRunner().add("revise identity", IDENTITY).add("change impact", IMPACT).add("route change", PLAN)
    out = await d(ChangeDriver).handle(started, root_view(h, status=ProjectStatus.RUNNING), r)
    assert isinstance(out[0], ev.IdentityProposed) and r.calls[0].role == Role.S5


async def test_leaf_root_routes_the_change_to_itself_and_its_leaf_makes_it():
    leaf_root = unit("u-root", title="Root")
    h = History()
    h.unit(leaf_root, goal="Write the report")
    h.state("u-root", UnitState.FINAL)
    started = queued(h)
    view = make_view(leaf_root, history=h.events, status=ProjectStatus.RUNNING)
    out = await d(ChangeDriver).handle(started, view, ScriptedRunner())
    assert [type(e) for e in out] == [ev.UnitStateChanged, ev.ChangeRouted]
    routed = out[1]
    assert routed.route.to_existing_child == "u-root" == routed.route.at_unit_id
    state = FakeState([leaf_root])
    assert d(ChangeDriver).target_unit(routed, state) is None
    assert d(LeafDriver).target_unit(routed, state) == "u-root"
    r = ScriptedRunner().add("change request", "ok")
    from sutra.core.documents import Contract
    c = Contract(id="k", unit_id="u-root", goal="Write the report", acceptance=AC, budget=budget())
    await d(LeafDriver).handle(routed, make_view(leaf_root, contract=c, history=h.events), r)
    assert "Add dark mode and CSV export" in r.calls[0].turn.prompt


async def test_change_routed_to_a_viable_child_is_routed_further():
    mid = unit("u-be", parent="u-root", depth=1, title="Backend", kind=UnitKind.VIABLE)
    api = unit("u-api", parent="u-be", depth=2, title="API")
    h = org()
    h.unit(api, goal="REST API")
    h.state("u-api", UnitState.FINAL)
    routed = h.add(ev.ChangeRouted, None, change_request_id="cr1",
                   route=ChangeRoute(at_unit_id="u-root", to_existing_child="u-be", reason="Add a CSV endpoint"))
    plan = ChangePlan(routes=[RouteStep(at_unit_id="u-be", to_existing_child="u-api", reason="Add GET /export.csv")])
    r = ScriptedRunner().add("change impact", S4Analysis(activities=[], drivers=[], affected_unit_ids=["u-api"])) \
        .add("route change", plan)
    assert d(ChangeDriver).target_unit(routed, FakeState([ROOT, mid, api])) == "u-be"
    out = await d(ChangeDriver).handle(routed, make_view(mid, children=[api], history=h.events,
                                                         status=ProjectStatus.RUNNING), r)
    assert "Add a CSV endpoint" in r.calls[0].turn.prompt
    route = [e for e in out if isinstance(e, ev.ChangeRouted)][0].route
    assert route.at_unit_id == "u-be" and route.to_existing_child == "u-api"
    assert [e.unit_id for e in out if isinstance(e, ev.UnitStateChanged)] == ["u-be", "u-api"]


# ------------------------------------------------------------------ failure analysis
async def test_failure_analysis_and_report(tmp_path):
    h = org()
    h.state("u-fe", UnitState.WORKING)
    failed = h.add(ev.ProjectStatusChanged, None, status=ProjectStatus.FAILED, reason="Stopped by the user")
    analysis = FailureAnalysis(failed_unit_ids=["u-fe", "u-be"], cause="Frontend ran out of budget",
                               completed_unit_ids=[], suggestions=[SuggestedFix(
                                   title="More budget", change_request="Finish the UI with a medium budget")])
    r = ScriptedRunner().add("failure analysis", analysis)
    out = await d(FailureDriver).handle(failed, root_view(h, status=ProjectStatus.FAILED, workspace=str(tmp_path)), r)
    fa, report = out
    assert fa.analysis.failed_unit_ids == ["u-fe"]  # u-be had passed: it's completed, not failed
    assert "u-be" in fa.analysis.completed_unit_ids and "u-root" in fa.analysis.completed_unit_ids
    assert "Stopped by the user" in r.calls[0].turn.prompt and r.calls[0].role == Role.S4
    assert (tmp_path / REPORT_PATH).exists() and report.path == REPORT_PATH
    assert "**Status:** failed (Stopped by the user)" in (tmp_path / REPORT_PATH).read_text(encoding="utf-8")
    ready = failed.model_copy(update={"status": ProjectStatus.READY})
    assert await d(FailureDriver).handle(ready, root_view(h), ScriptedRunner()) == []


async def test_report_is_rewritten_when_the_project_becomes_ready(tmp_path):
    from sutra.vsm.drivers.report_driver import ReportDriver

    h = org()
    ready = h.add(ev.ProjectStatusChanged, None, status=ProjectStatus.READY)
    view = root_view(h, workspace=str(tmp_path))
    assert d(ReportDriver).target_unit(ready, FakeState([ROOT, BE, FE])) == "u-root"
    assert await d(ReportDriver).handle(ready, view, ScriptedRunner()) == []  # no root pass yet: no report
    h.add(ev.RunReportWritten, None, path=REPORT_PATH)
    (tmp_path / "output").mkdir()
    (tmp_path / REPORT_PATH).write_text("**Status:** running", encoding="utf-8")  # an earlier, stale report
    again = h.add(ev.ProjectStatusChanged, None, status=ProjectStatus.READY)
    (written,) = await d(ReportDriver).handle(again, root_view(h, workspace=str(tmp_path)), ScriptedRunner())
    assert written.path == REPORT_PATH
    assert "**Status:** ready" in (tmp_path / REPORT_PATH).read_text(encoding="utf-8")
    running = again.model_copy(update={"status": ProjectStatus.RUNNING})
    assert d(ReportDriver).target_unit(running, FakeState([ROOT])) is None


# ------------------------------------------------------------------ public interface check, summary, report
def test_check_interface(tmp_path):
    h = History()
    h.unit(ROOT, kind=UnitKind.VIABLE)
    h.unit(BE)
    h.unit(FE)
    spec = InterfaceSpec(id="i-api", name="API", description="d", path="units/root/_interfaces/i-api/api.json",
                         shape={"type": "object", "required": ["paths"]}, provider="u-be", consumers=["u-fe"])
    h.add(ev.InterfaceRegistered, "u-root", interface=spec)
    target = tmp_path / spec.path
    target.parent.mkdir(parents=True)
    target.write_text(json.dumps({"paths": {}}))
    assert check_interface(h.events, "u-be", "i-api", spec.path, tmp_path) == []
    target.write_text("{}")
    assert check_interface(h.events, "u-be", "i-api", spec.path, tmp_path) == ["$: missing required key 'paths'"]
    assert check_interface(h.events, "u-fe", "i-api", spec.path, tmp_path) == ["this unit does not provide this interface"]
    assert check_interface(h.events, "u-be", "i-x", spec.path, tmp_path) == ["unknown interface 'i-x'"]
    assert check_interface(h.events, "u-root", "i-api", spec.path, tmp_path) == ["unit 'u-root' has no coordinating parent"]


def test_summary_and_report_on_split_fixture(split_events):
    summary = project_summary(split_events)
    assert "Settlement [u-settle]" in summary and "Float rupees vs integer paise" in summary
    assert "[cr1] completed" in summary
    report = run_report(split_events)
    for heading in ("## Identity", "## Organisation", "## Splits", "## Conflicts", "## Audits and rework",
                    "## Budget", "## Change requests", "## Deliverables"):
        assert heading in report
    assert "Verdict: **approve**" in report and "Rework Backend [u-be] -> Settlement [u-settle]" in report
