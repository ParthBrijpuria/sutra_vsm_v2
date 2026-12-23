"""Criteria a unit can't check alone (orchestrator, after the real s2 run):

1. S3 is told when a child's criterion names a sibling or needs something live/running (a soft check:
   one repair turn, never a failure);
2. the parent's S3 renegotiates a criterion its unit can't meet (revise / guide / escalate);
4. byte-identical files after any failed audit reuse that audit (no S3* call), and the same criterion
   failing twice goes to the parent's review.
(3, "continue" with an empty note, is in test_drivers_stall.py.)
"""

from sutra.core import events as ev
from sutra.core.documents import (
    AcceptanceCriterion, AuditResult, Contract, CriterionResult, InterfaceSpec, ProposedChild, SplitProposal,
)
from sutra.core.domain import ProjectStatus, Role, UnitKind, UnitState
from sutra.core.events import ApprovalKind
from sutra.vsm.decisions import CriterionReview, FirstStructure
from sutra.vsm.drivers.audit import AuditDriver
from sutra.vsm.drivers.control import ReworkDriver
from sutra.vsm.drivers.intake import S3IntakeDriver
from sutra.vsm.drivers.review import MAX_REVIEWS, ContractReviewDriver
from sutra.vsm.drivers.stall import STUCK_PREFIX
from sutra.vsm.rubric import joint_criteria, joint_criteria_in

from vsm_helpers import FIXED_TS, TOO_MUCH, FakeState, History, ScriptedRunner, budget, make_view, unit

ROOT = unit("u-root", title="Root", kind=UnitKind.VIABLE)
BE = unit("u-be", parent="u-root", depth=1, title="Backend")
FE = unit("u-fe", parent="u-root", depth=1, title="Frontend")
FE_AC = [AcceptanceCriterion(id="fe-a1", description="index.html is one static file", check="ls output"),
         AcceptanceCriterion(id="fe-a3", description="Submitting the form in a live browser against the backend "
                             "on port 8000 shows the new expense")]
ROOT_AC = [AcceptanceCriterion(id="root-a1", description="server.py serves the page")]


def d(cls):
    return cls(now=lambda: FIXED_TS)


def c(cid, text, check=""):
    return AcceptanceCriterion(id=cid, description=text, check=check)


def fe_contract(acceptance=FE_AC):
    return Contract(id="k-u-fe", unit_id="u-fe", goal="index.html", acceptance=acceptance, budget=budget(2, 100, 1000))


def root_contract():
    return Contract(id="k-u-root", unit_id="u-root", goal="the app", acceptance=ROOT_AC, budget=budget())


def org() -> History:
    h = History()
    h.unit(ROOT, kind=UnitKind.VIABLE)
    h.unit(BE)
    h.unit(FE)
    h.add(ev.ContractSigned, "u-fe", contract=fe_contract())
    return h


def failed(uid="u-fe", ids=("fe-a3",), ok=("fe-a1",), summary="fe-a3 needs a live run"):
    return AuditResult(unit_id=uid, level="unit", passed=False, summary=summary,
                       results=[CriterionResult(criterion_id=i, passed=True, evidence="read it") for i in ok]
                       + [CriterionResult(criterion_id=i, passed=False, evidence="not verified live") for i in ids])


def passed(uid="u-fe", ids=("fe-a1", "fe-a3")):
    return AuditResult(unit_id=uid, level="unit", passed=True, summary="all good",
                       results=[CriterionResult(criterion_id=i, passed=True, evidence="ok") for i in ids])


# ------------------------------------------------------------------ 1. criteria a unit can check itself
def test_joint_criteria_flags_siblings_and_live_runs_but_not_own_work():
    others = [("backend", "Backend: API and server.py")]
    flagged = joint_criteria("frontend", "Frontend", [
        c("f1", "The form posts to the Backend and the list refreshes"),
        c("f2", "Works in a live browser"),
        c("f3", "End-to-end: adding an expense shows it"),
        c("f4", "With the server running, the page lists expenses"),
        c("f5", "index.html posts {payer, amount} as the API contract says", "read the script against the contract"),
    ], others)
    assert [p.split()[2] for p in flagged] == ["'f1'", "'f2'", "'f3'", "'f4'"]
    assert "names another operational unit" in flagged[0] and "parent's own acceptance criteria" in flagged[0]
    # a unit's own server running is its own check
    assert joint_criteria("backend", "Backend server", [c("b1", "Start server.py; with the server running "
                                                                "GET /api/expenses returns []")], []) == []


async def test_first_structure_hears_about_joint_criteria_once_and_may_keep_its_answer():
    def fs(fe_ac):
        kids = [ProposedChild(key="backend", title="Backend", goal="API", acceptance=[c("b1", "GET works")],
                              budget=budget(2, 100, 1000)),
                ProposedChild(key="frontend", title="Frontend", goal="UI", acceptance=fe_ac,
                              budget=budget(2, 100, 1000))]
        api = InterfaceSpec(id="i-api", name="API", description="d", path="api.json", provider="backend",
                            consumers=["frontend"])
        return FirstStructure(root_goal="app", root_acceptance=ROOT_AC, split=True,
                              structure=SplitProposal(unit_id="?", reason="r", driver="technology", children=kids,
                                                      interfaces=[api]))

    joint = [c("f1", "Adding an expense against the running backend shows it")]
    r = ScriptedRunner().add("first structure", fs(joint)).add("first structure (repair)", fs(joint))
    view = make_view(unit("u-root", title="Root"), status=ProjectStatus.INTAKE)
    (_, out) = await d(S3IntakeDriver).handle(ev.AnalysisRecorded(ts=FIXED_TS, project_id="p1", unit_id="u-root",
                                                                analysis={"activities": [], "limits": [TOO_MUCH]}), view, r)
    assert r.purposes() == ["first structure", "first structure (repair)", "weigh split"]
    assert "'f1'" in r.calls[1].turn.prompt and "checkable inside that unit" in r.calls[1].turn.prompt
    assert out.structure is not None  # kept after hearing the advice: no failure
    assert joint_criteria_in(out.structure)  # (still joint: S3's call)


# ------------------------------------------------------------------ 4. the waste guard, any failed audit
async def test_identical_files_after_a_judged_failure_reuse_the_audit_until_the_contract_changes(tmp_path):
    h = org()
    (tmp_path / "units/root/u-fe/output").mkdir(parents=True)
    (tmp_path / "units/root/u-fe/output/index.html").write_text("<h1>x</h1>")
    sub = h.add(ev.DeliverableSubmitted, "u-fe", summary="page", paths=["output/index.html"])
    r = ScriptedRunner().add("audit", failed())
    (first,) = await d(AuditDriver).handle(sub, make_view(FE, contract=fe_contract(), history=h.events,
                                                          workspace=str(tmp_path)), r)
    assert not first.result.passed and first.fingerprint and not first.repeated
    h.events.append(first.model_copy(update={"seq": len(h.events) + 1}))

    again = h.add(ev.DeliverableSubmitted, "u-fe", summary="page", paths=["output/index.html"])
    r2 = ScriptedRunner()  # no S3* call
    (second,) = await d(AuditDriver).handle(again, make_view(FE, contract=fe_contract(), history=h.events,
                                                             workspace=str(tmp_path)), r2)
    assert r2.calls == [] and not second.result.passed and second.repeated
    assert second.result.summary.startswith("Resubmitted unchanged") and "fe-a3 needs a live run" in second.result.summary
    assert [x.criterion_id for x in second.result.results if not x.passed] == ["fe-a3"]
    h.events.append(second.model_copy(update={"seq": len(h.events) + 1}))
    third = h.add(ev.DeliverableSubmitted, "u-fe", summary="page", paths=["output/index.html"])
    (again_reused,) = await d(AuditDriver).handle(third, make_view(FE, contract=fe_contract(), history=h.events,
                                                                   workspace=str(tmp_path)), ScriptedRunner())
    assert again_reused.result.summary.count("Resubmitted unchanged") == 1  # no pile-up

    # the summary is judged too: the same files with a corrected one get a real audit, but only once
    h.events.append(again_reused.model_copy(update={"seq": len(h.events) + 1}))
    for summary, checked in (("page, corrected", True), ("page, corrected again", False)):
        third = h.add(ev.DeliverableSubmitted, "u-fe", summary=summary, paths=["output/index.html"])
        r3 = ScriptedRunner().add("audit", failed())
        (out,) = await d(AuditDriver).handle(third, make_view(FE, contract=fe_contract(), history=h.events,
                                                              workspace=str(tmp_path)), r3)
        assert bool(r3.calls) is checked and out.repeated is not checked
        h.events.append(out.model_copy(update={"seq": len(h.events) + 1}))

    # the same files under a revised contract get a real audit
    revised = fe_contract([FE_AC[0], c("fe-a3", "index.html posts the form as the contract says")])
    r3 = ScriptedRunner().add("audit", passed())
    out = await d(AuditDriver).handle(third, make_view(FE, contract=revised, history=h.events,
                                                       workspace=str(tmp_path)), r3)
    assert r3.purposes() == ["audit"] and out[0].result.passed


async def test_the_same_criterion_failing_twice_goes_to_the_parent_not_another_rework():
    h = org()
    one = h.add(ev.AuditCompleted, "u-fe", result=failed())
    out = await d(ReworkDriver).handle(one, make_view(FE, history=h.events), ScriptedRunner())
    assert [type(e) for e in out] == [ev.ReworkRouted]  # first failure: rework as before
    h.events += [e.model_copy(update={"seq": len(h.events) + 1}) for e in out]
    two = h.add(ev.AuditCompleted, "u-fe", result=failed(summary="unchanged"))
    (req,) = await d(ReworkDriver).handle(two, make_view(FE, history=h.events), ScriptedRunner())
    assert isinstance(req, ev.ContractReviewRequested) and req.unit_id == "u-fe" and req.parent_unit_id == "u-root"
    assert req.criterion_id == "fe-a3" and req.trigger == "repeated_failure"
    # different criteria failing don't count as stuck
    h2 = org()
    h2.add(ev.AuditCompleted, "u-fe", result=failed(ids=("fe-a1",), ok=("fe-a3",)))
    two = h2.add(ev.AuditCompleted, "u-fe", result=failed())
    (rw,) = await d(ReworkDriver).handle(two, make_view(FE, history=h2.events), ScriptedRunner())
    assert isinstance(rw, ev.ReworkRouted)
    # the root has no parent: it keeps reworking
    hr = History()
    root = unit("u-root", title="Root")
    hr.unit(root)
    hr.add(ev.AuditCompleted, "u-root", result=failed("u-root", ids=("c1",), ok=()))
    two = hr.add(ev.AuditCompleted, "u-root", result=failed("u-root", ids=("c1",), ok=()))
    out = await d(ReworkDriver).handle(two, make_view(root, history=hr.events), ScriptedRunner())
    assert isinstance(out[0], ev.ReworkRouted)


# ------------------------------------------------------------------ 2. the parent's review
def review_view(h):
    return make_view(ROOT, contract=root_contract(), history=h.events, children=[BE, FE],
                     child_contracts={"u-fe": fe_contract()})


def asked(h, cid="fe-a3"):
    return h.add(ev.ContractReviewRequested, "u-fe", parent_unit_id="u-root", criterion_id=cid,
                 trigger="repeated_failure", reason=f"Its audit failed [{cid}] twice")


async def test_review_goes_to_the_parent_and_revise_moves_the_check_up_and_reaudits():
    h = org()
    h.add(ev.DeliverableSubmitted, "u-fe", summary="page done", paths=["output/index.html"])
    h.add(ev.AuditCompleted, "u-fe", result=failed())
    req = asked(h)
    assert d(ContractReviewDriver).target_unit(req, FakeState([ROOT, BE, FE])) == "u-root"
    assert d(ContractReviewDriver).target_unit(h.events[-2], FakeState([ROOT, BE, FE])) is None
    assert d(ContractReviewDriver).triggers() == ("contract_review_requested",)
    review = CriterionReview(
        decision="revise", criterion_id="fe-a3",
        revised_criterion=c("fe-a3", "index.html posts {payer, amount, description} as the API contract says",
                            "read the script against the contract"),
        parent_criterion=c("root-a1", "End to end: with the server running, adding an expense shows it"),
        reason="a frontend can't run the backend")
    r = ScriptedRunner().add("contract review", review)
    out = await d(ContractReviewDriver).handle(req, review_view(h), r)
    call = r.calls[0]
    assert call.role == Role.S3 and "live browser" in call.turn.prompt and "fe-a3" in call.turn.prompt
    assert [type(e) for e in out] == [ev.ContractReviewed, ev.ContractSigned, ev.ContractSigned,
                                      ev.DeliverableSubmitted]
    assert out[0].decision == "revise" and out[0].unit_id == "u-fe" and out[0].request_seq == req.seq
    assert out[0].parent_unit_id == "u-root"
    child, parent = out[1].contract, out[2].contract
    assert child.unit_id == "u-fe" and child.id != "k-u-fe" and "fe-a3 rewritten" in child.notes
    assert [a.check for a in child.acceptance if a.id == "fe-a3"] == ["read the script against the contract"]
    assert parent.unit_id == "u-root" and [a.id for a in parent.acceptance] == ["root-a1", "root-a1-2"]
    assert out[3].unit_id == "u-fe" and out[3].paths == ["output/index.html"]  # audited again as it stands
    # answered once: a duplicate request is ignored
    h.events += [e.model_copy(update={"seq": len(h.events) + 1 + i}) for i, e in enumerate(out)]
    assert await d(ContractReviewDriver).handle(req, review_view(h), ScriptedRunner()) == []


async def test_waiving_a_criterion_of_a_unit_that_never_submitted_sends_it_back_to_work():
    h = org()
    req = asked(h)
    review = CriterionReview(decision="revise", criterion_id="fe-a3", reason="can't be checked here")
    out = await d(ContractReviewDriver).handle(req, review_view(h), ScriptedRunner().add("contract review", review))
    assert [type(e) for e in out] == [ev.ContractReviewed, ev.ContractSigned, ev.ReworkRouted]
    assert [a.id for a in out[1].contract.acceptance] == ["fe-a1"]
    assert out[2].to_unit_id == "u-fe" and "waived" in out[2].reason


async def test_guide_reworks_the_unit_and_escalate_asks_a_human_about_the_unit():
    h = org()
    h.state("u-fe", UnitState.DELIVERED)
    req = asked(h)
    guide = CriterionReview(decision="guide", criterion_id="fe-a3", guidance="Serve output/ with python -m "
                            "http.server and a stub of the API contract, then check the form", reason="doable")
    out = await d(ContractReviewDriver).handle(req, review_view(h), ScriptedRunner().add("contract review", guide))
    assert [type(e) for e in out] == [ev.ContractReviewed, ev.ReworkRouted, ev.UnitStateChanged]
    assert out[1].from_unit_id == "u-root" and "stub of the API contract" in out[1].reason
    assert out[2].state == UnitState.WORKING

    up = CriterionReview(decision="escalate", guidance="Is a live check needed at all?", reason="policy")
    out = await d(ContractReviewDriver).handle(req, review_view(h), ScriptedRunner().add("contract review", up))
    ask = out[1]
    assert isinstance(ask, ev.ApprovalRequested) and ask.kind == ApprovalKind.ESCALATION
    assert ask.unit_id == "u-fe" and ask.approval_id.startswith(f"{STUCK_PREFIX}u-fe-")
    assert ask.title == "Frontend is stuck" and "Is a live check needed" in ask.detail


async def test_a_unit_the_user_stopped_gets_no_review():
    h = org()
    h.state("u-fe", UnitState.DELIVERED)
    req = asked(h)
    h.add(ev.ProjectCancelled, "u-fe")
    assert await d(ContractReviewDriver).handle(req, review_view(h), ScriptedRunner()) == []  # not even a call


async def test_a_unit_that_starts_again_after_a_stop_can_ask_for_a_review():
    from sutra.vsm.drivers.review import review_pending

    h = org()
    asked(h)
    assert review_pending(h.events, "u-fe")
    h.add(ev.ProjectCancelled, "u-be")
    assert review_pending(h.events, "u-fe")  # another unit's stop is not its own
    h.add(ev.ProjectCancelled, "u-fe")
    assert not review_pending(h.events, "u-fe")


async def test_a_review_that_names_no_known_criterion_is_repaired():
    h = org()
    req = asked(h)
    bad = CriterionReview(decision="revise", criterion_id="nope", reason="r")
    good = CriterionReview(decision="guide", guidance="do x", reason="r")
    r = ScriptedRunner().add("contract review", bad).add("contract review (repair)", good)
    await d(ContractReviewDriver).handle(req, review_view(h), r)
    assert "criterion_id must be one of" in r.calls[1].turn.prompt


async def test_after_max_reviews_the_unit_goes_to_a_human():
    from sutra.vsm.drivers.review import request_review

    h = org()
    view = make_view(FE, history=h.events)
    (req,) = request_review(d(ReworkDriver), view, "stuck", "repeated_failure", "fe-a3")
    assert isinstance(req, ev.ContractReviewRequested)
    h.events.append(req.model_copy(update={"seq": len(h.events) + 1}))
    assert request_review(d(ReworkDriver), make_view(FE, history=h.events), "stuck again", "leaf_blocked") == []  # one pending
    for i in range(MAX_REVIEWS):
        h.add(ev.ContractReviewed, "u-fe", parent_unit_id="u-root", request_seq=req.seq, decision="guide")
    (ask,) = request_review(d(ReworkDriver), make_view(FE, history=h.events), "stuck again", "leaf_blocked")
    assert isinstance(ask, ev.ApprovalRequested) and "already reviewed its contract 2 times" in ask.detail


async def test_a_viable_unit_is_audited_again_only_after_new_work_below(tmp_path):
    mid = unit("u-mid", parent="u-root", depth=1, title="Middle", kind=UnitKind.VIABLE)
    kid = unit("u-kid", parent="u-mid", depth=2, title="Kid")
    h = History()
    h.unit(ROOT, kind=UnitKind.VIABLE)
    h.unit(mid, kind=UnitKind.VIABLE)
    h.unit(kid)
    h.state("u-kid", UnitState.DELIVERED)
    (tmp_path / "units/root/u-mid/output").mkdir(parents=True)
    (tmp_path / "units/root/u-mid/output/a.md").write_text("a")
    mc = Contract(id="k-u-mid", unit_id="u-mid", goal="g", acceptance=[c("m1", "ok")], budget=budget(2, 100, 1000))

    def v():
        return make_view(mid, contract=mc, history=h.events, children=[kid], workspace=str(tmp_path))

    async def submit(runner, summary="integrated"):
        sub = h.add(ev.DeliverableSubmitted, "u-mid", summary=summary, paths=["output/a.md"])
        out = await d(AuditDriver).handle(sub, v(), runner)
        h.events.append(out[0].model_copy(update={"seq": len(h.events) + 1}))
        return out[0].result

    first = await submit(ScriptedRunner().add("audit", failed("u-mid", ("m1",), ())))
    assert not first.passed
    # re-integrated with nothing new from below: the same work, no S3* call
    again = await submit(ScriptedRunner())
    assert again.summary.startswith("Resubmitted unchanged")
    # the kid delivered again (a rework): a real audit, even though the integrated files look the same
    h.add(ev.DeliverableSubmitted, "u-kid", summary="fixed", paths=["output/k.md"])
    r = ScriptedRunner().add("audit", passed("u-mid", ("m1",)))
    assert (await submit(r, "after the kid's rework")).passed and r.purposes() == ["audit"]


async def test_child_identity_runs_in_a_one_off_session_with_a_small_prompt():
    from sutra.core.documents import IdentityStatement, Policy, PolicyLayerKind, Tascoi
    from sutra.vsm.drivers.intake import S5Driver

    ident = IdentityStatement(tascoi=Tascoi(transformation="TRANSFORMATION-TEXT", actors=["a"], suppliers=["s"],
                                            customers=["c"], owners=["o"], interveners=["i"]),
                              statement="Builds a tiny expense app.")
    h = org()
    signed = h.add(ev.ContractSigned, "u-be", contract=Contract(id="k-u-be", unit_id="u-be", goal="API",
                                                                acceptance=[c("b1", "GET works")], budget=budget()))
    r = ScriptedRunner().add("child identity", {"kind": "child_identity", "rules": []}) \
        .add("child identity (repair)", Policy(kind=PolicyLayerKind.CHILD_IDENTITY, rules=["Stdlib only"]))
    r.answers["child identity"] = ["not json"]  # force the repair turn
    view = make_view(ROOT, history=h.events, children=[BE, FE], identity=ident)
    (out,) = await d(S5Driver).handle(signed, view, r)
    assert isinstance(out, ev.ChildIdentityWritten) and out.unit_id == "u-be"
    first, repair = r.calls
    assert first.turn.ephemeral and repair.turn.ephemeral
    assert "Builds a tiny expense app." in first.turn.prompt and "TRANSFORMATION-TEXT" not in first.turn.prompt
    assert "GET works" in first.turn.prompt and "Spend money" not in first.turn.prompt  # inherited in code
    assert "The request:" in repair.turn.prompt and "GET works" in repair.turn.prompt  # restated: no resume
