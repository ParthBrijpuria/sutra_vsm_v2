"""Scenario 8: crash mid-project -> restart -> replay -> resume (Q47).

The `sutra` process is killed (the whole process tree, no graceful shutdown) while a leaf's
turn is running. Started again on the same home, it reopens the project from its event log:
the projection is rebuilt by replay, the interrupted call is closed ("interrupted: Sutra
restarted"), and only the unfinished work runs again, resuming its CLI session. Finished work
isn't repeated. The project then reaches Ready.

Fake mode: two children; one finishes, the other's turn hangs until the kill. Real mode: the
kill comes 20 s into the first leaf turn.
"""

from __future__ import annotations

import time

from sutra.core import events as e
from sutra.core.domain import ProjectStatus, Role, UnitState

from .harness import LIMIT, weighed
from .live import Approver, live, manifest, step, write_files  # noqa: F401  (live is the fixture)

ROOT, POEM, FACTS = "u-root", "u-poem", "u-facts"
ROOT_CRITERIA = ("a1", "root-manifest", "root-usage")
BUDGET = {"cost_usd": 4.0, "turns": 200, "seconds": 3600}
REAL_BUDGET = {"cost_usd": 1.2, "turns": 120, "seconds": 2400}
GOAL = "Write a river poem and a page of river facts"
# Long enough that a leaf turn reliably runs for more than MID_TURN_S (each file takes a real turn a while).
REAL_GOAL = ("Write two files about rivers, one per unit: poem.md, a 40-line poem in four stanzas that names ten "
             "real rivers, and facts.md, twenty numbered facts about rivers, each with one sentence of explanation. "
             "The deliverable is both files in output/, listed in output/deliverable.json.")
MID_TURN_S = 6  # the kill lands this long into a running leaf turn
AC = [{"id": "a1", "description": "The file exists and fits the goal", "check": ""}]


def audit(unit: str, criteria=("a1",)) -> dict:
    return {"unit_id": unit, "level": "unit", "passed": True, "summary": "checked",
            "results": [{"criterion_id": c, "passed": True, "evidence": "read it"} for c in criteria],
            "rework_for": []}


def child(key: str, title: str) -> dict:
    return {"key": key, "title": title, "goal": f"Write {key}.md", "acceptance": AC,
            "budget": {"cost_usd": 1.0, "turns": 50, "seconds": 1200}}


def fake_script() -> list[dict]:
    return [
        step("s5", ROOT, "intake questions", structured={"questions": []}),
        step("s5", ROOT, "identity", structured={
            "tascoi": {"transformation": "A topic into two short texts", "actors": ["Sutra"], "suppliers": ["User"],
                       "customers": ["Readers"], "owners": ["User"], "interveners": ["Policy"]},
            "statement": "Turns the topic of rivers into a poem and a fact page."}),
        step("s4", ROOT, "activities", structured={
            "activities": [{"name": "Poem", "description": "verse"}, {"name": "Facts", "description": "prose"}],
            "drivers": ["technology"], "limits": [LIMIT], "notes": ""}),
        step("s3", ROOT, "first structure", structured={
            "root_goal": "A poem and a fact page about rivers", "root_acceptance": AC, "split": True,
            "structure": {"unit_id": "?", "reason": "two different kinds of writing", "driver": "technology", "kept": ["a1"],
                          "children": [child("poem", "Poem"), child("facts", "Facts")], "interfaces": []}}),
        weighed(),
        step("s5", ROOT, "child identity", structured={"kind": "child_identity", "rules": ["Stay in scope"]},
             repeat=True),
        step("leaf", POEM, "start work", tools=[("submit_deliverable", {"summary": "poem", "paths": ["poem.md"]})]),
        # the facts leaf's first turn hangs until Sutra is killed ...
        step("leaf", FACTS, "start work", resume=False, delay_ms=600_000),
        # ... and after the restart the engine resumes that session
        step("leaf", FACTS, "start work", resume=True,
             tools=[("submit_deliverable", {"summary": "facts", "paths": ["facts.md"]})]),
        step("s3*", POEM, "audit", structured=audit(POEM), repeat=True),
        step("s3*", FACTS, "audit", structured=audit(FACTS), repeat=True),
        step("s3", ROOT, "integrate", structured={"summary": "both files", "paths": ["output/deliverable.json"]},
             repeat=True),
        step("s3*", ROOT, "audit", structured=audit(ROOT, ROOT_CRITERIA), repeat=True),
    ]


def leaf_calls(project, unit: str | None = None) -> list[e.AgentCallStarted]:
    return [x for x in project.of_type(e.AgentCallStarted)
            if x.role == Role.LEAF and (unit is None or x.unit_id == unit)]


def test_scenario_8_crash_restart_replay_resume(live):
    srv = live.server(fake_script=fake_script())
    ws = live.workspace()
    if not live.real:
        write_files(ws / "units/root", {f"{POEM}/poem.md": "Rivers run\n", f"{FACTS}/facts.md": "1. Rivers flow downhill.\n",
                                        "output/poem.md": "Rivers run\n", "output/facts.md": "1. Rivers flow downhill.\n",
                                        "output/deliverable.json": manifest("output/poem.md")})
    srv.start()
    p = live.create_project(srv, goal=REAL_GOAL if live.real else GOAL,
                            budget=REAL_BUDGET if live.real else BUDGET, approver=Approver())

    # wait until a leaf turn is running (fake: the poem is done and the facts turn hangs)
    if live.real:
        seen: dict[str, float] = {}

        def mid_turn(q) -> bool:
            if q.status in (ProjectStatus.READY, ProjectStatus.FAILED):
                raise AssertionError(f"the project reached {q.status.value} before a leaf turn ran {MID_TURN_S} s: "
                                     "give the leaves longer work")
            now = time.monotonic()
            for call in q.state.calls_in_flight.values():
                if call.role == Role.LEAF:
                    seen.setdefault(call.call_id, now)
                    if now - seen[call.call_id] >= MID_TURN_S:
                        return True
            return False

        p.wait_for(mid_turn, f"a leaf turn {MID_TURN_S} s in", timeout=900)
        p.refresh()  # the last look before the kill: the turn must still be running
    else:
        p.wait_for(lambda q: q.state.units.get(POEM) is not None
                   and q.state.units[POEM].state == UnitState.DELIVERED
                   and any(c.unit_id == FACTS and c.role == Role.LEAF for c in q.state.calls_in_flight.values()),
                   "the poem delivered and the facts turn running", timeout=30)
    interrupted = [c.call_id for c in p.state.calls_in_flight.values() if c.role == Role.LEAF]
    assert interrupted
    seq_at_kill = p.events[-1].seq

    srv.kill()  # crash
    srv.start()  # same home: the registry reopens the project and replays its log
    p = live.reattach(p, srv)
    p.refresh()
    assert p.events[seq_at_kill - 1].seq == seq_at_kill  # nothing written before the kill was lost
    # the kill landed mid-turn: the restart closed at least one leaf call as interrupted (a call that finished
    # in the instant between the last look and the kill is closed normally, and is not counted)
    cut = [x.call_id for x in p.of_type(e.AgentCallFinished) if x.error == "interrupted: Sutra restarted"]
    interrupted = [cid for cid in interrupted if cid in cut] if live.real else interrupted
    assert interrupted, "no leaf turn was running when Sutra was killed"

    p.wait_status(ProjectStatus.READY, timeout=live.timeout(30, 1500))
    s = p.state
    assert [x.seq for x in p.events] == list(range(1, len(p.events) + 1))  # one unbroken log
    closed = {x.call_id: x for x in p.of_type(e.AgentCallFinished)}
    for cid in interrupted:
        assert closed[cid].error == "interrupted: Sutra restarted" and not closed[cid].ok
    assert all(u.state == UnitState.FINAL for u in s.units.values())
    assert not s.calls_in_flight
    if not live.real:
        assert [c.purpose for c in leaf_calls(p, POEM)] == ["start work", "improve"]  # work finished before the crash wasn't run again
        facts = leaf_calls(p, FACTS)
        assert [c.purpose for c in facts] == ["start work", "start work", "improve"] and facts[0].session_id == facts[1].session_id  # resumed the same session
        assert facts[1].seq > seq_at_kill
