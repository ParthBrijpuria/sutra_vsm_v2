"""A child's criterion against its parent's request (real s4 rerun, s34d; `data/s34d_to_99.jsonl` is that run's log
up to the menu unit's failed audit, with the local workspace path replaced by C:\\ws).

The root's r2 needed menu.html to link to about.html; the menu unit's m3 said "no link or src to external files". The
root's audit failed r2 and routed the link down (75); the menu leaf added it; the menu's own S3* failed m3 because of
it (99) and sent it back to the leaf, which removed it; twice, until the root ran out of turns. Now:
1. the first structure gets advice on such a child criterion (`rubric.cross_reference_conflicts`);
2. the child's audit failing what its parent's rework asked for goes to the parent's contract review at once, and
   that review revises (or a human decides), never guides;
3. a root integration that held back output/ and the manifest gets one repair turn, and the audit summary leads
   with the criteria, not with the missing manifest.
"""

from __future__ import annotations

from pathlib import Path

from sutra.core import events as ev
from sutra.core.documents import AcceptanceCriterion, AuditResult, CriterionResult, ProposedChild, SplitProposal
from sutra.core.domain import UnitKind, UnitState
from sutra.core.events import parse_event
from sutra.vsm.decisions import CriterionReview, IntegrationReport, ReviewDecision
from sutra.vsm.drivers.audit import CODE_FAILED, AuditDriver
from sutra.vsm.drivers.control import IntegrationDriver, ReworkDriver, integrate
from sutra.vsm.drivers.review import REWORK_CONFLICT, ContractReviewDriver, rework_conflict
from sutra.vsm.rubric import child_files, cross_reference_conflicts
from vsm_helpers import FIXED_TS, ScriptedRunner, budget, make_view, unit

DATA = Path(__file__).parent / "data" / "s34d_to_99.jsonl"
P = "p-62c44b32"


def d(cls):
    return cls(now=lambda: FIXED_TS)


def real() -> list:
    return [parse_event(line) for line in DATA.read_text(encoding="utf-8").splitlines() if line.strip()]


def contract_of(history, uid):
    return next(e.contract for e in reversed(history) if isinstance(e, ev.ContractSigned) and e.contract.unit_id == uid)


ROOT = unit("u-root", title="Root", kind=UnitKind.VIABLE, project=P)
MENU = unit("u-menu", parent="u-root", depth=1, title="Menu page", project=P)
ABOUT = unit("u-about", parent="u-root", depth=1, title="About page", project=P)


def menu_view(history):
    return make_view(MENU, history=history, contract=contract_of(history, "u-menu"))


def root_view(history, workspace="C:/w"):
    return make_view(ROOT, history=history, contract=contract_of(history, "u-root"), children=[MENU, ABOUT],
                     child_contracts={u: contract_of(history, u) for u in ("u-menu", "u-about")}, workspace=workspace)


def seq(history, n):
    return next(e for e in history if e.seq == n)


# ---------------------------------------------------------------- 1. the first structure
def test_the_real_first_structure_gets_advice_on_both_pages_forbidding_the_cross_link():
    design = seq(real(), 19)
    assert child_files(design.structure) == {"menu": {"menu.html"}, "about": {"about.html"}}
    problems = cross_reference_conflicts(design.contract.acceptance, design.structure)
    assert len(problems) == 2
    assert problems[0].startswith("'menu' criterion 'm3' forbids references")
    assert "'r2' needs menu.html to reference about.html" in problems[0]
    assert problems[1].startswith("'about' criterion 'a5'")


def _pages(m3: str) -> SplitProposal:
    def kid(key, page, crit):
        return ProposedChild(key=key, title=key, goal=f"Produce output/{page}", budget=budget(1, 20, 100),
                             acceptance=[AcceptanceCriterion(id=f"{key[0]}1", description=crit)])
    return SplitProposal(unit_id="u-root", reason="two pages", driver="technology",
                         children=[kid("menu", "menu.html", m3), kid("about", "about.html", "Has the hours.")])


R2 = AcceptanceCriterion(id="r2", description='menu.html links to about.html with a relative href.')


def test_a_child_criterion_that_names_the_sibling_file_or_forbids_nothing_is_fine():
    assert cross_reference_conflicts([R2], _pages("Self-contained page: no links to external files.")) != []
    assert cross_reference_conflicts([R2], _pages('No links except the relative link to about.html.')) == []
    assert cross_reference_conflicts([R2], _pages("Lists six dishes with prices.")) == []
    # no parent criterion asks for a reference between the children
    unrelated = AcceptanceCriterion(id="r1", description="menu.html and about.html both exist.")
    assert cross_reference_conflicts([unrelated], _pages("No links to external files.")) == []


# ---------------------------------------------------------------- 2. the runtime conflict, on the real run
async def test_the_real_menu_audit_goes_to_the_roots_review_at_once_not_back_to_the_leaf():
    h = real()
    failed = seq(h, 99)
    assert rework_conflict(h, failed)[0] == "m3" and rework_conflict(h, failed)[1].seq == 75
    out = await d(ReworkDriver).handle(failed, menu_view(h), ScriptedRunner())
    assert [type(e) for e in out] == [ev.ContractReviewRequested]  # no ReworkRouted to itself
    req = out[0]
    assert (req.unit_id, req.parent_unit_id, req.criterion_id) == ("u-menu", "u-root", "m3")
    assert req.reason.startswith(REWORK_CONFLICT) and "event 75" in req.reason and "about.html" in req.reason


async def test_the_review_revises_m3_and_the_reworked_page_is_audited_again():
    h = real()
    req = ev.ContractReviewRequested(ts=FIXED_TS, project_id=P, unit_id="u-menu", seq=100, parent_unit_id="u-root",
                                     criterion_id="m3", trigger="repeated_failure",
                                     reason=f"{REWORK_CONFLICT}: its audit failed [m3] ...")
    h = [*h, req]
    m3 = AcceptanceCriterion(id="m3", description='Inline styling; no script, on* attributes, link tag or src; its '
                             'only href is the relative href="about.html", which it must have.')
    runner = ScriptedRunner().add("contract review", CriterionReview(
        decision=ReviewDecision.REVISE, criterion_id="m3", revised_criterion=m3, reason="r2 needs the link"))
    out = await d(ContractReviewDriver).handle(req, root_view(h), runner)
    assert [type(e) for e in out] == [ev.ContractReviewed, ev.ContractSigned, ev.DeliverableSubmitted]
    assert next(c for c in out[1].contract.acceptance if c.id == "m3").description == m3.description
    # the submission with the link (83), not a rework that would make the leaf remove it
    assert out[2].summary == seq(h, 83).summary and 'href="about.html"' in out[2].summary


async def test_a_review_of_the_conflict_that_keeps_guiding_is_pushed_to_revise_then_goes_to_a_human():
    h = real()
    req = ev.ContractReviewRequested(ts=FIXED_TS, project_id=P, unit_id="u-menu", seq=100, parent_unit_id="u-root",
                                     criterion_id="m3", trigger="repeated_failure",
                                     reason=f"{REWORK_CONFLICT}: its audit failed [m3] ...")
    h = [*h, req]
    guide = CriterionReview(decision=ReviewDecision.GUIDE, criterion_id="m3", guidance="Add the link.", reason="r2")
    runner = ScriptedRunner().add("contract review", guide).add("contract review (repair)", guide)
    out = await d(ContractReviewDriver).handle(req, root_view(h), runner)
    assert "Answer revise" in runner.calls[1].turn.prompt
    assert out[0].decision == "escalate" and not any(isinstance(e, ev.ReworkRouted) for e in out)


def test_the_second_audit_after_the_rework_or_an_unrelated_regression_is_no_conflict():
    h = real()
    failed = seq(h, 99)
    later = failed.model_copy(update={"seq": 120})
    assert rework_conflict([*h, later], later) is None  # not the first audit since the rework
    unrelated = failed.result.model_copy(update={"results": [
        CriterionResult(criterion_id="m2", passed=False, evidence="Only five dishes have a price.")]})
    other = failed.model_copy(update={"result": unrelated})
    assert rework_conflict(h[:-1] + [other], other) is None


async def test_an_unrelated_regression_reworks_the_leaf_and_reminds_it_of_the_parents_request():
    h = real()
    failed = seq(h, 99)
    result = failed.result.model_copy(update={"results": [
        CriterionResult(criterion_id="m2", passed=False, evidence="Only five dishes have a price.")]})
    other = failed.model_copy(update={"result": result})
    h = h[:-1] + [other]
    out = await d(ReworkDriver).handle(other, menu_view(h), ScriptedRunner())
    rework = next(e for e in out if isinstance(e, ev.ReworkRouted))
    assert rework.to_unit_id == "u-menu" and "keep what it asked for" in rework.reason
    assert "about.html" in rework.reason


# ---------------------------------------------------------------- 3. the root's integration and audit
async def test_a_root_integration_that_holds_back_gets_one_repair_and_never_fails(tmp_path):
    h = real()
    (tmp_path / "units" / "root").mkdir(parents=True)
    held = IntegrationReport(summary="Integration is blocked on r2, so I have not assembled output/.", paths=[])
    runner = ScriptedRunner().add("integrate", held).add("integrate (repair)", held)
    out = await integrate(d(IntegrationDriver), root_view(h, workspace=str(tmp_path)), runner)
    repair = runner.calls[1].turn.prompt
    assert "deliverable.json does not exist" in repair and "even with a criterion still unmet" in repair
    assert [type(e) for e in out] == [ev.IntegrationCompleted, ev.DeliverableSubmitted]  # kept, not a failure


async def test_a_root_integration_with_its_manifest_gets_no_repair(tmp_path):
    from sutra.vsm.manifest import EXAMPLE, MANIFEST_PATH
    h = real()
    root = tmp_path / "units" / "root"
    (root / "output").mkdir(parents=True)
    (root / MANIFEST_PATH).write_text(EXAMPLE.model_dump_json(), encoding="utf-8")
    (root / EXAMPLE.items[0].entry_point).write_text("# report", encoding="utf-8")
    runner = ScriptedRunner().add("integrate", IntegrationReport(summary="Assembled", paths=["output/menu.html"]))
    await integrate(d(IntegrationDriver), root_view(h, workspace=str(tmp_path)), runner)
    assert runner.purposes() == ["integrate"]


async def test_the_audit_summary_leads_with_the_criteria_not_the_missing_manifest(tmp_path):
    h = real()
    (tmp_path / "units" / "root").mkdir(parents=True)
    sub = ev.DeliverableSubmitted(ts=FIXED_TS, project_id=P, unit_id="u-root", seq=200, summary="Assembled", paths=[])
    done = [ev.UnitStateChanged(ts=FIXED_TS, project_id=P, unit_id=u.id, seq=198 + i, state=UnitState.DELIVERED)
            for i, u in enumerate((MENU, ABOUT))]
    h = [*h, *done, sub]
    ids = [c.id for c in contract_of(h, "u-root").acceptance]
    answer = AuditResult(unit_id="u-root", level="root", passed=False, summary="r2 fails: menu.html has no link.",
                         results=[CriterionResult(criterion_id=i, passed=i != "r2", evidence="seen") for i in ids])
    out = await d(AuditDriver).handle(sub, root_view(h, workspace=str(tmp_path)), ScriptedRunner().add("audit", answer))
    summary = out[0].result.summary
    assert summary.startswith("r2 fails: menu.html has no link.")
    assert f"\n{CODE_FAILED}: deliverable manifest:" in summary
