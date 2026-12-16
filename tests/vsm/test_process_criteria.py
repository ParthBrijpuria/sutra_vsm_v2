"""Real s3 run 2: "Out of budget: Root (no turns left)" with $3 of $4 unspent.

Root S3 gave Practice the criterion P3, "propose_split is called once, with exactly two children...". The split had
happened, but S3* can't see Sutra's records, so it failed P3 five times as "could not verify". Two contract reviews
answered "guide" ("make the files match"), which no file can do. Then the root ran out of turns.

1. Criteria about Sutra actions are rejected where criteria are written (a repair turn), and S3*'s prompt gets
   Sutra's facts about the unit from the event log.
2. When the auditor couldn't see the evidence, or the criterion is a Sutra action, the first review revises or
   waives it. Guidance after the advice goes to a human, never back to the unit.
3. Turns: S4's advice isn't asked again for the same failures, route_rework is a one-off session, and the
   first structure hears when the children's budgets leave the root too few turns of its own.
"""

from sutra.core import events as ev
from sutra.core.documents import (
    AcceptanceCriterion, Activity, AuditResult, Contract, CriterionResult, FactorScore, InterfaceSpec, ProposedChild,
    RubricFactor, RubricVerdict, S4Analysis, SplitProposal,
)
from sutra.core.domain import ProjectStatus, Role, UnitKind
from sutra.core.protocols import AgentResult
from sutra.vsm.decisions import CriterionReview, FirstStructure
from sutra.vsm.drivers.audit import UNCHANGED, AuditDriver
from sutra.vsm.drivers.control import ADVICE, earlier_advice
from sutra.vsm.drivers.intake import S3IntakeDriver
from sutra.vsm.drivers.review import ContractReviewDriver, unverifiable
from sutra.vsm.facts import NONE, sutra_facts
from sutra.vsm.rubric import own_share_problems, process_criteria
from sutra.vsm.structured import answer_of, salvage_leaked

from vsm_helpers import FIXED_TS, History, ScriptedRunner, budget, make_view, unit

ROOT = unit("u-root", title="Root", kind=UnitKind.VIABLE)
PRACTICE = unit("u-practice", parent="u-root", depth=1, title="Practice", kind=UnitKind.VIABLE)
QUIZ = unit("u-quiz", parent="u-practice", depth=2, title="Quiz")
KEY = unit("u-key", parent="u-practice", depth=2, title="Answer key")


def d(cls):
    return cls(now=lambda: FIXED_TS)


def c(cid, text, check=""):
    return AcceptanceCriterion(id=cid, description=text, check=check)


P2 = c("P2", "Progress report written to this unit's folder (progress.md) after the deck is complete and before "
       "propose_split. It states that the deck is done and gives the row count.", "Read progress.md")
P3 = c("P3", "propose_split is called once, with exactly two children, Quiz and Answer key. The deck is kept as "
       "completed work. The split is justified in the proposal.", "Read the split proposal")


def practice_contract(acceptance=(P2, P3)):
    return Contract(id="k-u-practice", unit_id="u-practice", goal="the practice pack", acceptance=list(acceptance),
                    budget=budget(2, 140, 1000))


def child(key, title, ac, turns=60):
    return ProposedChild(key=key, title=title, goal=title, acceptance=ac, budget=budget(1, turns, 600))


# ------------------------------------------------------------------ 1a. process criteria are rejected up front
def test_process_criteria_flags_sutra_actions_not_file_outcomes():
    flagged = process_criteria("practice", [
        P3,
        c("x1", "The unit reports progress once the deck is done"),
        c("x2", "Quiz publishes the questions via publish_interface"),
        c("x3", "The parent's approval of the split is recorded"),
        P2,  # a file written before the split: an outcome
        c("ok1", "flashcards.csv still has its 30 rows after the split", "python -c ..."),
        c("ok2", "The deck's progress report in progress.md gives the row count"),
    ])
    assert [p.split()[2] for p in flagged] == ["'P3'", "'x1'", "'x2'", "'x3'"]
    assert "'propose_split is called'" in flagged[0] and "never Sutra's records" in flagged[0]


async def test_first_structure_with_a_process_criterion_gets_a_repair_turn():
    def fs(practice_ac):
        kids = [child("guide", "Guide", [c("g1", "guide.md explains -ar verbs")]),
                child("practice", "Practice", practice_ac)]
        return FirstStructure(root_goal="kit", root_acceptance=[c("R1", "output/guide.md exists")], split=True,
                              structure=SplitProposal(unit_id="?", reason="r", driver="technology", children=kids))

    good = [P2, c("P3", "output/practice/flashcards.csv still has its rows after the split", "wc -l")]
    r = ScriptedRunner().add("first structure", fs([P2, P3])).add("first structure (repair)", fs(good))
    view = make_view(unit("u-root", title="Root"), status=ProjectStatus.INTAKE)
    (out,) = await d(S3IntakeDriver).handle(ev.AnalysisRecorded(ts=FIXED_TS, project_id="p1", unit_id="u-root",
                                                                analysis={"activities": [], "drivers": []}), view, r)
    assert r.purposes() == ["first structure", "first structure (repair)"]
    assert "'practice' criterion 'P3' checks a Sutra action" in r.calls[1].turn.prompt
    assert [a.id for a in out.structure.children[1].acceptance] == ["P2", "P3"]
    assert "propose_split" not in out.structure.children[1].acceptance[1].description


# ------------------------------------------------------------------ 1b. Sutra's facts for the auditor
def practice_history() -> History:
    h = History()
    h.unit(ROOT, kind=UnitKind.VIABLE)
    h.unit(PRACTICE)
    h.add(ev.ContractSigned, "u-practice", contract=practice_contract())
    h.add(ev.ProgressReported, "u-practice", text="Deck complete: 58 rows")
    h.add(ev.ProgressReported, "u-practice", text="Leaf's report: [split_proposed] done")  # Sutra's marker: not listed
    proposal = SplitProposal(unit_id="u-practice", reason="quiz and key are separate jobs", driver="technology",
                             keep_completed_work="flashcards.csv, 58 rows",
                             children=[child("quiz", "Quiz", [c("q1", "x")]), child("key", "Answer key", [c("a1", "y")])])
    h.add(ev.SplitProposed, "u-practice", proposal=proposal, mid_work=True)
    h.add(ev.SplitDecided, "u-practice", decided_by="u-root", verdict=RubricVerdict(
        scores=[FactorScore(factor=f, score=4, note="n") for f in RubricFactor], verdict="approve", reason="ok"))
    h.unit(QUIZ)
    h.unit(KEY)
    h.add(ev.InterfaceRegistered, "u-practice", interface=InterfaceSpec(
        id="questions-json", name="Questions", description="d", path="units/root/u-practice/_interfaces/q/q.json",
        provider="u-quiz", consumers=["u-key"]))
    return h


def test_sutra_facts_list_the_split_children_interfaces_and_progress():
    facts = sutra_facts(practice_history().events, "u-practice")
    assert "propose_split call 1 of 1" in facts and "2 children (Quiz, Answer key)" in facts
    assert "kept as completed work: flashcards.csv, 58 rows" in facts and "mid-work" in facts
    assert "the split was judged by Root" in facts and "approve" in facts
    assert "child units created: Quiz [u-quiz], Answer key [u-key]" in facts
    assert "interface 'questions-json' registered" in facts and "provider Quiz" in facts
    assert "report_progress" in facts and "Deck complete: 58 rows" in facts and "Leaf's report" not in facts
    assert sutra_facts(practice_history().events, "u-key") == NONE  # a consumer, with no actions of its own


async def test_the_audit_prompt_carries_sutras_facts(tmp_path):
    h = practice_history()
    (tmp_path / "units/root/u-practice/output").mkdir(parents=True)
    (tmp_path / "units/root/u-practice/output/deck.csv").write_text("verb,meaning\n")
    sub = h.add(ev.DeliverableSubmitted, "u-practice", summary="pack", paths=["output/deck.csv"])
    ok = AuditResult(unit_id="u-practice", level="unit", passed=True, summary="ok",
                     results=[CriterionResult(criterion_id=i, passed=True, evidence="e") for i in ("P2", "P3")])
    r = ScriptedRunner().add("audit", ok)
    await d(AuditDriver).handle(sub, make_view(PRACTICE, contract=practice_contract(), history=h.events,
                                               workspace=str(tmp_path)), r)
    prompt = r.calls[0].turn.prompt
    assert "What Sutra recorded about this unit's actions" in prompt and "propose_split call 1 of 1" in prompt
    assert "never fail it as \"could not verify\"" in r.calls[0].system


# ------------------------------------------------------------------ 2. the first review revises what can't be seen
def blind_audit(evidence="Could not verify. The propose_split record is not in the unit folder, and .sutra/ is "
                         "off-limits."):
    return AuditResult(unit_id="u-practice", level="unit", passed=False, summary="P3 failed",
                       results=[CriterionResult(criterion_id="P2", passed=True, evidence="read progress.md"),
                                CriterionResult(criterion_id="P3", passed=False, evidence=evidence)])


def test_unverifiable_reads_the_auditors_evidence():
    assert unverifiable(blind_audit(), "P3") == ["P3"]
    assert unverifiable(blind_audit("A relayed claim is not evidence that propose_split was called"), "P3") == ["P3"]
    assert unverifiable(blind_audit("the CSV has 12 rows, not 30"), "P3") == []
    assert unverifiable(blind_audit(), "P2") == [] and unverifiable(None) == []


def review_setup(acceptance=(P2, P3), evidence=None):
    h = practice_history()
    h.add(ev.DeliverableSubmitted, "u-practice", summary="pack", paths=["output/deck.csv"])
    h.add(ev.AuditCompleted, "u-practice", result=blind_audit(*([evidence] if evidence else [])))
    req = h.add(ev.ContractReviewRequested, "u-practice", parent_unit_id="u-root", criterion_id="P3",
                trigger="repeated_failure", reason="failed P3 twice")
    view = make_view(ROOT, contract=Contract(id="k-u-root", unit_id="u-root", goal="kit", acceptance=[c("R1", "x")],
                                             budget=budget()),
                     history=h.events, children=[PRACTICE], child_contracts={"u-practice": practice_contract(acceptance)})
    return req, view


GUIDE = CriterionReview(decision="guide", criterion_id="P3", guidance="Make split-proposal.md say the split was "
                        "submitted", reason="the criterion is right")
REVISE = CriterionReview(decision="revise", criterion_id="P3",
                         revised_criterion=c("P3", "flashcards.csv keeps its 58 rows after the split", "wc -l"),
                         reason="the auditor can't see Sutra's records; Sutra recorded the split")


async def test_a_criterion_the_auditor_cant_see_is_revised_on_the_first_review():
    req, view = review_setup()
    r = ScriptedRunner().add("contract review", GUIDE).add("contract review (repair)", REVISE)
    out = await d(ContractReviewDriver).handle(req, view, r)
    assert r.purposes() == ["contract review", "contract review (repair)"]
    assert "propose_split call 1 of 1" in r.calls[0].turn.prompt  # the parent sees Sutra's facts
    assert "revise it now, on this first review" in r.calls[0].turn.prompt
    assert "P3 can't be verified by the auditor" in r.calls[1].turn.prompt and "Answer revise" in r.calls[1].turn.prompt
    assert out[0].decision == "revise" and isinstance(out[1], ev.ContractSigned)
    assert [a.description for a in out[1].contract.acceptance if a.id == "P3"] == [
        "flashcards.csv keeps its 58 rows after the split"]
    assert isinstance(out[-1], ev.DeliverableSubmitted)  # audited again under the new contract


async def test_guidance_kept_after_the_advice_goes_to_a_human_not_the_unit():
    # the evidence doesn't say "could not verify", but the criterion itself is a Sutra action
    req, view = review_setup(evidence="propose_split was never called; a draft file is not the tool call")
    r = ScriptedRunner().add("contract review", GUIDE).add("contract review (repair)", GUIDE)
    out = await d(ContractReviewDriver).handle(req, view, r)
    assert r.purposes() == ["contract review", "contract review (repair)"]
    assert out[0].decision == "escalate" and isinstance(out[1], ev.ApprovalRequested)
    assert "P3 can't be verified" in out[1].detail and not any(isinstance(e, ev.ReworkRouted) for e in out)


async def test_a_revised_criterion_may_not_be_a_sutra_action_either():
    req, view = review_setup()
    again = REVISE.model_copy(update={"revised_criterion": c("P3", "propose_split was called once, as Sutra's "
                                                                   "records show")})
    r = ScriptedRunner().add("contract review", again).add("contract review (repair)", REVISE)
    out = await d(ContractReviewDriver).handle(req, view, r)
    assert "checks a Sutra action" in r.calls[1].turn.prompt and out[0].decision == "revise"


async def test_guidance_for_a_criterion_the_auditor_can_see_still_works():
    ok = c("P3", "flashcards.csv has 30 rows", "wc -l")
    req, view = review_setup(acceptance=(P2, ok), evidence="the CSV has 12 rows, not 30")
    out = await d(ContractReviewDriver).handle(req, view, ScriptedRunner().add("contract review", GUIDE))
    assert out[0].decision == "guide" and isinstance(out[1], ev.ReworkRouted)


def test_fields_leaked_into_a_string_as_tool_markup_are_salvaged():
    leaked = {"decision": "revise", "criterion_id": "P3",
              "reason": "P3 can't be checked inside the unit.</reason>\n<parameter name=\"revised_criterion\">"
                        "{\"id\": \"P3\", \"description\": \"split-proposal.md has the payload\", \"check\": \"read it\"}"}
    fixed = salvage_leaked(leaked)
    assert fixed["reason"] == "P3 can't be checked inside the unit."
    assert fixed["revised_criterion"]["description"] == "split-proposal.md has the payload"
    assert CriterionReview.model_validate(fixed).revised_criterion.id == "P3"
    assert answer_of(AgentResult(ok=True, structured=leaked, session_id="s"))["revised_criterion"]["id"] == "P3"
    # an answer that has the field keeps it; clean answers are untouched
    both = {**leaked, "revised_criterion": {"id": "P3", "description": "own", "check": ""}}
    assert salvage_leaked(both)["revised_criterion"]["description"] == "own"
    assert salvage_leaked({"reason": "plain"}) == {"reason": "plain"}


# ------------------------------------------------------------------ 3. turns
def test_s4_advice_is_reused_until_a_fresh_audit():
    h = practice_history()
    h.add(ev.AuditCompleted, "u-practice", result=blind_audit())
    assert earlier_advice(h.events, "u-practice") is None
    h.add(ev.AgentCallStarted, "u-practice", call_id="c1", role=Role.S4, session_id="s", model="m", purpose=ADVICE)
    h.add(ev.AnalysisRecorded, "u-practice", analysis=S4Analysis(activities=[Activity(name="a", description="d")],
                                                                 drivers=["time"], notes="P3 is the problem"))
    assert earlier_advice(h.events, "u-practice") == "P3 is the problem"
    reused = blind_audit().model_copy(update={"summary": UNCHANGED + "P3 failed"})
    h.add(ev.AuditCompleted, "u-practice", result=reused)
    assert earlier_advice(h.events, "u-practice") == "P3 is the problem"  # the same failures
    h.add(ev.AuditCompleted, "u-practice", result=blind_audit())
    assert earlier_advice(h.events, "u-practice") is None  # a fresh failure: ask S4 again


def test_children_must_leave_the_splitting_unit_turns_of_its_own():
    available = budget(3.4, 221, 3000)
    run2 = SplitProposal(unit_id="u-root", reason="r", driver="technology",
                         children=[child("guide", "Guide", [c("g", "x")], turns=60),
                                   child("practice", "Practice", [c("p", "y")], turns=140)])
    (turns,) = own_share_problems(run2, available)
    assert "leave this unit 21 turns" in turns and "at least 33" in turns
    roomy = run2.model_copy(update={"children": [child("guide", "Guide", [c("g", "x")], turns=50),
                                                 child("practice", "Practice", [c("p", "y")], turns=120)]})
    assert own_share_problems(roomy, available) == []
