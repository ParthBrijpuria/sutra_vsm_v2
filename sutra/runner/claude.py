"""`ClaudeCodeRunner`: runs agent turns with the Claude Code CLI (ADR 0001, docs/cli-facts.md).

One persistent CLI session per (unit, role): the first turn passes `--session-id`, later
turns `--resume` from the same cwd. Every call is isolated from the user's own setup:
`--strict-mcp-config` (Sutra's server only) + `--setting-sources project` +
`--disable-slash-commands`, plus whatever `disallowed_tools` the caller passes (connectors
not on the allowlist, see `connector_disallow_list`).

Per session, files are written to `<state dir>/<session id>/`: the MCP config, the Sutra
MCP server config, the hook settings + config and the system prompt. The prompt goes in
on stdin, and the system prompt from a file, so no long or quoted text ever passes through
`cmd.exe` (the npm `claude.CMD` shim is bypassed when it points at a real executable).

Output is `--output-format stream-json --verbose` (`--verbose` is required with stream-json in `-p`
mode, verified), read line by line while the call runs: each tool call, tool result and narration line
becomes an `AgentStep` for the step sink (sutra/runner/steps.py), and the final `result` line is parsed
exactly as the single `--output-format json` object was.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import shutil
import sys
import tempfile
import time
import uuid
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from sutra.core.domain import Role
from sutra.core.protocols import AgentResult, AgentSessionSpec, AgentTurn, EventStore, RunErrorKind
from sutra.core.tools import PERMISSION_TOOL, connector_prefix, mcp_tool_name
from sutra.mcp.handlers import SutraToolHandlers, ToolContext
from sutra.mcp.permissions import PermissionBridge
from sutra.mcp.relay import ToolRelay
from sutra.runner.parse import context_facts, parse_cli_output, parse_init_line
from sutra.runner import office
from sutra.runner.procs import ProcessJob, kill_process_tree, new_group_kwargs
from sutra.runner.steps import StepBuilder, StepRecorder, StepSink, current_call_id
from sutra.workspace.sandbox import HOOK_MATCHER, SCRATCH_DIR

log = logging.getLogger(__name__)

DEFAULT_TOOLS = "default"  # builtin_tools == ["default"] keeps the CLI's full built-in set
SUTRA_SERVER = "sutra"
# MCP tool calls (a permission prompt waiting for the user) must not time out. Value in ms.
MCP_TOOL_TIMEOUT_MS = str(7 * 24 * 3600 * 1000)
# Wall-clock cap per CLI call; on expiry the whole process tree is killed. A permission prompt
# waiting on the user counts, so this is generous; the engine's budget deadline is the real limit.
DEFAULT_CALL_TIMEOUT_S = 4 * 3600
# The CLI doesn't exit while a program the agent started is alive. This long after its result line, the call is over.
DEFAULT_RESULT_GRACE_S = 10.0
_READ_CHUNK = 1 << 16
# Recovery markers, verified on the real CLI (2.1.346, docs/cli-facts.md).
_SESSION_IN_USE = "is already in use"
_SESSION_MISSING = "No conversation found with session ID"


def claude_projects_dir() -> Path:
    """Where the CLI keeps session transcripts (honours CLAUDE_CONFIG_DIR)."""
    base = os.environ.get("CLAUDE_CONFIG_DIR")
    return (Path(base) if base else Path.home() / ".claude") / "projects"


def cwd_slug(cwd: str | Path) -> str:
    """The CLI's folder name for a cwd: every character outside [A-Za-z0-9] becomes '-' (verified)."""
    return re.sub(r"[^A-Za-z0-9]", "-", str(Path(cwd).resolve()))


def expected_transcript_path(cwd: str | Path, session_id: str) -> Path:
    return claude_projects_dir() / cwd_slug(cwd) / f"{session_id}.jsonl"


def find_transcript(session_id: str, cwd: str | Path | None = None) -> Path | None:
    """The session's transcript. It lives under the cwd the session was *created* in (a resume
    from another cwd keeps writing there, verified), so fall back to a search by id."""
    if cwd is not None:
        p = expected_transcript_path(cwd, session_id)
        if p.exists():
            return p
    root = claude_projects_dir()
    if root.is_dir():
        for p in root.glob(f"*/{session_id}.jsonl"):
            return p
    return None


class ClaudeNotFound(RuntimeError):
    pass


def resolve_claude(explicit: str | None = None) -> list[str]:
    """The command prefix that starts the CLI, bypassing an npm .CMD shim when possible."""
    path = explicit or shutil.which("claude")
    if not path:
        raise ClaudeNotFound("The Claude Code CLI ('claude') was not found on PATH")
    if path.lower().endswith((".cmd", ".bat")):
        target = _target_of_shim(Path(path))
        if target is not None:
            if target.suffix.lower() in (".js", ".cjs", ".mjs"):
                node = shutil.which("node")
                if node:
                    return [node, str(target)]
            else:
                return [str(target)]
    return [path]


def _target_of_shim(shim: Path) -> Path | None:
    try:
        text = shim.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    for m in re.finditer(r'"([^"]+\.(?:exe|js|cjs|mjs))"', text, re.I):
        raw = m.group(1)
        raw = re.sub(r"%~?dp0%?\\?", lambda _m: str(shim.parent) + "\\", raw, flags=re.I)
        candidate = Path(raw)
        if candidate.exists():
            return candidate
    return None


def connector_disallow_list(discovered: Iterable[str], allowlist: Iterable[str]) -> list[str]:
    """`--disallowedTools` entries removing every discovered connector not on the allowlist (F1)."""
    allowed = set(allowlist)
    return [connector_prefix(name) for name in discovered if name not in allowed and name != SUTRA_SERVER]


def _fwd(p: str | Path) -> str:
    return str(p).replace("\\", "/")


@dataclass
class _Running:
    spec: AgentSessionSpec
    proc: asyncio.subprocess.Process
    job: ProcessJob | None = None
    cancelled: bool = False
    result_at: float | None = None  # when the agent's answer (the result line) came, if nothing followed it


@dataclass
class SessionFiles:
    dir: Path
    mcp_config: Path
    settings: Path | None
    system_prompt: Path
    tokens: list[str] = field(default_factory=list)


class ClaudeCodeRunner:
    """Implements `AgentRunner` with asyncio subprocesses of the Claude Code CLI."""

    def __init__(
        self,
        store: EventStore,
        *,
        claude_command: list[str] | None = None,
        python_executable: str | None = None,
        state_dir: str | Path | None = None,
        handlers: SutraToolHandlers | None = None,
        bridge: PermissionBridge | None = None,
        extra_env: dict[str, str] | None = None,
        call_timeout_seconds: float = DEFAULT_CALL_TIMEOUT_S,
        result_grace_seconds: float = DEFAULT_RESULT_GRACE_S,
        step_sink: StepSink | None = None,
    ) -> None:
        self.store = store
        self._claude_command = claude_command
        self.python = python_executable or sys.executable
        self.state_dir = Path(state_dir) if state_dir else None
        self.handlers = handlers or SutraToolHandlers(store)
        self.bridge = bridge or PermissionBridge(store, clock=self.handlers.clock, new_id=self.handlers.new_id)
        self.relay = ToolRelay(self.handlers, self.bridge)
        self.extra_env = dict(extra_env or {})
        self.call_timeout_seconds = call_timeout_seconds
        self.result_grace_seconds = result_grace_seconds
        self._running: list[_Running] = []
        # Live steps of every call (decision 22): by default kept in the project's own database and handed to
        # listeners (`steps.add_listener`, the /api/stream `agent_step` frames).
        self.steps: StepSink = step_sink if step_sink is not None else StepRecorder.for_event_store(store)

    # ------------------------------------------------------------ AgentRunner
    async def run_turn(self, spec: AgentSessionSpec, turn: AgentTurn, *, resume: bool) -> AgentResult:
        """Run one turn. Safe to retry: a first turn whose session already exists (an earlier
        attempt created it) resumes it, and a resume of a session the CLI no longer has starts
        it again (the event log is the source of truth, Q15)."""
        await self.relay.start()
        # One builder for the whole call, so a recovery retry keeps counting the steps' index.
        builder = StepBuilder(project_id=spec.project_id, unit_id=spec.unit_id, role=spec.role,
                              call_id=current_call_id() or f"x-{uuid.uuid4().hex[:10]}", cwd=spec.cwd)
        result, raw = await self._run_once(spec, turn, resume=resume, builder=builder)
        recovered = None
        if not result.ok and not resume and _SESSION_IN_USE in raw:
            recovered = "session already existed: resumed it"
            result, raw = await self._run_once(spec, turn, resume=True, builder=builder)
        elif not result.ok and resume and _SESSION_MISSING in raw:
            recovered = "session not found by the CLI: started it again"
            result, raw = await self._run_once(spec, turn, resume=False, builder=builder)
        self._record_session(spec, result, recovered)
        return result

    async def _run_once(self, spec: AgentSessionSpec, turn: AgentTurn, *, resume: bool,
                        builder: StepBuilder | None = None) -> tuple[AgentResult, str]:
        """One CLI process. Returns the parsed result and the raw output (for recovery checks)."""
        try:
            command = self.command()
        except ClaudeNotFound:
            # Sutra starts without Claude Code (its setup screen says what to do); a call before then fails cleanly,
            # as AUTH so it isn't retried. Looked up again on the next call, so installing it needs no restart of runs.
            return AgentResult(ok=False, session_id=spec.session_id, error_kind=RunErrorKind.AUTH,
                               error="Claude Code isn't installed. Install it and log in (Sutra's setup screen shows "
                                     "how), then retry."), ""
        # Everything this call starts (a unit's background server included) dies when the call ends.
        job = ProcessJob()
        files = self._write_session_files(spec, write_roots=await self._write_roots(spec), job=job.name)
        argv = command + self.build_args(spec, turn, resume=resume, files=files)
        started = time.monotonic()
        try:
            proc = await asyncio.create_subprocess_exec(
                *argv,
                cwd=spec.cwd,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                env=self._env(spec, job),
                **new_group_kwargs(),
            )
        except OSError as exc:
            self._forget_tokens(files)
            job.close()
            return AgentResult(ok=False, session_id=spec.session_id, error_kind=RunErrorKind.CRASH,
                               error=f"could not start the Claude CLI: {exc}"), ""
        if not job.assign(proc.pid):
            log.warning("could not put the CLI process %s in a job; its children may outlive the turn", proc.pid)
        entry = _Running(spec, proc, job)
        self._running.append(entry)
        timed_out = closed_early = False
        stdout, stderr = bytearray(), bytearray()
        try:
            try:
                async with asyncio.timeout(self.call_timeout_seconds):
                    closed_early = await self._until_done(entry, asyncio.gather(
                        _feed_stdin(proc, turn.prompt.encode("utf-8")),
                        self._read_stdout(entry, stdout, builder),
                        _read_all(proc.stderr, stderr),
                        proc.wait(),
                    ))
            except TimeoutError:
                timed_out = True
                await kill_process_tree(proc)
        finally:
            self._running.remove(entry)
            self._forget_tokens(files)
            job.close()
            await self._close_office(spec)
        elapsed_ms = int((time.monotonic() - started) * 1000)
        out = stdout.decode("utf-8", errors="replace")
        context = context_facts(out)
        if entry.cancelled:
            return AgentResult(ok=False, session_id=spec.session_id, error_kind=RunErrorKind.CRASH, error="cancelled",
                               duration_ms=elapsed_ms, **context), ""
        if timed_out:
            return AgentResult(ok=False, session_id=spec.session_id, error_kind=RunErrorKind.CRASH,
                               error=f"timed out after {self.call_timeout_seconds:.0f} s; the CLI process tree was killed",
                               duration_ms=elapsed_ms, **context), ""
        err = stderr.decode("utf-8", errors="replace")
        code = None if closed_early else proc.returncode  # killed by us: the result line says how it went
        result = parse_cli_output(out, err, code, session_id=spec.session_id).model_copy(update=context)
        if not result.duration_ms:
            result.duration_ms = elapsed_ms
        if resume:
            await self._charge_difference(spec, result, total_saved=not closed_early)
        elif closed_early:
            result.session_total_usd = 0.0
        if not result.ok:
            self._capture_failure(files.dir, out, err, code, result)
        return result, f"{out}\n{err}"

    async def _until_done(self, entry: _Running, io: asyncio.Future) -> bool:
        """Wait for the CLI to exit and its pipes to close. A program the agent left open can hold up both, so
        `result_grace_seconds` after the result line (or the exit) the call's whole process tree is closed.
        True if the CLI itself had to be closed."""
        exited_at = None
        try:
            while not io.done():
                if exited_at is None and entry.proc.returncode is not None:
                    exited_at = time.monotonic()
                ended = entry.result_at or exited_at
                left = 1.0 if ended is None else ended + self.result_grace_seconds - time.monotonic()
                if left <= 0:
                    early = entry.proc.returncode is None
                    log.info("closing what a call of %s left open", entry.spec.unit_id)
                    if entry.job is not None:
                        entry.job.close()
                    await kill_process_tree(entry.proc)
                    await asyncio.wait({io}, timeout=5)  # the pipes close with their last holder
                    return early
                await asyncio.wait({io}, timeout=min(left, 1.0))
            io.result()  # raise what a reader raised
            return False
        finally:
            if not io.done():
                io.cancel()
                await asyncio.gather(io, return_exceptions=True)

    async def _close_office(self, spec: AgentSessionSpec) -> None:
        """A hidden Word or Excel that the call's scripts left open isn't in its job (`runner.office`)."""
        try:
            if closed := await asyncio.to_thread(office.close_left_open, spec.cwd or spec.sandbox_root):
                log.info("closed hidden Office programs %s left open: %s", spec.unit_id, closed)
        except Exception:  # noqa: BLE001 - tidying up must not fail a call that is done
            log.exception("could not look for Office programs left open")

    async def _charge_difference(self, spec: AgentSessionSpec, result: AgentResult, *, total_saved: bool) -> None:
        """The CLI reports a resumed session's running total (2.1.349, docs/cli-facts.md): charge what this call
        added. A total below the previous one is a fresh count (an older CLI, a reset), charged whole.

        The CLI saves the total only when it exits by itself, so after a call Sutra had to close
        (`total_saved=False`) the next resume counts on from the same point as this one did."""
        try:
            previous = previous_session_total(await self.store.read(spec.project_id), spec.session_id)
        except Exception:  # noqa: BLE001 - a store hiccup must not lose the call's result
            log.warning("could not read the previous total of session %s", spec.session_id, exc_info=True)
            return
        if result.session_total_usd is not None and result.session_total_usd >= previous:
            result.cost_usd = result.session_total_usd - previous
        if not total_saved:
            result.session_total_usd = previous

    async def _read_stdout(self, entry: _Running, out: bytearray, builder: StepBuilder | None) -> None:
        """Keep the whole stdout (the result line is parsed from it at the end) and turn each complete line
        into steps as it arrives. Read in chunks, not `readline`, so a huge line (a big tool result) can't
        overrun the stream's line limit."""
        stdout = entry.proc.stdout
        assert stdout is not None
        pending = bytearray()
        while chunk := await stdout.read(_READ_CHUNK):
            out.extend(chunk)
            pending.extend(chunk)
            if b"\n" in chunk:
                *lines, rest = bytes(pending).split(b"\n")
                pending = bytearray(rest)
                for line in lines:
                    kind = _line_type(line)
                    if kind == "result":
                        entry.result_at = time.monotonic()
                    elif kind in ("assistant", "user"):  # another round started: wait for its result
                        entry.result_at = None
                    if builder is not None:
                        await self._emit(builder, line)
        if builder is not None and pending.strip():
            await self._emit(builder, bytes(pending))

    async def _emit(self, builder: StepBuilder, line: bytes) -> None:
        try:
            steps = builder.feed_line(line)
        except Exception:  # noqa: BLE001 - an unexpected line shape must never stop the call
            log.debug("could not build steps from a stream-json line", exc_info=True)
            return
        for step in steps:
            try:
                await self.steps(step)
            except Exception:  # noqa: BLE001
                log.warning("step sink failed", exc_info=True)

    # ------------------------------------------------------------ transcripts and failure capture
    def transcript_path(self, spec: AgentSessionSpec) -> Path | None:
        """The CLI's transcript (JSONL) of this session, if it exists."""
        return find_transcript(spec.session_id, spec.cwd)

    def _record_session(self, spec: AgentSessionSpec, result: AgentResult, recovered: str | None) -> None:
        """Keep `<session dir>/session.json` current: where the transcript is, for prompt tuning."""
        d = self.session_dir(spec)
        path = d / "session.json"
        try:
            info = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        except (OSError, json.JSONDecodeError):
            info = {}
        transcript = find_transcript(spec.session_id, spec.cwd)
        info.update({
            "session_id": spec.session_id, "project_id": spec.project_id, "unit_id": spec.unit_id,
            "role": spec.role.value, "model": spec.model, "cwd": spec.cwd,
            "transcript_path": str(transcript) if transcript else str(expected_transcript_path(spec.cwd, spec.session_id)),
            "transcript_exists": transcript is not None,
            "turns_run": int(info.get("turns_run", 0)) + 1,
            "last_ok": result.ok,
        })
        if recovered:
            info.setdefault("recoveries", []).append(recovered)
        try:
            _write_json(path, info)
        except OSError:
            pass

    def _capture_failure(self, session_dir: Path, out: str, err: str, code: int | None, result: AgentResult) -> None:
        """Save the raw output of every failed call, so unknown shapes (the real rate-limit
        error, F5) can be read and added to the classifier and docs/cli-facts.md."""
        try:
            errors = session_dir / "errors"
            errors.mkdir(exist_ok=True)
            n = len(list(errors.glob("*.json"))) + 1
            _write_json(errors / f"{n:04d}.json", {
                "exit_code": code, "classified_as": result.error_kind.value if result.error_kind else None,
                "retry_after_seconds": result.retry_after_seconds,
                "stdout": out[-200_000:], "stderr": err[-50_000:],
            })
        except OSError:
            pass

    async def cancel(self, project_id: str, unit_id: str | None = None) -> None:
        for entry in list(self._running):
            if entry.spec.project_id == project_id and (unit_id is None or entry.spec.unit_id == unit_id):
                entry.cancelled = True
                await kill_process_tree(entry.proc)
                if entry.job is not None:
                    entry.job.close()

    async def discover_connectors(self) -> list[str]:
        """Read the stream-json init line (emitted before any API call), then kill the process."""
        argv = self.command() + [
            "-p", "--output-format", "stream-json", "--verbose", "--no-session-persistence",
            "--model", "haiku", "--tools", "",
        ]
        proc = await asyncio.create_subprocess_exec(
            *argv, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL, cwd=tempfile.gettempdir(), env=self._env(), **new_group_kwargs(),
        )
        job = ProcessJob()
        job.assign(proc.pid)
        try:
            assert proc.stdin is not None and proc.stdout is not None
            proc.stdin.write(b"Reply with OK.")
            await proc.stdin.drain()
            proc.stdin.close()
            async with asyncio.timeout(60):
                while line := await proc.stdout.readline():
                    names = parse_init_line(line.decode("utf-8", errors="replace"))
                    if names is not None:
                        return [n for n in names if n != SUTRA_SERVER]
            return []
        finally:
            await kill_process_tree(proc)
            job.close()

    async def aclose(self) -> None:
        for entry in list(self._running):
            await kill_process_tree(entry.proc)
            if entry.job is not None:
                entry.job.close()
        await self.relay.stop()
        closer = getattr(self.steps, "aclose", None)
        if closer is not None:
            await closer()

    # ------------------------------------------------------------ building the call
    def command(self) -> list[str]:
        if self._claude_command is None:
            self._claude_command = resolve_claude()
        return list(self._claude_command)

    def build_args(self, spec: AgentSessionSpec, turn: AgentTurn, *, resume: bool, files: SessionFiles) -> list[str]:
        args = ["-p", "--output-format", "stream-json", "--verbose", "--model", spec.model]
        args += ["--resume", spec.session_id] if resume else ["--session-id", spec.session_id]
        args += ["--strict-mcp-config", "--mcp-config", _fwd(files.mcp_config)]
        args += ["--setting-sources", "project", "--disable-slash-commands"]
        if files.settings is not None:
            args += ["--settings", _fwd(files.settings)]
        if spec.system_prompt:
            # No built-in tools (S2): Claude Code's default coding prompt is dead weight, so
            # replace it. Otherwise append, keeping its tool-use guidance.
            flag = "--system-prompt-file" if spec.builtin_tools == [] else "--append-system-prompt-file"
            args += [flag, _fwd(files.system_prompt)]
        if spec.builtin_tools != [DEFAULT_TOOLS]:
            args += ["--tools", ",".join(spec.builtin_tools)]
        allowed = list(dict.fromkeys([*spec.allowed_tools, *(mcp_tool_name(t) for t in spec.sutra_tools)]))
        if allowed:
            args += ["--allowedTools", ",".join(allowed)]
        if spec.disallowed_tools:
            args += ["--disallowedTools", ",".join(spec.disallowed_tools)]
        if spec.permission_prompts:
            args += ["--permission-prompt-tool", mcp_tool_name(PERMISSION_TOOL)]
        if turn.json_schema is not None:
            args += ["--json-schema", json.dumps(turn.json_schema, separators=(",", ":"))]
        if turn.max_cost_usd is not None:
            args += ["--max-budget-usd", f"{turn.max_cost_usd:.4f}"]
        if spec.effort:
            args += ["--effort", spec.effort]
        return args

    def session_dir(self, spec: AgentSessionSpec) -> Path:
        if self.state_dir is not None:
            base = self.state_dir
        elif spec.sandbox_root:
            base = Path(spec.sandbox_root) / ".sutra" / "sessions"
        else:
            base = Path(tempfile.gettempdir()) / "sutra-sessions"
        safe = re.sub(r"[^A-Za-z0-9_.-]", "_", spec.session_id)
        return base / safe

    async def _write_roots(self, spec: AgentSessionSpec) -> list[str]:
        """Where this session may write (docs/sandbox.md): the unit's folder, plus the folder of every
        interface the unit provides (`<parent folder>/_interfaces/<id>/`, from `interface_registered`)."""
        if not spec.sandbox_root:
            return []
        roots = [spec.cwd or spec.sandbox_root]
        try:
            events = await self.store.read(spec.project_id)
        except Exception:  # noqa: BLE001 - a store hiccup must not stop the turn; the unit folder still applies
            return roots
        for e in events:
            if getattr(e, "type", None) == "interface_registered" and e.interface.provider == spec.unit_id:
                folder = os.path.dirname(e.interface.path.replace("\\", "/"))
                if folder:
                    roots.append(os.path.join(spec.sandbox_root, folder))
        return roots

    def _write_session_files(self, spec: AgentSessionSpec, write_roots: list[str] | None = None,
                             job: str | None = None) -> SessionFiles:
        d = self.session_dir(spec)
        d.mkdir(parents=True, exist_ok=True)
        ctx = ToolContext(project_id=spec.project_id, unit_id=spec.unit_id, role=spec.role)
        relay = {"host": self.relay.host, "port": self.relay.port}
        tokens = []

        mcp_token = self.relay.register(ctx)
        tokens.append(mcp_token)
        server_cfg = d / "sutra-mcp.json"
        _write_json(server_cfg, {
            "project_id": spec.project_id, "unit_id": spec.unit_id, "role": spec.role.value,
            "tools": list(spec.sutra_tools), "permission_prompts": spec.permission_prompts,
            "relay": {**relay, "token": mcp_token},
        })
        mcp_config = d / "mcp.json"
        _write_json(mcp_config, {"mcpServers": {SUTRA_SERVER: {
            "command": _fwd(self.python),
            "args": ["-m", "sutra.mcp.server", "--config", _fwd(server_cfg)],
            "env": {"PYTHONPATH": _fwd(_package_root()), "PYTHONIOENCODING": "utf-8"},
        }}})

        settings = None
        if spec.sandbox_root:
            hook_token = self.relay.register(ctx)
            tokens.append(hook_token)
            hook_cfg = d / "hook.json"
            _write_json(hook_cfg, {"root": spec.sandbox_root, "write_roots": list(write_roots or [spec.cwd or spec.sandbox_root]),
                                   "job": job, "relay": {**relay, "token": hook_token}})
            # Run by path: the hook finds Sutra's package from there, so the CLI needs no PYTHONPATH for it.
            hook = _package_root() / "sutra" / "workspace" / "hook.py"
            command = f'"{_fwd(self.python)}" "{_fwd(hook)}" --config "{_fwd(hook_cfg)}"'
            settings = d / "settings.json"
            _write_json(settings, {"hooks": {"PreToolUse": [
                {"matcher": HOOK_MATCHER, "hooks": [{"type": "command", "command": command}]}
            ]}})

        system_prompt = d / "system_prompt.md"
        system_prompt.write_text(spec.system_prompt, encoding="utf-8")
        return SessionFiles(d, mcp_config, settings, system_prompt, tokens)

    def _forget_tokens(self, files: SessionFiles) -> None:
        for t in files.tokens:
            self.relay.unregister(t)

    def _env(self, spec: AgentSessionSpec | None = None, job: ProcessJob | None = None) -> dict[str, str]:
        """The CLI's environment, which the agent's shell inherits. So Sutra's own package folder must not be on
        PYTHONPATH (the MCP server gets it in its config), and temporary files go to the unit's scratch folder."""
        env = dict(os.environ)
        env.setdefault("MCP_TOOL_TIMEOUT", MCP_TOOL_TIMEOUT_MS)
        kept = [p for p in env.pop("PYTHONPATH", "").split(os.pathsep) if p and Path(p).resolve() != _package_root()]
        if kept:
            env["PYTHONPATH"] = os.pathsep.join(kept)
        if spec is not None and spec.sandbox_root:
            scratch = Path(spec.cwd or spec.sandbox_root).resolve() / SCRATCH_DIR
            scratch.mkdir(parents=True, exist_ok=True)
            env.update(dict.fromkeys(("TMPDIR", "TEMP", "TMP"), str(scratch)))
        if spec is not None and spec.role != Role.LEAF:
            # With --max-budget-usd the CLI tells the model how much money is left, and roles then judged and planned
            # by it. This switches that note off; the limit itself still holds. Workers do plan by their budget.
            env["CLAUDE_CODE_DISABLE_ATTACHMENTS"] = "1"
        if job is not None:
            env.update(job.env)
        env.update(self.extra_env)
        return env


def previous_session_total(events: Iterable[Any], session_id: str) -> float:
    """What the CLI session had cost in all when its last call ended, from the event log (0 if unknown). Calls
    recorded before v0.2 have no `session_total_usd`: their `cost_usd` was the CLI's total, taken as it came."""
    calls, total = set(), 0.0
    for e in events:
        if e.type == "agent_call_started" and e.session_id == session_id:
            calls.add(e.call_id)
        elif e.type == "agent_call_finished" and e.call_id in calls:
            if e.session_total_usd is not None:
                total = e.session_total_usd
            elif e.cost_usd > 0:
                total = e.cost_usd
    return total


_TYPE_RE = re.compile(rb'"type"\s*:\s*"(result|assistant|user)"')


def _line_type(line: bytes) -> str | None:
    """The `type` of a stream-json line if it is a result, assistant or user line. The search first: most lines
    don't need parsing, and some are megabytes long."""
    if not _TYPE_RE.search(line):
        return None
    try:
        obj = json.loads(line)
    except ValueError:
        return None
    return obj.get("type") if isinstance(obj, dict) else None


async def _feed_stdin(proc: asyncio.subprocess.Process, data: bytes) -> None:
    """Send the prompt and close stdin (the CLI reads the prompt to EOF). A process that died early is not
    an error here: its exit shows in the result."""
    assert proc.stdin is not None
    try:
        proc.stdin.write(data)
        await proc.stdin.drain()
    except (BrokenPipeError, ConnectionResetError, OSError):
        pass
    finally:
        try:
            proc.stdin.close()
        except (BrokenPipeError, ConnectionResetError, OSError, RuntimeError):
            pass


async def _read_all(stream: asyncio.StreamReader | None, into: bytearray) -> None:
    if stream is None:
        return
    while chunk := await stream.read(_READ_CHUNK):
        into.extend(chunk)


def _package_root() -> Path:
    return Path(__file__).resolve().parents[2]


def _write_json(path: Path, data: Any) -> None:
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")
