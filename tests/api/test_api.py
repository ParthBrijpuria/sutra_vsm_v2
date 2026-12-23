"""The REST + WebSocket API (sutra/core/api.py) over a real engine with fakes for the runner,
workspace manager, deliverables and health check."""

from __future__ import annotations

import json
import sys
from types import SimpleNamespace
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from sutra.api.app import Services, create_app
from sutra.api.home import ProjectRegistry, load_settings
from sutra.core import documents as d
from sutra.core import events as e
from sutra.core.api import HealthStatus
from sutra.core.domain import Role
from sutra.core.protocols import AgentResult
from sutra.orchestrator import Engine
from sutra.orchestrator.sessions import session_id

BUDGET = {"cost_usd": 10.0, "turns": 600, "seconds": 7200}
BRIEF = {"kind": "goal_brief", "scope": "demo"}


class Runner:
    def __init__(self) -> None:
        self.cancelled: list = []

    async def run_turn(self, spec, turn, *, resume):
        return AgentResult(ok=True, session_id=spec.session_id, cost_usd=0.01, turns=1)

    async def cancel(self, project_id, unit_id=None):
        self.cancelled.append((project_id, unit_id))

    async def discover_connectors(self):
        return ["claude.ai Gmail", "claude.ai Slack"]


class Workspace:
    def __init__(self) -> None:
        self.rolled_back: list[str] = []

    async def ensure_layout(self):
        pass

    async def snapshot(self, label):
        return "c0ffee"

    async def diff(self, a, b):
        return f"diff {a}..{b}"

    async def rollback(self, to):
        self.rolled_back.append(to)


class Hosting:
    def can_host(self, workspace, item):
        return item.type == d.DeliverableType.WEB_APP

    def host(self, workspace, item):
        return "http://127.0.0.1:5555/"


class DeliverableRunner:
    def __init__(self) -> None:
        self.started: list = []
        self.kinds: list = []

    async def start(self, workspace, item, *, user_initiated, project_id="", index=0, kind="run"):
        self.started.append((item.name, user_initiated))
        self.kinds.append(kind)
        return SimpleNamespace(run_id=f"run-{len(self.started)}", project_id=project_id)


async def healthy():
    return HealthStatus(claude_cli_found=True, claude_cli_version="2.1.346", logged_in=True)


@pytest.fixture
def env(tmp_path, monkeypatch):
    home = tmp_path / "home"
    monkeypatch.setenv("SUTRA_HOME", str(home))
    return tmp_path, home


def make_app(tmp_path: Path, home: Path, ui_dir: Path | None = None, deliverable_runner=None):
    ws = Workspace()
    runner = Runner()
    revealed: list[Path] = []
    services = Services(
        engine=Engine(settings=load_settings(home), runner=runner, workspace_factory=lambda f, p: ws),
        registry=ProjectRegistry(home), home=home, ui_dir=ui_dir, hosting=Hosting(),
        deliverable_runner=deliverable_runner or DeliverableRunner(), show_in_folder=revealed.append, health=healthy,
        claude_projects_dir=tmp_path / "claude-projects")
    return create_app(services), services, ws, revealed


def create(client: TestClient, tmp_path: Path, name: str = "Demo", folder: str = "ws") -> dict:
    r = client.post("/api/projects", json={"name": name, "goal": "Build a demo", "workspace": str(tmp_path / folder),
                                           "budget": BUDGET, "goal_brief": BRIEF})
    assert r.status_code == 200, r.text
    return r.json()


def inject(client: TestClient, services: Services, pid: str, *events: e.EventBase) -> None:
    orch = services.engine.projects[pid]

    async def go():
        await orch.append(*events)
        await orch.idle()

    client.portal.call(go)


def base(client, services, pid):
    return dict(ts=services.engine.clock.now(), project_id=pid)


def test_health_and_connectors(env):
    tmp_path, home = env
    app, *_ = make_app(tmp_path, home)
    with TestClient(app) as client:
        assert client.get("/api/health").json()["claude_cli_version"] == "2.1.346"
        assert client.get("/api/connectors").json() == ["claude.ai Gmail", "claude.ai Slack"]


def test_create_list_and_read_projects(env):
    tmp_path, home = env
    app, services, *_ = make_app(tmp_path, home)
    with TestClient(app) as client:
        p = create(client, tmp_path)
        assert p["status"] == "intake" and p["last_event_seq"] == 3 and p["needs_approval"] == 0
        assert (tmp_path / "ws" / ".sutra" / "sutra.db").exists()
        assert json.loads((home / "projects.json").read_text())["projects"][0]["id"] == p["id"]
        assert [x["id"] for x in client.get("/api/projects").json()] == [p["id"]]
        assert client.get(f"/api/projects/{p['id']}").json()["name"] == "Demo"
        events = client.get(f"/api/projects/{p['id']}/events").json()
        assert [x["type"] for x in events] == ["project_created", "unit_created", "budget_allocated"]
        assert [x["seq"] for x in client.get(f"/api/projects/{p['id']}/events?after=2").json()] == [3]
        # one project per workspace
        r = client.post("/api/projects", json={"name": "Again", "goal": "g", "workspace": str(tmp_path / "ws"),
                                               "budget": BUDGET, "goal_brief": BRIEF})
        assert r.status_code == 409
        assert client.get("/api/projects/p-nope").status_code == 404


def test_projects_reopen_on_restart(env):
    tmp_path, home = env
    app, *_ = make_app(tmp_path, home)
    with TestClient(app) as client:
        p = create(client, tmp_path)
    app2, *_ = make_app(tmp_path, home)
    with TestClient(app2) as client:
        assert [x["id"] for x in client.get("/api/projects").json()] == [p["id"]]
        assert client.get(f"/api/projects/{p['id']}").json()["last_event_seq"] == 3


def test_websocket_sends_backlog_then_live(env):
    tmp_path, home = env
    app, *_ = make_app(tmp_path, home)
    with TestClient(app) as client:
        pid = create(client, tmp_path)["id"]
        with client.websocket_connect(f"/api/stream?project={pid}&after=1") as ws:
            frames = [json.loads(ws.receive_text()) for _ in range(3)]
            assert [f["kind"] for f in frames] == ["event", "event", "backlog_done"]
            assert [f["event"]["seq"] for f in frames[:2]] == [2, 3]
            client.post(f"/api/projects/{pid}/control", json={"action": "pause"})
            live = json.loads(ws.receive_text())
            assert live["kind"] == "event" and live["event"]["type"] == "project_paused"
        with client.websocket_connect("/api/stream?project=p-nope") as ws:
            with pytest.raises(Exception):
                ws.receive_text()


def test_intake_design_control_and_approvals(env):
    tmp_path, home = env
    app, services, ws, _ = make_app(tmp_path, home)
    with TestClient(app) as client:
        pid = create(client, tmp_path)["id"]
        assert client.post(f"/api/projects/{pid}/intake/answers", json={"answers": ["students"]}).status_code == 200
        assert services.engine.projects[pid].state.intake_answers == ["students"]
        r = client.post(f"/api/projects/{pid}/design", json={"approved": True})
        assert r.status_code == 409 and "no design" in r.json()["detail"]

        contract = d.Contract(id="k-root", unit_id="u-root", goal="g", acceptance=[],
                              budget=services.engine.projects[pid].state.budgets["u-root"].allocated)
        inject(client, services, pid, e.DesignProposed(**base(client, services, pid), unit_id="u-root",
                                                       analysis=d.S4Analysis(activities=[], drivers=[]),
                                                       contract=contract, structure=None))
        assert client.get(f"/api/projects/{pid}").json()["needs_approval"] == 1
        assert client.post(f"/api/projects/{pid}/design", json={"approved": True}).status_code == 200
        client.portal.call(services.engine.projects[pid].idle)
        assert client.get(f"/api/projects/{pid}").json()["status"] == "running"

        assert client.post(f"/api/projects/{pid}/control", json={"action": "pause", "unit_id": "u-x"}).status_code == 409
        assert client.post(f"/api/projects/{pid}/control", json={"action": "pause", "unit_id": "u-root"}).status_code == 200
        assert services.engine.projects[pid].state.units["u-root"].paused

        inject(client, services, pid, e.ApprovalRequested(
            **base(client, services, pid), unit_id="u-root", approval_id="ap-perm-1", kind=e.ApprovalKind.PERMISSION,
            title="Allow Bash?", detail="npm install", tool_name="Bash", tool_input={"command": "npm install"},
            options=["once", "unit", "run", "deny"]))
        r = client.post("/api/approvals/ap-perm-1", json={"approved": True, "scope": "run"})
        assert r.status_code == 200
        client.portal.call(services.engine.projects[pid].idle)
        assert services.engine.projects[pid].state.has_grant("Bash", "u-anything")
        assert client.post("/api/approvals/ap-perm-1", json={"approved": True}).status_code == 409
        assert client.post("/api/approvals/ap-missing", json={"approved": True}).status_code == 404


def test_follow_ups_and_change_request_edits(env):
    tmp_path, home = env
    app, services, *_ = make_app(tmp_path, home)
    with TestClient(app) as client:
        pid = create(client, tmp_path)["id"]
        fid = client.post(f"/api/projects/{pid}/follow-ups", json={"text": "Add dark mode"}).json()["follow_up_id"]
        assert client.post(f"/api/projects/{pid}/follow-ups/{fid}/reclassify",
                           json={"kind": "change_request"}).status_code == 200
        client.portal.call(services.engine.projects[pid].idle)
        state = services.engine.projects[pid].state
        cid = f"cr-{fid}"
        assert state.change_requests[cid].status.value == "queued"
        assert client.patch(f"/api/projects/{pid}/change-requests/{cid}", json={"text": "Add a dark theme"}).status_code == 200
        client.portal.call(services.engine.projects[pid].idle)
        assert state.change_requests[cid].text == "Add a dark theme"
        assert client.delete(f"/api/projects/{pid}/change-requests/{cid}").status_code == 200
        client.portal.call(services.engine.projects[pid].idle)
        assert state.change_requests[cid].status.value == "withdrawn"
        assert client.patch(f"/api/projects/{pid}/change-requests/{cid}", json={"text": "x"}).status_code == 409
        assert client.delete(f"/api/projects/{pid}/change-requests/cr-none").status_code == 409
        assert client.post(f"/api/projects/{pid}/follow-ups/f-none/reclassify", json={"kind": "question"}).status_code == 409


def test_settings_round_trip(env):
    tmp_path, home = env
    app, services, *_ = make_app(tmp_path, home)
    with TestClient(app) as client:
        s = client.get("/api/settings").json()
        assert s["max_concurrent_calls"] == 4 and s["models"]["s5"] == "opus"
        s["max_concurrent_calls"] = 2
        s["models"]["leaf"] = "haiku"
        s["organisation_policy"]["allowed_connectors"] = ["claude.ai Gmail"]
        assert client.put("/api/settings", json=s).status_code == 200
        assert services.engine.limiter.limit == 2 and services.engine.settings.models[Role.LEAF] == "haiku"
        assert load_settings(home).organisation_policy.allowed_connectors == ["claude.ai Gmail"]
        assert client.put("/api/settings", json={**s, "max_concurrent_calls": 0}).status_code == 422


def test_workspace_versions(env):
    tmp_path, home = env
    app, services, ws, _ = make_app(tmp_path, home)
    with TestClient(app) as client:
        pid = create(client, tmp_path)["id"]
        assert client.get(f"/api/projects/{pid}/diff?from=a&to=b").json() == {"diff": "diff a..b"}
        assert client.post(f"/api/projects/{pid}/rollback", json={"to_commit": "deadbee"}).status_code == 404
        inject(client, services, pid, e.WorkspaceSnapshotted(**base(client, services, pid), commit="abc1234",
                                                             label="final"))
        assert client.post(f"/api/projects/{pid}/rollback", json={"to_commit": "abc1234"}).status_code == 200
        client.portal.call(services.engine.projects[pid].idle)
        assert ws.rolled_back == ["abc1234"]
        assert services.engine.projects[pid].state.history[-1].type == "workspace_rolled_back"


def test_deliverables_report_and_transcript(env):
    tmp_path, home = env
    app, services, _, revealed = make_app(tmp_path, home)
    with TestClient(app) as client:
        pid = create(client, tmp_path)["id"]
        assert client.post(f"/api/projects/{pid}/deliverables/0/open").status_code == 404
        manifest = d.DeliverableManifest(summary="s", items=[
            d.DeliverableItem(name="App", type=d.DeliverableType.WEB_APP, entry_point="output/app",
                              serve_command="npm run dev", run_command="npm run dev"),
            d.DeliverableItem(name="Script", type=d.DeliverableType.SCRIPT, entry_point="output/s.py",
                              run_command="python output/s.py"),
            d.DeliverableItem(name="Escape", type=d.DeliverableType.OTHER, entry_point="../outside")])
        inject(client, services, pid, e.DeliverableManifestWritten(**base(client, services, pid), unit_id="u-root",
                                                                   manifest=manifest))
        assert client.post(f"/api/projects/{pid}/deliverables/0/open").json() == {"url": "http://127.0.0.1:5555/"}
        assert client.post(f"/api/projects/{pid}/deliverables/1/open").json() == {"url": None, "opened": False}
        assert client.post(f"/api/projects/{pid}/deliverables/1/reveal").status_code == 200
        assert revealed == [(tmp_path / "ws" / "output" / "s.py").resolve()]
        assert client.post(f"/api/projects/{pid}/deliverables/2/reveal").status_code == 409
        run = client.post(f"/api/projects/{pid}/deliverables/1/run").json()
        assert run["run_id"].startswith("run-")
        assert services.deliverable_runner.started == [("Script", True)]
        assert run == {"run_id": run["run_id"], "kind": "run", "url": None}
        assert client.post(f"/api/projects/{pid}/deliverables/9/run").status_code == 404

        assert client.get(f"/api/projects/{pid}/report").status_code == 404
        (tmp_path / "ws" / "output").mkdir(parents=True, exist_ok=True)
        (tmp_path / "ws" / "output" / "run-report.md").write_text("# Run report", encoding="utf-8")
        inject(client, services, pid, e.RunReportWritten(**base(client, services, pid), path="output/run-report.md"))
        assert client.get(f"/api/projects/{pid}/report").json() == {"markdown": "# Run report"}

        sid = session_id(pid, "u-root", Role.S5)
        folder = tmp_path / "claude-projects" / "C--ws-units-root"
        folder.mkdir(parents=True)
        (folder / f"{sid}.jsonl").write_text('{"type":"user","text":"hi"}\nnot json\n', encoding="utf-8")
        lines = client.get(f"/api/projects/{pid}/units/u-root/transcript").json()["lines"]
        assert lines == [{"role": "s5", "type": "user", "text": "hi"}]
        assert client.get(f"/api/projects/{pid}/units/u-x/transcript").status_code == 404


def test_serves_the_built_ui(env):
    tmp_path, home = env
    ui = tmp_path / "dist"
    (ui / "assets").mkdir(parents=True)
    (ui / "index.html").write_text("<html>sutra</html>", encoding="utf-8")
    (ui / "assets" / "app.js").write_text("console.log(1)", encoding="utf-8")
    app, *_ = make_app(tmp_path, home, ui_dir=ui)
    with TestClient(app) as client:
        assert client.get("/").text == "<html>sutra</html>"
        assert client.get("/projects/p-1").text == "<html>sutra</html>"  # single-page app routes
        assert client.get("/assets/app.js").text == "console.log(1)"
        assert client.get("/api/nothing").status_code == 404


def test_deliverable_run_streams_output_stops_and_keeps_a_log(env):
    from sutra.workspace.deliverables import DeliverableRunner as RealRunner

    tmp_path, home = env
    runner = RealRunner()
    app, services, _, _ = make_app(tmp_path, home, deliverable_runner=runner)
    runner.on_output = services.publish_run_output
    py = f'"{sys.executable}"'
    with TestClient(app) as client:
        pid = create(client, tmp_path)["id"]
        manifest = d.DeliverableManifest(summary="s", items=[
            d.DeliverableItem(name="Hello", type=d.DeliverableType.SCRIPT, entry_point="a.py",
                              run_command=f"{py} -c \"print('hello run')\""),
            d.DeliverableItem(name="Slow", type=d.DeliverableType.SCRIPT, entry_point="b.py",
                              run_command=f"{py} -c \"import time; print('started', flush=True); time.sleep(60)\"")])
        inject(client, services, pid, e.DeliverableManifestWritten(**base(client, services, pid), unit_id="u-root",
                                                                   manifest=manifest))
        with client.websocket_connect(f"/api/stream?project={pid}") as ws:
            while json.loads(ws.receive_text())["kind"] != "backlog_done":
                pass
            run_id = client.post(f"/api/projects/{pid}/deliverables/0/run").json()["run_id"]
            chunks = []
            while not any("hello run" in c["text"] for c in chunks):
                frame = json.loads(ws.receive_text())
                if frame["kind"] == "run_output":
                    assert frame["run_output"]["run_id"] == run_id  # the id the run route returned
                    chunks.append(frame["run_output"])
        client.portal.call(services.runs[run_id].wait)
        assert "hello run" in client.get(f"/api/projects/{pid}/deliverables/runs/{run_id}/log").json()["text"]

        slow = client.post(f"/api/projects/{pid}/deliverables/1/run").json()["run_id"]
        assert client.post(f"/api/projects/{pid}/deliverables/runs/{slow}/stop").json() == {"ok": True}
        assert "[stopped]" in client.get(f"/api/projects/{pid}/deliverables/runs/{slow}/log").json()["text"]
        assert client.post(f"/api/projects/{pid}/deliverables/runs/run-nope/stop").status_code == 404
        assert client.get(f"/api/projects/{pid}/deliverables/runs/run-nope/log").status_code == 404


def test_run_starts_a_serve_only_item_and_refuses_multi_line_commands(env):
    tmp_path, home = env
    app, services, _, _ = make_app(tmp_path, home)
    with TestClient(app) as client:
        pid = create(client, tmp_path)["id"]
        web = dict(type=d.DeliverableType.WEB_APP, entry_point="output/app")
        manifest = d.DeliverableManifest(summary="s", items=[
            d.DeliverableItem(name="Site", serve_command="python units/root/backend/server.py",
                              description="Open http://localhost:8000 after starting it", **web),
            d.DeliverableItem(name="Dev", serve_command="npx vite --port 5173", **web),
            d.DeliverableItem(name="Quiet", serve_command="node server.js", **web),
            d.DeliverableItem(name="Doc", type=d.DeliverableType.DOCUMENT, entry_point="output/r.md"),
            d.DeliverableItem(name="Two lines", type=d.DeliverableType.SCRIPT, entry_point="output/s.py",
                              run_command="echo one\necho two"),
            d.DeliverableItem(name="Bad setup", type=d.DeliverableType.SCRIPT, entry_point="output/s.py",
                              setup_steps=["pip install a\r\npip install b"], run_command="python output/s.py")])
        inject(client, services, pid, e.DeliverableManifestWritten(**base(client, services, pid), unit_id="u-root",
                                                                   manifest=manifest))
        runs = [client.post(f"/api/projects/{pid}/deliverables/{i}/run") for i in range(6)]
        assert [r.json()["url"] for r in runs[:3]] == ["http://localhost:8000", "http://localhost:5173/", None]
        assert all(r.json()["kind"] == "serve" for r in runs[:3])
        assert services.deliverable_runner.kinds == ["serve"] * 3
        assert runs[3].status_code == 409 and "no run or serve command" in runs[3].json()["detail"]
        assert all(r.status_code == 409 and "several lines" in r.json()["detail"] for r in runs[4:])
        assert len(services.deliverable_runner.started) == 3  # nothing multi-line was started


def test_serve_only_item_really_serves_with_the_real_runner(env):
    from sutra.workspace.deliverables import DeliverableRunner as RealRunner

    tmp_path, home = env
    runner = RealRunner()
    app, services, _, _ = make_app(tmp_path, home, deliverable_runner=runner)
    py = f'"{sys.executable}"'
    with TestClient(app) as client:
        pid = create(client, tmp_path)["id"]
        manifest = d.DeliverableManifest(summary="s", items=[d.DeliverableItem(
            name="App", type=d.DeliverableType.WEB_APP, entry_point="output/app",
            serve_command=f"{py} -c \"import time; print('serving on port 8123', flush=True); time.sleep(60)\"")])
        inject(client, services, pid, e.DeliverableManifestWritten(**base(client, services, pid), unit_id="u-root",
                                                                   manifest=manifest))
        r = client.post(f"/api/projects/{pid}/deliverables/0/run")
        assert r.status_code == 200 and r.json()["kind"] == "serve" and r.json()["url"] == "http://localhost:8123/"
        run_id = r.json()["run_id"]
        assert client.post(f"/api/projects/{pid}/deliverables/runs/{run_id}/stop").json() == {"ok": True}
        log_text = client.get(f"/api/projects/{pid}/deliverables/runs/{run_id}/log").json()["text"]
        assert "serving on port 8123" in log_text or "[stopped]" in log_text


def test_retry_route_refuses_what_is_not_a_driver_failure(env):
    tmp_path, home = env
    app, *_ = make_app(tmp_path, home)
    with TestClient(app) as client:
        pid = create(client, tmp_path)["id"]
        r = client.post(f"/api/projects/{pid}/units/u-root/retry", json={"failure_seq": 2})
        assert r.status_code == 409 and "not a driver failure" in r.json()["detail"]
        assert client.post(f"/api/projects/{pid}/units/u-x/retry", json={"failure_seq": 2}).status_code == 404


def test_held_unit_note_and_stop_routes(env):
    tmp_path, home = env
    app, services, _, _ = make_app(tmp_path, home)
    with TestClient(app) as client:
        pid = create(client, tmp_path)["id"]
        url = f"/api/projects/{pid}/units/u-root"
        assert client.post(f"{url}/note", json={"note": "try X"}).status_code == 409  # not held
        assert client.post(f"{url}/stop").status_code == 409
        assert client.post(f"/api/projects/{pid}/units/u-x/stop").status_code == 404
        before = next(p for p in client.get("/api/projects").json() if p["id"] == pid)["needs_approval"]

        def hold():
            inject(client, services, pid, e.UnitHeld(**base(client, services, pid), unit_id="u-root",
                                                     reason="I can't reach the payment API"))

        hold()
        orch = services.engine.projects[pid]
        assert orch.state.held["u-root"].reason == "I can't reach the payment API"
        listed = next(p for p in client.get("/api/projects").json() if p["id"] == pid)
        assert listed["needs_approval"] == before + 1  # a held unit needs the human: the project isn't idle
        assert client.post(f"{url}/note", json={"note": ""}).status_code == 422
        assert client.post(f"{url}/note", json={"note": "   "}).status_code == 422
        assert client.post(f"{url}/note", json={"note": " use the sandbox key "}).status_code == 200
        released = orch.state.history[-1]
        assert (released.type, released.by, released.note) == ("unit_released", "note", "use the sandbox key")
        assert "u-root" not in orch.state.held
        assert client.post(f"{url}/note", json={"note": "again"}).status_code == 409  # released already

        hold()
        assert client.post(f"{url}/stop").json()["ok"] is True
        released = next(x for x in reversed(orch.state.history) if x.type == "unit_released")  # the project may have ended since
        assert (released.by, orch.state.held) == ("stop", {})


def test_design_view_and_edited_structure_routes(env):
    tmp_path, home = env
    app, services, ws, _ = make_app(tmp_path, home)
    with TestClient(app) as client:
        pid = create(client, tmp_path)["id"]
        assert client.get(f"/api/projects/{pid}/design").status_code == 404
        assert client.post(f"/api/projects/{pid}/intake/answers",
                           json={"answers": [], "notes": "three parts"}).status_code == 200
        assert services.engine.projects[pid].state.intake_notes == "three parts"
        budget = services.engine.projects[pid].state.budgets["u-root"].allocated
        contract = d.Contract(id="k-root", unit_id="u-root", goal="g", acceptance=[], budget=budget)
        warning = d.DesignWarning(code="too_few_units", text="One unit can't split", fixes=[
            d.QuickFix(kind=d.QuickFixKind.SUTRA_DECIDES, label="Let Sutra decide")])
        inject(client, services, pid, e.DesignProposed(**base(client, services, pid), unit_id="u-root",
                                                       analysis=d.S4Analysis(activities=[], drivers=[]),
                                                       contract=contract, structure=None, warnings=[warning]))
        view = client.get(f"/api/projects/{pid}/design").json()
        assert view["approval_id"] and view["structure"] == {"split": False, "units": []}
        assert view["warnings"][0]["actions"][0]["request"]["sutra_decides"] is True
        r = client.post(f"/api/projects/{pid}/design",
                        json={"approved": True, "structure": {"split": True, "units": [{"title": "Only"}]}})
        assert r.status_code == 409 and "at least two" in r.json()["detail"]
        r = client.post(f"/api/projects/{pid}/design", json={"approved": True, "structure": {
            "split": True, "units": [{"title": "A", "goal": "a"}, {"title": "B", "goal": "b"}]}})
        assert r.status_code == 200
        client.portal.call(services.engine.projects[pid].idle)
        s = services.engine.projects[pid].state
        assert s.project.status.value == "running" and s.design_decision.structure.units[1].title == "B"


def test_observer_routes_and_frame(env):
    """docs/observer.md API: flow, summary, threads, cap and the raw `observer` WS frame (no runner: no CLI)."""
    tmp_path, home = env
    app, services, *_ = make_app(tmp_path, home)
    with TestClient(app) as client:
        pid = create(client, tmp_path)["id"]
        r = client.get(f"/api/projects/{pid}/observer/flow")
        assert r.status_code == 200, r.text
        flow = r.json()
        assert flow["lanes"][0]["lane_id"] == "you" and flow["meter"] == {"spent_usd": 0.0, "cap_usd": 1.0,
                                                                            "capped": False}
        assert (tmp_path / "ws" / ".sutra" / "observer.db").exists()
        assert client.get(f"/api/projects/{pid}/observer/flow?level=u-nope").status_code == 404
        assert client.get(f"/api/projects/{pid}/observer/calls/c-nope/summary").status_code == 404
        assert client.get(f"/api/projects/{pid}/observer/threads?place=run").json() == {"messages": []}
        assert client.get(f"/api/projects/{pid}/observer/threads?place=elsewhere").status_code == 422
        assert client.post(f"/api/projects/{pid}/observer/threads", json={"question": "why?"}).status_code == 503
        assert client.post(f"/api/projects/{pid}/observer/cap", json={"add_usd": 1}).json()["cap_usd"] == 2.0
        with client.websocket_connect(f"/api/stream?project={pid}&after=999") as ws:
            assert json.loads(ws.receive_text())["kind"] == "backlog_done"
            services.observer.publish(pid, "meter", meter={"spent_usd": 0, "cap_usd": 2, "capped": False})
            frame = json.loads(ws.receive_text())
            assert frame["type"] == "observer" and frame["kind"] == "meter" and frame["project_id"] == pid
