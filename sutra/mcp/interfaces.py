"""Adapter from `publish_interface` to VSM's interface check (VSM Q10).

The shape rules live in one place, S2's registry in `sutra.vsm.interfaces.check_interface`.
This module only gathers what that check needs (the project's events and workspace) and
runs it off the event loop. VSM is imported lazily so Runtime never depends on it at import
time; if it can't be imported, the publish is rejected with a clear problem, not accepted.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable

from sutra.core.protocols import EventStore
from sutra.mcp.handlers import ToolContext

InterfaceValidator = Callable[[ToolContext, str, str], Awaitable[list[str]]]


def vsm_interface_validator(store: EventStore) -> InterfaceValidator:
    async def validate(ctx: ToolContext, interface_id: str, path: str) -> list[str]:
        try:
            from sutra.vsm.interfaces import check_interface
        except ImportError as exc:  # VSM not available: never accept unchecked
            return [f"interface check unavailable: {exc}"]
        events = await store.read(ctx.project_id)
        workspace = next((e.workspace for e in events if e.type == "project_created"), None)
        if workspace is None:
            return ["the project has no workspace (no project_created event)"]
        return await asyncio.to_thread(check_interface, events, ctx.unit_id, interface_id, path, workspace)

    return validate
