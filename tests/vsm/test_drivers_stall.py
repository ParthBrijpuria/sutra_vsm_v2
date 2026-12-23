"""No leaf turn ends in silence: LeafWatchDriver (continue turns, then an escalation) and the
leaf's own "blocked" report."""

import pytest

from sutra.core import events as ev
from sutra.core.documents import Contract
from sutra.core.domain import ProjectStatus, Role, UnitKind
from sutra.core.events import ApprovalKind
from sutra.core.protocols import AgentResult
from sutra.vsm.drivers.leaf import LeafDriver
from sutra.vsm.drivers.review import MAX_REVIEWS
from sutra.vsm.drivers.stall import LEAF_CONTINUES, STUCK_PREFIX, LeafWatchDriver

from vsm_helpers import FIXED_TS, ROOT_POLICY, History, ScriptedRunner, budget, make_view, unit

ROOT = unit("u-root", title="Root", kind=UnitKind.VIABLE)
FE = unit("u-fe", parent="u-root", depth=1, title="Frontend")
MORE = {"status": "needs_more_turns", "note": "the CSV export is left"}


def d(cls):
    return cls(now=lambda: FIXED_TS)


def started() -> History:
    h = History()
    h.unit(ROOT, kind=UnitKind.VIABLE)
    h.unit(FE, goal="React UI")
    h.add(ev.ChildIdentityWritten, "u-fe", policy=ROOT_POLICY, written_by="u-root")
    return h


def leaf_call(h: History, purpose="start work", words="[no report] done") -> ev.ProgressReported:
    """A leaf turn as the log shows it: the call, then the turn-ended marker its job writes."""
    h.add(ev.AgentCallStarted, "u-fe", call_id=f"c{len(h.events)}", role=Role.LEAF, session_id="s", model="m",
          purpose=purpose)
    h.add(ev.AgentCallFinished, "u-fe", call_id=f"c{len(h.events)}", role=Role.LEAF, ok=True, cost_usd=0.01,
          turns=1, duration_ms=10)
    return h.add(ev.ProgressReported, "u-fe", text=f"Worker's report: {words}")


def view(h: History, u=FE, **kw):
    contract = Contract(id="k-u-fe", unit_id="u-fe", goal="React UI", acceptance=[], budget=budget(2, 100, 1000))
    return make_view(u, contract=contract, history=h.events, **kw)


async def test_a_silent_turn_gets_a_continue_turn_that_says_what_is_missing():
    h = started()
    h.add(ev.ReworkRouted, "u-root", from_unit_id="u-root", to_unit_id="u-fe",
          reason="items.0.type: Input should be 'document' (got \"pdf\")")
    done = leaf_call(h, "rework")
    r = ScriptedRunner().add("continue work", "I could not work out the fields")  # silent again: no outcome
    out = await d(LeafWatchDriver).handle(done, view(h), r)
    assert [e.text for e in out] == ["Worker's report: [no report] I could not work out the fields"]
    assert r.purposes() == ["continue work"]
    prompt = r.calls[0].turn.prompt
    assert "haven't called submit_deliverable since your deliverable was sent back for rework" in prompt
    assert "(got \"pdf\")" in prompt and f"Tries left before a human is asked: {LEAF_CONTINUES - 1}" in prompt
    assert r.calls[0].turn.json_schema is not None


async def test_needs_more_turns_keeps_the_leafs_words_for_the_next_continue():
    h = started()
    done = leaf_call(h)
    r = ScriptedRunner().add("continue work", MORE)
    (marker,) = await d(LeafWatchDriver).handle(done, view(h), r)
    assert marker.text == "Worker's report: [needs_more_turns] the CSV export is left"
    h.add(ev.AgentCallStarted, "u-fe", call_id="cx", role=Role.LEAF, session_id="s", model="m",
          purpose="continue work")
    again = h.add(ev.ProgressReported, "u-fe", text=marker.text)
    r2 = ScriptedRunner().add("continue work", MORE)
    await d(LeafWatchDriver).handle(again, view(h), r2)
    assert "What you last said: the CSV export is left" in r2.calls[0].turn.prompt


async def test_after_the_continue_limit_the_parent_reviews_then_a_human_is_asked_with_the_leafs_words():
    h = started()
    for _ in range(LEAF_CONTINUES):
        done = leaf_call(h, "continue work", words="[needs_more_turns] I can't find the manifest schema")
    r = ScriptedRunner()
    (req,) = await d(LeafWatchDriver).handle(done, view(h), r)
    assert r.calls == []
    assert isinstance(req, ev.ContractReviewRequested) and req.unit_id == "u-fe" and req.parent_unit_id == "u-root"
    assert req.trigger == "continues_exhausted" and "I can't find the manifest schema" in req.reason
    # once the parent has reviewed it MAX_REVIEWS times, a human is asked with the leaf's own words
    for i in range(MAX_REVIEWS):
        h.add(ev.ContractReviewed, "u-fe", parent_unit_id="u-root", request_seq=1, decision="guide", notes=f"try {i}")
    (ask,) = await d(LeafWatchDriver).handle(done, view(h), r)
    assert isinstance(ask, ev.ApprovalRequested) and ask.kind == ApprovalKind.ESCALATION
    assert ask.approval_id.startswith(f"{STUCK_PREFIX}u-fe-") and ask.unit_id == "u-fe"
    assert "I can't find the manifest schema" in ask.detail and "Frontend" in ask.title
    assert ask.options == ["continue with my note", "stop this unit"]


async def test_a_blocked_leaf_goes_to_its_parent_and_the_root_leaf_to_a_human():
    h = started()
    r = ScriptedRunner().add("start work", {"status": "blocked", "note": "I need the API key for the maps service"})
    out = await d(LeafDriver).handle(h.events[-1], view(h), r)
    assert [type(e) for e in out] == [ev.ContractReviewRequested, ev.ProgressReported]
    assert out[0].trigger == "leaf_blocked" and "API key" in out[0].reason
    assert out[1].text.startswith("Worker's report: [blocked]")
    # the watcher then sees the pending review and leaves the leaf alone
    h.events += [e.model_copy(update={"seq": len(h.events) + 1 + i}) for i, e in enumerate(out)]
    assert await d(LeafWatchDriver).handle(h.events[-1], view(h), ScriptedRunner()) == []

    # the root has no parent: a human is asked at once
    root = unit("u-root", title="Root")
    hr = History()
    hr.unit(root)
    r = ScriptedRunner().add("start work", {"status": "blocked", "note": "I need the API key for the maps service"})
    out = await d(LeafDriver).handle(hr.events[-1], make_view(root, history=hr.events), r)
    assert [type(e) for e in out] == [ev.ApprovalRequested, ev.ProgressReported]
    assert "API key" in out[0].detail
    hr.events += [e.model_copy(update={"seq": len(hr.events) + 1 + i}) for i, e in enumerate(out)]
    assert await d(LeafWatchDriver).handle(hr.events[-1], make_view(root, history=hr.events), ScriptedRunner()) == []
    # nobody above it holds the result, so the user can also take the files as they are; no worker runs then
    assert out[0].options == ["continue with my note", "deliver what exists", "stop this unit"]
    assert "marked unfinished" in out[0].detail
    take = hr.add(ev.ApprovalResolved, None, approval_id=out[0].approval_id, approved=True, choice="deliver what exists")
    assert await d(LeafWatchDriver).handle(take, make_view(root, history=hr.events), ScriptedRunner()) == []


async def test_continue_with_an_empty_note_goes_to_the_parent_not_a_rerun():
    h = started()
    h.add(ev.ApprovalRequested, "u-fe", approval_id=f"{STUCK_PREFIX}u-fe-9", kind=ApprovalKind.ESCALATION,
          title="Frontend is stuck", detail="d", options=["continue with my note", "stop this unit"])
    yes = h.add(ev.ApprovalResolved, None, approval_id=f"{STUCK_PREFIX}u-fe-9", approved=True,
                choice="continue with my note", note="  ")
    r = ScriptedRunner()  # no leaf turn
    (req,) = await d(LeafWatchDriver).handle(yes, view(h), r)
    assert r.calls == [] and req.trigger == "empty_note" and "without a note" in req.reason


async def test_nothing_to_do_when_it_submitted_or_waits_on_something():
    for wait in ("submitted", "split", "blocked", "approval"):
        h = started()
        if wait == "submitted":  # missing outcome counts as done only because a submission happened
            h.add(ev.DeliverableSubmitted, "u-fe", summary="UI", paths=["index.html"])
        elif wait == "split":
            kid = {"title": "A", "goal": "g", "acceptance": [{"id": "c", "description": "d"}],
                   "budget": {"cost_usd": 0.1, "turns": 5, "seconds": 60}}
            h.add(ev.SplitProposed, "u-fe", proposal={"unit_id": "u-fe", "reason": "r", "driver": "technology",
                                                       "children": [{**kid, "key": "a"}, {**kid, "key": "b",
                                                                                          "title": "B"}]},
                  mid_work=True)
        elif wait == "blocked":
            h.add(ev.UnitBlocked, "u-fe", waiting_for=["i-api"])
        else:
            h.add(ev.ApprovalRequested, "u-fe", approval_id="ap-1", kind=ApprovalKind.PERMISSION, title="t",
                  detail="d")
        r = ScriptedRunner()
        assert await d(LeafWatchDriver).handle(leaf_call(h), view(h), r) == [], wait
        assert r.calls == [], wait


async def test_a_low_budget_card_is_nothing_to_wait_for():
    h = started()
    h.add(ev.ApprovalRequested, "u-fe", approval_id="ap-s1", kind=ApprovalKind.SIGNAL, title="t", detail="d")
    r = ScriptedRunner().add("continue work", MORE)  # its answer wakes nobody, so the unit goes on by itself
    await d(LeafWatchDriver).handle(leaf_call(h), view(h), r)
    assert r.purposes() == ["continue work"]


@pytest.mark.parametrize("answer", ["budget", "human"])
async def test_an_answer_that_came_during_the_turn_starts_the_next_one_itself(answer):
    h = started()
    h.add(ev.AgentCallStarted, "u-fe", call_id="c", role=Role.LEAF, session_id="s", model="m", purpose="start work")
    if answer == "budget":
        h.add(ev.BudgetRequested, "u-fe", request_id="br", amount=budget(1, 10, 0), reason="r")
        h.add(ev.BudgetRequestDecided, "u-fe", request_id="br", granted=None, reason="no", decided_by="u-root")
    else:
        h.add(ev.ApprovalRequested, "u-fe", approval_id=f"{STUCK_PREFIX}u-fe-9", kind=ApprovalKind.ESCALATION, title="t", detail="d")
        h.add(ev.ApprovalResolved, None, approval_id=f"{STUCK_PREFIX}u-fe-9", approved=True, note="Use the example")
    ended = h.add(ev.ProgressReported, "u-fe", text="Worker's report: [needs_more_turns] asked")
    assert await d(LeafWatchDriver).handle(ended, view(h), ScriptedRunner()) == []  # the answer's turn is on its way
    r = ScriptedRunner().add("continue work", MORE)
    await d(LeafWatchDriver).handle(leaf_call(h, "budget decided"), view(h), r)
    assert r.purposes() == ["continue work"]


async def test_only_turn_markers_wake_it_and_non_leaves_are_ignored():
    h = started()
    plain = h.add(ev.ProgressReported, "u-fe", text="Halfway there")  # the leaf's own report_progress
    assert d(LeafWatchDriver).target_unit(plain, None) is None
    ok = leaf_call(h)
    assert d(LeafWatchDriver).target_unit(ok, None) == "u-fe"
    viable = FE.model_copy(update={"kind": UnitKind.VIABLE})
    assert await d(LeafWatchDriver).handle(ok, view(h, u=viable), ScriptedRunner()) == []
    assert await d(LeafWatchDriver).handle(ok, view(h, status=ProjectStatus.READY), ScriptedRunner()) == []


async def test_the_humans_note_comes_back_as_guidance_and_resets_the_count():
    h = started()
    for _ in range(LEAF_CONTINUES):
        leaf_call(h, "continue work")
    h.add(ev.ApprovalRequested, "u-fe", approval_id=f"{STUCK_PREFIX}u-fe-9", kind=ApprovalKind.ESCALATION,
          title="Frontend is stuck", detail="d", options=["continue with my note", "stop this unit"])
    yes = h.add(ev.ApprovalResolved, None, approval_id=f"{STUCK_PREFIX}u-fe-9", approved=True,
                choice="continue with my note", note="Use type 'document'")
    r = ScriptedRunner().add("human guidance", AgentResult(ok=True, session_id="s", text="ok"))
    (marker,) = await d(LeafWatchDriver).handle(yes, view(h), r)
    assert marker.text == "Worker's report: [no report] ok"
    assert "Use type 'document'" in r.calls[0].turn.prompt
    # after the answer, a silent turn gets continue turns again (the count restarts)
    done = leaf_call(h, "human guidance")
    r2 = ScriptedRunner().add("continue work", "hm")
    await d(LeafWatchDriver).handle(done, view(h), r2)

    assert r2.purposes() == ["continue work"] and "a human answered your escalation" in r2.calls[0].turn.prompt
    # "stop this unit": nothing more
    no = h.add(ev.ApprovalResolved, None, approval_id=f"{STUCK_PREFIX}u-fe-9", approved=False, choice="stop this unit")
    assert await d(LeafWatchDriver).handle(no, view(h), ScriptedRunner()) == []


async def test_the_same_empty_answer_to_the_same_situation_holds_the_unit():
    h = started()

    def answer(n):
        h.add(ev.ApprovalRequested, "u-fe", approval_id=f"{STUCK_PREFIX}u-fe-{n}", kind=ApprovalKind.ESCALATION,
              title="Frontend is stuck", detail="d", options=["continue with my note", "stop this unit"])
        return h.add(ev.ApprovalResolved, None, approval_id=f"{STUCK_PREFIX}u-fe-{n}", approved=True,
                     choice="continue with my note", note="")

    first = answer(1)
    (req,) = await d(LeafWatchDriver).handle(first, view(h), ScriptedRunner())
    assert isinstance(req, ev.ContractReviewRequested)  # the first empty answer moves things on once
    h.events.append(req.model_copy(update={"seq": len(h.events) + 1}))
    h.add(ev.ContractReviewed, "u-fe", parent_unit_id="u-root", request_seq=req.seq, decision="escalate")
    second = answer(2)  # nothing changed for the unit in between
    (held,) = await d(LeafWatchDriver).handle(second, view(h), ScriptedRunner())
    assert isinstance(held, ev.UnitHeld) and held.unit_id == "u-fe" and held.needs == "note_or_stop"
    h.events.append(held.model_copy(update={"seq": len(h.events) + 1}))
    assert await d(LeafWatchDriver).handle(answer(3), view(h), ScriptedRunner()) == []  # said once, then quiet
    # something new for the unit (a rework from its parent): an empty answer may move things on again
    h.add(ev.ReworkRouted, "u-root", from_unit_id="u-root", to_unit_id="u-fe", reason="try the stub server")
    (req,) = await d(LeafWatchDriver).handle(answer(4), view(h), ScriptedRunner())
    assert isinstance(req, ev.ContractReviewRequested)


async def test_a_failing_sutra_tool_is_a_platform_fault_not_a_contract_question():
    h = started()
    r = ScriptedRunner().add("start work", {"status": "blocked", "note": "propose_split fails with an exception: "
                                                                          "'NoneType' object has no attribute 'key'"})
    out = await d(LeafDriver).handle(h.events[-1], view(h), r)
    assert [type(e) for e in out] == [ev.ApprovalRequested, ev.ProgressReported]  # no contract review
    assert out[0].title == "Frontend: a Sutra tool failed" and "fault in Sutra" in out[0].detail
    # an empty "continue" on it retries the leaf once (it may be transient), never a contract review
    h.events += [e.model_copy(update={"seq": len(h.events) + 1 + i}) for i, e in enumerate(out)]
    yes = h.add(ev.ApprovalResolved, None, approval_id=out[0].approval_id, approved=True, choice="continue", note="")
    r = ScriptedRunner().add("human guidance", {"status": "submitted"})
    await d(LeafWatchDriver).handle(yes, view(h), r)
    assert r.purposes() == ["human guidance"]



async def test_a_held_unit_waits_takes_a_note_and_is_released_by_new_work():
    from sutra.vsm.drivers.stall import HoldReleaseDriver, waiting_on

    h = started()
    leaf_call(h, "rework", words="[blocked] I can't tell what to show on a server error")
    held = h.add(ev.UnitHeld, "u-fe", reason="Frontend can't go on without you")
    assert waiting_on(h.events, "u-fe", 0) == "held for a human note"
    # stop: nothing more; a note: one guidance turn with it
    stop = h.add(ev.UnitReleased, "u-fe", by="stop")
    assert d(LeafWatchDriver).target_unit(stop, None) == "u-fe"
    assert await d(LeafWatchDriver).handle(stop, view(h), ScriptedRunner()) == []
    note = h.add(ev.UnitReleased, "u-fe", by="note", note="Show the response's message above the form")
    r = ScriptedRunner().add("human guidance", {"status": "submitted"})
    out = await d(LeafWatchDriver).handle(note, view(h), r)
    assert r.purposes() == ["human guidance"] and "Show the response's message" in r.calls[0].turn.prompt
    assert out[-1].text.startswith("Worker's report: [submitted]")

    # new work reaching a held unit releases it; nothing to release when it isn't held
    h2 = started()
    h2.add(ev.UnitHeld, "u-fe", reason="r")
    rework = h2.add(ev.ReworkRouted, "u-root", from_unit_id="u-root", to_unit_id="u-fe", reason="use a stub")
    rel = d(HoldReleaseDriver)
    assert rel.target_unit(rework, None) == "u-fe"
    (released,) = await rel.handle(rework, view(h2), ScriptedRunner())
    assert isinstance(released, ev.UnitReleased) and released.by == "new_work" and released.unit_id == "u-fe"
    h2.events.append(released.model_copy(update={"seq": len(h2.events) + 1}))
    assert await rel.handle(rework, view(h2), ScriptedRunner()) == []
    # the hold is never raised twice without a release in between
    from sutra.vsm.drivers.stall import hold

    h3 = started()
    (first,) = hold(d(LeafWatchDriver), view(h3))
    h3.events.append(first.model_copy(update={"seq": len(h3.events) + 1}))
    assert hold(d(LeafWatchDriver), view(h3)) == []


# ------------------------------------------------------------------ real s5: waiting for an approval nobody gives
def test_awaiting_approval_reads_the_real_runs_words_but_not_ordinary_waits():
    from sutra.vsm.drivers.stall import awaiting_approval

    for words in ["Three-line report drafted. Waiting for the human's approval before the first POST.",
                  "Waiting on human approval for POST 1. Nothing sent yet.",
                  "Still blocked on explicit human approval. The 'try again' note does not approve the first POST",
                  "The deploy needs your permission first", "Approval for the email has not been given yet"]:
        assert awaiting_approval(words), words
    for words in ["Waiting for the questions-json interface to be published", "the CSV export is left",
                  "Blocked: the criterion needs a live browser run"]:
        assert not awaiting_approval(words), words


async def test_a_leaf_waiting_for_approval_gets_the_outbound_rule_not_a_review():
    from sutra.vsm.drivers.stall import APPROVAL_PURPOSE, after_turn

    h = started()
    words = "[blocked] Blocked on human approval, so I have not run the POST."
    marker = leaf_call(h, words=words)
    r = ScriptedRunner().add(APPROVAL_PURPOSE, {"status": "submitted"})
    out = await d(LeafWatchDriver).handle(marker, view(h), r)
    assert r.purposes() == [APPROVAL_PURPOSE]
    prompt = r.calls[0].turn.prompt
    assert "just run the command" in prompt and "Never wait for, or ask for, approval yourself" in prompt
    assert "Blocked on human approval" in prompt
    assert not any(isinstance(e, (ev.ContractReviewRequested, ev.ApprovalRequested)) for e in out)
    # the blocked report itself raises no review while the correction is still to come
    blocked = AgentResult(ok=True, structured={"status": "blocked", "note": "Blocked on human approval"},
                          session_id="s")
    (only,) = after_turn(d(LeafWatchDriver), view(h), blocked, ScriptedRunner())
    assert isinstance(only, ev.ProgressReported)
    # corrected once already and still saying it: the usual path (a continue turn here)
    h.add(ev.AgentCallStarted, "u-fe", call_id="cx", role=Role.LEAF, session_id="s", model="m", purpose=APPROVAL_PURPOSE)
    again = h.add(ev.ProgressReported, "u-fe", text=f"Worker's report: {words}")
    r2 = ScriptedRunner().add("continue work", MORE)
    await d(LeafWatchDriver).handle(again, view(h), r2)
    assert r2.purposes() == ["continue work"]


async def test_continue_on_an_escalation_about_approval_means_run_the_action_now():
    from sutra.vsm.drivers.stall import APPROVAL_PURPOSE

    h = started()
    h.add(ev.ApprovalRequested, "u-fe", approval_id=f"{STUCK_PREFIX}u-fe-30", kind=ApprovalKind.ESCALATION,
          title="Frontend is stuck", detail="It reports it is blocked: Blocked on human approval, so I have not "
          "called submit_deliverable.", options=["continue with my note", "stop this unit"])
    answer = h.add(ev.ApprovalResolved, None, approval_id=f"{STUCK_PREFIX}u-fe-30", approved=True, choice="", note="")
    r = ScriptedRunner().add(APPROVAL_PURPOSE, {"status": "submitted"})
    out = await d(LeafWatchDriver).handle(answer, view(h), r)
    assert r.purposes() == [APPROVAL_PURPOSE] and "just run the command" in r.calls[0].turn.prompt
    assert not any(isinstance(e, (ev.ContractReviewRequested, ev.UnitHeld)) for e in out)


def test_the_policy_text_says_sutra_asks_the_human():
    from sutra.vsm import render

    text = render.policy(ROOT_POLICY.model_copy(update={"outbound_requires_approval": True}))
    assert "just run it: Sutra asks them for you" in text and "ask the human first" not in text
