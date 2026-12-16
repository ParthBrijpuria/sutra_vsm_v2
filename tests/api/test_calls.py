"""The role panel's routes (docs/vsm-view.md): a unit's calls by role, and what each call was sent."""

from __future__ import annotations

from fastapi.testclient import TestClient

from sutra.core import events as e
from sutra.core.domain import Role
from sutra.core.protocols import AgentTurn
from tests.orchestrator.fakes import FnDriver

from .test_api import base, create, env, inject, make_app  # noqa: F401  (env is a fixture)


def drivers():
    async def work(event, view, runner):
        await runner.call(Role.LEAF, "You are the leaf of Root.", AgentTurn(prompt=f"Do: {event.text}", purpose="work"))
        return [e.DeliverableSubmitted(ts=event.ts, project_id=view.project.id, unit_id=view.unit.id, summary="done")]

    async def audit(event, view, runner):
        await runner.call(Role.S3_STAR, "You are the auditor.", AgentTurn(
            prompt="Audit it.", purpose="audit", json_schema={"type": "object"}))
        return []

    return [FnDriver(Role.LEAF, ["progress_reported"], work), FnDriver(Role.S3_STAR, ["deliverable_submitted"], audit)]


def run_two_calls(client, services, pid):
    services.engine.drivers.extend(drivers())
    inject(client, services, pid, e.ProgressReported(**base(client, services, pid), unit_id="u-root", text="write"))


def test_a_units_calls_by_role(env):
    tmp_path, home = env
    app, services, *_ = make_app(tmp_path, home)
    with TestClient(app) as client:
        pid = create(client, tmp_path)["id"]
        assert client.get(f"/api/projects/{pid}/units/u-root/calls").json() == {"calls": []}
        run_two_calls(client, services, pid)
        calls = client.get(f"/api/projects/{pid}/units/u-root/calls").json()["calls"]
        assert [(c["role"], c["purpose"], c["ok"], c["turns"]) for c in calls] == [
            ("leaf", "work", True, 1), ("s3*", "audit", True, 1)]
        leaf, audit = calls
        assert leaf["model"] and leaf["session_id"] and leaf["finished_at"] and leaf["cost_usd"] == 0.01
        history = services.engine.projects[pid].state.history
        produced = [x.type for x in history if leaf["started_seq"] <= x.seq <= leaf["events_to_seq"]
                    and x.unit_id == "u-root"]
        assert produced[0] == "agent_call_started" and "deliverable_submitted" in produced
        assert "agent_call_started" not in produced[1:]  # stops before the audit's call
        assert audit["events_to_seq"] == history[-1].seq  # the last call runs to the end of the log
        only = client.get(f"/api/projects/{pid}/units/u-root/calls", params={"role": "s3*"}).json()["calls"]
        assert [c["call_id"] for c in only] == [audit["call_id"]]
        assert client.get(f"/api/projects/{pid}/units/u-root/calls", params={"role": "s9"}).status_code == 422
        assert client.get(f"/api/projects/{pid}/units/u-x/calls").status_code == 404


def test_each_call_records_what_it_was_sent(env):
    tmp_path, home = env
    app, services, *_ = make_app(tmp_path, home)
    with TestClient(app) as client:
        pid = create(client, tmp_path)["id"]
        run_two_calls(client, services, pid)
        leaf, audit = client.get(f"/api/projects/{pid}/units/u-root/calls").json()["calls"]
        sent = client.get(f"/api/projects/{pid}/calls/{leaf['call_id']}/prompt").json()
        assert sent["system_prompt"] == "You are the leaf of Root." and sent["message"] == "Do: write"
        assert (sent["role"], sent["unit_id"], sent["resume"], sent["json_schema"]) == ("leaf", "u-root", False, None)
        assert sent["session_id"] == leaf["session_id"]
        sent = client.get(f"/api/projects/{pid}/calls/{audit['call_id']}/prompt").json()
        assert (sent["system_prompt"], sent["message"], sent["json_schema"]) == (
            "You are the auditor.", "Audit it.", {"type": "object"})
        assert client.get(f"/api/projects/{pid}/calls/c-nope/prompt").status_code == 404
