"""`sutra-observer`: the ask agent's read-only MCP server (stdio), scoped to one project.

    python -m sutra.observer.mcp_server --workspace <ws> --project <id> [--claude-projects-dir <dir>]

It reads the run's sutra.db and observer.db read-only and the workspace under the sandbox's read rules. It has
no way to write anything: no relay to the engine, no file writes.
"""

from __future__ import annotations

import argparse
import logging
import sys
from typing import Annotated, Any

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError as McpToolError
from pydantic import Field

from sutra.observer.tools import ObserverTools, ToolError

SERVER_NAME = "sutra-observer"
TOOL_NAMES = ("query_events", "list_calls", "get_call", "get_flow", "list_files", "read_file")
log = logging.getLogger("sutra.observer.mcp")


def mcp_tool_names() -> list[str]:
    return [f"mcp__{SERVER_NAME}__{n}" for n in TOOL_NAMES]


def build_server(tools: ObserverTools) -> MCPServer:
    server = MCPServer(SERVER_NAME, instructions="Read-only access to one Sutra run: its event log, agent calls, "
                                                 "the observer's flow and the workspace files.")

    def run(name: str, **args: Any) -> dict[str, Any]:
        try:
            return tools.call(name, {k: v for k, v in args.items() if v is not None})
        except ToolError as exc:
            raise McpToolError(str(exc)) from exc
        except Exception as exc:
            log.exception("tool %s failed", name)
            raise McpToolError(f"{type(exc).__name__}: {exc}") from exc

    @server.tool(description="Events from the run's log, compact (long text cut, secrets masked), oldest first.")
    def query_events(types: Annotated[list[str] | None, Field(description="Event types, e.g. ['audit_completed']")] = None,
                     unit_id: str | None = None, role: str | None = None, seq_from: int | None = None,
                     seq_to: int | None = None, limit: Annotated[int, Field(ge=1, le=200)] = 100) -> dict[str, Any]:
        return run("query_events", types=types, unit_id=unit_id, role=role, seq_from=seq_from, seq_to=seq_to,
                   limit=limit)

    @server.tool(description="The run's agent calls: id, role, unit, purpose, seq range, cost and turns.")
    def list_calls(unit_id: str | None = None, role: str | None = None) -> dict[str, Any]:
        return run("list_calls", unit_id=unit_id, role=role)

    @server.tool(description="One agent call: its summary, transcript (paged), prompt, message or events.")
    def get_call(call_id: str,
                 part: Annotated[str, Field(description="summary | transcript | prompt | message | events")] = "summary",
                 page: int = 0) -> dict[str, Any]:
        return run("get_call", call_id=call_id, part=part, page=page)

    @server.tool(description="The flow at one level: lanes and steps with titles, captions and trouble (the map).")
    def get_flow(level_unit_id: str | None = None) -> dict[str, Any]:
        return run("get_flow", level_unit_id=level_unit_id)

    @server.tool(description="Workspace files matching a glob (e.g. 'units/**/output/*'); never .sutra/.")
    def list_files(glob: str = "**/*") -> dict[str, Any]:
        return run("list_files", glob=glob)

    @server.tool(description="A workspace text file, by lines (secrets masked); never .sutra/.")
    def read_file(path: str, offset: int = 0, limit: Annotated[int, Field(ge=1, le=400)] = 200) -> dict[str, Any]:
        return run("read_file", path=path, offset=offset, limit=limit)

    return server


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog=SERVER_NAME)
    parser.add_argument("--workspace", required=True)
    parser.add_argument("--project", required=True)
    parser.add_argument("--claude-projects-dir", default=None)
    parser.add_argument("--log", default=None)
    ns = parser.parse_args(argv)
    if ns.log:
        logging.basicConfig(filename=ns.log, level=logging.INFO, encoding="utf-8",
                            format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    build_server(ObserverTools(ns.workspace, ns.project, claude_projects_dir=ns.claude_projects_dir)).run("stdio")


if __name__ == "__main__":
    sys.exit(main())
