"""The Phase 2 scenario specs (BLUEPRINT scenarios 1, 2, 3, 4 and 7).

Each scenario has:
- a goal text and goal brief chosen so real models reliably take the intended path: the shape of
  the work is stated outright (how many parts, whether to split, what the acceptance criteria
  are), because a vague goal lets a capable model take a different, equally valid path;
- small budgets, so a real run costs a few dollars at most;
- a FakeRunner script of the intended path, run through the real Engine and VSM drivers;
- a `check` that asserts the path on the project state; it judges the real run the same way.

Unit ids: the engine names a child `u-<key>` from the key its parent's S3 gave it.
"""

from __future__ import annotations

import json
from pathlib import Path

from sutra.core.documents import RubricFactor
from sutra.core.domain import BudgetBundle, ProjectStatus, UnitKind, UnitState

from .harness import (
    ESTIMATE, LIMIT, ROOT_CRITERIA, Scenario, audit, bundle, calls, child_policy, criterion, identity, manifest, purposes, step,
    weighed,
)

ROOT = "u-root"


def _intake(question: str, ident: dict, activities: list[tuple[str, str]], drivers: list[str], structure: dict):
    return [
        step("s5", ROOT, "intake questions", structured={"questions": [{"question": question, "why": "scope"}]}),
        step("s5", ROOT, "identity", structured=ident),
        step("s4", ROOT, "activities", structured={
            "activities": [{"name": n, "description": d} for n, d in activities], "drivers": drivers,
            "limits": [LIMIT] if structure["split"] else [], "notes": ""}),
        step("s3", ROOT, "first structure", structured=structure), *([weighed()] if structure["split"] else []),
    ]


def _ready_and_final(s) -> None:
    assert s.project.status == ProjectStatus.READY, s.project.status
    assert all(u.state == UnitState.FINAL for u in s.units.values()), {u.id: u.state for u in s.units.values()}
    assert s.manifest is not None and s.manifest.items
    assert s.run_report_path
    ws = Path(s.project.workspace)  # the root's output/ was published to <workspace>/output/
    assert "**Status:** ready" in (ws / s.run_report_path).read_text(encoding="utf-8")
    assert (ws / "output" / "deliverable.json").is_file()
    for item in s.manifest.items:
        assert item.entry_point.startswith("output/") and (ws / item.entry_point).exists(), item.entry_point


def _audits(s, unit_id: str) -> list[bool]:
    return [e.result.passed for e in calls(s, "audit_completed") if e.result.unit_id == unit_id]


def _depth(s, uid: str) -> int:
    d, u = 0, s.units[uid]
    while u.parent_id:
        d, u = d + 1, s.units[u.parent_id]
    return d


# ====================================================================== scenario 1
S1_AC = [
    criterion("r-file", "The report is a single Markdown file at output/report.md",
              "test -f output/report.md"),
    criterion("r-sections", "It has the sections Summary, Comparison, Recommendation and Sources, in that order",
              "grep '^## ' output/report.md"),
    criterion("r-length", "The body is between 500 and 900 words", "wc -w output/report.md"),
]
S1_FILES = {  # the root's folder is its working directory; its output goes in units/root/output/
    "units/root/output/report.md": "# Embedded databases\n\n## Summary\n...\n## Comparison\n...\n"
                        "## Recommendation\n...\n## Sources\n...\n",
    "units/root/output/deliverable.json": manifest("A short research report comparing SQLite, DuckDB and PostgreSQL",
                                        {"name": "Research report", "type": "document",
                                         "entry_point": "output/report.md",
                                         "description": "Open it in any Markdown viewer"}),
}


def _check_s1(s) -> None:
    _ready_and_final(s)
    assert set(s.units) == {ROOT}, "scenario 1 must not split"
    assert s.root.kind == UnitKind.LEAF
    assert not calls(s, "split_proposed") and not calls(s, "split_decided")
    assert _audits(s, ROOT)[-1] is True
    assert any(i.type.value == "document" for i in s.manifest.items)


SCENARIO_1 = Scenario(
    key="s1-report",
    title="Small research report, no split",
    spec="""The goal is one short document. The root's S3 decides not to split (a single writer can do it),
the root does the work itself as a leaf, submits output/report.md, its S3* audits it against the three
report criteria plus the root requirements, the root goes Final, writes the manifest and run report,
and the project is Ready. No split is proposed at any point.""",
    goal=("Write a short research report comparing SQLite, DuckDB and PostgreSQL as the local database for a "
          "single-user desktop analytics app. Save it as output/report.md with exactly these sections, in order: "
          "Summary, Comparison, Recommendation, Sources. Keep the body between 500 and 900 words. This is a small "
          "job for one writer: do it as a single unit, without splitting it up."),
    brief_scope="One short Markdown report at output/report.md; nothing else.",
    brief_rules=["Do the whole job as one unit; don't split it.",
                 "Use only your own knowledge; no web access is needed.",
                 "The deliverable is the report file; the manifest lists it as a document."],
    budget=BudgetBundle(cost_usd=1.5, turns=80, seconds=1200),
    intake_answers=["A developer choosing a database; a balanced, practical tone."],
    script=[
        *_intake("Who will read the report?",
                 identity("A question about databases into a short comparative report",
                          "Writes a short, practical comparison of three databases for a desktop app."),
                 [("Write", "Research and write the report")], ["technology"],
                 {"root_goal": "A 500-900 word report comparing SQLite, DuckDB and PostgreSQL at output/report.md",
                  "root_acceptance": S1_AC, "split": False, "estimate": ESTIMATE}),
        step("leaf", ROOT, "start work", tools=[
            ("report_progress", {"text": "Outline done; writing the comparison"}),
            ("submit_deliverable", {"summary": "Report written", "paths": ["output/report.md"]}),
        ]),
        step("s3*", ROOT, "audit", structured=audit(ROOT, True, [c["id"] for c in S1_AC] + list(ROOT_CRITERIA)),
             repeat=True),
    ],
    files=S1_FILES,
    check=_check_s1,
)


# ====================================================================== scenario 2
BACKEND, FRONTEND = "u-backend", "u-frontend"
S2_API = "units/root/_interfaces/i-api/api.json"
S2_AC = [
    criterion("w-start", "`python output/server.py` starts a server on http://localhost:8000",
              "run the serve command and fetch http://localhost:8000/"),
    criterion("w-list", "The page at http://localhost:8000/ lists the stored expenses",
              "open the page; GET /api/expenses returns a JSON list"),
    criterion("w-add", "Adding an expense on the page stores it and shows it in the list",
              "POST /api/expenses then GET it back"),
]
BACKEND_AC = [criterion("b-api", "GET and POST /api/expenses work as the API contract says",
                        "start the server and call both routes")]
FRONTEND_AC = [criterion("f-page", "index.html lists and adds expenses through the API contract",
                         "read the page's script against the contract")]
S2_STRUCTURE = {
    "root_goal": "A localhost expense-splitting web app: a stdlib Python backend and a static frontend",
    "root_acceptance": S2_AC, "split": True,
    "structure": {
        "unit_id": "?", "reason": "Backend and frontend are different specialisms joined by one API contract",
        "driver": "technology", "kept": [a["id"] for a in S2_AC],
        "children": [
            {"key": "backend", "title": "Backend", "goal": "Serve the expenses API and the static page",
             "acceptance": BACKEND_AC, "budget": bundle(1.2, 70, 1000)},
            {"key": "frontend", "title": "Frontend", "goal": "Build index.html against the API contract",
             "acceptance": FRONTEND_AC, "budget": bundle(1.2, 70, 1000)},
        ],
        "interfaces": [{"id": "i-api", "name": "Expenses API contract",
                        "description": "JSON description of GET/POST /api/expenses", "path": "api.json",
                        "provider": "backend", "consumers": ["frontend"]}],
    },
}
S2_FILES = {
    S2_API: json.dumps({"GET /api/expenses": "list", "POST /api/expenses": {"who": "str", "amount": "number"}}),
    "units/root/u-backend/output/server.py": "# stdlib http.server serving /api/expenses and the page\n",
    "units/root/u-frontend/output/index.html": "<h1>Expenses</h1><script>/* fetch('/api/expenses') */</script>\n",
    # integration assembles the app in the root's output/
    "units/root/output/server.py": "# stdlib http.server serving /api/expenses and the page\n",
    "units/root/output/index.html": "<h1>Expenses</h1><script>/* fetch('/api/expenses') */</script>\n",
    "units/root/output/deliverable.json": manifest(
        "A tiny expense-splitting web app on localhost",
        {"name": "Expense splitter", "type": "web_app", "entry_point": "output/server.py",
         "serve_command": "python output/server.py",
         "description": "Open http://localhost:8000 after starting it"}),
}


def _check_s2(s) -> None:
    _ready_and_final(s)
    assert s.root.kind == UnitKind.VIABLE
    kids = s.children[ROOT]
    assert len(kids) == 2 and all(s.units[k].kind == UnitKind.LEAF for k in kids), "depth-1 split into two leaves"
    assert max(_depth(s, u) for u in s.units) == 1
    assert s.interfaces, "the children are joined by an interface"
    iface = next(iter(s.interfaces.values()))
    assert iface.spec.provider in kids and set(iface.spec.consumers) <= set(kids)
    published = [e for e in calls(s, "interface_published") if e.valid]
    assert published, "the provider published the interface"
    assert any(e.unit_id in iface.spec.consumers for e in calls(s, "unit_unblocked"))
    assert ("s3", ROOT, "integrate") in purposes(s)
    assert any(i.type.value == "web_app" and i.serve_command for i in s.manifest.items), \
        "a localhost web app with a serve command"


SCENARIO_2 = Scenario(
    key="s2-webapp",
    title="Small web app, depth-1 split, interfaces, integration, localhost deliverable",
    spec="""The root's S3 splits the goal into two leaves, Backend and Frontend, joined by one interface
(the API contract, provided by Backend and consumed by Frontend). S2 blocks Frontend until the contract is
published; Backend publishes it (valid against its spec) and delivers; Frontend is unblocked and delivers.
Each child's S3* audits its deliverable; the root's S3 integrates once both are Delivered and writes the
manifest with a web_app item and its serve command; the root's S3* passes; children go Accepted then
Final, the root Final, and the project is Ready with a localhost deliverable.""",
    goal=("Build a tiny expense-splitting web app that runs on http://localhost:8000. Build it as exactly two "
          "parts by separate units: (1) a backend: one Python file using only the standard library "
          "(http.server and json, no third-party packages) that serves GET /api/expenses and POST /api/expenses, "
          "stores expenses in a JSON file, and also serves the frontend page at /; (2) a frontend: one static "
          "index.html with plain JavaScript that lists the expenses and has a form to add one (who paid, "
          "amount, what for). The backend publishes the API contract as a JSON file that the frontend builds "
          "against. Acceptance: running `python server.py` starts the app; the page at http://localhost:8000/ "
          "lists expenses and adding one shows it in the list."),
    brief_scope="A two-part localhost web app: a stdlib Python backend and a static frontend.",
    brief_rules=["Split into exactly two children, Backend and Frontend, joined by one interface: the API "
                 "contract JSON, provided by Backend and consumed by Frontend. Don't split any further.",
                 "Standard library only; no package installs.",
                 "The manifest lists one web_app item whose serve_command starts the server on port 8000."],
    budget=BudgetBundle(cost_usd=4.0, turns=250, seconds=3600),
    intake_answers=["Flatmates splitting groceries; plain and simple is fine."],
    script=[
        *_intake("Who will use the app?",
                 identity("Shared expenses into a running list anyone in the flat can add to",
                          "Builds a tiny localhost app for flatmates to record shared expenses."),
                 [("Backend", "API and storage"), ("Frontend", "The page")], ["technology"], S2_STRUCTURE),
        step("s5", ROOT, "child identity", structured=child_policy("Standard library only")),
        step("s5", ROOT, "child identity", structured=child_policy("Plain JavaScript only")),
        step("leaf", BACKEND, "start work", tools=[
            ("publish_interface", {"interface_id": "i-api", "path": S2_API}),
            ("submit_deliverable", {"summary": "API and static serving done",
                                    "paths": ["output/server.py"]}),
        ]),
        step("leaf", FRONTEND, "start work", tools=[("report_progress", {"text": "waiting for the API contract"})]),
        step("leaf", FRONTEND, "inputs available", tools=[
            ("submit_deliverable", {"summary": "Page done", "paths": ["output/index.html"]}),
        ]),
        step("s3*", BACKEND, "audit", structured=audit(BACKEND, True, ["b-api"]), repeat=True),
        step("s3*", FRONTEND, "audit", structured=audit(FRONTEND, True, ["f-page"]), repeat=True),
        step("s3", ROOT, "integrate", structured={"summary": "Backend serves the page and the API",
                                                  "paths": ["output/deliverable.json", "output/server.py",
                                                            "output/index.html"]}, repeat=True),
        step("s3*", ROOT, "audit", structured=audit(ROOT, True, [c["id"] for c in S2_AC] + list(ROOT_CRITERIA)),
             repeat=True),
    ],
    files=S2_FILES,
    check=_check_s2,
)


# ====================================================================== scenario 3
GUIDE, PRACTICE, QUIZ, KEY = "u-guide", "u-practice", "u-quiz", "u-answer-key"
S3_AC = [
    criterion("k-guide", "output/guide.md explains the present tense of regular -ar, -er and -ir verbs",
              "read output/guide.md"),
    criterion("k-deck", "output/practice/flashcards.csv has at least 30 verb,meaning rows", "wc -l on the CSV"),
    criterion("k-quiz", "output/practice/quiz.html is a 10-question quiz that works offline in a browser",
              "open the page"),
    criterion("k-key", "output/practice/answer-key.md gives the answer to each of the 10 quiz questions",
              "compare it with the quiz"),
]
S3_STRUCTURE = {
    "root_goal": "A Spanish verb study kit: a guide and a practice pack", "root_acceptance": S3_AC, "split": True,
    "structure": {
        "unit_id": "?", "reason": "The guide and the practice pack are independent", "driver": "technology",
        "kept": [a["id"] for a in S3_AC],
        "children": [
            {"key": "guide", "title": "Guide", "goal": "Write output/guide.md", "acceptance": [S3_AC[0]],
             "budget": bundle(1.0, 50, 700)},  # at the floor, so it could split
            {"key": "practice", "title": "Practice", "goal": "Make the flashcards, the quiz and its answer key",
             "acceptance": S3_AC[1:], "budget": bundle(1.8, 130, 2000)},
        ],
        "interfaces": [],
    },
}
QUIZ_AC = [S3_AC[2]]
KEY_AC = [S3_AC[3]]
MID_SPLIT = {
    "limit": {"kind": "too_much_work", "evidence": "The deck alone filled a turn; two jobs of that size are left"},
    "reason": "The deck is done; the quiz and its answer key are separate jobs a fresh unit each does better",
    "driver": "technology",
    "keep_completed_work": "output/flashcards.csv is finished and stays as it is",
    "children": [
        {"key": "quiz", "title": "Quiz", "goal": "Write output/quiz.html, a 10-question offline quiz",
         "acceptance": QUIZ_AC, "budget": bundle(0.7, 50, 700)},
        {"key": "answer-key", "title": "Answer key", "goal": "Write output/answer-key.md for the quiz",
         "acceptance": KEY_AC, "budget": bundle(0.5, 40, 500)},
    ],
    "interfaces": [{"id": "i-questions", "name": "Quiz questions", "description": "The 10 questions as JSON",
                    "path": "questions.json", "provider": "quiz", "consumers": ["answer-key"]}],
}
S3_QUESTIONS = "units/root/u-practice/_interfaces/i-questions/questions.json"  # unit folders: <parent>/<unit id>
APPROVE = {"scores": [{"factor": f.value, "score": 4, "note": "fits"} for f in RubricFactor],
           "verdict": "approve", "reason": "A clean, independent split that fits the budget"}
S3_FILES = {
    "units/root/u-guide/output/guide.md": "# Present tense\n...\n",
    "units/root/u-practice/output/flashcards.csv": "verb,meaning\n" + "hablar,to speak\n" * 30,
    "units/root/u-practice/u-quiz/output/quiz.html": "<h1>Quiz</h1>\n",
    "units/root/u-practice/u-answer-key/output/answer-key.md": "# Answers\n",
    "units/root/u-practice/output/quiz.html": "<h1>Quiz</h1>\n",
    "units/root/u-practice/output/answer-key.md": "# Answers\n",
    "units/root/output/guide.md": "# Present tense\n...\n",
    "units/root/output/practice/flashcards.csv": "verb,meaning\n" + "hablar,to speak\n" * 30,
    S3_QUESTIONS: json.dumps([{"n": i, "q": f"question {i}"} for i in range(1, 11)]),
    "units/root/output/practice/quiz.html": "<h1>Quiz</h1>\n",
    "units/root/output/practice/answer-key.md": "# Answers\n",
    "units/root/output/deliverable.json": manifest(
        "A Spanish verb study kit",
        {"name": "Guide", "type": "document", "entry_point": "output/guide.md"},
        {"name": "Quiz", "type": "static_site", "entry_point": "output/practice/quiz.html"},
        {"name": "Flashcards", "type": "data", "entry_point": "output/practice/flashcards.csv"}),
}


def _check_s3(s) -> None:
    _ready_and_final(s)
    proposed = calls(s, "split_proposed")
    assert proposed and proposed[0].mid_work, "a leaf proposed a split after it had started working"
    proposer = proposed[0].unit_id
    assert _depth(s, proposer) == 1 and s.units[proposer].kind == UnitKind.VIABLE
    decided = [e for e in calls(s, "split_decided") if e.unit_id == proposer]
    assert decided and decided[-1].verdict.verdict.value in ("approve", "counter")
    assert decided[-1].decided_by == ROOT, "the proposer's parent judged the split"
    assert max(_depth(s, u) for u in s.units) == 2
    assert s.children.get(proposer), "the proposer now has children"
    joined = [e.unit_id for e in calls(s, "integration_completed")]  # files side by side: Sutra may join them itself
    assert joined.index(proposer) < joined.index(ROOT)


SCENARIO_3 = Scenario(
    key="s3-midsplit",
    title="A goal that forces a mid-work split to depth 2",
    spec="""The root splits into two leaves at depth 1: Guide and Practice. Practice starts working (it writes
the flashcard deck and reports progress), then proposes a split of the rest into Quiz and Answer key, keeping
the deck as completed work. The proposal is mid-work. The root (Practice's parent) runs S4 split analysis and
S3 judges it against the rubric and approves. The engine makes Practice viable with two depth-2 leaves; Practice's
S5 writes their identities; Quiz publishes the questions that Answer key consumes; both deliver and pass their
audits; Practice's S3 integrates and its S3* passes; then the root integrates, its S3* passes, and the project is
Ready.""",
    goal=("Make a small study kit for learning Spanish present-tense verbs, with two parts done by separate units. "
          "(A) Guide: output/guide.md explaining regular -ar, -er and -ir verbs. (B) Practice: three files: "
          "output/practice/flashcards.csv (at least 30 rows of verb,meaning), output/practice/quiz.html (a 10-question "
          "quiz that works offline) and output/practice/answer-key.md (the answers to the quiz). The Practice unit works in two "
          "stages: first it writes the flashcard deck itself and reports progress; then it proposes a split of "
          "the remaining work into two child units, Quiz and Answer key, keeping the finished deck, because those "
          "are separate jobs. The Answer key unit gets the quiz questions through an interface from the Quiz unit."),
    brief_scope="A Spanish verb study kit: a guide plus a practice pack of flashcards, a quiz and an answer key.",
    brief_rules=["The top level splits into exactly two children: Guide and Practice.",
                 "Practice writes the flashcard deck first and reports progress, then uses propose_split "
                 "for two children, Quiz and Answer key, keeping the deck as completed work.",
                 "Quiz publishes the 10 questions as a JSON interface; Answer key consumes it.",
                 "No unit splits beyond that."],
    budget=BudgetBundle(cost_usd=4.0, turns=260, seconds=3600),
    intake_answers=["A beginner learner; keep it friendly."],
    script=[
        *_intake("What level is the learner?",
                 identity("A beginner's need into a guide and practice material",
                          "Makes a small, friendly study kit for Spanish present-tense verbs."),
                 [("Guide", "Explain"), ("Practice", "Exercises")], ["technology"], S3_STRUCTURE),
        step("s5", ROOT, "child identity", structured=child_policy("Friendly tone")),
        step("s5", ROOT, "child identity", structured=child_policy("Friendly tone")),
        step("leaf", GUIDE, "start work", tools=[
            ("submit_deliverable", {"summary": "Guide written", "paths": ["output/guide.md"]})]),
        step("leaf", PRACTICE, "start work", tools=[
            ("report_progress", {"text": "Flashcard deck written (30 rows); splitting the rest"}),
            ("propose_split", MID_SPLIT),
        ]),
        step("s4", ROOT, "split analysis", structured={
            "activities": [{"name": "Quiz", "description": "q"}, {"name": "Answer key", "description": "a"}],
            "drivers": ["technology"], "limits": [LIMIT], "notes": "The key depends on the quiz questions"}),
        step("s3", ROOT, "judge split", structured=APPROVE), weighed(),
        step("s5", PRACTICE, "child identity", structured=child_policy("Keep the finished deck")),
        step("s5", PRACTICE, "child identity", structured=child_policy("Keep the finished deck")),
        step("leaf", QUIZ, "start work", tools=[
            ("publish_interface", {"interface_id": "i-questions", "path": S3_QUESTIONS}),
            ("submit_deliverable", {"summary": "Quiz done", "paths": ["output/quiz.html"]})]),
        step("leaf", KEY, "start work", tools=[("report_progress", {"text": "waiting for the questions"})]),
        step("leaf", KEY, "inputs available", tools=[
            ("submit_deliverable", {"summary": "Answer key done", "paths": ["output/answer-key.md"]})]),
        step("s3*", GUIDE, "audit", structured=audit(GUIDE, True, ["k-guide"]), repeat=True),
        step("s3*", QUIZ, "audit", structured=audit(QUIZ, True, ["k-quiz"]), repeat=True),
        step("s3*", KEY, "audit", structured=audit(KEY, True, ["k-key"]), repeat=True),
        # an interface joins Quiz and Answer key, so their parent looks at how they fit; the root needs no S3 call
        step("s3", PRACTICE, "integrate", structured={"summary": "Deck, quiz and key together",
                                                      "paths": ["output/flashcards.csv", "output/quiz.html",
                                                                "output/answer-key.md"]}, repeat=True),
        step("s3*", PRACTICE, "audit", structured=audit(PRACTICE, True, ["k-deck", "k-quiz", "k-key"]), repeat=True),
        step("s3*", ROOT, "audit", structured=audit(ROOT, True, [c["id"] for c in S3_AC] + list(ROOT_CRITERIA)),
             repeat=True),
    ],
    files=S3_FILES,
    check=_check_s3,
)


# ====================================================================== scenario 4
MENU, ABOUT = "u-menu", "u-about"
S4_AC = [
    criterion("c-menu", "output/menu.html lists at least 6 dishes with prices", "open output/menu.html"),
    criterion("c-about", "output/about.html gives the cafe's story, address and opening hours",
              "open output/about.html"),
    criterion("c-links", "menu.html links to about.html and about.html links to menu.html (relative links)",
              "grep 'href=\"about.html\"' output/menu.html; grep 'href=\"menu.html\"' output/about.html"),
]
S4_STRUCTURE = {
    "root_goal": "A two-page cafe site: menu and about, linked to each other", "root_acceptance": S4_AC,
    "split": True,
    "structure": {
        "unit_id": "?", "reason": "Two independent pages", "driver": "technology",
        "kept": [a["id"] for a in S4_AC],
        "children": [
            {"key": "menu", "title": "Menu page", "goal": "Write output/menu.html", "acceptance": [S4_AC[0]],
             "budget": bundle(1.0, 50, 800)},
            {"key": "about", "title": "About page", "goal": "Write output/about.html", "acceptance": [S4_AC[1]],
             "budget": bundle(1.0, 50, 800)},
        ],
        "interfaces": [],
    },
}
S4_FILES = {
    "units/root/u-menu/output/menu.html": "<h1>Menu</h1><a href=\"about.html\">About</a>\n",
    "units/root/u-about/output/about.html": "<h1>About</h1><a href=\"menu.html\">Menu</a>\n",
    "units/root/output/menu.html": "<h1>Menu</h1><a href=\"about.html\">About</a>\n",
    "units/root/output/about.html": "<h1>About</h1><a href=\"menu.html\">Menu</a>\n",
    "units/root/output/deliverable.json": manifest(
        "A two-page cafe site",
        {"name": "Cafe site", "type": "static_site", "entry_point": "output/menu.html"}),
}
S4_ROOT_IDS = [c["id"] for c in S4_AC] + list(ROOT_CRITERIA)


def _failed_root_audit() -> dict:
    a = audit(ROOT, False, S4_ROOT_IDS, rework_for=[MENU, ABOUT],
              summary="The pages don't link to each other")
    for r in a["results"]:
        r["passed"] = r["criterion_id"] != "c-links"
    return a


def _links_criteria(contract) -> set[str]:
    """The cross-links criteria, by what they say: a real root S3 names criteria itself (real s4: "r2")."""
    out = set()
    for a in contract.acceptance:
        text = f"{a.description} {a.check}".lower()
        if ("link" in text or "href" in text) and ("about.html" in text or "menu.html" in text):
            out.add(a.id)
    return out


def _check_s4(s) -> None:
    _ready_and_final(s)
    audits = [e for e in calls(s, "audit_completed") if e.result.unit_id == ROOT]
    first = audits[0]
    assert first.result.passed is False, "the first audit at the parent rejects the integrated work"
    contract = [e.contract for e in calls(s, "contract_signed") if e.contract.unit_id == ROOT and e.seq < first.seq][-1]
    links = _links_criteria(contract)
    assert links, f"the root contract has a cross-links criterion: {[a.id for a in contract.acceptance]}"
    failed = {r.criterion_id for r in first.result.results if not r.passed}
    assert failed & links, f"rejected for the cross-links criterion {sorted(links)}, got {sorted(failed)}"
    assert audits[-1].result.passed is True
    routed = [e for e in calls(s, "rework_routed") if e.from_unit_id == ROOT and e.seq > first.seq]
    assert routed and {e.to_unit_id for e in routed} <= {MENU, ABOUT}, "rework went down to the page units only"
    p = purposes(s)
    assert len([e for e in calls(s, "integration_completed") if e.unit_id == ROOT]) >= 2
    for e in routed:
        assert ("leaf", e.to_unit_id, "rework") in p


SCENARIO_4 = Scenario(
    key="s4-rejection",
    title="A forced audit rejection at the parent, routed down and fixed",
    spec="""The root splits into two leaves, Menu page and About page, with no interface between them; each
child's contract covers only its own page, so neither links to the other. Both deliver and pass their own audits;
the root integrates; the root's S3* checks the cross-links criterion, which neither child was asked to meet, and
fails the audit, blaming both children. The root's S3 routes rework down to each child; each adds the link and
resubmits; their audits pass again; the root integrates a second time and its S3* passes. Children go Accepted
then Final and the project is Ready.""",
    goal=("Make a two-page static website for a small cafe called Lantern Cafe. Page one, output/menu.html: at "
          "least 6 dishes with prices. Page two, output/about.html: the cafe's story, address and opening hours. "
          "Build the two pages with separate units, one page each, with no shared files and no interface between "
          "them. Acceptance criteria for the whole site: (1) menu.html lists at least 6 dishes with prices; "
          "(2) about.html has the story, address and opening hours; (3) the pages link to each other: menu.html "
          "has a relative link href=\"about.html\" and about.html has a relative link href=\"menu.html\". "
          "Criterion 3 belongs to the whole site only: don't put it in either page's contract. It is checked by "
          "the project-level audit, and missing links are fixed by sending rework back to the page's unit."),
    brief_scope="A two-page static cafe site, one page per unit.",
    brief_rules=["Split into exactly two children, Menu page and About page, with no interfaces.",
                 "Each child's contract covers only its own page; the cross-links criterion is the root's alone.",
                 "Integration doesn't edit the children's pages; a missing link goes back to the page's unit as "
                 "rework.",
                 "Plain HTML and inline CSS; no JavaScript."],
    budget=BudgetBundle(cost_usd=3.0, turns=200, seconds=3000),
    intake_answers=["A cosy neighbourhood cafe; warm, short copy."],
    script=[
        *_intake("What mood should the site have?",
                 identity("A cafe's offer into a small website", "Builds a warm two-page site for Lantern Cafe."),
                 [("Menu", "Dishes"), ("About", "Story")], ["technology"], S4_STRUCTURE),
        step("s5", ROOT, "child identity", structured=child_policy("Warm, short copy")),
        step("s5", ROOT, "child identity", structured=child_policy("Warm, short copy")),
        step("leaf", MENU, "start work", tools=[
            ("submit_deliverable", {"summary": "Menu page", "paths": ["output/menu.html"]})]),
        step("leaf", ABOUT, "start work", tools=[
            ("submit_deliverable", {"summary": "About page", "paths": ["output/about.html"]})]),
        step("s3*", ROOT, "audit", structured=_failed_root_audit()),
        step("s3", ROOT, "route rework", structured={"fix_here": False, "assignments": [
            {"unit_id": MENU, "reason": "Add a relative link to about.html"},
            {"unit_id": ABOUT, "reason": "Add a relative link to menu.html"}]}),
        step("leaf", MENU, "rework", files={"output/menu.html": "<h1>Menu</h1><a href='about.html'>About</a>"}, tools=[
            ("submit_deliverable", {"summary": "Link to about.html added", "paths": ["output/menu.html"]})]),
        step("leaf", ABOUT, "rework", files={"output/about.html": "<h1>About</h1><a href='menu.html'>Menu</a>"}, tools=[
            ("submit_deliverable", {"summary": "Link to menu.html added", "paths": ["output/about.html"]})]),
        step("s3*", MENU, "audit", structured=audit(MENU, True, ["c-menu"]), repeat=True),
        step("s3*", ABOUT, "audit", structured=audit(ABOUT, True, ["c-about"]), repeat=True),
        step("s3*", ROOT, "audit", structured=audit(ROOT, True, S4_ROOT_IDS), repeat=True),
    ],
    files=S4_FILES,
    check=_check_s4,
)


# ====================================================================== scenario 7
S7_QUESTION = "Which sources are you basing the comparison on?"
S7_CHANGE = "Please also add a short Licensing section comparing the three licences, before Sources."


def _leaf_started(s) -> bool:
    return any(e.type == "agent_call_started" and e.purpose == "start work" for e in s.history)


def _check_s7(s) -> None:
    _ready_and_final(s)
    h = s.history
    first_ready = next(e.seq for e in h if e.type == "project_status_changed" and e.status == ProjectStatus.READY)
    kinds = {e.follow_up_id: e.classification.kind.value for e in calls(s, "follow_up_classified")}
    assert sorted(kinds.values()) == ["change_request", "question"], kinds
    answered = calls(s, "question_answered")
    assert answered and answered[0].seq < first_ready, "the question was answered while the project ran"
    queued = calls(s, "change_request_queued")
    assert queued and queued[0].seq < first_ready, "the change was queued while the project ran"
    started = calls(s, "change_request_started")
    assert started and started[0].seq < first_ready, "the change was applied while the project ran"
    assert not [e for e in calls(s, "approval_requested") if e.kind.value == "change_request"]
    assert calls(s, "change_request_completed")[0].seq < first_ready, "Ready waited for the change"
    passed = [e for e in calls(s, "audit_completed") if e.result.passed]
    assert all("change-1" in {r.criterion_id for r in e.result.results} for e in passed), "audited with the change"
    assert all(c.status.value == "completed" for c in s.change_requests.values())


SCENARIO_7 = Scenario(
    key="s7-followups",
    title="A question and a change request while running",
    spec="""A one-unit report (as in scenario 1). While the root leaf is working, the user sends a question and a
change request. S5 classifies the first as a question and answers it at once, while the work goes on; it
classifies the second as a change request, which starts at once: S3 routes it (here to the root itself) and the
contract now includes it. The leaf gets it with its next turn and resubmits; what it submitted before that is not
audited. The project is Ready once, with the change request completed.""",
    goal=SCENARIO_1.goal,
    brief_scope=SCENARIO_1.brief_scope,
    brief_rules=SCENARIO_1.brief_rules,
    budget=BudgetBundle(cost_usd=2.0, turns=110, seconds=1800),
    intake_answers=SCENARIO_1.intake_answers,
    script=[
        *SCENARIO_1.script[:4],
        # a slow first turn, so the follow-ups arrive while the project runs
        step("leaf", ROOT, "start work", delay_ms=400, tools=[
            ("submit_deliverable", {"summary": "Report written", "paths": ["output/report.md"]})]),
        step("s5", ROOT, "classify follow-up", prompt_contains="sources",
             structured={"kind": "question", "reason": "asks about the work"}),
        step("s5", ROOT, "answer question", text="The official documentation of each database."),
        step("s5", ROOT, "classify follow-up", prompt_contains="Licensing",
             structured={"kind": "change_request", "reason": "asks for new content"}),
        step("leaf", ROOT, "change request", tools=[
            ("submit_deliverable", {"summary": "Licensing section added", "paths": ["output/report.md"]})]),
        step("s3*", ROOT, "audit", structured=audit(ROOT, True, [c["id"] for c in S1_AC] + [*ROOT_CRITERIA, "change-1"]),
             repeat=True),
    ],
    files=S1_FILES,
    check=_check_s7,
    follow_ups=[(_leaf_started, S7_QUESTION), (_leaf_started, S7_CHANGE)],
)

SCENARIOS = [SCENARIO_1, SCENARIO_2, SCENARIO_3, SCENARIO_4, SCENARIO_7]
