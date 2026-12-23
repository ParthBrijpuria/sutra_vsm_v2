"""The library (sutra/library): what goes in, what is found, and what is left out. Temporary homes only."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from sutra.core import events as ev
from sutra.core.documents import (
    AcceptanceCriterion, AuditResult, Contract, CriterionResult, DeliverableItem, DeliverableManifest, FailureAnalysis,
    IntakeQuestion, IntakeQuestions, Policy, PolicyLayerKind,
)
from sutra.core.domain import BudgetBundle, ProjectStatus, Role
from sutra.core.events import parse_event
from sutra.library.harvest import harvest, usage_of
from sutra.library.match import CLOSE, similarity
from sutra.library.models import Draft, Item
from sutra.library.safe import clean, holds_secret
from sutra.library.store import LibraryStore

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "events"
T0 = datetime(2026, 12, 16, 12, 0, tzinfo=UTC)
BUDGET = BudgetBundle(cost_usd=2, turns=100, seconds=1800)
POLICY = Policy(kind=PolicyLayerKind.GOAL_BRIEF)
CSV_GOAL = "Convert the monthly orders CSV into JSON"


class Log:
    """A project's events, one second apart."""

    def __init__(self, pid: str = "p-1", goal: str = CSV_GOAL, name: str = "Orders") -> None:
        self.pid, self.events = pid, []
        self.add(ev.ProjectCreated, name=name, goal=goal, workspace="x", budget=BUDGET, goal_brief=POLICY,
                 organisation_policy=POLICY)
        self.add(ev.UnitCreated, "u-root", parent_id=None, depth=0, title="Root", path="units/root", policy=POLICY)

    def add(self, cls, unit_id=None, **kw):
        seq = len(self.events) + 1
        self.events.append(cls(ts=T0 + timedelta(seconds=seq), seq=seq, project_id=self.pid, unit_id=unit_id, **kw))

    def status(self, status):
        self.add(ev.ProjectStatusChanged, status=status)

    def audit(self, passed: bool, saw: str = "ok"):
        self.add(ev.AuditCompleted, "u-root", result=AuditResult(
            unit_id="u-root", level="root", passed=passed, summary="", results=[
                CriterionResult(criterion_id="a1", passed=passed, evidence=saw)]))


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


CONVERT = '"""Orders to JSON.\n\nUsage: python output/convert.py in.csv out.json\n"""\nimport csv\n'


def finished(ws: Path, pid: str = "p-1") -> Log:
    write(ws / "output" / "convert.py", CONVERT)
    write(ws / "units/root/output/convert.py", CONVERT)
    write(ws / "units/root/output/helper.py", "X = 1\n")
    log = Log(pid)
    log.add(ev.ContractSigned, "u-root", contract=Contract(id="k", unit_id="u-root", goal="g", budget=BUDGET, acceptance=[
        AcceptanceCriterion(id="a1", title="Every row is kept", description="d")]))
    log.add(ev.IntakeQuestionsAsked, "u-root", questions=IntakeQuestions(questions=[
        IntakeQuestion(question="Which separator?", why="w", default="comma"),
        IntakeQuestion(question="Pretty print?", why="w", default="yes")]))
    log.add(ev.IntakeAnswered, "u-root", answers=["semicolon", "yes"])
    log.status(ProjectStatus.RUNNING)
    log.add(ev.AgentCallStarted, "u-root", call_id="c", role=Role.LEAF, session_id="s", model="sonnet", purpose="start")
    log.add(ev.BudgetConsumed, "u-root", role=Role.LEAF, amount=BudgetBundle(cost_usd=0.5, turns=3, seconds=9))
    log.add(ev.DeliverableSubmitted, "u-root", summary="first try")
    log.audit(False, "99 of 100 rows")
    log.add(ev.ReworkRouted, "u-root", from_unit_id="u-root", to_unit_id="u-root", reason="rows")
    log.add(ev.DeliverableSubmitted, "u-root", summary="Kept the last row without a newline")
    log.audit(True)
    log.add(ev.DeliverableManifestWritten, "u-root", manifest=DeliverableManifest(summary="s", items=[DeliverableItem(
        name="Orders converter", type="script", entry_point="output/convert.py", description="Turns orders CSV into JSON",
        run_command="python output/convert.py in.csv out.json")]))
    log.status(ProjectStatus.READY)
    return log


@pytest.fixture(params=[True, False], ids=["fts5", "no-fts5"])
def store(tmp_path, request):
    s = LibraryStore(tmp_path / "home" / "library", fts=request.param)
    assert s.fts is request.param
    yield s
    s.close()


# ---------------------------------------------------------------- what goes in
def test_a_ready_project_leaves_its_deliverable_method_and_lessons(tmp_path):
    drafts = {d.item.kind: d for d in harvest(finished(tmp_path).events, tmp_path)}
    art = drafts["artifact"]
    assert art.item.title == "Orders converter" and art.item.goal == CSV_GOAL
    assert [rel for _, rel in art.files] == ["output/convert.py"]
    m = drafts["method"].item.data
    assert m["cost_usd"] == 0.5 and m["rework"] == 1 and m["models"] == {"leaf": "sonnet"} and m["units"] == []
    assert m["seconds"] == 9
    assert m["scripts"] == [{"path": "scripts/convert.py", "usage": "python output/convert.py in.csv out.json"}]
    lesson = drafts["lesson"].item.data
    assert lesson["criteria"] == [{"criterion": "Every row is kept", "times": 1, "saw": "99 of 100 rows",
                                   "fixed_by": "Kept the last row without a newline"}]
    assert lesson["answers"] == [{"question": "Which separator?", "answer": "semicolon"}]  # the default taught nothing


def test_a_failed_project_leaves_only_lessons(tmp_path):
    log = finished(tmp_path)
    log.status(ProjectStatus.FAILED)
    log.add(ev.FailureAnalysed, analysis=FailureAnalysis(failed_unit_ids=[], cause="It ran out of money",
                                                         completed_unit_ids=[], suggestions=[]))
    [only] = harvest(log.events, tmp_path)
    assert only.item.kind == "lesson" and only.item.data["cause"] == "It ran out of money"
    assert harvest(Log().events, tmp_path) == []  # nothing learned, nothing stored


@pytest.mark.parametrize("name", ["small", "split", "failed"])
def test_v010_event_logs_still_harvest(tmp_path, name):
    events = [parse_event(x) for x in (FIXTURES / f"{name}.jsonl").read_text(encoding="utf-8").splitlines()]
    kinds = [d.item.kind for d in harvest(events, tmp_path)]
    assert ("method" in kinds) == (name != "failed")
    if name == "split":
        method = next(d.item for d in harvest(events, tmp_path) if d.item.kind == "method")
        assert method.data["axis"] == "technology" and len(method.data["units"]) >= 2
        lesson = next(d.item for d in harvest(events, tmp_path) if d.item.kind == "lesson")
        assert lesson.data["criteria"][0]["fixed_by"] == "Rounding fixed (largest remainder)"


def test_secrets_dependencies_and_big_files_stay_out(tmp_path):
    site = tmp_path / "output" / "site"
    write(site / "index.html", "<h1>hi</h1>")
    write(site / ".env", "A=1")
    write(site / "node_modules" / "x.js", "1")
    write(site / "config.js", 'const apiKey = "a1b2c3d4e5f6g7h8"')
    write(site / "login.py", 'password = form["password"]')
    (site / "big.bin").write_bytes(b"0" * (5 * 1024 * 1024 + 1))
    log = Log()
    log.add(ev.DeliverableManifestWritten, "u-root", manifest=DeliverableManifest(summary="", items=[
        DeliverableItem(name="Site", type="static_site", entry_point="output/site/index.html"),
        DeliverableItem(name="Outside", type="other", entry_point="../../elsewhere")]))
    log.status(ProjectStatus.READY)
    drafts = harvest(log.events, tmp_path)
    assert sorted(rel for _, rel in drafts[0].files) == ["output/site/index.html", "output/site/login.py"]
    assert len(drafts[0].item.data["skipped"]) == 3 and drafts[1].files == []


def test_text_is_cleaned_but_ordinary_words_stay():
    assert clean("use " + "sk-ant-" + "a1" * 10 + " now") == "use [removed] now"
    assert clean("the password is hunter2, ok") == "the password is [removed], ok"
    assert clean("a basic calculator with token counting") == "a basic calculator with token counting"
    assert holds_secret(b"-----BEGIN RSA PRIVATE KEY-----\nabc")
    assert not holds_secret(b'token = "your-token-here"')


def test_usage_of_a_script():
    assert usage_of("# Usage: node x.js\n", "x.js") == "node x.js"
    assert usage_of("usage:\n    python x.py IN\n", "x.py") == "python x.py IN"
    assert usage_of("if __name__ == '__main__':\n  main()", "x.py") == ""
    assert usage_of("export const a = 1", "a.js") is None


# ---------------------------------------------------------------- storing
def test_the_same_project_again_updates(store, tmp_path):
    log = finished(tmp_path)
    ids = store.save("p-1", harvest(log.events, tmp_path), replace=True)
    store.record_reuse(ids[0], "p-9", "Later")
    write(tmp_path / "output" / "convert.py", CONVERT + "# v2\n")
    assert store.save("p-1", harvest(log.events, tmp_path), replace=True) == ids
    assert len(store.search()) == 3
    item = store.get(ids[0])
    assert item.reused == 1 and item.reused_by == ["Later"]
    assert (store.files_dir(ids[0]) / "output/convert.py").read_text(encoding="utf-8").endswith("# v2\n")


def test_an_artifact_reused_unchanged_is_not_stored_twice(store, tmp_path):
    store.save("p-1", harvest(finished(tmp_path / "a").events, tmp_path / "a"), replace=True)
    store.save("p-2", harvest(finished(tmp_path / "b", "p-2").events, tmp_path / "b"), replace=True)
    assert [i.project_id for i in store.search(kind="artifact")] == ["p-1"]


def test_deleted_items_stay_deleted(store, tmp_path):
    drafts = harvest(finished(tmp_path).events, tmp_path)
    ids = store.save("p-1", drafts, replace=True)
    assert store.delete(ids[0]) and not store.delete(ids[0])
    assert not store.files_dir(ids[0]).exists()
    assert ids[0] not in store.save("p-1", drafts, replace=True)


def test_items_stored_without_fts5_are_found_once_it_is_there(tmp_path):
    old = LibraryStore(tmp_path / "lib", fts=False)
    old.save("p-1", harvest(finished(tmp_path / "ws").events, tmp_path / "ws"), replace=True)
    old.close()
    new = LibraryStore(tmp_path / "lib")
    assert new.fts and len(new.find(CSV_GOAL)) == 3
    new.close()


# ---------------------------------------------------------------- finding
def add(store, pid, goal, title="", what=""):
    store.save(pid, [Draft(Item(id=f"lib-{pid}", kind="artifact", project_id=pid, project_name=pid, title=title or pid,
                                what=what, goal=goal))], replace=True)


def test_close_goals_are_found_and_weak_ones_are_not(store):
    add(store, "bakery", "Build a website for a bakery in Pune")
    add(store, "snake", "Make a snake game in JavaScript")
    add(store, "cars", "Write a report comparing electric scooters in India")
    found = store.find("Create a snake game for the browser")
    assert [m.item.project_id for m in found] == ["snake"] and "snake" in found[0].why
    assert [m.item.project_id for m in store.find("Report that compares electric scooters sold in India")] == ["cars"]
    for other in ("Build a website for a law firm", "Make a tic tac toe game in JavaScript", "Write a haiku about tea",
                  "Build an app", ""):
        assert store.find(other) == [], other
    assert store.find("Make a snake game", exclude_project="snake") == []


def test_a_part_of_another_project_is_found_by_what_it_is(store):
    add(store, "shop", "Run the whole back office of a furniture shop, from suppliers to payroll and tax",
        "Invoice PDF generator", "Makes invoice PDFs")
    [m] = store.find("Generate invoice PDFs from a price list")
    assert m.why.startswith("what it is")


def test_search_needs_every_word_and_takes_word_starts(store):
    add(store, "bakery", "Build a website for a bakery in Pune")
    add(store, "bank", "Build a website for a bank")
    assert [i.project_id for i in store.search("bak web")] == ["bakery"]
    assert [i.project_id for i in store.search('"bakery" (*')] == ["bakery"]  # odd input never breaks the query
    assert store.search("bakery", kind="lesson") == []


def test_similarity_ignores_word_forms():
    assert similarity("Converting expenses", "Convert an expense")[0] >= CLOSE
