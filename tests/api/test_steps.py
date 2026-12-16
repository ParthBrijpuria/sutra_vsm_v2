"""Live steps and per-call transcripts for the role panel (docs/vsm-view.md): the engine names each call
for the runner, steps are read back per call or by time, streamed as `agent_step` frames, and a call's
transcript is its slice of the session."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

from sutra.core import events as e
from sutra.core.api import AgentStep
from sutra.core.domain import Role
from sutra.core.protocols import AgentResult, AgentTurn
from sutra.orchestrator.sessions import session_id
from sutra.runner.claude import cwd_slug
from sutra.runner.steps import current_call_id
from tests.orchestrator.fakes import FnDriver

from .test_api import base, create, env, inject, make_app  # noqa: F401  (env is a fixture)

T0 = datetime(2026, 12, 17, 9, 0, tzinfo=timezone.utc)


def step(pid: str, call_id: str, index: int, at: datetime, summary: str = "", kind: str = "tool") -> AgentStep:
    return AgentStep(project_id=pid, unit_id="u-root", role=Role.LEAF, call_id=call_id, index=index, ts=at,
                     kind=kind, tool="Bash" if kind == "tool" else "", summary=summary or f"step {index}")


class SteppingRunner:
    """Like the real runner: names its steps with the engine's call id (`current_call_id()`)."""

    def __init__(self, services) -> None:
        self.services = services
        self.call_ids: list[str | None] = []

    async def run_turn(self, spec, turn, *, resume):
        cid = current_call_id()
        self.call_ids.append(cid)
        for i, text in enumerate(["npm test", "all passed"]):
            await self.services.steps(AgentStep(
                project_id=spec.project_id, unit_id=spec.unit_id, role=spec.role, call_id=cid, index=i,
                ts=datetime.now(timezone.utc), kind="tool" if i == 0 else "result", tool="Bash", summary=text,
                ok=None if i == 0 else True))
        return AgentResult(ok=True, session_id=spec.session_id, cost_usd=0.01, turns=1)

    async def cancel(self, project_id, unit_id=None):
        pass

    async def discover_connectors(self):
        return []


def test_steps_are_named_with_the_engines_call_id_and_read_back_per_call(env):
    tmp_path, home = env
    app, services, *_ = make_app(tmp_path, home)
    runner = services.engine.runner = SteppingRunner(services)

    async def work(event, view, runner_):
        await runner_.call(Role.LEAF, "You are the leaf.", AgentTurn(prompt="Test it.", purpose="work"))

    services.engine.drivers.append(FnDriver(Role.LEAF, ["progress_reported"], work))
    with TestClient(app) as client:
        pid = create(client, tmp_path)["id"]
        inject(client, services, pid, e.ProgressReported(**base(client, services, pid), unit_id="u-root", text="go"))
        [call] = client.get(f"/api/projects/{pid}/units/u-root/calls").json()["calls"]
        assert runner.call_ids == [call["call_id"]]
        got = client.get(f"/api/projects/{pid}/calls/{call['call_id']}/steps").json()["steps"]
        assert [(s["index"], s["kind"], s["summary"], s["ok"]) for s in got] == [
            (0, "tool", "npm test", None), (1, "result", "all passed", True)]
        assert client.get(f"/api/projects/{pid}/calls/c-nope/steps").status_code == 404


def test_steps_in_a_time_range_for_the_scrubber(env):
    tmp_path, home = env
    app, services, *_ = make_app(tmp_path, home)
    with TestClient(app) as client:
        pid = create(client, tmp_path)["id"]
        for i in range(4):
            client.portal.call(services.steps, step(pid, "c-1", i, T0 + timedelta(seconds=10 * i)))
        url = f"/api/projects/{pid}/steps"
        assert len(client.get(url).json()["steps"]) == 4
        mid = client.get(url, params={"since_ts": (T0 + timedelta(seconds=10)).isoformat(),
                                      "until_ts": (T0 + timedelta(seconds=30)).isoformat()}).json()
        assert [s["index"] for s in mid["steps"]] == [1, 2] and mid["truncated"] is False
        capped = client.get(url, params={"limit": 3}).json()
        assert len(capped["steps"]) == 3 and capped["truncated"] is True
        assert client.get(url, params={"unit_id": "u-other"}).json()["steps"] == []
        assert client.get("/api/projects/p-nope/steps").status_code == 404


def test_steps_stream_live_and_running_calls_steps_follow_the_backlog(env):
    tmp_path, home = env
    app, services, *_ = make_app(tmp_path, home)
    with TestClient(app) as client:
        pid = create(client, tmp_path)["id"]
        inject(client, services, pid, e.AgentCallStarted(**base(client, services, pid), unit_id="u-root",
                                                         call_id="c-run", role=Role.LEAF, session_id="s-1",
                                                         model="haiku", purpose="work"))
        client.portal.call(services.steps, step(pid, "c-run", 0, T0, "earlier step"))
        with client.websocket_connect(f"/api/stream?project={pid}") as ws:
            while json.loads(ws.receive_text())["kind"] != "backlog_done":
                pass
            first = json.loads(ws.receive_text())  # the running call's steps so far
            assert (first["kind"], first["agent_step"]["summary"]) == ("agent_step", "earlier step")
            client.portal.call(services.steps, step("p-other", "c-x", 0, T0, "another project"))
            client.portal.call(services.steps, step(pid, "c-run", 1, T0, "live step"))
            live = json.loads(ws.receive_text())
            assert (live["kind"], live["agent_step"]["summary"], live["agent_step"]["call_id"]) == (
                "agent_step", "live step", "c-run")


def write_transcript(path, lines):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(json.dumps(x) for x in lines), encoding="utf-8")


def line(kind: str, at: datetime, content) -> dict:
    return {"type": kind, "timestamp": at.isoformat().replace("+00:00", "Z"), "message": {"content": content}}


def test_a_calls_transcript_is_its_slice_of_the_session(env):
    tmp_path, home = env
    app, services, *_ = make_app(tmp_path, home)
    with TestClient(app) as client:
        pid = create(client, tmp_path)["id"]
        b = dict(project_id=pid, unit_id="u-root", role=Role.LEAF)
        inject(client, services, pid,
               e.AgentCallStarted(ts=T0, call_id="c-1", session_id="s-1", model="haiku", purpose="work", **b),
               e.AgentCallFinished(ts=T0 + timedelta(minutes=1), call_id="c-1", ok=True, cost_usd=0.01, turns=2,
                                   duration_ms=60000, **b))
        cwd = tmp_path / "ws" / "units" / "root"
        write_transcript(services.claude_projects_dir / cwd_slug(cwd) / "s-1.jsonl", [
            line("user", T0 - timedelta(minutes=5), "an earlier call's message"),
            line("user", T0 + timedelta(seconds=1), "Write the guide."),
            line("assistant", T0 + timedelta(seconds=5), [
                {"type": "text", "text": "Writing it now."},
                {"type": "tool_use", "id": "t1", "name": "Write", "input": {"file_path": str(cwd / "output/g.md")}}]),
            line("user", T0 + timedelta(seconds=6), [{"type": "tool_result", "tool_use_id": "t1", "content": "ok"}]),
            line("assistant", T0 + timedelta(minutes=3), [{"type": "text", "text": "a later call"}]),
        ])
        got = client.get(f"/api/projects/{pid}/calls/c-1/transcript").json()
        assert (got["scope"], got["found"], got["session_id"]) == ("call", True, "s-1")
        texts = [it["text"] for it in got["items"]]
        assert texts[0] == "Write the guide." and "Writing it now." in texts
        assert not any("earlier" in t or "later" in t for t in texts)
        [tool] = [it for it in got["items"] if it["kind"] == "tool"]
        assert tool["tool"] == "Write" and tool["ok"] is True and "output/g.md" in tool["text"]
        assert client.get(f"/api/projects/{pid}/calls/c-nope/transcript").status_code == 404


def test_a_call_with_no_transcript_says_so(env):
    tmp_path, home = env
    app, services, *_ = make_app(tmp_path, home)
    with TestClient(app) as client:
        pid = create(client, tmp_path)["id"]
        inject(client, services, pid, e.AgentCallStarted(ts=T0, project_id=pid, unit_id="u-root", role=Role.S3,
                                                         call_id="c-2", session_id="s-none", model="m", purpose="p"))
        got = client.get(f"/api/projects/{pid}/calls/c-2/transcript").json()
        assert (got["found"], got["items"]) == (False, [])


def test_the_unit_transcript_route_returns_normalised_items(env):
    tmp_path, home = env
    app, services, *_ = make_app(tmp_path, home)
    with TestClient(app) as client:
        pid = create(client, tmp_path)["id"]
        cwd = tmp_path / "ws" / "units" / "root"
        write_transcript(services.claude_projects_dir / cwd_slug(cwd) / f"{session_id(pid, 'u-root', Role.S3)}.jsonl",
                         [line("user", T0, "Plan the work."), line("assistant", T0, [{"type": "text", "text": "Ok."}])])
        got = client.get(f"/api/projects/{pid}/units/u-root/transcript").json()
        assert [(it["session_role"], it["role"], it["text"]) for it in got["items"]] == [
            ("s3", "user", "Plan the work."), ("s3", "assistant", "Ok.")]
        assert len(got["lines"]) == 2 and "deprecated" in got
