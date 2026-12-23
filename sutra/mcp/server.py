"""Sutra's MCP server: one stdio process per CLI session (Q34).

Started by the Claude CLI from the session's `--mcp-config`:

    python -m sutra.mcp.server --config <session dir>/sutra-mcp.json

The config names the session's project, unit and role, the Sutra tools its role may use,
and the relay address + token. Every tool call is forwarded to the engine's `ToolRelay`,
which validates it and writes the events. Tool input schemas come from `sutra.core.tools`.
"""

from __future__ import annotations

import argparse
import inspect
import json
import logging
import sys
from pathlib import Path
from typing import Annotated, Any

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError as McpToolError
from pydantic import Field, WithJsonSchema
from pydantic_core import to_jsonable_python

from sutra.core.tools import PERMISSION_TOOL, TOOL_INPUTS
from sutra.mcp.relay import RelayClient
from sutra.vsm.structured import schema_of

log = logging.getLogger("sutra.mcp.server")

TOOL_DESCRIPTIONS: dict[str, str] = {
    "check_manifest": "Check the root's manifest, output/deliverable.json in the root unit's folder (schema and entry points), before you submit. Returns ok and a list of problems to fix.",
    "read_contract": "Read your unit's contract (goal, acceptance criteria, budget, interfaces) and policy.",
    "report_progress": "Report progress on your work in one or two sentences.",
    "report_limit": "Say what stops you from doing the job well, with evidence. Your parent's S3 decides what to do about it; end the turn after this call: you continue in a later one.",
    "propose_split": "Propose splitting your task into child units, when there is too much work or too much to hold at once for one unit, or it is too slow for a stated deadline. Your parent's S3 decides.",
    "request_budget": "Ask your parent for more budget when your job is fine for one unit but your budget is too small. Your parent's S3 decides; you continue in a later turn.",
    "submit_deliverable": "Submit your finished deliverable for audit, with a summary and the paths of the files.",
    "publish_interface": "Publish an interface you provide (for example an API schema file) so units that depend on it can continue.",
    "post_to_s2": "Post a message to coordination (S2). Add a decision to record it on the decision board.",
    "raise_conflict": "Report a conflict with work you depend on or share files with.",
    "resolve_conflict": "Resolve a coordination conflict between units.",
    "raise_signal": "Raise an algedonic signal: an urgent problem that must go straight up to the root.",
    "request_approval": "Ask the user to decide something you can't settle. The decision arrives in a later turn.",
    PERMISSION_TOOL: "Internal: Sutra's permission bridge. Do not call this yourself.",
}


def _make_tool(name: str, client: RelayClient):
    model = TOOL_INPUTS[name]
    kind = "permission" if name == PERMISSION_TOOL else "tool"

    async def fn(**kwargs: Any) -> dict[str, Any]:
        # Any exception other than the SDK's ToolError reaches the model only as the bare "Error executing
        # tool <name>" (the SDK hides crash text). So every failure becomes a ToolError with its real
        # message, and the traceback is logged here (the session's mcp-server.log).
        try:
            # Nested models too (a list of ProposedChild): model_dump on the top level alone left them
            # as objects, and json.dumps raised TypeError (the real s3-midsplit propose_split failure).
            args = to_jsonable_python(kwargs)
            try:
                reply = await client.request(kind, args, tool=name)
            except OSError as exc:
                raise McpToolError(f"Sutra is not reachable: {exc}") from exc
            if not reply.get("ok"):
                raise McpToolError(reply.get("error") or "Sutra rejected the call")
            return reply.get("result") or {}
        except McpToolError:
            raise
        except Exception as exc:
            log.exception("tool %s failed", name)
            raise McpToolError(f"{type(exc).__name__}: {exc}") from exc

    params = []
    asked = schema_of(model)["properties"] if model.model_fields else {}  # like a decision's: only what is asked for
    for field_name, field in model.model_fields.items():
        # Keep constraints and descriptions, but never the field's own default: the
        # parameter carries it (a FieldInfo default plus a parameter default is an error).
        extras = [*field.metadata, WithJsonSchema(asked[field_name])]
        if field.description:
            extras.append(Field(description=field.description))
        annotation = Annotated[(field.annotation, *extras)]
        if field.is_required():
            default = inspect.Parameter.empty
        elif field.default_factory is not None:
            default = field.default_factory()
        else:
            default = field.default
        params.append(inspect.Parameter(field_name, inspect.Parameter.KEYWORD_ONLY, default=default, annotation=annotation))
    fn.__signature__ = inspect.Signature(params, return_annotation=dict[str, Any])  # type: ignore[attr-defined]
    fn.__name__ = name
    return fn


def build_server(tools: list[str], client: RelayClient) -> MCPServer:
    server = MCPServer("sutra", instructions="Sutra: how your unit talks to the rest of the organisation.")
    for name in tools:
        if name not in TOOL_INPUTS:
            raise ValueError(f"unknown Sutra tool {name!r}")
        # The permission tool must return a dict (docs/cli-facts.md). Verified on the real CLI:
        # the reply must be JSON text content only; adding structured content makes the CLI
        # report "Permission prompt tool returned an invalid result".
        server.add_tool(_make_tool(name, client), name=name, description=TOOL_DESCRIPTIONS.get(name, name),
                        structured_output=False)
    return server


def load_config(path: str | Path) -> dict[str, Any]:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="sutra-mcp")
    parser.add_argument("--config", required=True)
    ns = parser.parse_args(argv)
    cfg = load_config(ns.config)
    # Tracebacks go next to the config (stdout is the MCP channel; stderr is the CLI's to keep or drop).
    logging.basicConfig(filename=str(Path(ns.config).with_name("mcp-server.log")), level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s", encoding="utf-8")
    relay = cfg["relay"]
    client = RelayClient(relay["host"], int(relay["port"]), relay["token"])
    tools = list(cfg["tools"])
    if cfg.get("permission_prompts", True) and PERMISSION_TOOL not in tools:
        tools.append(PERMISSION_TOOL)
    build_server(tools, client).run("stdio")


if __name__ == "__main__":
    sys.exit(main())
