"""I6: "your input changed" is sent once, after the provider's audit passed, and costs the consumer only a look."""

from sutra.core import events as ev
from sutra.core.documents import AuditResult, InterfaceSpec
from sutra.core.domain import UnitKind, UnitState
from sutra.vsm.drivers.stall import WORDS_PREFIX, LeafWatchDriver
from sutra.vsm.history import Tree
from sutra.vsm.lifecycle import basefn, change_notices

from vsm_helpers import FIXED_TS, ROOT_POLICY, History, ScriptedRunner, make_view, unit

ROOT = unit("u-root", title="Root", kind=UnitKind.VIABLE)
BE, FE, DOC = (unit(u, parent="u-root", depth=1) for u in ("u-be", "u-fe", "u-doc"))
API = InterfaceSpec(id="i-api", name="API schema", description="d", path="units/root/_interfaces/i-api/api.json",
                    provider="u-be", consumers=["u-fe", "u-doc"])


def call(h, uid, role="leaf"):
    h.add(ev.AgentCallStarted, uid, call_id=f"c{len(h.events)}", role=role, session_id="s", model="m", purpose="start work")


def publish(h, digest):
    h.add(ev.InterfacePublished, "u-be", interface_id="i-api", path=API.path, valid=True, digest=digest)


def passed(h, uid):
    h.add(ev.AuditCompleted, uid, result=AuditResult(unit_id=uid, level="unit", passed=True, results=[], summary="ok"))


def org():
    """The frontend worked on the first version and delivered; the docs unit hasn't started."""
    h = History()
    h.unit(ROOT, kind=UnitKind.VIABLE)
    for u in (BE, FE, DOC):
        h.unit(u)
    h.add(ev.InterfaceRegistered, "u-root", interface=API)
    h.add(ev.ChildIdentityWritten, "u-fe", policy=ROOT_POLICY, written_by="u-root")
    publish(h, "v1")
    call(h, "u-fe")
    h.add(ev.DeliverableSubmitted, "u-fe", summary="UI", paths=["output/"])
    h.state("u-fe", UnitState.DELIVERED)
    return h


def notices(h):
    return change_notices(h.events, Tree.from_history(h.events), "u-be", basefn("p1", lambda: FIXED_TS))


def test_a_consumer_still_waiting_for_inputs_is_left_alone():
    h = org()
    h.add(ev.UnitBlocked, "u-doc", waiting_for=["i-api", "i-style"])
    call(h, "u-doc")  # it prepared what it could
    publish(h, "v2")
    assert notices(h)[-1].delivered_to == ["u-fe"]
    h.add(ev.UnitUnblocked, "u-doc")
    assert notices(h)[-1].delivered_to == ["u-doc", "u-fe"]


def test_the_notice_goes_once_to_started_consumers_and_only_for_other_bytes():
    h = org()
    assert notices(h) == []  # the version they worked with
    publish(h, "v1")
    assert notices(h) == []  # published again, byte for byte the same
    publish(h, "v2")
    publish(h, "v3")
    reopened, note = notices(h)  # two changes, one notice
    assert (reopened.unit_id, reopened.state) == ("u-fe", UnitState.WORKING)
    assert note.delivered_to == ["u-fe"] and note.unit_id == "u-root" and "u-be" not in note.text
    passed(h, "u-be")
    assert notices(h) == []  # told after that audit


def test_a_viable_consumer_gets_the_change_as_rework():
    h = org()
    h.unit(unit("u-sub", parent="u-fe", depth=2))
    publish(h, "v2")
    routed = [e for e in notices(h) if isinstance(e, ev.ReworkRouted)]
    assert [(e.from_unit_id, e.to_unit_id) for e in routed] == [("u-root", "u-fe")]


async def test_a_reopened_unit_that_changed_nothing_is_submitted_again_by_sutra():
    h = org()
    publish(h, "v2")
    for e in notices(h):
        h.events.append(e.model_copy(update={"seq": len(h.events) + 1}))
    driver = LeafWatchDriver(now=lambda: FIXED_TS)

    def view():
        return make_view(FE, history=h.events)
    looked = h.add(ev.ProgressReported, "u-fe", text=f"{WORDS_PREFIX}[submitted] It still fits")
    (again,) = await driver.handle(looked, view(), ScriptedRunner())
    assert isinstance(again, ev.DeliverableSubmitted) and again.paths == ["output/"]
    more = h.add(ev.ProgressReported, "u-fe", text=f"{WORDS_PREFIX}[needs_more_turns] Updating the list")
    r = ScriptedRunner().add("continue work", {"status": "submitted", "note": "done"})
    await driver.handle(more, view(), r)
    assert r.purposes() == ["continue work"]
