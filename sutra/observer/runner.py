"""The observer's CLI calls (docs/observer.md): outside `MeteredRunner` and the ledger, like `discover_connectors`
(sutra/runner/claude.py). One-shot `claude -p` processes: no session persistence, no built-in tools, a JSON
schema for the answer, a cost ceiling, and a cwd outside the workspace. The cost comes from the CLI's result and
goes on the observer's own meter, never the project's budget."""

from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
from pathlib import Path
from typing import Literal, Protocol, TypeVar

from pydantic import BaseModel, ValidationError

from sutra.observer.mcp_server import SERVER_NAME, mcp_tool_names
from sutra.runner.parse import parse_cli_output
from sutra.runner.procs import ProcessJob, kill_process_tree, new_group_kwargs

M = TypeVar("M", bound=BaseModel)
CALL_TIMEOUT_S = 600


class ObserverCallError(RuntimeError):
    def __init__(self, message: str, cost_usd: float = 0.0) -> None:
        super().__init__(message)
        self.cost_usd = cost_usd


class ObserverRunner(Protocol):
    async def run(self, prompt: str, message: str, *, model: str, schema: type[M],
                  tools: Literal["none", "observer"], max_cost_usd: float) -> tuple[M, float]:
        """The parsed answer and what the call cost. Raises ObserverCallError (with its cost) on failure."""
        ...


class ClaudeObserverRunner:
    """Runs the observer's calls on the Claude CLI. `scope(workspace, project_id)` gives the runner for one
    project (the `sutra-observer` MCP server needs to know which run it reads)."""

    def __init__(self, command: list[str] | None = None, *, claude_projects_dir: Path | None = None,
                 workspace: str | None = None, project_id: str | None = None, env: dict[str, str] | None = None) -> None:
        self._command = command
        self.claude_projects_dir = claude_projects_dir
        self.workspace = workspace
        self.project_id = project_id
        self.env = env

    def scope(self, workspace: str, project_id: str) -> ClaudeObserverRunner:
        return ClaudeObserverRunner(self._command, claude_projects_dir=self.claude_projects_dir, workspace=workspace,
                                    project_id=project_id, env=self.env)

    def command(self) -> list[str]:
        if self._command is None:
            from sutra.runner.claude import resolve_claude
            self._command = resolve_claude()
        return list(self._command)

    def _mcp_config(self, folder: Path) -> Path:
        if self.workspace is None or self.project_id is None:
            raise ObserverCallError("the observer's tools need a project (scope the runner first)")
        args = ["-m", "sutra.observer.mcp_server", "--workspace", self.workspace, "--project", self.project_id,
                "--log", str(folder / "observer-mcp.log")]
        if self.claude_projects_dir is not None:
            args += ["--claude-projects-dir", str(self.claude_projects_dir)]
        path = folder / "observer-mcp.json"
        path.write_text(json.dumps({"mcpServers": {SERVER_NAME: {"command": sys.executable, "args": args}}}),
                        encoding="utf-8")
        return path

    async def run(self, prompt: str, message: str, *, model: str, schema: type[M],
                  tools: Literal["none", "observer"], max_cost_usd: float) -> tuple[M, float]:
        from sutra.runner.claude import _package_root

        with tempfile.TemporaryDirectory(prefix="sutra-observer-") as tmp:
            folder = Path(tmp)
            system = folder / "system.md"
            system.write_text(prompt, encoding="utf-8")
            argv = self.command() + [
                "-p", "--output-format", "json", "--no-session-persistence", "--model", model, "--tools", "",
                "--disable-slash-commands", "--system-prompt-file", str(system),
                "--json-schema", json.dumps(schema.model_json_schema(), separators=(",", ":")),
                "--max-budget-usd", f"{max(0.0, max_cost_usd):.4f}"]
            if tools == "observer":
                argv += ["--strict-mcp-config", "--mcp-config", str(self._mcp_config(folder)),
                         "--allowedTools", ",".join(mcp_tool_names())]
            else:
                argv += ["--strict-mcp-config"]
            env = dict(self.env or os.environ)
            env["PYTHONPATH"] = os.pathsep.join(filter(None, [str(_package_root()), env.get("PYTHONPATH", "")]))
            proc = await asyncio.create_subprocess_exec(
                *argv, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
                cwd=tmp, env=env, **new_group_kwargs())
            job = ProcessJob()
            job.assign(proc.pid)
            try:
                async with asyncio.timeout(CALL_TIMEOUT_S):
                    out, err = await proc.communicate(message.encode("utf-8"))
            except TimeoutError as exc:
                raise ObserverCallError("the observer's call timed out") from exc
            finally:
                await kill_process_tree(proc)
                job.close()
        result = parse_cli_output(out.decode("utf-8", errors="replace"), err.decode("utf-8", errors="replace"),
                                  proc.returncode)
        cost = result.cost_usd or 0.0
        if not result.ok:
            raise ObserverCallError(result.error or "the observer's call failed", cost)
        data = result.structured
        if data is None:
            try:
                data = json.loads(result.text)
            except (TypeError, json.JSONDecodeError) as exc:
                raise ObserverCallError("the observer's answer wasn't JSON", cost) from exc
        try:
            return schema.model_validate(data), cost
        except ValidationError as exc:
            raise ObserverCallError(f"the observer's answer didn't match its schema: {exc}", cost) from exc
