from sutra.core import events as ev
from sutra.core.domain import CheckLevel, UnitKind, UnitState
from sutra.vsm.history import Tree
from sutra.vsm.lifecycle import passed_events, ready_to_integrate, rework_events

from vsm_helpers import FIXED_TS, History, unit

ROOT = unit("u-root", title="Root")
BE = unit("u-be", parent="u-root", depth=1, title="Backend")
FE = unit("u-fe", parent="u-root", depth=1, title="Frontend")
API = unit("u-api", parent="u-be", depth=2, title="API")


def base(uid):
    return {"ts": FIXED_TS, "project_id": "p1", "unit_id": uid}


def tree3() -> History:
    h = History()
    h.unit(ROOT, kind=UnitKind.VIABLE)
    h.unit(BE, kind=UnitKind.VIABLE)
    h.unit(FE)
    h.unit(API)
    return h


def kinds(out):
    return [(type(e).__name__, e.unit_id, getattr(e, "state", getattr(e, "level", None))) for e in out]


def test_leaf_pass_is_delivered():
    t = Tree.from_history(tree3().events)
    assert kinds(passed_events(t, "u-api", base)) == [
        ("CheckRecorded", "u-api", CheckLevel.UNIT), ("UnitStateChanged", "u-api", UnitState.DELIVERED)]


def test_viable_pass_accepts_delivered_children():
    h = tree3()
    h.state("u-api", UnitState.DELIVERED)
    out = passed_events(Tree.from_history(h.events), "u-be", base)
    assert kinds(out) == [("CheckRecorded", "u-api", CheckLevel.PARENT), ("UnitStateChanged", "u-api", UnitState.ACCEPTED),
                          ("CheckRecorded", "u-be", CheckLevel.UNIT), ("UnitStateChanged", "u-be", UnitState.DELIVERED)]


def test_root_pass_makes_everything_final():
    h = tree3()
    for u in ("u-api", "u-be", "u-fe"):
        h.state(u, UnitState.DELIVERED)
    h.state("u-api", UnitState.ACCEPTED)
    out = passed_events(Tree.from_history(h.events), "u-root", base)
    finals = [e.unit_id for e in out if isinstance(e, ev.UnitStateChanged) and e.state == UnitState.FINAL]
    assert finals == ["u-root", "u-be", "u-fe", "u-api"]
    accepted = [e.unit_id for e in out if isinstance(e, ev.UnitStateChanged) and e.state == UnitState.ACCEPTED]
    assert accepted == ["u-be", "u-fe"]


def test_root_pass_after_change_leaves_final_units_alone():
    h = tree3()
    for u in ("u-root", "u-be", "u-fe", "u-api"):
        h.state(u, UnitState.FINAL)
    h.state("u-fe", UnitState.WORKING)
    h.state("u-root", UnitState.WORKING)
    h.state("u-fe", UnitState.DELIVERED)
    out = passed_events(Tree.from_history(h.events), "u-root", base)
    changed = {e.unit_id for e in out if isinstance(e, ev.UnitStateChanged) and e.state == UnitState.FINAL}
    assert changed == {"u-root", "u-fe"}


def test_ready_to_integrate():
    h = tree3()
    t = lambda: Tree.from_history(h.events)  # noqa: E731
    assert not ready_to_integrate(t(), "u-root")  # nobody delivered
    h.state("u-be", UnitState.DELIVERED)
    assert not ready_to_integrate(t(), "u-root")  # u-fe still working
    h.state("u-fe", UnitState.DELIVERED)
    assert ready_to_integrate(t(), "u-root")
    h.add(ev.DeliverableSubmitted, "u-root", summary="integrated")
    assert not ready_to_integrate(t(), "u-root")  # already integrated since the last delivery
    assert not ready_to_integrate(t(), "u-fe")  # a leaf has nothing to integrate


def test_ready_after_change_with_final_siblings():
    h = tree3()
    for u in ("u-be", "u-fe"):
        h.state(u, UnitState.FINAL)
    h.add(ev.DeliverableSubmitted, "u-root", summary="v1")
    h.state("u-fe", UnitState.WORKING)
    h.state("u-fe", UnitState.DELIVERED)
    assert ready_to_integrate(Tree.from_history(h.events), "u-root")


def test_rework_events_one_level_down():
    h = tree3()
    h.state("u-be", UnitState.DELIVERED)
    out = rework_events(Tree.from_history(h.events), "u-root", "u-be", "Totals wrong", base)
    assert kinds(out) == [("CheckRecorded", "u-be", CheckLevel.PARENT), ("ReworkRouted", "u-root", None),
                          ("UnitStateChanged", "u-be", UnitState.WORKING)]
    own = rework_events(Tree.from_history(h.events), "u-api", "u-api", "fix", base)
    assert kinds(own) == [("ReworkRouted", "u-api", None)]


def test_tree_on_split_fixture(split_events):
    t = Tree.from_history(split_events)
    assert t.root_id == "u-root"
    assert {u.id for u in t.descendants("u-root")} == {"u-be", "u-fe", "u-api", "u-settle", "u-csv"}
    assert all(u.state == UnitState.FINAL for u in t.units.values())
    assert t.ancestry("u-settle") == ["u-settle", "u-be", "u-root"]
