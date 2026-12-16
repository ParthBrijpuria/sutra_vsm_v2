"""No leaf turn ends in silence: LeafWatchDriver (continue turns, then an escalation) and the
leaf's own "blocked" report."""

from sutra.core import events as ev
from sutra.core.documents import Contract
from sutra.core.domain import ProjectStatus, Role, UnitKind
from sutra.core.events import ApprovalKind
from sutra.core.protocols import AgentResult
from sutra.vsm.drivers.leaf import LeafDriver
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
    return h.add(ev.ProgressReported, "u-fe", text=f"Leaf's report: {words}")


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
    assert [e.text for e in out] == ["Leaf's report: [no report] I could not work out the fields"]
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
    assert marker.text == "Leaf's report: [needs_more_turns] the CSV export is left"
    h.add(ev.AgentCallStarted, "u-fe", call_id="cx", role=Role.LEAF, session_id="s", model="m",
          purpose="continue work")
    again = h.add(ev.ProgressReported, "u-fe", text=marker.text)
    r2 = ScriptedRunner().add("continue work", MORE)
    await d(LeafWatchDriver).handle(again, view(h), r2)
    assert "What you last said: the CSV export is left" in r2.calls[0].turn.prompt


async def test_after_the_continue_limit_a_human_is_asked_with_the_leafs_words():
    h = started()
    for _ in range(LEAF_CONTINUES):
        done = leaf_call(h, "continue work", words="[needs_more_turns] I can't find the manifest schema")
    r = ScriptedRunner()
    (ask,) = await d(LeafWatchDriver).handle(done, view(h), r)
    assert r.calls == []
    assert isinstance(ask, ev.ApprovalRequested) and ask.kind == ApprovalKind.ESCALATION
    assert ask.approval_id.startswith(f"{STUCK_PREFIX}u-fe-") and ask.unit_id == "u-fe"
    assert "I can't find the manifest schema" in ask.detail and "Frontend" in ask.title
    assert ask.options == ["continue with my note", "stop this unit"]


async def test_a_leaf_that_reports_blocked_is_escalated_at_once():
    h = started()
    r = ScriptedRunner().add("start work", {"status": "blocked", "note": "I need the API key for the maps service"})
    out = await d(LeafDriver).handle(h.events[-1], view(h), r)
    assert [type(e) for e in out] == [ev.ApprovalRequested, ev.ProgressReported]
    assert "API key" in out[0].detail and out[1].text.startswith("Leaf's report: [blocked]")
    # the watcher then sees the pending approval and leaves the leaf alone
    h.events += [e.model_copy(update={"seq": len(h.events) + 1 + i}) for i, e in enumerate(out)]
    assert await d(LeafWatchDriver).handle(h.events[-1], view(h), ScriptedRunner()) == []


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
    assert marker.text == "Leaf's report: [no report] ok"
    assert "Use type 'document'" in r.calls[0].turn.prompt
    # after the answer, a silent turn gets continue turns again (the count restarts)
    done = leaf_call(h, "human guidance")
    r2 = ScriptedRunner().add("continue work", "hm")
    await d(LeafWatchDriver).handle(done, view(h), r2)

    assert r2.purposes() == ["continue work"] and "a human answered your escalation" in r2.calls[0].turn.prompt
    # "stop this unit": nothing more
    no = h.add(ev.ApprovalResolved, None, approval_id=f"{STUCK_PREFIX}u-fe-9", approved=False, choice="stop this unit")
    assert await d(LeafWatchDriver).handle(no, view(h), ScriptedRunner()) == []
