"""B12: a run that ends early leaves what exists, marked unfinished. B13: the report counts the first structure."""

from sutra.core import events as ev
from sutra.core.documents import (
    AcceptanceCriterion, AuditResult, Contract, CriterionResult, ProposedChild, S4Analysis, SplitProposal,
)
from sutra.core.domain import ProjectStatus, UnitKind, UnitState
from sutra.vsm.drivers.followups import FailureDriver
from sutra.vsm.drivers.report_driver import ReportDriver
from sutra.vsm.report import run_report

from vsm_helpers import FIXED_TS, History, ScriptedRunner, budget, make_view, unit

ROOT = unit("u-root", title="Root", kind=UnitKind.VIABLE)
A, B = (unit(u, parent="u-root", depth=1, title=t) for u, t in (("u-a", "Guide"), ("u-b", "Quiz")))
CONTRACT = Contract(id="k", unit_id="u-root", goal="A study kit", budget=budget(),
                    acceptance=[AcceptanceCriterion(id="c1", description="works", check="")])


def half_done(ws):
    h = History()
    h.unit(ROOT, kind=UnitKind.VIABLE)
    h.unit(A)
    h.unit(B, goal="Ten questions")
    h.add(ev.DeliverableSubmitted, "u-a", summary="The guide", paths=["output/"])
    h.state("u-a", UnitState.DELIVERED)
    h.add(ev.AuditCompleted, "u-b", result=AuditResult(unit_id="u-b", level="unit", passed=False, summary="no", results=[
        CriterionResult(criterion_id="q1", passed=False, evidence="only six questions")]))
    for name, text in (("u-a/output/guide.md", "guide"), ("u-b/output/quiz.html", "quiz"), ("u-b/notes.txt", "x")):
        (ws / "units/root" / name).parent.mkdir(parents=True, exist_ok=True)
        (ws / "units/root" / name).write_text(text)
    (ws / "output").mkdir()
    (ws / "output/earlier.md").write_text("finished before")
    return h


async def end(h, ws, status, reason=""):
    e = h.add(ev.ProjectStatusChanged, None, status=status, reason=reason)
    view = make_view(ROOT, status=status, history=h.events, workspace=str(ws), contract=CONTRACT)
    return e, view, await ReportDriver(now=lambda: FIXED_TS).handle(e, view, ScriptedRunner())


async def test_a_failed_run_hands_over_what_exists_and_says_what_is_missing(tmp_path):
    h = half_done(tmp_path)
    _, _, (written,) = await end(h, tmp_path, ProjectStatus.FAILED, "Out of budget: stopped by the user")
    out = tmp_path / "output/unfinished"
    assert written.unfinished == "output/unfinished"
    assert sorted(p.relative_to(out).as_posix() for p in out.rglob("*") if p.is_file()) == [
        "UNFINISHED.md", "u-a/guide.md", "u-b/quiz.html"]
    note = (out / "UNFINISHED.md").read_text(encoding="utf-8")
    done, rest = note.split("## Not done")
    assert "stopped by the user" in done and "Guide: The guide" in done and "Quiz: Ten questions" in rest
    assert "Quiz, [q1]: only six questions" in rest
    assert (tmp_path / "output/earlier.md").read_text() == "finished before"
    h.events.append(written.model_copy(update={"seq": len(h.events) + 1}))
    # a later finished run takes the unfinished copy away
    _, _, (again,) = await end(h, tmp_path, ProjectStatus.READY)
    assert again.unfinished == "" and not out.exists()


async def test_the_joined_result_is_handed_over_once_it_has_all_units_work(tmp_path):
    h = half_done(tmp_path)
    h.add(ev.DeliverableSubmitted, "u-b", summary="The quiz", paths=["output/"])
    h.add(ev.DeliverableSubmitted, "u-root", summary="Both", paths=["output/"])
    (tmp_path / "units/root/output").mkdir()
    (tmp_path / "units/root/output/index.html").write_text("all")
    await end(h, tmp_path, ProjectStatus.FAILED)
    assert sorted(p.name for p in (tmp_path / "output/unfinished").iterdir()) == ["UNFINISHED.md", "index.html"]


async def test_a_delivery_the_human_chose_is_not_analysed(tmp_path):
    e, view, _ = await end(half_done(tmp_path), tmp_path, ProjectStatus.FAILED, ev.DELIVERED_UNFINISHED)
    assert await FailureDriver(now=lambda: FIXED_TS).handle(e, view, ScriptedRunner()) == []


def test_the_report_counts_the_first_structure_as_a_split():
    kids = [ProposedChild(key=k, title=k.title(), goal=k, acceptance=CONTRACT.acceptance, budget=budget(1, 10, 100))
            for k in ("guide", "quiz")]
    h = History()
    h.unit(unit("u-root", title="Root"))
    h.add(ev.DesignProposed, "u-root", analysis=S4Analysis(activities=[], drivers=[]), contract=CONTRACT,
          structure=SplitProposal(unit_id="u-root", reason="two skills", driver="technology", children=kids))
    assert "No unit split." in run_report(h.events)  # proposed isn't split yet
    h.add(ev.UnitKindChanged, "u-root", kind=UnitKind.VIABLE)
    text = run_report(h.events)
    assert "No unit split." not in text and "Divided into Guide, Quiz because: two skills" in text
