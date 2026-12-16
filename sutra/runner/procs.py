"""Process helpers shared by the CLI runner and the deliverable Run button (Windows first, Q47)."""

from __future__ import annotations

import asyncio
import os
import signal
import subprocess
from typing import Any

IS_WINDOWS = os.name == "nt"


def new_group_kwargs() -> dict[str, Any]:
    """Start a child in its own process group so its whole tree can be killed."""
    if IS_WINDOWS:
        return {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}
    return {"start_new_session": True}


async def kill_process_tree(proc: asyncio.subprocess.Process) -> None:
    """Kill a process and everything it started."""
    if proc.returncode is not None:
        return
    try:
        if IS_WINDOWS:
            killer = await asyncio.create_subprocess_exec(
                "taskkill", "/PID", str(proc.pid), "/T", "/F",
                stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
            )
            await killer.wait()
        else:
            os.killpg(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, OSError):
        pass
    try:
        async with asyncio.timeout(10):
            await proc.wait()
    except TimeoutError:
        proc.kill()
