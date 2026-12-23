from datetime import UTC, datetime

from sutra.core import events as ev
from sutra.core.changes import Changes
from sutra.core.documents import ChangeRoute, Policy, PolicyLayerKind


def test_a_running_change_does_not_wait_for_a_unit_the_user_stopped():
    log: list = []

    def add(cls, unit=None, **kw):
        log.append(cls(ts=datetime.now(UTC), project_id="p", unit_id=unit, seq=len(log) + 1, **kw))

    policy = Policy(kind=PolicyLayerKind.GOAL_BRIEF, scope="x")
    for unit, parent in (("u-root", None), ("u-a", "u-root"), ("u-b", "u-root"), ("u-b1", "u-b")):
        add(ev.UnitCreated, unit, parent_id=parent, depth=0, title=unit, path=unit, policy=policy)
    add(ev.UnitStateChanged, "u-a", state="delivered")
    add(ev.ChangeRequestStarted, change_request_id="c")
    to_b = {"change_request_id": "c", "route": ChangeRoute(at_unit_id="u-root", to_existing_child="u-b", reason="r")}
    add(ev.ChangeRouted, "u-root", **to_b)
    assert not Changes(log).all_routed() and not Changes(log).answered("u-root", 99)
    add(ev.ProjectCancelled, "u-b")
    assert Changes(log).all_routed() and Changes(log).answered("u-root", 99)
    add(ev.ChangeRouted, "u-root", **to_b)
    assert not Changes(log).answered("u-root", 99)  # it works again
