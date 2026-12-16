"""Deliverables (Q45, Q50–Q52, Q65): the manifest, localhost hosting, Show in folder, Run.

- `read_manifest` reads and validates `output/deliverable.json`.
- `DeliverableHosting` serves static web deliverables (an HTML entry point) on a localhost
  link. Nothing is deployed publicly (Q51), and nothing the agents wrote is executed.
- `show_in_folder` opens the system file browser at a deliverable.
- `DeliverableRunner` runs an item's setup steps and run (or serve) command in the
  workspace with live output, **only when the user clicked Run** (Q52, Q65): `start`
  refuses unless `user_initiated=True`.
"""

from __future__ import annotations

import asyncio
import functools
import json
import os
import subprocess
import sys
import threading
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Literal

from pydantic import ValidationError

from sutra.core.documents import DeliverableItem, DeliverableManifest, DeliverableType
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


@dataclass
class RunHandle:
    """A user-started run. Iterate `lines()` for live output; `cancel()` kills the whole tree."""

    item: DeliverableItem
    commands: list[str]
    _queue: asyncio.Queue = field(default_factory=asyncio.Queue)
    _proc: asyncio.subprocess.Process | None = None
    _task: asyncio.Task | None = None
    _cancelled: bool = False
    exit_code: int | None = None

    async def lines(self) -> AsyncIterator[str]:
        while (line := await self._queue.get()) is not None:
            yield line

    async def wait(self) -> int | None:
        if self._task is not None:
            await self._task
        return self.exit_code

    async def cancel(self) -> None:
        self._cancelled = True
        if self._proc is not None:
            await kill_process_tree(self._proc)

    @property
    def cancelled(self) -> bool:
        return self._cancelled


class DeliverableRunner:
    def __init__(self) -> None:
        self.runs: list[RunHandle] = []

    async def start(
        self, workspace: str | Path, item: DeliverableItem, *, user_initiated: bool, kind: RunKind = "run",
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
        handle = RunHandle(item=item, commands=[*item.setup_steps, main])
        handle._task = asyncio.create_task(self._execute(Path(workspace), handle))
        self.runs.append(handle)
        return handle

    async def cancel_all(self) -> None:
        for h in self.runs:
            await h.cancel()

    async def _execute(self, cwd: Path, handle: RunHandle) -> None:
        env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUNBUFFERED": "1"}
        try:
            for command in handle.commands:
                if handle.cancelled:
                    break
                handle._queue.put_nowait(f"$ {command}")
                proc = await asyncio.create_subprocess_shell(
                    command, cwd=str(cwd), env=env, stdin=asyncio.subprocess.DEVNULL,
                    stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT, **new_group_kwargs(),
                )
                handle._proc = proc
                assert proc.stdout is not None
                while raw := await proc.stdout.readline():
                    handle._queue.put_nowait(raw.decode("utf-8", errors="replace").rstrip("\r\n"))
                handle.exit_code = await proc.wait()
                if handle.exit_code != 0:
                    break
            if handle.cancelled:
                handle._queue.put_nowait("[stopped]")
        except OSError as exc:
            handle._queue.put_nowait(f"[could not start: {exc}]")
            handle.exit_code = -1
        finally:
            handle._queue.put_nowait(None)
