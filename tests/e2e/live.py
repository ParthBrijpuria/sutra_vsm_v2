"""The live e2e harness: runs the real `sutra` command in a subprocess and drives it over the
REST API, the way the UI does. (tests/e2e/harness.py is VSM's in-process FakeRunner driver.)

- `mode="fake"`: `sutra --fake <script>` (Runtime's FakeRunner; no Claude CLI, no cost).
- `mode="real"`: `sutra` with the real Claude Code CLI. Only when `SUTRA_REAL_CLI=1`.

Each scenario gets a temporary `SUTRA_HOME` and workspace, a hard cost cap (default $1.50,
`SUTRA_E2E_COST_CAP` overrides) that cancels the project and fails the test when crossed, and
an `Approver` that answers intake questions and approvals the way the scenario asks. On
failure the conftest saves the event log, the server log and the CLI transcripts under
`.sutra/e2e-artifacts/<scenario>/`.

Reusing it (import the fixture into your test module so pytest finds it):

    from .live import Approver, live, manifest, step, write_files  # noqa: F401  (live is the fixture)

    def test_my_scenario(live):                # runs as [fake] always, [real] with SUTRA_REAL_CLI=1
        srv = live.server(fake_script=[step("s5", "u-root", "intake questions", structured=...), ...])
        srv.start()
        p = live.create_project(srv, goal="...", budget={"cost_usd": 0.5, "turns": 60, "seconds": 1800},
                                approver=Approver(signals={"low_budget": "deny"}))
        p.wait_status(ProjectStatus.READY, timeout=live.timeout(60, 1200))
        assert p.state.root.state == UnitState.FINAL     # p.state is the engine's own projection

- `live.real` tells the two modes apart: put fake-only setup (files a scripted session would
  have written, `write_files`) and real-only goals behind it.
- `Project.tick()` (called by every wait) folds new events, enforces the cost cap, answers the
  intake questions and decides approvals with the `Approver`; `wait_for(pred, what, timeout)`
  waits for any condition on the project.
- `srv.kill()` is a crash (the whole process tree, no graceful shutdown); `srv.start()` again
  restarts on the same home, and `live.reattach(project, srv)` follows the project from seq 1.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

from sutra.core import events as e
from sutra.core.domain import ProjectStatus
from sutra.core.events import parse_event
from sutra.store.projection import ApprovalView, ProjectState

REPO = Path(__file__).resolve().parents[2]
ARTIFACTS = REPO / ".sutra" / "e2e-artifacts"
REAL = os.environ.get("SUTRA_REAL_CLI") == "1"
COST_CAP_ENV = "SUTRA_E2E_COST_CAP"
DEFAULT_COST_CAP = 1.50
POLL_SECONDS = 0.2


def cost_cap() -> float:
    return float(os.environ.get(COST_CAP_ENV) or DEFAULT_COST_CAP)


class CostCapExceeded(AssertionError):
    pass


class ScenarioTimeout(AssertionError):
    pass


class ApprovalLoop(AssertionError):
    """The run keeps asking the human the same thing: fail fast instead of answering forever."""


class UnitHeldFailure(AssertionError):
    """A unit is held waiting for a human's note and the scenario gave none: fail fast with its reason."""


class DriverFailure(AssertionError):
    """A role driver failed again after the harness retried it (or can't be retried): fail fast with its error."""


# ---------------------------------------------------------------- fake scripts
def step(role: str, unit: str | None = None, purpose: str | None = None, *, structured: Any = None,
         tools: tuple = (), cost: float = 0.01, turns: int = 1, ok: bool = True, error_kind: str | None = None,
         repeat: bool = False, delay_ms: int = 0, **match: Any) -> dict:
    """One FakeRunner step (fixtures/fake_cli/README.md)."""
    m: dict[str, Any] = {"role": role, **match}
    if unit:
        m["unit_id"] = unit
    if purpose:
        m["purpose"] = purpose
    result: dict[str, Any] = {"ok": ok, "turns": turns, "cost_usd": cost, "duration_ms": 1000}
    if structured is not None:
        result["structured"] = structured.model_dump(mode="json") if hasattr(structured, "model_dump") else structured
    if not ok:
        result["error_kind"] = error_kind or "crash"
        result["error"] = f"{result['error_kind']} error"
    out: dict[str, Any] = {"match": m, "result": result, "repeat": repeat,
                           "tool_calls": [{"tool": t, "input": i} for t, i in tools]}
    if delay_ms:
        out["delay_ms"] = delay_ms
    return out


# ---------------------------------------------------------------- approvals
@dataclass
class Approver:
    """Answers the human-in-the-loop steps for a scenario.

    - intake questions: `intake_answers` (padded with "No preference")
    - design: approve when `design` is True; leave pending when None
    - permissions: approve with `permission_scope` ("once" | "unit" | "run"), or deny when None
    - signals: `signals[trigger]` is the choice ("grant", "deny", "continue", "stop"); a trigger not
      listed uses `default_signal`; None leaves it pending
    - change requests: approve when `change_requests` is True
    - held units (`UnitHeld`): sent `held_notes[unit_id]`, else `held_note`; with neither the run fails at
      once (`UnitHeldFailure`, with the unit's reason). A held unit is never stopped by the harness
    - driver failures (`DriverFailed`): retried via POST /units/{uid}/retry, as the UI's Retry button does, up to
      `driver_retries` times per (unit, role); one more failure, or one that isn't retryable, fails the run at
      once (`DriverFailure`, with the error and the last events; the project is cancelled)
    - loop guard: more than `max_same` approvals of the same kind and title for one unit, or more than
      `max_total` in all, fail the run (`ApprovalLoop`, the project is cancelled) instead of answering forever
    """

    intake_answers: list[str] = field(default_factory=list)
    design: bool | None = True
    permission_scope: str | None = "run"
    signals: dict[str, str | None] = field(default_factory=dict)
    default_signal: str | None = "continue"
    change_requests: bool | None = True
    held_note: str | None = None
    held_notes: dict[str, str] = field(default_factory=dict)
    max_same: int = 5
    max_total: int = 60
    driver_retries: int = 1
    decided: list[tuple[str, dict]] = field(default_factory=list)
    asked: dict[tuple[str | None, str, str], int] = field(default_factory=dict)  # (unit, kind, title) -> count
    retried: dict[tuple[str | None, str], list[int]] = field(default_factory=dict)  # (unit, role) -> failure seqs

    def guard(self, ap: ApprovalView) -> str | None:
        """Count an approval about to be answered; why the run is looping, or None."""
        key = (ap.request.unit_id, ap.request.kind.value, ap.request.title)
        self.asked[key] = self.asked.get(key, 0) + 1
        if self.asked[key] > self.max_same:
            return (f"{self.asked[key]} {key[1]} approvals {key[2]!r} for {key[0]} (more than {self.max_same}); "
                    f"latest detail: {ap.request.detail[:300]!r}")
        total = sum(self.asked.values())
        if total > self.max_total:
            return f"{total} approvals in this run (more than {self.max_total})"
        return None

    def decide(self, ap: ApprovalView, state: ProjectState) -> dict | None:
        kind = ap.request.kind
        if kind == e.ApprovalKind.DESIGN:
            return None if self.design is None else {"approved": self.design}
        if kind == e.ApprovalKind.PERMISSION:
            if self.permission_scope is None:
                return {"approved": False}
            return {"approved": True, "scope": self.permission_scope}
        if kind == e.ApprovalKind.SIGNAL:
            sig = state.signals.get(ap.id.removeprefix("ap-"))
            trigger = sig.trigger.value if sig is not None else ""
            choice = self.signals.get(trigger, self.default_signal)
            if choice is None:
                return None
            if choice not in ap.request.options:  # e.g. "grant" asked of the root, which can't be granted
                choice = {"grant": "continue", "deny": "continue", "continue": "grant", "stop": "deny"}.get(choice, choice)
            return {"approved": choice in ("grant", "continue"), "choice": choice}
        if kind == e.ApprovalKind.CHANGE_REQUEST:
            return None if self.change_requests is None else {"approved": self.change_requests}
        return {"approved": True}


# ---------------------------------------------------------------- HTTP
class Api:
    def __init__(self, base: str) -> None:
        self.base = base

    def request(self, method: str, path: str, body: Any = None, timeout: float = 30) -> Any:
        data = None if body is None else json.dumps(body).encode("utf-8")
        req = urllib.request.Request(self.base + path, data=data, method=method,
                                     headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read()
        except urllib.error.HTTPError as exc:
            raise AssertionError(f"{method} {path} -> {exc.code}: {exc.read().decode('utf-8', 'replace')}") from exc
        return json.loads(raw) if raw else None

    def get(self, path: str) -> Any:
        return self.request("GET", path)

    def post(self, path: str, body: Any = None) -> Any:
        return self.request("POST", path, body if body is not None else {})


# ---------------------------------------------------------------- the server process
def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


MODELS_ENV = "SUTRA_E2E_MODELS"
CHEAP_MODELS = "s5=sonnet,s4=sonnet,s3=haiku,s3*=haiku,leaf=haiku,s2=haiku"


def apply_model_override(home: Path) -> None:
    """`SUTRA_E2E_MODELS=cheap` or `role=model,...` writes those models into the scenario's settings.json."""
    raw = os.environ.get(MODELS_ENV, "").strip()
    if not raw:
        return
    from sutra.api.home import load_settings, save_settings
    from sutra.core.domain import Role

    settings = load_settings(home)
    for pair in (CHEAP_MODELS if raw == "cheap" else raw).split(","):
        role, _, model = pair.partition("=")
        settings.models[Role(role.strip())] = model.strip()
    save_settings(settings, home)


class SutraServer:
    """`python -m sutra.cli` in a subprocess with its own SUTRA_HOME. `kill()` is a crash."""

    def __init__(self, home: Path, log_path: Path, fake_script: Path | None) -> None:
        self.home = home
        self.log_path = log_path
        self.fake_script = fake_script
        self.port = free_port()
        self.proc: subprocess.Popen | None = None
        self.api = Api(f"http://127.0.0.1:{self.port}")
        self.starts = 0

    def start(self, timeout: float = 60) -> None:
        args = [sys.executable, "-m", "sutra.cli", "--no-browser", "--port", str(self.port)]
        if self.fake_script is not None:
            args += ["--fake", str(self.fake_script)]
        env = {**os.environ, "SUTRA_HOME": str(self.home), "PYTHONUTF8": "1"}
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        log = open(self.log_path, "a", encoding="utf-8")
        log.write(f"\n===== start {self.starts + 1}: {' '.join(args)}\n")
        log.flush()
        kw: dict[str, Any] = {}
        if os.name == "nt":
            kw["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
        else:
            kw["start_new_session"] = True
        self.proc = subprocess.Popen(args, cwd=REPO, env=env, stdout=log, stderr=subprocess.STDOUT, **kw)
        log.close()
        self.starts += 1
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if self.proc.poll() is not None:
                raise AssertionError(f"sutra exited with {self.proc.returncode}; see {self.log_path}")
            try:
                self.api.get("/api/health")
                return
            except (OSError, AssertionError):
                time.sleep(0.2)
        raise ScenarioTimeout(f"sutra didn't start in {timeout}s; see {self.log_path}")

    def kill(self) -> None:
        """A crash: no graceful shutdown. Takes the CLI processes it started down with it."""
        if self.proc is None or self.proc.poll() is not None:
            return
        if os.name == "nt":
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(self.proc.pid)], capture_output=True)
        else:
            os.killpg(self.proc.pid, signal.SIGKILL)
        self.proc.wait(timeout=30)

    def stop(self) -> None:
        self.kill()


# ---------------------------------------------------------------- a project under test
class Project:
    """Follows one project's events through the API, folding them into the engine's own
    projection, and answers the human-in-the-loop steps with the scenario's Approver."""

    def __init__(self, server: SutraServer, project_id: str, approver: Approver, cap: float) -> None:
        self.server = server
        self.id = project_id
        self.approver = approver
        self.cap = cap
        self.state = ProjectState()
        self.events: list[e.EventBase] = []
        self.answered_intake = False
        self.capped = False

    @property
    def api(self) -> Api:
        return self.server.api

    @property
    def status(self) -> ProjectStatus:
        return self.state.project.status

    def spent(self) -> float:
        return sum(ev.amount.cost_usd for ev in self.events if isinstance(ev, e.BudgetConsumed))

    def refresh(self) -> None:
        after = self.events[-1].seq if self.events else 0
        for raw in self.api.get(f"/api/projects/{self.id}/events?after={after}"):
            ev = parse_event(json.dumps(raw))
            self.events.append(ev)
            self.state.apply(ev)

    def tick(self) -> None:
        """One poll: new events, the cost cap, then intake answers and approvals."""
        self.refresh()
        if self.spent() > self.cap and not self.capped:
            self.capped = True
            try:
                self.api.post(f"/api/projects/{self.id}/control", {"action": "cancel"})
            finally:
                raise CostCapExceeded(f"spent ${self.spent():.2f}, over the scenario cap of ${self.cap:.2f}")
        s = self.state
        if s.project.status == ProjectStatus.INTAKE and s.intake_questions is not None and not self.answered_intake:
            if not any(isinstance(ev, e.IntakeAnswered) for ev in self.events):
                n = len(s.intake_questions.questions)
                if n:
                    answers = (self.approver.intake_answers + ["No preference"] * n)[:n]
                    self.api.post(f"/api/projects/{self.id}/intake/answers", {"answers": answers})
            self.answered_intake = True
        for ap in s.pending_approvals():
            if any(aid == ap.id for aid, _ in self.approver.decided):
                continue
            decision = self.approver.decide(ap, s)
            if decision is None:
                continue
            if (loop := self.approver.guard(ap)) is not None:
                last = [f"{ev.seq} {ev.type} {ev.unit_id or ''}".rstrip() for ev in self.events[-12:]]
                try:
                    self.api.post(f"/api/projects/{self.id}/control", {"action": "cancel"})
                finally:
                    raise ApprovalLoop(f"approval loop: {loop}; last events: {last}")
            self.approver.decided.append((ap.id, decision))
            self.api.post(f"/api/approvals/{ap.id}", decision)
        for uid, hold in list(s.held.items()):
            if any(aid == f"held-{hold.seq}" for aid, _ in self.approver.decided):
                continue  # this hold was answered; the release is on its way
            note = self.approver.held_notes.get(uid, self.approver.held_note)
            last = [f"{ev.seq} {ev.type} {ev.unit_id or ''}".rstrip() for ev in self.events[-12:]]
            if note is None:
                try:
                    self.api.post(f"/api/projects/{self.id}/control", {"action": "cancel"})
                finally:
                    raise UnitHeldFailure(f"{uid} is held waiting for a human note: {hold.reason!r}; "
                                          f"last events: {last}")
            key = (uid, "held", hold.reason)
            self.approver.asked[key] = self.approver.asked.get(key, 0) + 1
            if self.approver.asked[key] > self.approver.max_same:
                try:
                    self.api.post(f"/api/projects/{self.id}/control", {"action": "cancel"})
                finally:
                    raise ApprovalLoop(f"approval loop: {uid} held {self.approver.asked[key]} times for "
                                       f"{hold.reason!r}; last events: {last}")
            self.approver.decided.append((f"held-{hold.seq}", {"note": note}))
            self.api.post(f"/api/projects/{self.id}/units/{uid}/note", {"note": note})
        for seq, fail in sorted(s.driver_failures.items()):
            key = (fail.unit_id, fail.role.value)
            done = self.approver.retried.setdefault(key, [])
            if seq in done:
                continue  # retried; the DriverRetried event is on its way
            if not fail.retryable or len(done) >= self.approver.driver_retries:
                last = [f"{ev.seq} {ev.type} {ev.unit_id or ''}".rstrip() for ev in self.events[-12:]]
                why = "not retryable" if not fail.retryable else f"failed again after {len(done)} retry(s)"
                try:
                    self.api.post(f"/api/projects/{self.id}/control", {"action": "cancel"})
                finally:
                    raise DriverFailure(f"driver {fail.role.value}@{fail.unit_id} {why}: {fail.error[:500]}; "
                                        f"last events: {last}")
            done.append(seq)
            self.api.post(f"/api/projects/{self.id}/units/{fail.unit_id}/retry", {"failure_seq": seq})

    def report_pending(self) -> bool:
        """Ready, but the run report hasn't been rewritten since: VSM's ReportDriver rewrites the file when
        the project becomes Ready, and a read before its `run_report_written` can see it half-written."""
        if self.status != ProjectStatus.READY:
            return False
        ready = max((ev.seq for ev in self.events if isinstance(ev, e.ProjectStatusChanged)
                     and ev.status == ProjectStatus.READY), default=0)
        return not any(isinstance(ev, e.RunReportWritten) and ev.seq > ready for ev in self.events)

    def wait_for(self, pred: Callable[[Project], bool], what: str, timeout: float) -> None:
        """Poll until `pred` holds. When it holds at Ready, also wait for the report written after Ready
        (an event, not a delay), so checks never read a file that is being rewritten."""
        end = time.monotonic() + timeout
        while True:
            self.tick()
            if pred(self) and not (self.report_pending() and time.monotonic() <= end):
                return
            if time.monotonic() > end:
                last = [f"{ev.seq} {ev.type}" for ev in self.events[-8:]]
                raise ScenarioTimeout(f"timed out after {timeout:.0f}s waiting for {what}; status "
                                      f"{self.status.value}; last events: {last}")
            time.sleep(POLL_SECONDS)

    def unrecovered_failures(self) -> list[str]:
        """Agent calls that failed and were never followed by a successful call of the same (unit, role),
        plus driver failures. A retried rate limit or crash that then succeeded is not one."""
        out, finished = [], self.of_type(e.AgentCallFinished)
        for i, ev in enumerate(finished):
            if ev.ok or ev.error.startswith("interrupted"):
                continue
            if not any(later.ok and later.unit_id == ev.unit_id and later.role == ev.role for later in finished[i + 1:]):
                out.append(f"{ev.role.value}@{ev.unit_id}: {ev.error[:200]}")
        out += [f"driver {ev.role.value}@{ev.unit_id}: {ev.error[:200]}" for ev in self.of_type(e.DriverFailed)]
        return out

    def wait_status(self, status: ProjectStatus, timeout: float) -> None:
        """Waiting for Failed fails at once if the project reaches Ready instead (nothing would fail it then)."""
        def reached(p: Project) -> bool:
            if status == ProjectStatus.FAILED and p.status == ProjectStatus.READY:
                last = [f"{ev.seq} {ev.type} {ev.unit_id or ''}".rstrip() for ev in p.events[-12:]]
                raise AssertionError(f"waiting for status failed, but the project reached ready; last events: {last}")
            return p.status == status

        self.wait_for(reached, f"status {status.value}", timeout)

    def follow_up(self, text: str, budget: dict | None = None) -> str:
        body: dict[str, Any] = {"text": text}
        if budget is not None:
            body["budget"] = budget
        return self.api.post(f"/api/projects/{self.id}/follow-ups", body)["follow_up_id"]

    def of_type(self, cls: type) -> list:
        return [ev for ev in self.events if isinstance(ev, cls)]


# ---------------------------------------------------------------- one scenario
class Scenario:
    """Everything one scenario owns: its home, workspaces, servers and projects."""

    def __init__(self, name: str, mode: str, root: Path) -> None:
        self.name = name
        self.mode = mode
        self.root = root
        self.home = root / "home"
        self.home.mkdir(parents=True, exist_ok=True)
        self.cap = cost_cap()
        apply_model_override(self.home)
        self.servers: list[SutraServer] = []
        self.projects: list[Project] = []

    @property
    def real(self) -> bool:
        return self.mode == "real"

    def timeout(self, fake: float, real: float) -> float:
        return real if self.real else fake

    def workspace(self, name: str = "ws") -> Path:
        return self.root / name

    def server(self, fake_script: list[dict] | None = None) -> SutraServer:
        script_path = None
        if not self.real:
            script_path = self.root / f"script{len(self.servers) + 1}.json"
            script_path.write_text(json.dumps(fake_script or [], indent=1), encoding="utf-8")
        srv = SutraServer(self.home, self.root / "sutra.log", script_path)
        self.servers.append(srv)
        return srv

    def create_project(self, server: SutraServer, *, goal: str, budget: dict, approver: Approver,
                       name: str = "e2e", workspace: Path | None = None, brief: str = "") -> Project:
        ws = workspace or self.workspace()
        summary = server.api.post("/api/projects", {
            "name": name, "goal": goal, "workspace": str(ws), "budget": budget,
            "goal_brief": {"kind": "goal_brief", "scope": goal, "rules": [brief] if brief else []},
        })
        project = Project(server, summary["id"], approver, self.cap)
        self.projects.append(project)
        return project

    def reattach(self, project: Project, server: SutraServer) -> Project:
        """Follow the same project through a restarted server (fresh fold from seq 1)."""
        fresh = Project(server, project.id, project.approver, self.cap)
        fresh.answered_intake = project.answered_intake
        self.projects.append(fresh)
        return fresh

    def close(self) -> None:
        for srv in self.servers:
            srv.stop()

    # ------------------------------------------------------------ artifacts
    def save_artifacts(self) -> Path:
        """Event logs (read straight from each workspace's SQLite store), the server log and
        the CLI transcripts of every session that ran."""
        import asyncio

        from sutra.runner.claude import find_transcript
        from sutra.store.sqlite import SqliteEventStore

        out = ARTIFACTS / self.name
        if out.exists():
            shutil.rmtree(out, ignore_errors=True)
        out.mkdir(parents=True, exist_ok=True)
        log = self.root / "sutra.log"
        if log.exists():
            shutil.copy2(log, out / "sutra.log")
        for script in self.root.glob("script*.json"):
            shutil.copy2(script, out / script.name)

        seen: set[str] = set()
        for project in self.projects:
            if project.id in seen:
                continue
            seen.add(project.id)
            db = Path(project.state.project.workspace or "") / ".sutra" / "sutra.db" if project.events else None

            async def read(db_path: Path, pid: str) -> list:
                store = await SqliteEventStore.open(db_path)
                try:
                    return list(await store.read(pid))
                finally:
                    await store.close()

            events = project.events
            if db is not None and db.exists():
                try:
                    events = asyncio.run(read(db, project.id))
                except Exception:  # noqa: BLE001  fall back to what the harness saw
                    events = project.events
            with open(out / f"{project.id}.events.jsonl", "w", encoding="utf-8") as f:
                for ev in events:
                    f.write(ev.model_dump_json() + "\n")
            sessions = {ev.session_id for ev in events if isinstance(ev, e.AgentCallStarted) and ev.session_id}
            tdir = out / "transcripts"
            for sid in sorted(sessions):
                path = find_transcript(sid) if self.real else None
                if path is not None and path.exists():
                    tdir.mkdir(exist_ok=True)
                    shutil.copy2(path, tdir / f"{sid}.jsonl")
            report = project.state.run_report_path
            ws = project.state.project.workspace if project.events else None
            if report and ws and (Path(ws) / report).exists():
                shutil.copy2(Path(ws) / report, out / f"{project.id}.run-report.md")
        return out


def write_files(root: Path, files: dict[str, str]) -> None:
    """Files a scripted (fake) session would have written; the fake runner edits nothing."""
    for rel, text in files.items():
        f = root / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text, encoding="utf-8")


def manifest(entry_point: str, kind: str = "document") -> str:
    return json.dumps({"summary": "The deliverable", "items": [
        {"name": "Deliverable", "type": kind, "entry_point": entry_point}]})


# ---------------------------------------------------------------- the fixture
MODES = [
    pytest.param("fake", id="fake"),
    pytest.param("real", id="real", marks=pytest.mark.skipif(not REAL, reason="set SUTRA_REAL_CLI=1 to run")),
]


@pytest.fixture(params=MODES)
def live(request, tmp_path):
    """A `Scenario` in fake or real mode. Servers are killed afterwards; when the test failed, its
    artifacts are saved under .sutra/e2e-artifacts/<test name>/."""
    name = re.sub(r"[^A-Za-z0-9_.-]+", "-", request.node.name).strip("-")
    scenario = Scenario(name, request.param, tmp_path)
    failed_before = request.session.testsfailed
    try:
        yield scenario
    finally:
        scenario.close()
        if request.session.testsfailed > failed_before:
            path = scenario.save_artifacts()
            print(f"\ne2e artifacts: {path}")
