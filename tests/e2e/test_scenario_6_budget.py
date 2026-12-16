"""Scenario 6: budget exhaustion -> failure view -> a fixing change request -> resume (Q21, Q59, Q63).

The project's budget runs out while the root works (it is one leaf unit). The low-budget signal
asks the human, who chooses to continue; with nothing left the engine fails the project
("Out of budget: ..."). Root S4 writes the failure analysis and the run report. The user then
sends one of its suggested fixes as a change request with a top-up; once approved the project
runs again from where it stopped and reaches Ready.

Fake mode scripts that path (it runs out of money). Real mode runs out of turns, which doesn't depend on the
model's price: 15 turns, while the leaf's first call alone takes about 20. A call is never cut off by the
budget, so that call overshoots, and the next call (the root audit) finds no turns left.
"""

from __future__ import annotations

import os

from sutra.core import events as e
from sutra.core.domain import ProjectStatus, UnitState

from .live import COST_CAP_ENV, Approver, live, manifest, step, write_files  # noqa: F401  (live is the fixture)

ROOT = "u-root"
ROOT_CRITERIA = ("a1", "root-manifest", "root-usage")
BUDGET = {"cost_usd": 1.0, "turns": 100, "seconds": 3600}
TOP_UP = {"cost_usd": 0.5, "turns": 50, "seconds": 1800}
# Generous money, few turns: the whole real run costs about $0.10 on haiku (s6a), its leaf's first call took 22 turns.
REAL_BUDGET = {"cost_usd": 1.0, "turns": 15, "seconds": 1800}
# The top-up first pays back the overshoot (the turns spent past 15), then the fix: classification, change impact,
# the leaf (20+ turns) and the audit. 150 turns leaves room for a second leaf turn or a rework.
REAL_TOP_UP = {"cost_usd": 0.5, "turns": 150, "seconds": 2400}
REAL_CAP = 2.5  # the cap counts everything spent, not the budget: the budget and the top-up together are $1.50
REAL_BRIEF = "One unit: the root writes the guide itself. Don't split the work."

GOAL = "Write a short guide to brewing green tea in output/guide.md"
REAL_GOAL = ("Write output/guide.md: a thorough, 3,000-word guide to brewing green tea, with ten sections (history, "
             "varieties, water, temperature, timing, vessels, re-steeping, storage, food pairing, mistakes), "
             "each with a worked example. Also write output/deliverable.json listing it as a document.")
FIX = "Make output/guide.md a short 150-word guide instead, and finish it."

AUDIT_PASS = {"unit_id": ROOT, "level": "root", "passed": True, "summary": "guide checked",
              "results": [{"criterion_id": c, "passed": True, "evidence": "read it"} for c in ROOT_CRITERIA],
              "rework_for": []}


def fake_script() -> list[dict]:
    return [
        step("s5", ROOT, "intake questions",
             structured={"questions": [{"question": "Who is it for?", "why": "tone"}]}),
        step("s5", ROOT, "identity", structured={
            "tascoi": {"transformation": "Curiosity into a brewed cup", "actors": ["Sutra"], "suppliers": ["User"],
                       "customers": ["Tea beginners"], "owners": ["User"], "interveners": ["Policy"]},
            "statement": "Turns a beginner's curiosity into a well-brewed cup of green tea."}),
        step("s4", ROOT, "activities", structured={
            "activities": [{"name": "Write", "description": "Write the guide"}], "drivers": [], "notes": ""}),
        step("s3", ROOT, "first structure", structured={
            "root_goal": "A short green tea guide", "split": False,
            "root_acceptance": [{"id": "a1", "description": "guide.md explains brewing", "check": ""}]}),
        # the leaf's first turn uses up everything that is left (the CLI stops at the cost ceiling)
        step("leaf", ROOT, "start work", ok=False, error_kind="budget", cost=0.96, turns=12),
        step("s4", ROOT, "failure analysis", structured={
            "failed_unit_ids": [ROOT], "completed_unit_ids": [], "cause": "The guide was too long for the budget",
            "suggestions": [{"title": "Shorten it", "change_request": FIX}]}),
        step("s5", ROOT, "classify follow-up", structured={"kind": "change_request", "reason": "asks for a change"}),
        step("leaf", ROOT, "change request", tools=[
            ("submit_deliverable", {"summary": "Short guide written", "paths": ["output/guide.md"]})]),
        step("s3*", ROOT, "audit", structured=AUDIT_PASS),
    ]


def test_scenario_6_budget_exhaustion_then_fix(live):
    if live.real and not os.environ.get(COST_CAP_ENV):
        live.cap = max(live.cap, REAL_CAP)
    srv = live.server(fake_script=fake_script())
    ws = live.workspace()
    if not live.real:  # what the scripted leaf "wrote"
        write_files(ws / "units/root", {"output/guide.md": "# Green tea\nUse water at 80 C for 2 minutes.\n",
                                        "output/deliverable.json": manifest("output/guide.md")})
    srv.start()
    # The human declines more budget when told it is low: "deny" for a unit with a parent (no grant, so it
    # fails even if a real run splits), which becomes "continue" at the root (no grant from anywhere).
    # Either way the project fails out of budget instead of being rescued by a grant.
    approver = Approver(intake_answers=["Beginners"], signals={"low_budget": "deny"})
    p = live.create_project(srv, goal=REAL_GOAL if live.real else GOAL,
                            budget=REAL_BUDGET if live.real else BUDGET, approver=approver,
                            brief=REAL_BRIEF if live.real else "")

    p.wait_status(ProjectStatus.FAILED, timeout=live.timeout(30, 1200))
    s = p.state
    reason = p.of_type(e.ProjectStatusChanged)[-1].reason
    assert reason.startswith("Out of budget: "), reason
    if live.real:
        assert reason.endswith("(no turns left)"), reason
    else:
        assert reason == "Out of budget: Root (no cost budget left)"
    # Guaranteed in real mode too: even when one turn goes from above the threshold straight to zero, the
    # engine raises the low-budget signal and waits for the human before it fails the project (MeteredRunner:
    # fail_out_of_budget only after the signal is decided). At the root, low on turns with money left, the signal
    # offers grant / continue / stop; the Approver's "deny" isn't offered there and becomes "continue".
    signals = [x for x in s.signals.values() if x.trigger == e.AlgedonicTrigger.LOW_BUDGET]
    assert signals, "the human was asked before the project failed"
    failed_at = p.of_type(e.ProjectStatusChanged)[-1].seq
    assert min(x.seq for x in signals) < failed_at
    assert all(not a.pending for a in s.approvals.values() if a.request.kind == e.ApprovalKind.SIGNAL)

    # the failure view: what failed, why, and fixes the user can send as change requests
    p.wait_for(lambda q: q.state.failure is not None and q.state.run_report_path,
               "the failure analysis and run report", timeout=live.timeout(20, 300))
    analysis = p.of_type(e.FailureAnalysed)[-1].analysis
    assert analysis.suggestions and analysis.cause
    spent_at_failure = p.spent()

    fix = analysis.suggestions[0].change_request if live.real else FIX
    fid = p.follow_up(fix, budget=REAL_TOP_UP if live.real else TOP_UP)
    p.wait_for(lambda q: any(isinstance(x, e.ChangeRequestStarted) for x in q.events),
               "the change request to start", timeout=live.timeout(20, 300))
    topped = p.of_type(e.BudgetToppedUp)[-1]
    assert topped.unit_id == ROOT and topped.amount.cost_usd == (REAL_TOP_UP if live.real else TOP_UP)["cost_usd"]

    p.wait_status(ProjectStatus.READY, timeout=live.timeout(30, 1500))
    s = p.state
    assert s.root.state == UnitState.FINAL
    cr = next(c for c in s.change_requests.values() if c.follow_up_id == fid)
    assert cr.status.value == "completed"
    assert s.manifest is not None
    assert p.spent() > spent_at_failure  # the work resumed on the top-up
    if not live.real:
        # intake 4 x 0.01 + 0.96 (exhausted) + failure analysis, classification, change, audit
        assert abs(p.spent() - 1.04) < 1e-6
