"""Startup check (Q46): is the Claude Code CLI installed, and is it logged in?

Installed: `shutil.which("claude")` plus `claude --version` (docs/cli-facts.md: a bare
"claude" fails on Windows, so the resolved path is used). Logged in: the CLI has no free
status command we have verified, so this checks for credentials the CLI keeps
(`~/.claude/.credentials.json`) or an `ANTHROPIC_API_KEY`; when neither is found the
first real call will say so (auth errors are classified by the runner).
"""

from __future__ import annotations

import asyncio
import os
import shutil
from pathlib import Path

from sutra.core.api import HealthStatus


async def check_claude_cli(timeout: float = 15.0) -> HealthStatus:
    exe = shutil.which("claude")
    if exe is None:
        return HealthStatus(claude_cli_found=False, logged_in=False,
                            detail="The Claude Code CLI was not found. Install it, then run `claude` once to log in.")
    try:
        proc = await asyncio.create_subprocess_exec(
            exe, "--version", stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        out, _ = await asyncio.wait_for(proc.communicate(), timeout)
        version = out.decode("utf-8", "replace").strip().splitlines()[-1] if out.strip() else ""
    except (OSError, asyncio.TimeoutError) as exc:
        return HealthStatus(claude_cli_found=True, logged_in=False, detail=f"`claude --version` failed: {exc}")
    logged_in = _has_credentials()
    detail = "" if logged_in else ("No Claude login found. Run `claude` in a terminal and log in, "
                                   "or set ANTHROPIC_API_KEY.")
    return HealthStatus(claude_cli_found=True, claude_cli_version=version, logged_in=logged_in, detail=detail)


def _has_credentials() -> bool:
    if os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("CLAUDE_CODE_OAUTH_TOKEN"):
        return True
    config_dir = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
    return (config_dir / ".credentials.json").exists() or (Path.home() / ".claude.json").exists()
