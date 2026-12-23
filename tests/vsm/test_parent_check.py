"""The check of a unit whose parts were made by units below it: their checks are evidence and never a verdict, a focused
check samples only what they really show, and a fault in the plan goes to whoever decided it. Two levels deep."""

import json

import pytest

from sutra.core import events as ev
from sutra.core.documents import AcceptanceCriterion, AuditResult, Contract, CriterionResult, JobPart, JobSplit
from sutra.core.domain import Role, UnitKind, UnitState
from sutra.core.settings import Settings
from sutra.vsm.decisions import ReworkAssignment, ReworkPlan
from sutra.vsm.drivers.audit import AuditDriver, join_audits
from sutra.vsm.drivers.control import ReworkDriver
from sutra.vsm.manifest import MANIFEST_PATH
from sutra.vsm.prompts import load_template
from sutra.vsm.report import run_report
from sutra.vsm.requirements import part_checks, to_sample

from vsm_helpers import FIXED_TS, History, ScriptedRunner, budget, make_view, unit

ROOT = unit("u-root", title="Root", kind=UnitKind.VIABLE)
PACK = unit("u-pack", parent="u-root", depth=1, title="Pack", kind=UnitKind.VIABLE)
SITE = unit("u-site", parent="u-root", depth=1, title="Site")
MEMO = unit("u-memo", parent="u-pack", depth=2, title="Memo", path="units/root/u-pack/u-memo")
DATA = unit("u-data", parent="u-pack", depth=2, title="Data", path="units/root/u-pack/u-data")


def c(cid, *serves):
    return AcceptanceCriterion(id=cid, description=f"{cid} holds", serves=list(serves))


def res(cid, how="ran", passed=True, rests_on=()):
    return CriterionResult(criterion_id=cid, passed=passed, evidence=f"saw {cid}", how=how, rests_on=list(rests_on))


def result(uid, *results, **kw):
    return AuditResult(unit_id=uid, level="unit", passed=all(r.passed for r in results), summary="s", results=list(results), **kw)


def signed(h, u, *criteria):
    k = Contract(id=f"k-{u.id}", unit_id=u.id, goal=u.title, acceptance=list(criteria), budget=budget())
    h.add(ev.ContractSigned, u.id, contract=k)
    return k


def checked(h, u, *results):
    h.add(ev.AuditCompleted, u.id, result=result(u.id, *results))
    h.state(u.id, UnitState.DELIVERED)


@pytest.fixture(params=[(ROOT, PACK, SITE), (PACK, MEMO, DATA)], ids=["top", "inside"])
def org(request):
    """A unit with parts a and b: p1 is served by both, p2 by a (only read), p3 by b, p4 by nobody."""
    top, a, b = request.param
    h = History()
    for u in (ROOT, PACK, SITE, MEMO, DATA):
        h.unit(u, kind=u.kind)
    for u in (MEMO, DATA):
        h.state(u.id, UnitState.DELIVERED)
    k = signed(h, top, c("p1"), c("p2"), c("p3"), c("p4"))
    signed(h, a, c("a1", "p1"), c("a2", "p2"))
    signed(h, b, c("b1", "p1"), c("b3", "p3"))
    checked(h, a, res("a1"), res("a2", "read"))
    checked(h, b, res("b1"), res("b3"))
    return h, top, a, b, k


async def run(org, tmp_path, *answers, mode="full"):
    h, top, a, b, k = org
    r = ScriptedRunner().add("audit", answers[0])
    for x in answers[1:]:
        r.add("audit (repair)", x)
    view = make_view(top, contract=k, children=[a, b], history=h.events, workspace=str(tmp_path), settings=Settings(parent_check=mode))
    page = tmp_path / top.path / "output" / "index.html"
    page.parent.mkdir(parents=True, exist_ok=True)
    page.write_text(str(len(h.events)))  # other work each time
    (tmp_path / top.path / MANIFEST_PATH).write_text(json.dumps({"summary": "s", "items": [
        {"name": "Page", "type": "document", "entry_point": "output/index.html"}]}))
    sub = h.add(ev.DeliverableSubmitted, top.id, summary="s", paths=["output/index.html"])
    out = await AuditDriver(now=lambda: FIXED_TS).handle(sub, view, r)
    return next(e for e in out if isinstance(e, ev.AuditCompleted)).result, [x.turn.prompt for x in r.calls]


def whole(top):
    return result(top.id, *(res(i) for i in ("p1", "p2", "p3", "p4")))


async def test_the_auditor_gets_the_parts_checks_as_evidence_and_never_as_a_verdict(org, tmp_path):
    h, top, a, b, _ = org
    _, [prompt] = await run(org, tmp_path, whole(top))
    assert "never a verdict" in prompt and "Check every criterion yourself" in prompt and "focused check" not in prompt
    assert f"{a.id} [a2] a2 holds (judged)\n    passed (read): saw a2" in prompt
    assert "- [p4] no operational unit serves it" in prompt and f"folder {b.id}/" in prompt
    # the parts all passed; this unit's own check still decides
    done, _ = await run(org, tmp_path, result(top.id, res("p1", passed=False), res("p2"), res("p3"), res("p4")))
    assert not done.passed


def test_a_stale_pass_of_a_part_does_not_count(org):
    h, top, a, b, _ = org
    assert to_sample(h.events, top.id) == {"p1": [a.id, b.id], "p3": [b.id]}
    signed(h, a, c("a1", "p1").model_copy(update={"description": "other words"}), c("a2", "p2"))
    assert [p.result and p.result.status for p in part_checks(h.events, top.id)["p1"]] == [None, "passed"]
    h.state(b.id, UnitState.WORKING)
    assert part_checks(h.events, top.id)["p3"][0].result is None and to_sample(h.events, top.id) == {}


@pytest.mark.parametrize("weak", [res("b3", "read"), res("b3", "not_possible", False), res("b3", None), res("b3", rests_on=["u-x"])])
def test_what_a_part_did_not_run_itself_is_checked_completely(org, weak):
    h, top, _, b, _ = org
    checked(h, b, res("b1"), weak)
    assert "p3" not in to_sample(h.events, top.id)


async def test_a_focused_check_samples_each_part_and_says_what_the_rest_stands_on(org, tmp_path):
    h, top, a, b, _ = org
    good = result(top.id, res("p1"), res("p2"), res("p3", rests_on=[b.id]), res("p4"))
    done, [prompt] = await run(org, tmp_path, good, mode="focused")
    assert "completely yourself: p2, p4." in prompt and "For the others (p1, p3)" in prompt and "crosses the parts" in prompt
    assert done.passed and [r.rests_on for r in done.results] == [[], [], [b.id], []]
    h.add(ev.AuditCompleted, top.id, result=done)
    assert f"passed (by the check of {b.title} [{b.id}])" in run_report(h.events)


@pytest.mark.parametrize("mode, on, problem", [
    ("focused", {"p2": 0}, "check p2 yourself"),  # its part was only read
    ("focused", {"p3": 0}, "check p3 yourself"),  # that unit doesn't serve it
    ("focused", {"p1": 1, "p3": 1}, "none yet for {b}"),
    ("full", {"p3": 1}, "check p3 yourself")])
async def test_a_criterion_can_only_rest_on_a_check_that_shows_it(org, tmp_path, mode, on, problem):
    h, top, a, b, _ = org
    bad = result(top.id, *(res(i, rests_on=[(a, b)[on[i]].id] if i in on else []) for i in ("p1", "p2", "p3", "p4")))
    done, prompts = await run(org, tmp_path, bad, whole(top), mode=mode)
    assert problem.format(b=b.id) in prompts[1] and done.passed


def test_an_audit_done_in_parts_keeps_what_it_rests_on_and_the_fault_in_the_plan():
    split = JobSplit(axis="area", reason="r", parts=[JobPart(title=t, brief="b", covers=[t]) for t in ("p1", "p2")])
    done = join_audits(["p1", "p2"], split, [result("u", res("p1", rests_on=["u-a"])),
                                             result("u", res("p2", passed=False), plan_fault="The plan says net")])
    assert done.results[0].rests_on == ["u-a"] and done.plan_fault == "The plan says net"


async def test_the_original_requirements_stand_above_the_plan_and_s3_hears_that_the_plan_is_wrong(org, tmp_path):
    h, top, a, b, k = org
    fault = "It was agreed to show net amounts; the user asked for gross"
    done, _ = await run(org, tmp_path, result(top.id, res("p1", passed=False), res("p2"), res("p3"), res("p4"), plan_fault=fault))
    failed = h.add(ev.AuditCompleted, top.id, result=done)
    r = ScriptedRunner().add("route rework", ReworkPlan(fix_here=False, agreed="Gross amounts", assignments=[
        ReworkAssignment(unit_id=a.id, reason="Show gross")]))
    out = await ReworkDriver(now=lambda: FIXED_TS).handle(failed, make_view(top, contract=k, children=[a, b], history=h.events), r)
    assert fault in r.calls[0].turn.prompt and "Whoever decided it must correct it" in r.calls[0].turn.prompt
    assert any(isinstance(e, ev.ReworkRouted) and "Gross amounts" in e.reason for e in out)


async def test_a_worker_whose_contract_is_wrong_goes_to_the_unit_that_signed_it(org):
    h, _, _, b, _ = org
    failed = h.add(ev.AuditCompleted, b.id, result=result(b.id, res("b1", passed=False), res("b3"), plan_fault="Net, not gross"))
    [asked] = await ReworkDriver(now=lambda: FIXED_TS).handle(failed, make_view(b, history=h.events), ScriptedRunner())
    assert isinstance(asked, ev.ContractReviewRequested) and asked.parent_unit_id == b.parent_id
    assert asked.criterion_id == "b1" and "Net, not gross" in asked.reason


def test_the_auditor_is_told_that_no_plan_excuses_a_missed_requirement():
    system = load_template(Role.S3_STAR).system
    assert "stand above everything decided since" in system and "plan_fault" in system
