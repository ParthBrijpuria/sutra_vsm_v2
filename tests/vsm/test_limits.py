"""A worker reports what stops it, its parent's S3 picks a remedy, and the worker hears it. At three levels: a unit with no
parent, one inside it, and one a level further down."""

import pytest

from sutra.core import events as ev
from sutra.core import limits
from sutra.core.documents import AcceptanceCriterion, AuditResult, Contract, CriterionResult, Limit, LimitKind, Remedy
from sutra.core.domain import Role, UnitKind
from sutra.core.settings import Settings
from sutra.vsm.drivers.leaf import LeafDriver
from sutra.vsm.drivers.limits import LimitDecision, LimitDriver
from sutra.vsm.drivers.stall import LeafWatchDriver, waiting_on

from vsm_helpers import BRIEF, FIXED_TS, FakeState, History, ScriptedRunner, budget, make_view, unit

VIABLE = UnitKind.VIABLE
DONE = {"status": "submitted", "note": "done"}


class Org:
    """The worker at `level` has reported; `judge` is the unit whose S3 decides."""

    def __init__(self, level: int = 1, kind: LimitKind = LimitKind.TOO_MUCH_WORK) -> None:
        self.units = [unit("u-root", kind=VIABLE if level else UnitKind.LEAF)]
        for n in range(1, level + 1):
            self.units.append(unit(f"u-{n}", parent=self.units[-1].id, depth=n, kind=VIABLE if n < level else UnitKind.LEAF))
        self.worker, self.judge, self.h = self.units[-1], self.units[max(level - 1, 0)], History()
        for u in self.units:
            self.h.unit(u, kind=u.kind)
            if u.parent_id:
                self.h.add(ev.ChildIdentityWritten, u.id, policy=BRIEF, written_by=u.parent_id)
        self.kind, self.n = kind, 0

    def report(self, kind: LimitKind | None = None) -> ev.LimitReported:
        self.n += 1
        return self.h.add(ev.LimitReported, self.worker.id, report_id=f"lr-{self.n}", done="chapter one", left="nine chapters",
                          tried="shorter notes", limit=Limit(kind=kind or self.kind, evidence="400 sources", threatens=["c1"]))

    def contract(self) -> Contract:
        return Contract(id="k", unit_id=self.worker.id, goal="A long report", budget=budget(2, 100, 1000),
                        acceptance=[AcceptanceCriterion(id="c1", description="works")])

    async def decide(self, event, runner=None, **settings) -> list:
        own = self.judge is self.worker
        view = make_view(self.judge, history=self.h.events, children=[] if own else [self.worker], settings=Settings(**settings),
                         contract=self.contract() if own else None, child_contracts={} if own else {self.worker.id: self.contract()})
        out = await LimitDriver(now=lambda: FIXED_TS).handle(event, view, runner or ScriptedRunner())
        for e in out:
            self.h.events.append(e.model_copy(update={"seq": len(self.h.events) + 1}))
        return out

    async def answered(self, remedy: Remedy, guidance: str = "", runner=None) -> list:
        runner = runner or ScriptedRunner()
        return await self.decide(self.report(), runner.add("judge limit", LimitDecision(
            remedy=remedy, reason="because", guidance=guidance)))

    async def next_turn(self, purpose: str, events=None):
        r = ScriptedRunner().add(purpose, DONE)
        await LeafDriver(now=lambda: FIXED_TS).handle_all(events or [self.h.events[-1]], make_view(
            self.worker, history=self.h.events, contract=self.contract()), r)
        return r.calls


@pytest.mark.parametrize("level, judge", [(0, "u-root"), (1, "u-root"), (2, "u-1")])
async def test_the_parents_s3_decides_at_every_level(level, judge):
    org, r = Org(level), ScriptedRunner()
    assert LimitDriver().target_unit(org.report(), FakeState(org.units)) == judge
    assert waiting_on(org.h.events, org.worker.id, 0) == "reported limit pending"
    [out] = await org.answered(Remedy.GUIDE, "Read the summaries only", r)
    assert (out.unit_id, out.decided_by, out.report_id) == (org.worker.id, judge, "lr-2")
    for said in ("400 sources", "nine chapters", "shorter notes", "A long report", "too_much_work"):
        assert said in r.calls[0].turn.prompt
    assert waiting_on(org.h.events, org.worker.id, 0) == "its next turn is due"
    [call] = await org.next_turn("limit decided")
    assert "Read the summaries only" in call.turn.prompt and call.turn.handles == [org.h.events[-1].seq]


@pytest.mark.parametrize("remedy, said", [
    (Remedy.GO_ON, "Nothing here stops one worker"), (Remedy.BUDGET, "Call request_budget"), (Remedy.SPLIT, "Call propose_split")])
async def test_the_worker_hears_what_to_do_next(remedy, said):
    org = Org()
    await org.answered(remedy)
    [call] = await org.next_turn("limit decided")
    assert said in call.turn.prompt and "400 sources" in call.turn.prompt and "because" in call.turn.prompt


async def test_a_fresh_worker_gets_the_handover():
    org = Org(kind=LimitKind.LOST_THREAD)
    org.h.add(ev.AuditCompleted, "u-1", result=AuditResult(unit_id="u-1", level="unit", passed=False, summary="wrong totals", results=[
        CriterionResult(criterion_id="c1", passed=False, evidence="row 7 is off")]))
    await org.answered(Remedy.FRESH_WORKER, "Keep chapter one, drop the old outline")
    decided = org.h.events[-1]
    notice = org.h.add(ev.S2MessagePosted, "u-root", topic="style", text="Use tabs", delivered_to=["u-1"])
    [call] = await org.next_turn("fresh worker", [notice])  # whatever wakes it first, the handover is in that turn
    for text in ("chapter one", "nine chapters", "shorter notes", "Keep chapter one", "row 7 is off", "A long report", "Use tabs"):
        assert text in call.turn.prompt
    assert call.turn.handles == [decided.seq]
    org.h.add(ev.AgentCallStarted, "u-1", call_id="c", role=Role.LEAF, session_id="s", model="m", purpose="fresh worker",
              handles=call.turn.handles)
    org.h.add(ev.AgentCallFinished, "u-1", call_id="c", role=Role.LEAF, ok=False, cost_usd=0, turns=0, duration_ms=0, error="crash")
    assert limits.untold(org.h.events, "u-1") == decided  # a turn that failed told nothing
    org.h.add(ev.AgentCallStarted, "u-1", call_id="c2", role=Role.LEAF, session_id="s", model="m", purpose="fresh worker",
              handles=call.turn.handles)
    org.h.add(ev.AgentCallFinished, "u-1", call_id="c2", role=Role.LEAF, ok=True, cost_usd=0, turns=1, duration_ms=0)
    assert await org.next_turn("fresh worker", [decided]) == []  # told once


async def test_the_contract_review_is_asked_for_the_criterion_at_risk():
    org = Org(kind=LimitKind.WRONG_REQUIREMENT)
    asked, decided = await org.answered(Remedy.REVIEW_CONTRACT)
    assert isinstance(asked, ev.ContractReviewRequested) and (asked.unit_id, asked.parent_unit_id, asked.criterion_id) == ("u-1", "u-root", "c1")
    assert waiting_on(org.h.events, "u-1", 0) == "contract review pending"
    assert await org.next_turn("limit decided", [decided]) == []  # it hears what the review decides


@pytest.mark.parametrize("level", [0, 2])
async def test_the_user_is_asked_and_the_answer_reaches_the_worker(level):
    org = Org(level, LimitKind.MISSING_INFORMATION)
    asked, _ = await org.answered(Remedy.ASK_USER, "Which year?")
    uid = org.worker.id
    assert isinstance(asked, ev.ApprovalRequested) and asked.unit_id == uid and "Which year?" in asked.detail and asked.title.endswith("needs your answer")
    assert waiting_on(org.h.events, uid, 0) == "approval pending"
    answer = org.h.add(ev.ApprovalResolved, uid, approval_id=asked.approval_id, approved=True, note="2026")
    r = ScriptedRunner().add("human guidance", DONE)
    await LeafWatchDriver(now=lambda: FIXED_TS).handle(answer, make_view(org.worker, history=org.h.events), r)
    assert "2026" in r.calls[0].turn.prompt


@pytest.mark.parametrize("kind, wrong, said", [
    (LimitKind.REPEATED_FAILURE, LimitDecision(remedy=Remedy.SPLIT, reason="r"), "a split doesn't solve repeated_failure"),
    (LimitKind.LOST_THREAD, LimitDecision(remedy=Remedy.FRESH_WORKER, reason="r"), "fresh_worker needs guidance"),
    (LimitKind.LOST_THREAD, LimitDecision(remedy=Remedy.GUIDE, reason="r"), "guide needs guidance")])
async def test_a_remedy_that_cannot_work_is_sent_back(kind, wrong, said):
    org = Org(kind=kind)
    r = ScriptedRunner().add("judge limit", wrong).add("judge limit (repair)", LimitDecision(remedy=Remedy.GO_ON, reason="r"))
    [out] = await org.decide(org.report(), r)
    assert said in r.calls[1].turn.prompt and out.remedy == Remedy.GO_ON


async def test_no_split_below_the_safety_limit_on_depth():
    org = Org(level=2)
    r = ScriptedRunner().add("judge limit", LimitDecision(remedy=Remedy.SPLIT, reason="r")) \
        .add("judge limit (repair)", LimitDecision(remedy=Remedy.GO_ON, reason="r"))
    await org.decide(org.report(), r, max_depth=2)
    assert "safety limit on depth" in r.calls[1].turn.prompt


# ------------------------------------------------------------------ when it stops
async def test_the_same_report_with_nothing_new_is_answered_by_code():
    org = Org()
    await org.answered(Remedy.GO_ON)
    [again] = await org.decide(org.report())  # no agent call: the runner has no answer
    assert again.remedy == Remedy.GO_ON and again.decided_by == "sutra" and "Nothing is new" in again.reason
    [other] = await org.decide(org.report(LimitKind.TOO_SLOW), ScriptedRunner().add("judge limit", LimitDecision(
        remedy=Remedy.GO_ON, reason="r")))
    assert other.decided_by == "u-root"


@pytest.mark.parametrize("new", ["audit", "submission", "contract"])
async def test_something_new_makes_it_a_new_question(new):
    org = Org()
    await org.answered(Remedy.GO_ON)
    match new:
        case "audit":
            org.h.add(ev.AuditCompleted, "u-1", result=AuditResult(unit_id="u-1", level="unit", passed=False, results=[], summary="s"))
        case "submission":
            org.h.add(ev.DeliverableSubmitted, "u-1", summary="s", paths=[])
        case _:
            org.h.add(ev.ContractSigned, "u-1", contract=org.contract())
    [out] = await org.answered(Remedy.GUIDE, "g")
    assert out.decided_by == "u-root"


async def test_after_enough_reports_the_user_is_asked():
    org = Org()
    for _ in range(2):
        await org.answered(Remedy.GUIDE, "g")
    asked, decided = await org.decide(org.report(), limit_reports=2)
    assert decided.remedy == Remedy.ASK_USER and decided.decided_by == "sutra" and isinstance(asked, ev.ApprovalRequested)


async def test_a_report_that_was_closed_is_left_alone():
    org = Org()
    report = org.report()
    org.h.add(ev.LimitDecided, "u-1", report_id=report.report_id, remedy=Remedy.GO_ON, reason=limits.STOPPED, decided_by="sutra")
    assert await org.decide(report) == []
    assert limits.untold(org.h.events, "u-1") is None and not limits.repeats(org.h.events, org.report())


# ------------------------------------------------------------------ the facts
def test_the_facts_come_from_the_log():
    org = Org()
    h = org.h

    def turn(tokens):
        h.add(ev.AgentCallFinished, "u-1", call_id="c", role=Role.LEAF, ok=True, cost_usd=0, turns=5, duration_ms=0,
              context_tokens=tokens, context_window=200_000)

    def audit(*failed):
        h.add(ev.AuditCompleted, "u-1", result=AuditResult(unit_id="u-1", level="unit", passed=not failed, summary="s", results=[
            CriterionResult(criterion_id=c, passed=c not in failed, evidence="e") for c in ("a", "b", "c")]))
    turn(90_000), turn(60_000), audit("a", "b"), audit("b", "c")
    f = limits.facts(h.events, "u-1", LimitKind.LOST_THREAD, 3)
    assert (f.context_used, f.context_window, f.turns, f.failed_checks, f.same_failure, f.files) == (90_000, 200_000, 10, 2, ["b"], 3)
    h.add(ev.LimitDecided, "u-1", report_id="x", remedy=Remedy.FRESH_WORKER, reason="r", decided_by="u-root")
    turn(20_000), audit()
    f = limits.facts(h.events, "u-1", LimitKind.LOST_THREAD, 3)
    assert (f.context_used, f.failed_checks, f.same_failure) == (20_000, 0, [])  # another memory


# ------------------------------------------------------------------ the turn that reported
async def test_a_turn_that_reported_and_says_blocked_asks_for_nothing_else():
    org = Org()
    start = next(e for e in org.h.events if isinstance(e, ev.ChildIdentityWritten))
    before = make_view(org.worker, history=list(org.h.events))
    org.h.add(ev.AgentCallStarted, "u-1", call_id="c", role=Role.LEAF, session_id="s", model="m", purpose="start work")
    org.report()
    r = ScriptedRunner().add("start work", {"status": "blocked", "note": "too many sources"})
    r.view = lambda: make_view(org.worker, history=org.h.events)
    [marker] = await LeafDriver(now=lambda: FIXED_TS).handle_all([start], before, r)
    assert isinstance(marker, ev.ProgressReported)
