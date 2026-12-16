import json

import pytest

from sutra.core.documents import InterfaceSpec
from sutra.core.documents import Policy, PolicyLayerKind
from sutra.core.events import (
    BoardDecisionPosted, ConflictRaised, ConflictResolved, InterfacePublished, InterfaceRegistered,
    S2MessagePosted, UnitBlocked, UnitCreated, UnitUnblocked,
)
from sutra.vsm.s2 import Coordinator, CycleError, NotAChild, OwnershipConflict, neutral_interface_path

from vsm_helpers import FIXED_TS, Ids

P = "p1"
POLICY = Policy(kind=PolicyLayerKind.CHILD_IDENTITY)


def unit_created(uid: str, parent: str, path: str) -> UnitCreated:
    return UnitCreated(ts=FIXED_TS, project_id=P, unit_id=uid, parent_id=parent, depth=1,
                       title=uid, path=path, policy=POLICY)


def spec(iid: str, provider: str, consumers: list[str], shape: dict | None = None) -> InterfaceSpec:
    return InterfaceSpec(id=iid, name=iid.upper(), description=f"{iid} artifact",
                         path=neutral_interface_path("units/root", iid, "data.json"), shape=shape or {},
                         provider=provider, consumers=consumers)


@pytest.fixture
def s2() -> Coordinator:
    c = Coordinator(project_id=P, unit_id="u-root", now=lambda: FIXED_TS, new_id=Ids())
    for uid in ("u-be", "u-fe", "u-doc"):
        c.apply(unit_created(uid, "u-root", f"units/root/{uid}"))
    return c


def test_register_blocks_consumers(s2):
    out = s2.register_interfaces([spec("i-api", "u-be", ["u-fe"])])
    assert [type(e) for e in out] == [InterfaceRegistered, UnitBlocked]
    assert out[0].unit_id == "u-root"
    assert out[1].unit_id == "u-fe" and out[1].waiting_for == ["i-api"]


def test_register_refuses_cycles_atomically(s2):
    s2.register_interfaces([spec("i1", "u-be", ["u-fe"])])
    with pytest.raises(CycleError):
        s2.register_interfaces([spec("i2", "u-doc", ["u-be"]), spec("i3", "u-fe", ["u-doc"])])
    assert "i2" not in s2.registry and s2.graph.blocked_on("u-be") == []


def test_register_refuses_strangers(s2):
    with pytest.raises(NotAChild):
        s2.register_interfaces([spec("i1", "u-be", ["u-elsewhere"])])


def test_publish_checks_shape_releases_and_announces_changes(s2):
    s2.register_interfaces([spec("i-api", "u-be", ["u-fe", "u-doc"], {"type": "object", "required": ["paths"]})])
    path = neutral_interface_path("units/root", "i-api", "data.json")

    bad = s2.publish("u-be", "i-api", path, "{}")
    assert len(bad) == 1 and not bad[0].valid and bad[0].problems

    good = s2.publish("u-be", "i-api", path, json.dumps({"paths": {}}))
    assert isinstance(good[0], InterfacePublished) and good[0].valid
    assert sorted(e.unit_id for e in good if isinstance(e, UnitUnblocked)) == ["u-doc", "u-fe"]

    changed = s2.publish("u-be", "i-api", path, json.dumps({"paths": {"/x": {}}}))
    notice = [e for e in changed if isinstance(e, S2MessagePosted)]
    assert len(notice) == 1 and notice[0].delivered_to == ["u-doc", "u-fe"]
    assert "u-be" not in notice[0].text  # never names the provider
    assert not [e for e in changed if isinstance(e, UnitUnblocked)]


def test_publish_by_non_provider_or_unknown_interface(s2):
    s2.register_interfaces([spec("i-api", "u-be", ["u-fe"])])
    assert not s2.publish("u-fe", "i-api", neutral_interface_path("units/root", "i-api", "data.json"), "{}")[0].valid
    assert not s2.publish("u-be", "nope", "x", "{}")[0].valid


def test_messages_exclude_sender(s2):
    s2.subscribe("u-be", "schema")
    s2.subscribe("u-fe", "schema")
    (e,) = s2.post_message("u-be", "schema", "hello")
    assert e.delivered_to == ["u-fe"]


def test_decision_check_and_conflict_flow(s2):
    events, check = s2.post_decision("u-be", "Amounts stored as float rupees", decision_id="b1")
    assert isinstance(events[0], BoardDecisionPosted) and events[0].board_of == "u-root" and check is None
    events, check = s2.post_decision("u-fe", "Amounts are integer paise", decision_id="b2")
    assert check is not None and [d.id for d in check.existing] == ["b1"]

    (raised,) = s2.conflict_from_check(check, ["b1"], "Float rupees vs integer paise", "Use paise everywhere")
    assert isinstance(raised, ConflictRaised) and raised.detected_by == "auto_check"
    assert raised.conflict.unit_ids == ["u-fe", "u-be"]
    cid = raised.conflict.id

    (escalated,) = s2.resolve_conflict(cid, "Needs an interface change", escalate=True)
    assert escalated.escalated_to_s3 and cid in s2.open_conflicts

    (resolved,) = s2.resolve_conflict(cid, "Integer paise everywhere", escalate=False, withdraw=["b1"])
    assert isinstance(resolved, ConflictResolved) and not resolved.escalated_to_s3
    assert resolved.replaces == ["b1"]
    assert cid not in s2.open_conflicts
    assert [d.id for d in s2.board.view()] == ["b2"]
    # replay drops the replaced decision too
    replayed = Coordinator.from_events(P, "u-root", [*[unit_created(u, "u-root", f"units/root/{u}") for u in
                                                       ("u-be", "u-fe", "u-doc")],
                                                     *s2_events_for_replay(s2), resolved])
    assert [d.id for d in replayed.board.view()] == ["b2"]


def s2_events_for_replay(s2):
    from sutra.core.events import BoardDecisionPosted as B
    return [B(ts=FIXED_TS, project_id=P, unit_id=d.posted_by, decision=d, board_of="u-root")
            for d in s2.board._decisions]


def test_agent_can_always_raise_a_conflict(s2):
    (e,) = s2.raise_conflict("u-fe", "The API docs and contract disagree")
    assert e.detected_by == "agent" and e.conflict.unit_ids == ["u-fe"]


def test_view_never_reveals_siblings(s2):
    s2.register_interfaces([spec("i-api", "u-be", ["u-fe"]), spec("i-ui", "u-fe", ["u-doc"])])
    s2.post_decision("u-be", "REST, JSON bodies", decision_id="b1")
    view = s2.view_for("u-fe")
    assert [i.id for i in view.inputs] == ["i-api"] and [o.id for o in view.outputs] == ["i-ui"]
    assert view.waiting_for == ("i-api",)
    assert view.owned_paths == ("units/root/_interfaces/i-ui/data.json", "units/root/u-fe")
    text = repr(view)
    assert "u-be" not in text and "u-doc" not in text and "posted_by" not in text


def test_provider_owns_its_interface_path_and_stray_paths_are_refused(s2):
    s2.register_interfaces([spec("i-api", "u-be", ["u-fe"])])
    p = neutral_interface_path("units/root", "i-api", "data.json")
    assert s2.can_write("u-be", p) and not s2.can_write("u-fe", p)
    stray = spec("i-x", "u-be", ["u-doc"]).model_copy(update={"path": "units/root/u-fe/x.json"})
    with pytest.raises(OwnershipConflict):
        s2.register_interfaces([stray])
    assert "i-x" not in s2.registry


def test_ownership_comes_from_unit_folders(s2):
    assert s2.can_write("u-fe", "units/root/u-fe/src/App.tsx")
    assert not s2.can_write("u-fe", "units/root/u-be/server.py")


def test_own_events_replay_to_the_same_state(s2):
    log = [unit_created(u, "u-root", f"units/root/{u}") for u in ("u-be", "u-fe", "u-doc")]
    log += s2.register_interfaces([spec("i-api", "u-be", ["u-fe"])])
    log += s2.publish("u-be", "i-api", neutral_interface_path("units/root", "i-api", "data.json"), "{}")
    events, _ = s2.post_decision("u-be", "x", decision_id="b1")
    log += events
    log += s2.raise_conflict("u-fe", "y")
    again = Coordinator.from_events(P, "u-root", log)
    assert again.children == s2.children
    assert again.graph.blocked_on("u-fe") == s2.graph.blocked_on("u-fe") == []
    assert [d.id for d in again.board.view()] == ["b1"]
    assert set(again.open_conflicts) == set(s2.open_conflicts)


# ------------------------------------------------------------------ recorded fixture
def test_replay_split_fixture_root(split_events):
    before = [e for e in split_events if e.seq < 111]
    root = Coordinator.from_events("p-split", "u-root", before)
    assert root.children == {"u-be", "u-fe"}
    assert root.graph.blocked_on("u-fe") == ["i-api"]
    assert root.initial_blocks()[0].unit_id == "u-fe"

    root = Coordinator.from_events("p-split", "u-root", split_events)
    assert root.children == {"u-be", "u-fe", "u-csv"}
    assert root.graph.blocked_on("u-fe") == []
    assert root.registry.is_published("i-api")


def test_replay_split_fixture_backend(split_events):
    be = Coordinator.from_events("p-split", "u-be", split_events)
    assert be.children == {"u-api", "u-settle"}
    assert [d.text for d in be.board.view()] == ["Amounts stored as float rupees", "Amounts are integer paise"]
    assert be.open_conflicts == {}
    assert be.can_write("u-settle", "units/root/u-be/u-settle/settle.py")
    assert not be.can_write("u-api", "units/root/u-be/u-settle/settle.py")


def test_other_projects_are_ignored(split_events):
    c = Coordinator.from_events("someone-else", "u-root", split_events)
    assert c.children == set()
