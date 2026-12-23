"""FastAPI REST + WebSocket API, exactly as specified in `sutra/core/api.py`, plus the built UI.

`create_app(services)` takes everything it needs from `Services`, so tests can pass fakes.
Every request is turned into an engine call; the engine appends the events and the UI
rebuilds its state from the event stream.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import uuid
from collections.abc import Callable
from datetime import datetime
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Form, HTTPException, Query, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field

from sutra.core import events as e
from sutra.core.api import (
    AgentStep,
    ApprovalDecisionRequest,
    ControlRequest,
    DesignDecisionRequest,
    EditChangeRequest,
    FollowUpRequest,
    HealthStatus,
    IntakeAnswersRequest,
    NewProjectRequest,
    ProjectSummary,
    ReclassifyRequest,
    RetryRequest,
    UnitNoteRequest,
    RunOutput,
    StreamMessage,
    UploadInfo,
)
from sutra.core.domain import Role
from sutra.core.settings import Settings
from sutra.api.health import check_claude_cli
from sutra.api.home import ProjectEntry, ProjectRegistry, save_settings
from sutra.library import Library
from sutra.library.api import library_router
from sutra.observer.service import Observer, ObserverCapped, ObserverUnavailable
from sutra.orchestrator import Engine, EngineError, ProjectOrchestrator
from sutra.orchestrator.attachments import MAX_BYTES, UploadError, UploadStore
from sutra.orchestrator.design import design_view
from sutra.orchestrator.sessions import session_id
from sutra.runner.claude import claude_projects_dir, cwd_slug
from sutra.runner.steps import StepRecorder
from sutra.runner.transcript import read_transcript
from sutra.store.calls import find_call, unit_calls

log = logging.getLogger("sutra.api")


@dataclass
class Services:
    engine: Engine
    registry: ProjectRegistry
    home: Path
    ui_dir: Path | None = None
    hosting: Any = None  # sutra.workspace.deliverables.DeliverableHosting
    deliverable_runner: Any = None  # sutra.workspace.deliverables.DeliverableRunner
    show_in_folder: Callable[[Path], None] | None = None
    open_file: Callable[[Path], None] | None = None  # sutra.workspace.deliverables.open_with_default_app
    health: Callable[[], Any] = check_claude_cli
    claude_projects_dir: Path = field(default_factory=claude_projects_dir)  # honours CLAUDE_CONFIG_DIR
    steps: Any = None  # sutra.runner.steps.StepRecorder: the runner's, so live steps reach the stream
    runs: dict[str, Any] = field(default_factory=dict)  # run_id -> the deliverable runner's RunHandle
    on_shutdown: list[Callable[[], Any]] = field(default_factory=list)
    run_listeners: set[Callable[[RunOutput], None]] = field(default_factory=set)
    observer: Any = None  # sutra.observer.service.Observer; one without a runner (never calls the CLI) if None
    library: Any = None  # sutra.library.Library: finished work kept for later projects; made by create_app if None
    update: Any = None  # sutra.api.release.UpdateChecker (docs/packaging.md); none checks nothing

    def publish_run_output(self, chunk: RunOutput) -> None:
        """The deliverable runner's `on_output`: hand each chunk to every open stream (never an event)."""
        for listener in list(self.run_listeners):
            try:
                listener(chunk)
            except Exception:  # noqa: BLE001  a closed stream must not break the run
                log.debug("run output listener failed", exc_info=True)


class ObserverQuestion(BaseModel):
    place: str = "run"
    question: str
    selected_step_id: str | None = None


class ObserverCapRequest(BaseModel):
    add_usd: float = Field(default=1.0, gt=0, le=100)


class RollbackRequest(BaseModel):
    to_commit: str


class OutputFileRequest(BaseModel):
    """A file as the UI shows it: relative to the unit's folder with `unit_id`, else to the workspace root."""

    path: str
    unit_id: str | None = None


_LOCAL_URL = re.compile(r"https?://(?:localhost|127\.0\.0\.1|0\.0\.0\.0|\[::1\])(?::\d{1,5})?[^\s\"'<>)\]]*",
                        re.IGNORECASE)
_PORT = re.compile(r"(?:--port|-p|\bPORT=|\bport\b|\bhttp\.server)\s*[=:]?\s*(\d{2,5})\b", re.IGNORECASE)


def serve_url(item: Any) -> str | None:
    """The localhost URL a served deliverable says it listens on (Q52).

    The manifest has no URL field, so look where agents state it: a localhost URL in the entry point,
    the description or the serve command, else a port in the serve command or the description.
    """
    for text in (item.entry_point, item.description, item.serve_command):
        if m := _LOCAL_URL.search(text or ""):
            return m.group(0).rstrip(".,;:").replace("0.0.0.0", "localhost")
    for text in (item.serve_command, item.description):
        if m := _PORT.search(text or ""):
            return f"http://localhost:{m.group(1)}/"
    return None


def run_kind(item: Any) -> str:
    """Run means "start it", whichever command applies: the run command, else the serve command."""
    if item.run_command:
        return "run"
    if item.serve_command:
        return "serve"
    raise HTTPException(409, f"{item.name!r} has no run or serve command")


def multi_line(item: Any, kind: str) -> str | None:
    """A command that spans lines: cmd.exe would run only its first line, so refuse it (one step per line
    belongs in setup_steps)."""
    main = item.serve_command if kind == "serve" else item.run_command
    return next((c for c in [*item.setup_steps, main] if "\n" in c.strip() or "\r" in c.strip()), None)


def summary(orch: ProjectOrchestrator) -> ProjectSummary:
    s = orch.state
    return ProjectSummary(id=s.project.id, name=s.project.name, goal=s.project.goal, workspace=s.project.workspace,
                          status=s.project.status, needs_approval=s.needs_attention(),
                          created_at=s.project.created_at.isoformat(), last_event_seq=s.last_seq)


def event_json(ev: e.EventBase) -> dict:
    return json.loads(ev.model_dump_json())


def create_app(services: Services) -> FastAPI:
    engine = services.engine
    uploads = UploadStore(services.home)

    def attach(ids: list[str]):
        """Check the uploads now (unknown ids or too many fail before anything happens); copy them on send."""
        if not ids:
            return None
        try:
            uploads.check(ids)
        except UploadError as exc:
            raise HTTPException(exc.status, str(exc)) from exc
        return lambda workspace: uploads.take(ids, workspace)
    # the runner's step recorder (live listeners included); else one reading the same project databases
    steps = services.steps
    if steps is None:
        steps = services.steps = StepRecorder.for_event_store(engine.hub)
        services.on_shutdown.append(steps.aclose)

    observer = services.observer
    if observer is None:
        observer = services.observer = Observer(engine, None, claude_projects_dir=services.claude_projects_dir)
    services.on_shutdown.append(observer.aclose)
    library = services.library = services.library or Library(engine, services.home)
    services.on_shutdown.append(library.aclose)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        for entry in list(services.registry.entries.values()):
            try:
                await engine.open_project(entry.workspace, entry.id)
            except Exception as exc:  # a moved or deleted workspace must not stop Sutra starting
                log.warning("could not open project %s at %s: %s", entry.id, entry.workspace, exc)
        observer.start()  # captions follow the live event feed; the run never waits on them
        library.start()  # stores each project that becomes ready, from the same feed
        try:
            yield
        finally:
            for fn in services.on_shutdown:
                res = fn()
                if hasattr(res, "__await__"):
                    await res
            await engine.close()

    app = FastAPI(title="Sutra", lifespan=lifespan)

    @app.exception_handler(EngineError)
    async def engine_error(_, exc: EngineError):
        return JSONResponse(status_code=409, content={"detail": str(exc)})

    def project(pid: str) -> ProjectOrchestrator:
        orch = engine.projects.get(pid)
        if orch is None:
            raise HTTPException(404, f"unknown project {pid}")
        return orch

    # ------------------------------------------------------------ projects
    @app.get("/api/projects", response_model=list[ProjectSummary])
    async def list_projects():
        return sorted((summary(o) for o in engine.projects.values()), key=lambda p: p.created_at, reverse=True)

    @app.post("/api/projects", response_model=ProjectSummary)
    async def new_project(req: NewProjectRequest):
        folder = Path(req.workspace).expanduser().resolve()
        for entry in services.registry.entries.values():
            if Path(entry.workspace).resolve() == folder:
                raise HTTPException(409, f"{folder} already holds project {entry.name!r}")
        if (folder / ".sutra" / "sutra.db").exists():
            raise HTTPException(409, f"{folder} already holds a Sutra project")
        pid = f"p-{uuid.uuid4().hex[:8]}"
        orch = await engine.create_project(name=req.name, goal=req.goal, workspace=str(folder), budget=req.budget,
                                           goal_brief=req.goal_brief, project_id=pid,
                                           attach=attach(req.attachments))
        services.registry.add(ProjectEntry(id=pid, name=req.name, workspace=str(folder)))
        return summary(orch)

    @app.get("/api/projects/{pid}", response_model=ProjectSummary)
    async def get_project(pid: str):
        return summary(project(pid))

    @app.get("/api/projects/{pid}/events")
    async def get_events(pid: str, after: int = 0):
        orch = project(pid)
        return [event_json(ev) for ev in await orch.store.read(pid, after_seq=after)]

    # ------------------------------------------------------------ intake and follow-ups
    @app.post("/api/projects/{pid}/intake/answers")
    async def intake_answers(pid: str, req: IntakeAnswersRequest):
        await project(pid).answer_intake(req.answers, req.notes, attach=attach(req.attachments))
        return {"ok": True}

    @app.post("/api/projects/{pid}/design")
    async def design(pid: str, req: DesignDecisionRequest):
        await project(pid).decide_design(req.approved, req.edit_notes, structure=req.structure, budget=req.budget,
                                         go_on=req.go_on, sutra_decides=req.sutra_decides, attach=attach(req.attachments))
        return {"ok": True}

    @app.get("/api/projects/{pid}/design")
    async def get_design(pid: str):
        view = design_view(project(pid).state)
        if view is None:
            raise HTTPException(404, "no design has been proposed yet")
        return view.model_dump(mode="json")

    @app.post("/api/projects/{pid}/follow-ups")
    async def follow_up(pid: str, req: FollowUpRequest):
        return {"follow_up_id": await project(pid).follow_up(req.text, req.budget, attach=attach(req.attachments))}

    @app.post("/api/projects/{pid}/follow-ups/{fid}/reclassify")
    async def reclassify(pid: str, fid: str, req: ReclassifyRequest):
        await project(pid).reclassify(fid, req.kind)
        return {"ok": True}

    @app.patch("/api/projects/{pid}/change-requests/{cid}")
    async def edit_change_request(pid: str, cid: str, req: EditChangeRequest):
        await project(pid).edit_change_request(cid, req.text)
        return {"ok": True}

    @app.delete("/api/projects/{pid}/change-requests/{cid}")
    async def withdraw_change_request(pid: str, cid: str):
        await project(pid).withdraw_change_request(cid)
        return {"ok": True}

    # ------------------------------------------------------------ control and approvals
    @app.post("/api/projects/{pid}/control")
    async def control(pid: str, req: ControlRequest):
        await project(pid).control(req.action, req.unit_id)
        return {"ok": True}

    @app.post("/api/approvals/{approval_id}")
    async def decide_approval(approval_id: str, req: ApprovalDecisionRequest):
        for orch in engine.projects.values():
            if approval_id in orch.state.approvals:
                await orch.resolve_approval(approval_id, approved=req.approved, scope=req.scope, choice=req.choice,
                                            note=req.note, attach=attach(req.attachments))
                return {"ok": True}
        raise HTTPException(404, f"unknown approval {approval_id}")

    # ------------------------------------------------------------ workspace versions (Q60)
    def workspace(orch: ProjectOrchestrator):
        ws = orch.workspace()
        if ws is None:
            raise HTTPException(501, "no workspace manager configured")
        return ws

    @app.get("/api/projects/{pid}/diff")
    async def diff(pid: str, from_: str = Query(alias="from"), to: str = Query()):
        return {"diff": await workspace(project(pid)).diff(from_, to)}

    @app.post("/api/projects/{pid}/rollback")
    async def rollback(pid: str, req: RollbackRequest):
        orch = project(pid)
        if req.to_commit not in {s.commit for s in orch.state.snapshots}:
            raise HTTPException(404, f"{req.to_commit} is not one of this project's snapshots")
        await workspace(orch).rollback(req.to_commit)
        await orch.append(e.WorkspaceRolledBack(ts=orch.now(), project_id=pid, to_commit=req.to_commit))
        return {"ok": True}

    # ------------------------------------------------------------ deliverables (Q45, Q50-52, Q65)
    def deliverable(orch: ProjectOrchestrator, index: int):
        manifest = orch.state.manifest
        if manifest is None or not 0 <= index < len(manifest.items):
            raise HTTPException(404, "no such deliverable")
        return manifest.items[index]

    @app.post("/api/projects/{pid}/deliverables/{index}/open")
    async def open_deliverable(pid: str, index: int):
        orch = project(pid)
        item = deliverable(orch, index)
        if services.hosting is not None and services.hosting.can_host(orch.state.project.workspace, item):
            return {"url": services.hosting.host(orch.state.project.workspace, item)}
        if services.open_file is None:
            return {"url": None, "opened": False}
        # not hostable (a document, a CSV...): open it in the user's default app instead
        root = Path(orch.state.project.workspace).resolve()
        open_file(contained(root, root / item.entry_point, "the deliverable's entry point"))
        return {"url": None, "opened": True}

    @app.post("/api/projects/{pid}/deliverables/{index}/reveal")
    async def reveal_deliverable(pid: str, index: int):
        orch = project(pid)
        item = deliverable(orch, index)
        if services.show_in_folder is None:
            raise HTTPException(501, "show in folder is not available")
        root = Path(orch.state.project.workspace).resolve()
        target = (root / item.entry_point).resolve()
        if not target.is_relative_to(root):
            raise HTTPException(409, "the deliverable's entry point is outside the workspace")
        services.show_in_folder(target)
        return {"ok": True}

    # ------------------------------------------------------------ any output file: open, show in folder
    def contained(root: Path, target: Path, what: str) -> Path:
        """`target` resolved, refused unless inside the workspace and outside Sutra's own .sutra folder."""
        target = target.resolve()
        if not target.is_relative_to(root):
            raise HTTPException(409, f"{what} is outside the workspace")
        if target.is_relative_to(root / ".sutra"):
            raise HTTPException(409, f"{what} is in Sutra's own files (.sutra), which can't be opened")
        if not target.exists():
            raise HTTPException(404, f"{what} doesn't exist")
        return target

    def output_file(pid: str, req: OutputFileRequest) -> Path:
        s = project(pid).state
        root = Path(s.project.workspace).resolve()
        if not req.path.strip():
            raise HTTPException(422, "the path is empty")
        if req.unit_id is None:
            folder = root
        elif req.unit_id in s.units:
            folder = root / s.units[req.unit_id].path
        else:
            raise HTTPException(404, f"unknown unit {req.unit_id}")
        return contained(root, folder / req.path.strip(), "the file")

    def open_file(target: Path) -> None:
        from sutra.workspace.deliverables import WOULD_RUN_REASON, WouldRunError, would_run

        if services.open_file is None:
            raise HTTPException(501, "opening files is not available")
        if would_run(target):
            raise HTTPException(409, WOULD_RUN_REASON)
        try:
            services.open_file(target)
        except WouldRunError as exc:
            raise HTTPException(409, str(exc)) from exc
        except FileNotFoundError as exc:
            raise HTTPException(404, "the file doesn't exist") from exc
        except OSError as exc:
            raise HTTPException(500, f"the file couldn't be opened: {exc}") from exc

    @app.post("/api/uploads", response_model=UploadInfo)
    async def upload(file: UploadFile, annotates: str | None = Form(default=None)):
        data = await file.read(MAX_BYTES + 1)
        try:
            return await asyncio.to_thread(uploads.stage, file.filename or "file", data, annotates or None)
        except UploadError as exc:
            raise HTTPException(exc.status, str(exc)) from exc

    @app.get("/api/projects/{pid}/files/raw")
    async def raw_file(pid: str, path: str, unit_id: str | None = None):
        target = output_file(pid, OutputFileRequest(path=path, unit_id=unit_id))
        if not target.is_file():
            raise HTTPException(404, "the file doesn't exist")
        # sandboxed: an HTML or SVG file in the workspace must not run script with the API's origin
        return FileResponse(target, headers={"Cache-Control": "no-cache", "X-Content-Type-Options": "nosniff",
                                             "Content-Security-Policy": "sandbox"})

    @app.post("/api/projects/{pid}/files/open")
    async def open_output_file(pid: str, req: OutputFileRequest):
        open_file(output_file(pid, req))
        return {"ok": True}

    @app.post("/api/projects/{pid}/files/reveal")
    async def reveal_output_file(pid: str, req: OutputFileRequest):
        target = output_file(pid, req)
        if services.show_in_folder is None:
            raise HTTPException(501, "show in folder is not available")
        try:
            services.show_in_folder(target)
        except OSError as exc:
            raise HTTPException(500, f"the folder couldn't be shown: {exc}") from exc
        return {"ok": True}

    @app.post("/api/projects/{pid}/deliverables/{index}/run")
    async def run_deliverable(pid: str, index: int):
        orch = project(pid)
        item = deliverable(orch, index)
        if services.deliverable_runner is None:
            raise HTTPException(501, "running deliverables is not available")
        kind = run_kind(item)
        if bad := multi_line(item, kind):
            raise HTTPException(409, f"{item.name!r} has a command that spans several lines, which can't run "
                                     f"reliably (put each step in setup_steps): {bad.strip()[:200]!r}")
        try:  # only this route, behind the user's click, runs a deliverable (Q65)
            handle = await services.deliverable_runner.start(orch.state.project.workspace, item, user_initiated=True,
                                                             project_id=pid, index=index, kind=kind)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        services.runs[handle.run_id] = handle  # the id its output chunks carry
        return {"run_id": handle.run_id, "kind": kind, "url": serve_url(item) if kind == "serve" else None}

    def run_of(pid: str, run_id: str):
        handle = services.runs.get(run_id)
        if handle is None or handle.project_id != pid:
            raise HTTPException(404, f"unknown run {run_id}")
        return handle

    @app.post("/api/projects/{pid}/deliverables/runs/{run_id}/stop")
    async def stop_run(pid: str, run_id: str):
        project(pid)
        run_of(pid, run_id)
        await services.deliverable_runner.stop(run_id)
        return {"ok": True}

    @app.get("/api/projects/{pid}/deliverables/runs/{run_id}/log")
    async def run_log(pid: str, run_id: str):
        orch = project(pid)
        run_of(pid, run_id)
        try:
            text = services.deliverable_runner.read_log(orch.state.project.workspace, run_id)
        except ValueError as exc:
            raise HTTPException(404, str(exc)) from exc
        return {"text": text}

    # ------------------------------------------------------------ driver failures
    @app.post("/api/projects/{pid}/units/{uid}/retry")
    async def retry_unit(pid: str, uid: str, req: RetryRequest):
        orch = project(pid)
        if uid not in orch.state.units:
            raise HTTPException(404, f"unknown unit {uid}")
        await orch.retry_driver(uid, req.failure_seq)
        return {"ok": True}

    # ------------------------------------------------------------ held units (a human's note or stop)
    async def release(pid: str, uid: str, by: str, note: str = ""):
        orch = project(pid)
        if uid not in orch.state.units:
            raise HTTPException(404, f"unknown unit {uid}")
        try:
            stored = await orch.release_unit(uid, by, note)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        return {"ok": True, "seq": stored.seq}

    @app.post("/api/projects/{pid}/units/{uid}/note")
    async def note_unit(pid: str, uid: str, req: UnitNoteRequest):
        return await release(pid, uid, "note", req.note)

    @app.post("/api/projects/{pid}/units/{uid}/stop")
    async def stop_unit(pid: str, uid: str):
        return await release(pid, uid, "stop")

    # ------------------------------------------------------------ a role's calls (docs/vsm-view.md, role panel)
    def call_of(pid: str, call_id: str):
        record = find_call(project(pid).state, call_id)
        if record is None:
            raise HTTPException(404, f"unknown call {call_id}")
        return record

    @app.get("/api/projects/{pid}/units/{uid}/calls")
    async def calls(pid: str, uid: str, role: Role | None = None):
        orch = project(pid)
        if uid not in orch.state.units:
            raise HTTPException(404, f"unknown unit {uid}")
        return {"calls": [c.model_dump(mode="json") for c in unit_calls(orch.state, uid, role)]}

    @app.get("/api/projects/{pid}/calls/{call_id}/steps")
    async def call_steps(pid: str, call_id: str):
        call_of(pid, call_id)
        return {"steps": [s.model_dump(mode="json") for s in await steps.for_call(pid, call_id)]}

    @app.get("/api/projects/{pid}/steps")
    async def steps_between(pid: str, since_ts: datetime | None = None, until_ts: datetime | None = None,
                            unit_id: str | None = None, limit: int = Query(default=5000, ge=1, le=20000)):
        project(pid)
        found = await steps.between(pid, since_ts, until_ts, unit_id=unit_id, limit=limit)
        return {"steps": [s.model_dump(mode="json") for s in found], "truncated": len(found) >= limit}

    def transcript_file(session: str, cwd: Path) -> Path | None:
        """The CLI's transcript of a session: under the folder of the cwd it was created in, else found by id."""
        root = services.claude_projects_dir
        expected = root / cwd_slug(cwd) / f"{session}.jsonl"
        if expected.exists():
            return expected
        return next(iter(root.glob(f"*/{session}.jsonl")), None) if root.is_dir() else None

    @app.get("/api/projects/{pid}/calls/{call_id}/transcript")
    async def call_transcript(pid: str, call_id: str):
        record = call_of(pid, call_id)
        s = project(pid).state
        cwd = Path(s.project.workspace) / s.units[record.unit_id].path
        path = transcript_file(record.session_id, cwd)
        # this call's part of its session: the CLI's lines stamped between its start and finish
        items = [] if path is None else read_transcript(path, cwd=str(cwd), since=record.started_at,
                                                         until=record.finished_at)
        return {"call_id": call_id, "session_id": record.session_id, "scope": "call", "found": path is not None,
                "items": items}

    @app.get("/api/projects/{pid}/calls/{call_id}/prompt")
    async def call_prompt(pid: str, call_id: str):
        record = call_of(pid, call_id)
        sent = await project(pid).store.call_prompt(pid, call_id)
        if sent is None:
            raise HTTPException(404, "this call's prompt wasn't recorded (it ran before Sutra kept prompts)")
        return {"call_id": call_id, "unit_id": record.unit_id, "role": record.role.value, **sent}

    # ------------------------------------------------------------ transcripts and report
    @app.get("/api/projects/{pid}/units/{uid}/transcript")
    async def transcript(pid: str, uid: str):
        """Deprecated: use /calls/{call_id}/transcript. Every role's own session of the unit, normalised
        (`items`, each with its `session_role`); one-off sessions aren't included. `lines` (the raw CLI lines)
        stays until UI has moved."""
        orch = project(pid)
        if uid not in orch.state.units:
            raise HTTPException(404, f"unknown unit {uid}")
        cwd = Path(orch.state.project.workspace) / orch.state.units[uid].path
        lines: list[dict] = []
        items: list[dict] = []
        for role in Role:
            path = transcript_file(session_id(pid, uid, role), cwd)
            if path is None:
                continue
            for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
                try:
                    lines.append({"role": role.value, **json.loads(raw)})
                except json.JSONDecodeError:
                    continue
            items += [{"session_role": role.value, **it} for it in read_transcript(path, cwd=str(cwd))]
        return {"items": items, "lines": lines, "deprecated": "use /api/projects/{pid}/calls/{call_id}/transcript"}

    @app.get("/api/projects/{pid}/report")
    async def report(pid: str):
        orch = project(pid)
        rel = orch.state.run_report_path
        if rel is None:
            raise HTTPException(404, "no run report yet")
        path = (Path(orch.state.project.workspace) / rel).resolve()
        if not path.is_relative_to(Path(orch.state.project.workspace).resolve()) or not path.exists():
            raise HTTPException(404, "run report not found in the workspace")
        return {"markdown": path.read_text(encoding="utf-8", errors="replace")}

    # ------------------------------------------------------------ settings, connectors, health
    @app.get("/api/settings", response_model=Settings)
    async def get_settings():
        return engine.settings

    @app.put("/api/settings", response_model=Settings)
    async def put_settings(settings: Settings):
        save_settings(settings, services.home)
        await engine.update_settings(settings)
        return settings

    @app.get("/api/connectors", response_model=list[str])
    async def connectors():
        return await engine.connectors()

    @app.get("/api/health", response_model=HealthStatus)
    async def health():
        return await services.health()

    # ------------------------------------------------------------ the observer (docs/observer.md)
    def observed(pid: str) -> ProjectOrchestrator:
        orch = project(pid)
        if orch.state.project is None or not orch.state.units:
            raise HTTPException(409, "nothing to observe yet")
        return orch

    @app.get("/api/projects/{pid}/observer/flow")
    async def observer_flow(pid: str, level: str | None = None):
        observed(pid)
        try:
            return observer.flow(pid, level)
        except KeyError as exc:
            raise HTTPException(404, f"unknown unit {level}") from exc

    @app.get("/api/projects/{pid}/observer/calls/{call_id}/summary")
    async def observer_call_summary(pid: str, call_id: str):
        call_of(pid, call_id)
        return observer.summary(pid, call_id)

    @app.get("/api/projects/{pid}/observer/threads")
    async def observer_thread(pid: str, place: str = "run"):
        project(pid)
        return {"messages": observer.thread(pid, _place(pid, place))}

    def _place(pid: str, place: str) -> str:
        if place == "run":
            return place
        if place.startswith("call:"):
            call_of(pid, place.removeprefix("call:"))
            return place
        raise HTTPException(422, "place is run or call:<call_id>")

    @app.post("/api/projects/{pid}/observer/threads")
    async def observer_ask(pid: str, req: ObserverQuestion):
        observed(pid)
        place = _place(pid, req.place)
        if not req.question.strip():
            raise HTTPException(422, "ask a question")
        try:
            return await observer.ask(pid, place, req.question.strip(), req.selected_step_id)
        except ObserverCapped as exc:
            raise HTTPException(409, str(exc)) from exc
        except ObserverUnavailable as exc:
            raise HTTPException(503, str(exc)) from exc

    @app.post("/api/projects/{pid}/observer/cap")
    async def observer_cap(pid: str, req: ObserverCapRequest):
        observed(pid)
        return observer.raise_cap(pid, req.add_usd).model_dump()

    # ------------------------------------------------------------ live stream
    @app.websocket("/api/stream")
    async def stream(ws: WebSocket, project: str | None = None, after: int = 0):
        await ws.accept()
        if project is not None and project not in engine.projects:
            await ws.close(code=4404, reason=f"unknown project {project}")
            return
        sub = engine.hub.subscribe(project)  # before the backlog: no gap
        outbox: asyncio.Queue = asyncio.Queue()

        def on_run_output(chunk: RunOutput) -> None:  # only runs of this stream's project (all if none)
            handle = services.runs.get(chunk.run_id)
            if project is None or (handle is not None and handle.project_id == project):
                outbox.put_nowait(StreamMessage(kind="run_output", run_output=chunk))

        live_steps: set[tuple[str, int]] = set()  # (call_id, index) already sent, so a step goes out once

        def on_step(step: AgentStep) -> None:  # live steps of running calls (never events; backlog: /steps)
            if (project is None or step.project_id == project) and (step.call_id, step.index) not in live_steps:
                live_steps.add((step.call_id, step.index))
                outbox.put_nowait(StreamMessage(kind="agent_step", agent_step=step))

        def on_observer(pid: str, frame: dict[str, Any]) -> None:  # raw JSON, exactly as docs/observer.md
            if project is None or pid == project:
                outbox.put_nowait(frame)

        async def pump_events(last: dict[str, int]) -> None:
            async for ev in sub:
                if ev.seq <= last.get(ev.project_id, after if project else 0):
                    continue
                last[ev.project_id] = ev.seq
                await outbox.put(StreamMessage(kind="event", event=ev))
            await outbox.put(None)

        pump: asyncio.Task | None = None
        observer.listeners.add(on_observer)  # queued in the outbox until the backlog is out
        try:
            last: dict[str, int] = {}
            if project is not None:
                for ev in await engine.hub.read(project, after_seq=after):
                    last[project] = ev.seq
                    await ws.send_text(StreamMessage(kind="event", event=ev).model_dump_json())
            await ws.send_text(StreamMessage(kind="backlog_done").model_dump_json())
            services.run_listeners.add(on_run_output)
            steps.add_listener(on_step)
            if project is not None:  # the calls running now: their steps so far, then live (older: /steps)
                for call in list(engine.projects[project].state.calls_in_flight.values()):
                    for step in await steps.for_call(project, call.call_id):
                        on_step(step)
            pump = asyncio.create_task(pump_events(last))
            while (msg := await outbox.get()) is not None:
                await ws.send_text(json.dumps(msg) if isinstance(msg, dict) else msg.model_dump_json())
        except WebSocketDisconnect:
            pass
        finally:
            services.run_listeners.discard(on_run_output)
            steps.remove_listener(on_step)
            observer.listeners.discard(on_observer)
            if pump is not None:
                pump.cancel()
            sub.close()

    # ------------------------------------------------------------ version, setup, update (docs/packaging.md)
    from sutra.api.release import release_router

    app.include_router(release_router(services))
    app.include_router(library_router(library, services))

    # ------------------------------------------------------------ the built UI
    if services.ui_dir is not None and (services.ui_dir / "index.html").exists():
        ui_root = services.ui_dir.resolve()

        @app.get("/{path:path}", include_in_schema=False)
        async def ui(path: str):
            if path.startswith("api/"):
                raise HTTPException(404)
            target = (ui_root / path).resolve()
            if path and target.is_file() and target.is_relative_to(ui_root):
                return FileResponse(target)
            return FileResponse(ui_root / "index.html")  # single-page app: every other path is the app

    return app
