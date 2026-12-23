"""B9 in the leaf driver: several wake-ups make one turn, and an obsolete rework makes none."""

from sutra.core import events as ev
from sutra.core.changes import Changes
from sutra.core.documents import AuditResult, ChangeRoute, SplitProposal
from sutra.core.domain import Role, UnitKind
from sutra.vsm.drivers.leaf import LeafDriver

from vsm_helpers import BRIEF, FIXED_TS, History, ScriptedRunner, make_view, unit

ROOT = unit("u-root", title="Root", kind=UnitKind.VIABLE)
BE = unit("u-be", parent="u-root", depth=1)
DONE = {"status": "submitted", "note": "done"}


def org():
    h = History()
    h.unit(ROOT, kind=UnitKind.VIABLE)
    h.unit(BE)
    return h


def rework(h, frm, reason="Totals are off"):
    return h.add(ev.ReworkRouted, frm, from_unit_id=frm, to_unit_id="u-be", reason=reason)


def submitted_and_passed(h, uid):
    h.add(ev.DeliverableSubmitted, uid, summary="s", paths=["output/"])
    h.add(ev.AuditCompleted, uid, result=AuditResult(unit_id=uid, level="unit", passed=True, results=[], summary="ok"))


async def run(h, events, runner):
    return await LeafDriver(now=lambda: FIXED_TS).handle_all(events, make_view(BE, history=h.events), runner)


async def test_rework_change_and_notices_become_one_turn():
    h = org()
    events = [h.add(ev.S2MessagePosted, "u-root", topic="style", text="Use tabs", delivered_to=["u-be"]),
              rework(h, "u-root", "Totals are off"), rework(h, "u-root", "Add a footer"),
              h.add(ev.ChangeRouted, "u-root", change_request_id="cr", route=ChangeRoute(
                  at_unit_id="u-root", to_existing_child="u-be", reason="Show euros"))]
    r = ScriptedRunner().add("rework", DONE)
    await run(h, events, r)
    (only,) = r.calls
    for text in ("Totals are off", "Add a footer", "Show euros", "[style] Use tabs"):
        assert text in only.turn.prompt


async def test_a_rework_that_newer_passed_work_already_answered_is_dropped():
    h = org()
    own = rework(h, "u-be")
    asked = rework(h, "u-root", "Add a footer")
    submitted_and_passed(h, "u-be")
    r = ScriptedRunner().add("rework", DONE)
    await run(h, [own, asked], r)  # its own failure is answered; its parent's request isn't until the parent passes
    assert "Add a footer" in r.calls[0].turn.prompt and "Totals are off" not in r.calls[0].turn.prompt
    submitted_and_passed(h, "u-root")
    assert await run(h, [own, asked], ScriptedRunner()) == []


# ------------------------------------------------------------------ changes during the run (package 6)
def change(h, text="Show euros", cid="cr"):
    h.add(ev.ChangeRequestQueued, None, change_request_id=cid, follow_up_id="f", text=text, position=1)
    h.add(ev.ChangeRequestStarted, None, change_request_id=cid)
    return h.add(ev.ChangeRouted, None, change_request_id=cid, route=ChangeRoute(
        at_unit_id="u-root", to_existing_child="u-be", reason=text))


async def test_a_unit_that_has_not_started_has_the_change_in_its_first_turn():
    h = org()
    routed = change(h)
    assert await run(h, [routed], ScriptedRunner()) == []  # nothing to interrupt: its contract has the change
    start = h.add(ev.ChildIdentityWritten, "u-be", policy=BRIEF, written_by="u-root")
    r = ScriptedRunner().add("start work", DONE)
    await run(h, [start], r)
    (only,) = r.calls
    assert "Show euros" in only.turn.prompt and only.turn.handles == [routed.seq]


def test_only_work_from_a_turn_that_knew_the_change_answers_it():
    h = org()
    routed = change(h)
    h.add(ev.DeliverableSubmitted, "u-be", summary="from the turn it was in", paths=[])
    assert not Changes(h.events).answered("u-be") and Changes(h.events).waiting("u-be") == [routed]
    h.add(ev.AgentCallStarted, "u-be", call_id="c", role=Role.LEAF, session_id="s", model="m", purpose="rework",
          handles=[routed.seq])
    assert not Changes(h.events).answered("u-be") and Changes(h.events).waiting("u-be") == []
    h.add(ev.DeliverableSubmitted, "u-be", summary="changed", paths=[])
    assert Changes(h.events).answered("u-be")


def test_a_change_turn_in_a_v01_log_counts_by_its_purpose():
    h = org()
    change(h)
    h.add(ev.AgentCallStarted, "u-be", call_id="c", role=Role.LEAF, session_id="s", model="m", purpose="change request")
    h.add(ev.DeliverableSubmitted, "u-be", summary="changed", paths=[])
    assert Changes(h.events).answered("u-be")


def test_a_unit_that_splits_passes_on_a_change_it_did_not_know_when_it_proposed():
    h = org()
    kids = [{"title": t, "goal": t, "acceptance": [{"id": "a", "description": "works"}],
             "budget": {"cost_usd": 1, "turns": 10, "seconds": 60}} for t in ("API", "Data")]
    proposal = SplitProposal.model_validate({"unit_id": "u-be", "reason": "r", "driver": "size", "children": kids})
    h.add(ev.SplitProposed, "u-be", proposal=proposal)
    routed = change(h)
    h.unit(unit("u-api", parent="u-be", depth=2))
    assert Changes(h.events).unrouted("u-be") == {"cr": [routed]} and not Changes(h.events).all_routed()
    h.add(ev.ChangeRouted, None, change_request_id="cr", route=ChangeRoute(
        at_unit_id="u-be", to_existing_child="u-api", reason="euros"))
    assert Changes(h.events).all_routed()


def test_a_self_check_cut_off_by_a_restart_is_done_again():
    """Real X1: the restart ended the improve turn at once, and the audit started on half-changed files."""
    from sutra.vsm.drivers.improve import IMPROVE, improve_due
    h = History()
    u = unit("u-root", title="Root")
    h.unit(u)
    assert improve_due(make_view(u, history=h.events))
    h.add(ev.AgentCallStarted, "u-root", call_id="c1", role="leaf", session_id="s", model="m", purpose=IMPROVE)
    assert not improve_due(make_view(u, history=h.events))
    h.add(ev.AgentCallFinished, "u-root", call_id="c1", role="leaf", ok=False, cost_usd=0, turns=0, duration_ms=0,
          error="interrupted: Sutra restarted")
    assert improve_due(make_view(u, history=h.events))
