"""Deliverables (Q45, Q50–Q52, Q65): the manifest, localhost hosting, Show in folder, Run.

- `read_manifest` reads and validates `output/deliverable.json`.
- `DeliverableHosting` serves static web deliverables (an HTML entry point) on a localhost
  link. Nothing is deployed publicly (Q51), and nothing the agents wrote is executed.
- `show_in_folder` opens the system file browser at a deliverable.
- `open_with_default_app` opens any output file in its default app, refusing files that would run.
- `DeliverableRunner` runs an item's setup steps and run (or serve) command in the
  workspace, **only when the user clicked Run** (Q52, Q65): `start` refuses unless
  `user_initiated=True`. It writes run started/finished events, streams `RunOutput`
  chunks to a callback and saves the full log under `.sutra/runs/`.
"""

from __future__ import annotations

import asyncio
import functools
import inspect
import json
import os
import re
import subprocess
import sys
import threading
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Literal

from pydantic import ValidationError

from sutra.core import events as ev
from sutra.core.api import RunOutput
from sutra.core.documents import DeliverableItem, DeliverableManifest, DeliverableType
from sutra.core.protocols import EventStore
from sutra.mcp.handlers import short_id, utc_now
from sutra.runner.procs import kill_process_tree, new_group_kwargs

MANIFEST_PATH = "output/deliverable.json"
HOSTABLE = (DeliverableType.STATIC_SITE, DeliverableType.WEB_APP)


class ManifestError(ValueError):
    pass


def read_manifest(workspace: str | Path) -> DeliverableManifest | None:
    """The validated manifest, or None if the root hasn't written one. Invalid → ManifestError."""
    path = Path(workspace) / MANIFEST_PATH
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return DeliverableManifest.model_validate(data)
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise ManifestError(f"{MANIFEST_PATH} is not valid JSON: {exc}") from exc
    except ValidationError as exc:
        raise ManifestError(f"{MANIFEST_PATH} doesn't match the manifest format: {exc}") from exc


def entry_path(workspace: str | Path, item: DeliverableItem) -> Path:
    """Absolute path of an item's entry point, which must stay inside the workspace."""
    root = Path(workspace).resolve()
    p = (root / item.entry_point).resolve()
    if not p.is_relative_to(root) or p.is_relative_to(root / ".sutra"):
        raise ManifestError(f"entry point {item.entry_point!r} is outside the workspace")
    return p


# ---------------------------------------------------------------- Show in folder
def show_in_folder_command(path: Path) -> list[str]:
    if sys.platform == "win32":
        return ["explorer", f"/select,{path}"] if path.is_file() else ["explorer", str(path)]
    if sys.platform == "darwin":
        return ["open", "-R", str(path)] if path.is_file() else ["open", str(path)]
    return ["xdg-open", str(path if path.is_dir() else path.parent)]


def show_in_folder(path: str | Path) -> None:
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(str(p))
    subprocess.Popen(show_in_folder_command(p.resolve()), stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


# ---------------------------------------------------------------- Open in the default app
# The default app for these runs them rather than showing them: a click on "Open" must never execute a file.
RUNS_INSTEAD_OF_OPENING = frozenset({
    ".bat", ".cmd", ".com", ".exe", ".msi", ".msp", ".msc", ".scr", ".pif", ".cpl", ".lnk", ".url", ".scf",
    ".ps1", ".psm1", ".psd1", ".ps1xml", ".psc1", ".vb", ".vbs", ".vbe", ".js", ".jse", ".mjs", ".cjs", ".ws", ".wsf",
    ".wsh", ".wsc", ".hta", ".jar", ".reg", ".inf", ".application", ".appref-ms", ".gadget", ".py", ".pyw", ".pyz",
    ".pyc", ".sh", ".bash", ".zsh", ".ksh", ".csh", ".fish", ".command", ".tool", ".app", ".action", ".workflow",
    ".scpt", ".applescript", ".desktop", ".run", ".bin", ".appimage", ".deb", ".rpm", ".pkg", ".mpkg", ".dmg",
    ".elf", ".out", ".pl", ".rb", ".php",
})
WOULD_RUN_REASON = "this file would run, not open; use Show in folder or Run"


class WouldRunError(ValueError):
    """Opening this file with its default app would run it."""


def would_run(path: str | Path) -> bool:
    """Whether the system's default app would execute this file instead of showing it. Directories never do."""
    p = Path(path)
    if p.is_dir():
        return False
    suffix = p.name.rstrip(". ").rpartition(".")[2].lower()  # Windows ignores trailing dots and spaces
    suffix = f".{suffix}" if "." in p.name.rstrip(". ") else ""
    if suffix in RUNS_INSTEAD_OF_OPENING:
        return True
    if sys.platform == "win32":
        pathext = {x.strip().lower() for x in os.environ.get("PATHEXT", "").split(";") if x.strip()}
        return suffix in pathext
    # macOS `open` runs an executable file in Terminal; xdg-open may too
    return os.name == "posix" and p.is_file() and os.access(p, os.X_OK)  # Windows says X_OK for every file


def open_with_default_app_command(path: Path) -> list[str] | None:
    """The command that opens `path` in its default app (a folder in the file manager); None on Windows,
    where `os.startfile` does it."""
    if sys.platform == "win32":
        return None
    return ["open", str(path)] if sys.platform == "darwin" else ["xdg-open", str(path)]


def open_with_default_app(path: str | Path) -> None:
    """Open a file in its default app, or a folder in the file manager. Refuses files that would run."""
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(str(p))
    p = p.resolve()
    if would_run(p):
        raise WouldRunError(WOULD_RUN_REASON)
    cmd = open_with_default_app_command(p)
    if cmd is None:
        os.startfile(str(p))  # type: ignore[attr-defined]  # Windows only; no shell, no console
        return
    subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


# ---------------------------------------------------------------- localhost hosting
class _QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, format: str, *args: object) -> None:  # noqa: A002
        pass


@dataclass
class _Hosted:
    server: ThreadingHTTPServer
    thread: threading.Thread
    directory: Path

    @property
    def port(self) -> int:
        return self.server.server_address[1]


class DeliverableHosting:
    """Serves static web deliverables on 127.0.0.1, one server per folder, reused across calls."""

    def __init__(self) -> None:
        self._hosted: dict[Path, _Hosted] = {}

    def can_host(self, workspace: str | Path, item: DeliverableItem) -> bool:
        if item.type not in HOSTABLE:
            return False
        try:
            p = entry_path(workspace, item)
        except ManifestError:
            return False
        return p.is_dir() or p.suffix.lower() in (".html", ".htm")

    def host(self, workspace: str | Path, item: DeliverableItem) -> str:
        """Start (or reuse) a localhost server for the item; returns its URL."""
        if not self.can_host(workspace, item):
            raise ManifestError(f"{item.name!r} is not a static web deliverable that can be hosted")
        p = entry_path(workspace, item)
        if not p.exists():
            raise FileNotFoundError(str(p))
        directory = p if p.is_dir() else p.parent
        hosted = self._hosted.get(directory)
        if hosted is None:
            handler = functools.partial(_QuietHandler, directory=str(directory))
            server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
            thread = threading.Thread(target=server.serve_forever, name=f"sutra-host-{directory.name}", daemon=True)
            thread.start()
            hosted = self._hosted[directory] = _Hosted(server, thread, directory)
        page = "" if p.is_dir() else p.name
        return f"http://127.0.0.1:{hosted.port}/{page}"

    def stop(self, workspace: str | Path, item: DeliverableItem) -> None:
        p = entry_path(workspace, item)
        directory = p if p.is_dir() else p.parent
        hosted = self._hosted.pop(directory, None)
        if hosted:
            hosted.server.shutdown()
            hosted.server.server_close()

    def stop_all(self) -> None:
        for hosted in self._hosted.values():
            hosted.server.shutdown()
            hosted.server.server_close()
        self._hosted.clear()


# ---------------------------------------------------------------- Run button
RunKind = Literal["run", "serve"]
OutputCallback = Callable[[RunOutput], Awaitable[None] | None]
RUNS_DIR = ".sutra/runs"


@dataclass
class RunHandle:
    """A user-started run. `cancel()` kills the whole process tree; `wait()` returns the exit code."""

    run_id: str
    project_id: str
    index: int
    item: DeliverableItem
    commands: list[str]
    log_path: str  # relative to the workspace
    _proc: asyncio.subprocess.Process | None = None
    _task: asyncio.Task | None = None
    _cancelled: bool = False
    exit_code: int | None = None

    async def wait(self) -> int | None:
        if self._task is not None:
            await asyncio.shield(self._task)
        return self.exit_code

    async def cancel(self) -> None:
        self._cancelled = True
        if self._proc is not None:
            await kill_process_tree(self._proc)

    @property
    def cancelled(self) -> bool:
        return self._cancelled

    @property
    def done(self) -> bool:
        return self._task is not None and self._task.done()


class DeliverableRunner:
    """Runs deliverables when the user clicks Run (Q52, Q65).

    - writes `deliverable_run_started` / `deliverable_run_finished` through `store` (if given);
    - sends every output chunk to `on_output` as an ephemeral `RunOutput` (the engine forwards
      it as `StreamMessage(kind="run_output")`; chunks are never events);
    - saves the full output to `.sutra/runs/<run_id>.log`.
    """

    def __init__(
        self,
        store: EventStore | None = None,
        *,
        on_output: OutputCallback | None = None,
        clock: Callable[[], datetime] = utc_now,
        new_id: Callable[[str], str] = short_id,
    ) -> None:
        self.store = store
        self.on_output = on_output
        self.clock = clock
        self.new_id = new_id
        self.runs: dict[str, RunHandle] = {}

    async def start(
        self,
        workspace: str | Path,
        item: DeliverableItem,
        *,
        user_initiated: bool,
        project_id: str = "",
        index: int = 0,
        kind: RunKind = "run",
    ) -> RunHandle:
        """Run the item's setup steps, then its run (or serve) command, in the workspace.

        Sutra never runs deliverables on its own (Q65): callers must pass user_initiated=True,
        which only the API route behind the Run button does.
        """
        if not user_initiated:
            raise PermissionError("Deliverables only run when the user clicks Run")
        main = item.serve_command if kind == "serve" else item.run_command
        if not main:
            raise ManifestError(f"{item.name!r} has no {kind} command")
        root = Path(workspace)
        run_id = self.new_id("run")
        handle = RunHandle(run_id=run_id, project_id=project_id, index=index, item=item,
                           commands=[*item.setup_steps, main], log_path=f"{RUNS_DIR}/{run_id}.log")
        if self.store is not None:
            await self.store.append(ev.DeliverableRunStarted(
                ts=self.clock(), project_id=project_id, run_id=run_id, index=index, command=main))
        self.runs[run_id] = handle
        handle._task = asyncio.create_task(self._execute(root, handle))
        return handle

    async def stop(self, run_id: str) -> None:
        handle = self.runs.get(run_id)
        if handle is None:
            raise KeyError(run_id)
        await handle.cancel()
        await handle.wait()

    async def cancel_all(self) -> None:
        for h in list(self.runs.values()):
            await h.cancel()

    @staticmethod
    def read_log(workspace: str | Path, run_id: str) -> str:
        if not re.fullmatch(r"[A-Za-z0-9_-]+", run_id):
            raise ValueError("bad run id")
        p = Path(workspace) / RUNS_DIR / f"{run_id}.log"
        return p.read_text(encoding="utf-8", errors="replace") if p.exists() else ""

    async def _emit(self, handle: RunHandle, log, stream: str, text: str) -> None:
        log.write(text)
        log.flush()
        if self.on_output is not None:
            try:
                r = self.on_output(RunOutput(run_id=handle.run_id, stream=stream, text=text))
                if inspect.isawaitable(r):
                    await r
            except Exception:  # noqa: BLE001 - a broken listener must not break the run
                pass

    async def _pump(self, handle: RunHandle, log, stream: str, reader: asyncio.StreamReader) -> None:
        while raw := await reader.readline():
            text = raw.decode("utf-8", errors="replace").replace("\r\n", "\n")
            await self._emit(handle, log, stream, text)

    async def _execute(self, cwd: Path, handle: RunHandle) -> None:
        env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUNBUFFERED": "1"}
        log_file = cwd / handle.log_path
        log_file.parent.mkdir(parents=True, exist_ok=True)
        with log_file.open("w", encoding="utf-8", newline="\n") as log:
            try:
                for command in handle.commands:
                    if handle.cancelled:
                        break
                    await self._emit(handle, log, "stdout", f"$ {command}\n")
                    proc = await asyncio.create_subprocess_shell(
                        command, cwd=str(cwd), env=env, stdin=asyncio.subprocess.DEVNULL,
                        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, **new_group_kwargs(),
                    )
                    handle._proc = proc
                    assert proc.stdout is not None and proc.stderr is not None
                    await asyncio.gather(self._pump(handle, log, "stdout", proc.stdout),
                                         self._pump(handle, log, "stderr", proc.stderr))
                    handle.exit_code = await proc.wait()
                    if handle.cancelled or handle.exit_code != 0:
                        break
            except OSError as exc:
                await self._emit(handle, log, "stderr", f"[could not start: {exc}]\n")
                handle.exit_code = -1
            if handle.cancelled:
                handle.exit_code = None
                await self._emit(handle, log, "stderr", "[stopped]\n")
        if self.store is not None:
            await self.store.append(ev.DeliverableRunFinished(
                ts=self.clock(), project_id=handle.project_id, run_id=handle.run_id,
                exit_code=handle.exit_code, log_path=handle.log_path))
