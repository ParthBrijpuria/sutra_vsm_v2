"""Loopback relay between CLI-spawned helper processes and the engine process.

The Claude CLI starts Sutra's MCP server and the PreToolUse hook as child processes, but
events must be written through the engine's own `EventStore` (one writer, live
subscriptions). So those processes are thin: they forward each call over a localhost
TCP connection to the `ToolRelay` running inside the engine.

Protocol: one JSON line per request, one JSON line per response.
    request:  {"token": "...", "kind": "tool" | "permission" | "violation", "tool": "...", "args": {...}}
    response: {"ok": true, "result": {...}}  or  {"ok": false, "error": "..."}

Each CLI session gets its own random token, registered with the session's
(project, unit, role). The relay attributes every call by token, so a process can't
act as another unit.
"""

from __future__ import annotations

import asyncio
import json
import logging
import secrets
import socket
from typing import Any

from sutra.core import events as ev
from sutra.mcp.handlers import SutraToolHandlers, ToolContext, ToolError
from sutra.mcp.permissions import PermissionBridge

MAX_LINE = 16 * 1024 * 1024


log = logging.getLogger("sutra.mcp.relay")

class ToolRelay:
    def __init__(self, handlers: SutraToolHandlers, bridge: PermissionBridge, *, host: str = "127.0.0.1") -> None:
        self.handlers = handlers
        self.bridge = bridge
        self.host = host
        self.port: int | None = None
        self._server: asyncio.base_events.Server | None = None
        self._sessions: dict[str, ToolContext] = {}

    async def start(self) -> None:
        if self._server is not None:
            return
        self._server = await asyncio.start_server(self._serve, self.host, 0, limit=MAX_LINE)
        self.port = self._server.sockets[0].getsockname()[1]

    async def stop(self) -> None:
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
            self._server = None

    def register(self, ctx: ToolContext) -> str:
        token = secrets.token_urlsafe(24)
        self._sessions[token] = ctx
        return token

    def unregister(self, token: str) -> None:
        self._sessions.pop(token, None)

    async def handle(self, request: dict[str, Any]) -> dict[str, Any]:
        ctx = self._sessions.get(str(request.get("token")))
        if ctx is None:
            return {"ok": False, "error": "unknown session token"}
        kind = request.get("kind")
        args = request.get("args") or {}
        try:
            if kind == "tool":
                return {"ok": True, "result": await self.handlers.call(ctx, str(request.get("tool")), args)}
            if kind == "permission":
                return {"ok": True, "result": await self.bridge.decide(ctx, args)}
            if kind == "violation":
                await self.handlers.store.append(
                    ev.PolicyViolationBlocked(
                        ts=self.handlers.clock(), project_id=ctx.project_id, unit_id=ctx.unit_id,
                        tool_name=str(args.get("tool_name") or ""), detail=str(args.get("detail") or ""),
                    )
                )
                return {"ok": True, "result": {}}
        except ToolError as exc:
            return {"ok": False, "error": str(exc)}
        except Exception as exc:  # noqa: BLE001 - reported to the caller, never crashes the relay
            log.exception("relay %s request for %s/%s (%s) failed", kind, ctx.project_id, ctx.unit_id,
                          request.get("tool"))
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
        return {"ok": False, "error": f"unknown request kind {kind!r}"}

    async def _serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            while line := await reader.readline():
                try:
                    request = json.loads(line)
                except json.JSONDecodeError:
                    response = {"ok": False, "error": "bad request"}
                else:
                    response = await self.handle(request)
                writer.write((json.dumps(response) + "\n").encode())
                await writer.drain()
        except (ConnectionError, asyncio.IncompleteReadError):
            pass
        finally:
            writer.close()


# ---------------------------------------------------------------- client side (child processes)
class RelayClient:
    """Async client used by the MCP server process: one short connection per request,
    so concurrent tool calls (and a long permission wait) never block each other."""

    def __init__(self, host: str, port: int, token: str) -> None:
        self.host, self.port, self.token = host, port, token

    async def request(self, kind: str, args: dict[str, Any], tool: str | None = None) -> dict[str, Any]:
        return await _one_shot(self.host, self.port, self.token, kind, args, tool)


async def _one_shot(host: str, port: int, token: str, kind: str, args: dict[str, Any], tool: str | None) -> dict[str, Any]:
    reader, writer = await asyncio.open_connection(host, port, limit=MAX_LINE)
    try:
        writer.write((json.dumps({"token": token, "kind": kind, "tool": tool, "args": args}) + "\n").encode())
        await writer.drain()
        line = await reader.readline()
        if not line:
            raise ConnectionError("Sutra relay closed the connection")
        return json.loads(line)
    finally:
        writer.close()


def relay_request_sync(host: str, port: int, token: str, kind: str, args: dict[str, Any], *, timeout: float = 5.0) -> dict[str, Any]:
    """Blocking one-shot request, for the hook (a short-lived process)."""
    with socket.create_connection((host, port), timeout=timeout) as s:
        s.sendall((json.dumps({"token": token, "kind": kind, "args": args}) + "\n").encode())
        buf = b""
        while not buf.endswith(b"\n"):
            chunk = s.recv(65536)
            if not chunk:
                break
            buf += chunk
    return json.loads(buf or b'{"ok": false, "error": "no response"}')
