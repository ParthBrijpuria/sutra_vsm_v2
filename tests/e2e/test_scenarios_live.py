"""Scenarios 1, 2, 3, 4 and 7 through the real `sutra` command (Engine's `live.py`).

- [fake]: `sutra --fake` with the scenario's script, over REST: proves the same path end to end
  through the CLI, API and SQLite store, not just in-process (`test_scenarios_fake.py`).
- [real] (SUTRA_REAL_CLI=1): the scenario's goal text, brief and budget through the real Claude
  Code CLI. The scenario's `check` judges the run; on failure live.py saves the event log, the
  server log and the CLI transcripts under .sutra/e2e-artifacts/<test>/ for prompt tuning.

The cost cap is raised to 1.25x the scenario's own budget unless SUTRA_E2E_COST_CAP is set; the
project budget is the real limit, the cap a backstop.
"""

from __future__ import annotations

import os

import pytest

from sutra.core.domain import ProjectStatus

from .harness import Scenario as Spec
from .harness import write_files
from .live import COST_CAP_ENV, Approver, Project, live  # noqa: F401  (live is the fixture)
from .scenarios import SCENARIOS

SESSION_RACE = pytest.mark.xfail(strict=False, reason="Engine: resume decided before AgentCallFinished is applied "
                                                      "(see test_scenarios_fake.py)")
PARAMS = [pytest.param(s, id=s.key, marks=[SESSION_RACE] if s.key == "s3-midsplit" else []) for s in SCENARIOS]


def _create(live, srv, spec: Spec) -> Project:  # noqa: F811
    """Like live.create_project, but with the scenario's own brief (scope and a list of rules)."""
    summary = srv.api.post("/api/projects", {
        "name": spec.title, "goal": spec.goal, "workspace": str(live.workspace()),
        "budget": spec.budget.model_dump(mode="json"),
        "goal_brief": spec.brief().model_dump(mode="json"),
    })
    project = Project(srv, summary["id"], Approver(intake_answers=list(spec.intake_answers)), live.cap)
    live.projects.append(project)
    return project


def _done(p: Project, follow_ups: list) -> bool:
    s = p.state
    return (s.project.status == ProjectStatus.READY and not follow_ups and not s.pending_approvals()
            and not s.queued_change_requests()
            and not any(c.status.value == "running" for c in s.change_requests.values()))


@pytest.mark.parametrize("spec", PARAMS)
def test_scenario_live(live, spec: Spec):  # noqa: F811
    if not os.environ.get(COST_CAP_ENV):
        live.cap = max(live.cap, round(spec.budget.cost_usd * 1.25, 2))
    script = [dict(s) for s in spec.script]
    for s in script:  # follow-ups are polled over HTTP: a slow turn must outlast a few polls
        if s.get("delay_ms"):
            s["delay_ms"] = max(s["delay_ms"], 3000)
    srv = live.server(fake_script=script)
    if not live.real:
        write_files(live.workspace(), spec.files)
    srv.start()
    p = _create(live, srv, spec)

    pending = list(spec.follow_ups)

    def progressed(proj: Project) -> bool:
        if proj.status == ProjectStatus.FAILED:
            return True
        for item in list(pending):
            when, text = item
            if when(proj.state):
                pending.remove(item)
                proj.follow_up(text)
        return _done(proj, pending)

    p.wait_for(progressed, f"scenario {spec.key} to reach Ready", timeout=live.timeout(60, spec.real_timeout_s))
    assert p.status == ProjectStatus.READY, [f"{ev.seq} {ev.type}" for ev in p.events[-10:]]
    spec.check(p.state)
