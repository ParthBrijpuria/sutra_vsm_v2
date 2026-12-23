"""Requirements that can be traced (`requirements.py`): every criterion of a unit that splits keeps an owner, and its
words reach whoever works on it or judges it. Always two levels deep, with an "r1" at both."""

import pytest

from sutra.core import events as ev
from sutra.core.documents import (
    AcceptanceCriterion, AuditResult, Axis, Contract, CriterionResult, FollowUpClassification, ProposedChild,
    RubricVerdict, S4Analysis, SplitProposal, StructureEdit, UnitEdit, Verdict,
)
from sutra.core.domain import ProjectStatus, UnitKind
from sutra.vsm.decisions import ChangePlan, CriterionReview, FirstStructure, RouteStep
from sutra.vsm.drivers.audit import AuditDriver
from sutra.vsm.drivers.followups import ChangeDriver
from sutra.vsm.drivers.intake import S3IntakeDriver, StructureDriver
from sutra.vsm.drivers.review import ContractReviewDriver
from sutra.vsm.drivers.splits import SplitJudgeDriver
from sutra.vsm.report import run_report
from sutra.vsm.requirements import above, above_text, agreed_split, coverage_problems, joining, trace
from sutra.vsm.situation import situation

from vsm_helpers import FIXED_TS, TOO_MUCH, History, ScriptedRunner, budget, estimate, make_view, unit

ROOT = unit("u-root", title="Root", kind=UnitKind.VIABLE)
PACK = unit("u-pack", parent="u-root", depth=1, title="Pack", kind=UnitKind.VIABLE)
SITE = unit("u-site", parent="u-root", depth=1, title="Site")
MEMO = unit("u-memo", parent="u-pack", depth=2, title="Memo")
DATA = unit("u-data", parent="u-pack", depth=2, title="Data")
EVERY = "Every case over 1 million is shown"


def c(cid, text, serves=(), check=""):
    return AcceptanceCriterion(id=cid, description=text, check=check, serves=list(serves))


def signed(h, u, *criteria):
    contract = Contract(id=f"k-{u.id}", unit_id=u.id, goal=u.title, acceptance=list(criteria), budget=budget(2, 100, 1000))
    h.add(ev.ContractSigned, u.id, contract=contract)
    return contract


def org() -> tuple[History, dict[str, Contract]]:
    h = History()
    for u in (ROOT, PACK, SITE, MEMO, DATA):
        h.unit(u, kind=u.kind)
    return h, {
        "u-root": signed(h, ROOT, c("r1", "It opens on a phone"), c("r2", EVERY, check="count them"), c("r3", "No typos"),
                         c("root-usage", "One step")),
        "u-pack": signed(h, PACK, c("r1", "The memo and the data list the big cases", ["r2"]), c("r4", "Sorted by date")),
        "u-site": signed(h, SITE, c("s1", "The page fits 360 px", ["r1", "root-usage"])),
        "u-memo": signed(h, MEMO, c("m1", "The memo names the big cases", ["r1"])),
        "u-data": signed(h, DATA, c("d1", "The CSV has the big cases", ["r1"]), c("d2", "Sorted by date", ["r4"])),
    }


def audited(h, u, **passed):
    h.add(ev.AuditCompleted, u.id, result=AuditResult(unit_id=u.id, level="unit", passed=all(passed.values()), summary="s", results=[
        CriterionResult(criterion_id=k, passed=v, evidence=f"saw {k}", how="read") for k, v in passed.items()]))


def d(cls):
    return cls(now=lambda: FIXED_TS)


def owners(h, u):
    return {r.criterion.id: r.owner for r in trace(h.events, u.id)}


# ------------------------------------------------------------------ what the log says
def test_the_words_above_come_from_the_whole_chain_as_they_read_now():
    h, k = org()
    assert [a.description for a in above(h.events, "u-memo")] == ["The memo and the data list the big cases", EVERY]
    assert above(h.events, "u-root") == [] and above_text(h.events, "u-root") == ""
    signed(h, ROOT, *[a.model_copy(update={"description": "Every case over 2 million is shown"}) if a.id == "r2" else a
                      for a in k["u-root"].acceptance])
    text = above_text(h.events, "u-memo")
    assert "2 million is shown (check: count them)" in text and "phone" not in text and "[r" not in text
    # the same words as its own criterion aren't said twice
    assert above_text(h.events, "u-data").count("Sorted by date") == 0


def test_the_worker_sees_the_words_above_and_nothing_when_there_are_none():
    h, k = org()
    assert EVERY in situation(make_view(MEMO, contract=k["u-memo"], history=h.events))
    plain = signed(h, SITE, c("s1", "The page fits 360 px"))
    assert "full requirements" not in situation(make_view(SITE, contract=plain, history=h.events))


def test_every_criterion_has_one_unit_that_answers_for_it_at_both_levels():
    h, _ = org()
    assert owners(h, ROOT) == {"r1": "u-site", "r2": "u-pack", "r3": "u-root", "root-usage": "u-root"}
    assert owners(h, PACK) == {"r1": "u-pack", "r4": "u-data"}  # two units contribute to r1, so the splitting one answers
    assert owners(h, MEMO) == {"m1": "u-memo"}
    assert [(uid, a.id) for uid, a in trace(h.events, "u-pack")[0].parts] == [("u-memo", "m1"), ("u-data", "d1")]
    # what the unit said it keeps stays its own, even with a child helping
    split = SplitProposal(unit_id="u-pack", reason="r", driver="skill", kept=["r4"], children=[
        ProposedChild(title=t, goal=t, acceptance=[c("x", "x")]) for t in ("Memo", "Data")])
    split.join = "One folder; the memo's numbers are recomputed from the data"
    h.add(ev.SplitProposed, "u-pack", proposal=split)
    assert agreed_split(h.events, "u-pack") is None  # not decided yet
    h.add(ev.SplitDecided, "u-pack", decided_by="u-root", verdict=RubricVerdict(verdict=Verdict.APPROVE, reason="r"))
    assert owners(h, PACK)["r4"] == "u-pack"
    assert split.join in joining(h.events, "u-pack") and "No operational unit" not in joining(h.events, "u-pack")
    assert "No operational unit works on r3:" in joining(h.events, "u-root")


async def test_the_auditor_sees_the_words_above(tmp_path):
    h, k = org()
    (tmp_path / "memo.md").write_text("x")
    done = h.add(ev.DeliverableSubmitted, "u-memo", summary="s", paths=[str(tmp_path / "memo.md")])
    r = ScriptedRunner().add("audit", AuditResult(unit_id="u-memo", level="unit", passed=True, summary="s", results=[
        CriterionResult(criterion_id="m1", passed=True, evidence="e", how="read")]))
    await d(AuditDriver).handle(done, make_view(MEMO, contract=k["u-memo"], history=h.events, workspace=str(tmp_path)), r)
    assert EVERY in r.calls[0].turn.prompt


def test_the_run_report_traces_every_unit_that_split():
    h, _ = org()
    audited(h, PACK, r1=False, r4=True)
    report = run_report(h.events)
    assert ("| Pack [u-pack] | The memo and the data list the big cases | Pack [u-pack] | Memo [u-memo], Data [u-data] "
            "| failed (read) | saw r1 |") in report
    assert f"| Root [u-root] | {EVERY} | Pack [u-pack] |  | not checked |  |" in report
    assert "| Memo [u-memo] |" not in report  # a worker's own criteria: only when it is the only unit


def test_the_status_is_the_units_own_latest_audit_of_these_words():
    h, k = org()
    audited(h, DATA, d1=True, d2=True)
    assert [r.result for r in trace(h.events, "u-pack")] == [None, None]  # a child's pass isn't the unit's
    audited(h, PACK, r1=False, r4=True)
    audited(h, PACK, r1=True, r4=True)
    assert [(r.result.status, r.result.how, r.result.evidence) for r in trace(h.events, "u-pack")] == [
        ("passed", "read", "saw r1"), ("passed", "read", "saw r4")]
    signed(h, PACK, c("r1", "The memo lists every big case", ["r2"]), k["u-pack"].acceptance[1])
    assert [r.result and r.result.status for r in trace(h.events, "u-pack")] == [None, "passed"]


# ------------------------------------------------------------------ the check when a unit splits
def structure(serves=(), kept=(), join=""):
    return SplitProposal(unit_id="?", reason="r", driver="skill", kept=list(kept), join=join, own_work=estimate(), children=[
        ProposedChild(key=k, title=k.title(), goal=k, estimate=estimate(), budget=budget(1, 50, 600),
                      acceptance=[c("x1", f"{k} is complete", serves)]) for k in ("memo", "data")])


def test_the_check_names_unclaimed_and_unknown_ids_but_not_sutras_own():
    criteria = [c("r1", "a"), c("r2", "b"), c("root-manifest", "m")]
    unknown, unclaimed = coverage_problems(criteria, structure(["r1", "r9"]))
    assert "not r9" in unknown and "serves r2," in unclaimed
    assert coverage_problems(criteria, structure(["r1", "root-manifest"], kept=["r2"])) == []


@pytest.mark.parametrize("edited", [False, True])
async def test_s3_hears_once_about_a_lost_criterion_and_then_its_answer_stands(edited):
    fs = FirstStructure(root_goal="g", root_acceptance=[c("r1", "a"), c("r2", EVERY)], split=True, structure=structure(["r1"]))
    name = "write structure" if edited else "first structure"
    r = ScriptedRunner().add(name, fs).add(f"{name} (repair)", fs)
    at = {"ts": FIXED_TS, "project_id": "p1", "unit_id": "u-root", "seq": 1}
    if edited:
        e = ev.DesignDecided(**at, approved=True, structure=StructureEdit(
            split=True, units=[UnitEdit(title="Memo"), UnitEdit(title="Data")]))
        out = await d(StructureDriver).handle(e, make_view(unit("u-root", title="Root"), history=[e]), r)
    else:
        e = ev.AnalysisRecorded(**at, analysis=S4Analysis(activities=[], limits=[TOO_MUCH]))
        out = await d(S3IntakeDriver).handle(e, make_view(unit("u-root", title="Root"), status=ProjectStatus.INTAKE), r)
    assert "no child's criterion serves r2" in r.calls[1].turn.prompt and "r1," not in r.calls[1].turn.prompt
    assert out[-1].structure.children[0].acceptance[0].serves == ["r1"]


async def test_the_judges_of_a_workers_split_see_what_it_leaves_out_and_the_words_above():
    h, k = org()
    analysis = S4Analysis(activities=[], axes=[Axis(name="skill", evidence="e")], limits=[TOO_MUCH])
    r = ScriptedRunner().add("split analysis", analysis).add("judge split", RubricVerdict(verdict=Verdict.APPROVE, reason="r"))
    view = make_view(PACK, contract=k["u-pack"], children=[MEMO, DATA], history=h.events,
                     child_contracts={"u-memo": k["u-memo"], "u-data": k["u-data"]})
    await d(SplitJudgeDriver).handle(ev.SplitProposed(ts=FIXED_TS, project_id="p1", unit_id="u-memo", seq=99,
                                                      proposal=structure(["r1"])), view, r)
    judge = r.calls[1].turn.prompt
    assert all(EVERY in call.turn.prompt for call in r.calls[:2])
    assert "no child's criterion serves m1" in judge and "(m1), not r1" in judge  # r1 is its parent's, not its own


# ------------------------------------------------------------------ contracts that change on the way
def review_of(h, k, **kw):
    req = h.add(ev.ContractReviewRequested, "u-data", parent_unit_id="u-pack", criterion_id="d2",
                trigger="repeated_failure", reason="twice")
    view = make_view(PACK, contract=k["u-pack"], children=[MEMO, DATA], history=h.events,
                     child_contracts={"u-memo": k["u-memo"], "u-data": k["u-data"]})
    review = CriterionReview(decision="revise", criterion_id="d2", reason="r", **kw)
    return d(ContractReviewDriver).handle(req, view, ScriptedRunner().add("contract review", review))


def extend(h, out):
    h.events += [e.model_copy(update={"seq": len(h.events) + 1 + i}) for i, e in enumerate(out)]


async def test_a_rewritten_criterion_stays_linked_and_a_waived_one_falls_back_to_the_unit_above():
    h, k = org()
    out = await review_of(h, k, revised_criterion=c("new-id", "Rows are in date order", ["r9"]),
                          parent_criterion=c("joint", "Memo and data agree", ["r4"]))
    child, parent = (e.contract for e in out if isinstance(e, ev.ContractSigned))
    assert [(a.id, a.serves) for a in child.acceptance] == [("d1", ["r1"]), ("d2", ["r4"])]
    assert parent.acceptance[-1].serves == []  # it named this unit's ids, not those of the unit above
    extend(h, out)
    assert owners(h, PACK)["r4"] == "u-data"

    h, k = org()
    extend(h, await review_of(h, k))
    assert [a.id for a in above(h.events, "u-data")] == ["r1", "r2"]
    assert owners(h, PACK) == {"r1": "u-pack", "r4": "u-pack"}  # r4 still stands, and Pack's own audit checks it


async def test_a_change_stays_linked_through_two_levels():
    h, k = org()
    h.add(ev.FollowUpReceived, None, follow_up_id="f", text="Add a chart")
    h.add(ev.FollowUpClassified, None, follow_up_id="f", classification=FollowUpClassification(kind="change_request", reason="r"))
    h.add(ev.ChangeRequestQueued, None, change_request_id="cr", follow_up_id="f", text="Add a chart", position=1)
    start = h.add(ev.ChangeRequestStarted, None, change_request_id="cr")
    impact = S4Analysis(activities=[])

    def runner(*plans):
        r = ScriptedRunner().add("change impact", impact)
        for name, p in zip(("route change", "route change (repair)"), plans, strict=False):
            r.add(name, ChangePlan(routes=p))
        return r
    view = make_view(ROOT, contract=k["u-root"], children=[PACK, SITE], history=h.events,
                     child_contracts={u: k[u] for u in ("u-pack", "u-site")})
    rewrite = c("r1", "The memo, the data and the chart list the big cases", ["r9"])
    r = runner([RouteStep(at_unit_id="u-root", to_existing_child="u-pack", reason="Chart", acceptance=[rewrite])],
               [RouteStep(at_unit_id="u-root", to_existing_child="u-pack", reason="Chart",
                          acceptance=[rewrite.model_copy(update={"serves": []})])])
    out = await d(ChangeDriver).handle(start, view, r)
    assert "not r9" in r.calls[2].turn.prompt and "[change-1]" in r.calls[1].turn.prompt
    extend(h, out)
    pack = next(e.contract for e in reversed(out) if isinstance(e, ev.ContractSigned) and e.unit_id == "u-pack")
    assert pack.acceptance[0].serves == ["r2", "change-1"]  # what it served, and the change

    view = make_view(PACK, contract=pack, children=[MEMO, DATA], history=h.events,
                     child_contracts={u: k[u] for u in ("u-memo", "u-data")})
    chart = ProposedChild(title="Chart", goal="Draw it", acceptance=[c("x", "A chart")], estimate=estimate())
    out = await d(ChangeDriver).handle(h.events[-1], view, runner([
        RouteStep(at_unit_id="u-pack", to_existing_child="u-data", reason="Chart data"),
        RouteStep(at_unit_id="u-pack", new_child=chart, reason="Chart")]))
    data = next(e.contract for e in out if isinstance(e, ev.ContractSigned))
    assert data.acceptance[-1].serves == ["r1"]  # Sutra's own wording of the instruction, linked to what the change rewrote
    assert next(e for e in out if isinstance(e, ev.ChangeRouted) and e.route.new_child).route.new_child.acceptance[0].serves == ["r1"]
    extend(h, out)
    assert [a.id for a in above(h.events, "u-data")] == ["r1", "r4", "r2", "change-1"]
