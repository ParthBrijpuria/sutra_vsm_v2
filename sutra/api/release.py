"""What the app knows about itself as a shipped program (docs/packaging.md, Contracts).

    GET /api/version  {"version": "0.1.0"}
    GET /api/setup    is the Claude Code CLI installed and logged in, and the steps if not (per OS)
    GET /api/update   is a newer release out: GitHub releases tagged sutra-vsm-v* of SUTRA_VSM_UPDATE_REPO

The update check runs at start and every 6 hours in a daemon thread and keeps its last answer;
it is silent when it fails (offline, rate limited) and off with SUTRA_VSM_NO_UPDATE_CHECK=1.
Prereleases (tags with a -suffix) are never offered as updates.
"""

from __future__ import annotations

import json
import logging
import os
import re
import sys
import threading
import urllib.request
from typing import Any, Callable

from fastapi import APIRouter

from sutra import __version__

log = logging.getLogger("sutra.release")

DEFAULT_REPO = "sankalpasawa/sutra"
TAG_PREFIX = "sutra-vsm-v"
CHECK_EVERY_S = 6 * 3600
# Where the install scripts live: sutra-vsm/ in the default repo; a repo given for testing keeps them at its root.
DEFAULT_INSTALL_BASE = f"https://raw.githubusercontent.com/{DEFAULT_REPO}/main/sutra-vsm"


def update_repo() -> str:
    return os.environ.get("SUTRA_VSM_UPDATE_REPO") or DEFAULT_REPO


def update_check_enabled() -> bool:
    return os.environ.get("SUTRA_VSM_NO_UPDATE_CHECK", "").strip().lower() not in ("1", "true", "yes")


# ------------------------------------------------------------------ versions

_VERSION = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)(?:[-.]?([0-9A-Za-z.]+))?$")


def parse_version(text: str) -> tuple[tuple[int, int, int], bool] | None:
    """`0.1.0` -> ((0, 1, 0), False); `0.1.0-rc.1` -> ((0, 1, 0), True); anything else -> None."""
    m = _VERSION.match(text.strip())
    if not m:
        return None
    return (int(m[1]), int(m[2]), int(m[3])), m[4] is not None


def is_newer(latest: str, current: str) -> bool:
    a, b = parse_version(latest), parse_version(current)
    if a is None or b is None:
        return False
    if a[0] != b[0]:
        return a[0] > b[0]
    return b[1] and not a[1]  # the same numbers: a release is newer than its prerelease


# ------------------------------------------------------------------ install / upgrade one-liners

def install_base(repo: str | None = None) -> str:
    repo = repo or update_repo()
    if base := os.environ.get("SUTRA_VSM_INSTALL_BASE"):
        return base.rstrip("/")
    return DEFAULT_INSTALL_BASE if repo == DEFAULT_REPO else f"https://raw.githubusercontent.com/{repo}/main"


def upgrade_command(platform: str | None = None, repo: str | None = None) -> str:
    """The install one-liner for the server's OS; running it again upgrades."""
    platform = platform or sys.platform
    repo = repo or update_repo()
    base = install_base(repo)
    custom = repo != DEFAULT_REPO
    if platform.startswith("win"):
        prefix = f"$env:SUTRA_VSM_REPO='{repo}'; " if custom else ""
        return f"{prefix}irm {base}/install.ps1 | iex"
    env = f"SUTRA_VSM_REPO={repo} " if custom else ""
    return f"curl -fsSL {base}/install.sh | {env}sh"


# ------------------------------------------------------------------ the update check

def fetch_releases(repo: str, timeout: float = 10.0) -> list[dict[str, Any]]:
    req = urllib.request.Request(f"https://api.github.com/repos/{repo}/releases?per_page=100",
                                 headers={"Accept": "application/vnd.github+json", "User-Agent": "sutra-vsm"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310  fixed https URL
        return json.loads(resp.read().decode("utf-8"))


def latest_release(releases: list[dict[str, Any]]) -> tuple[str, str] | None:
    """(version, html_url) of the newest published, non-prerelease sutra-vsm-v* release."""
    best: tuple[tuple[int, int, int], str, str] | None = None
    for r in releases:
        tag = str(r.get("tag_name") or "")
        if not tag.startswith(TAG_PREFIX) or r.get("draft") or r.get("prerelease"):
            continue
        version = tag[len(TAG_PREFIX):]
        parsed = parse_version(version)
        if parsed is None or parsed[1]:
            continue
        if best is None or parsed[0] > best[0]:
            best = (parsed[0], version, str(r.get("html_url") or ""))
    return (best[1], best[2]) if best else None


class UpdateChecker:
    """Asks GitHub for the latest release at start and every `every` seconds; keeps the last answer."""

    def __init__(self, *, current: str = __version__, repo: str | None = None,
                 fetch: Callable[[str], list[dict[str, Any]]] = fetch_releases,
                 enabled: bool | None = None, every: float = CHECK_EVERY_S, platform: str | None = None) -> None:
        self.current = current
        self.repo = repo or update_repo()
        self.fetch = fetch
        self.enabled = update_check_enabled() if enabled is None else enabled
        self.every = every
        self.platform = platform
        self.latest: tuple[str, str] | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def check_now(self) -> None:
        if not self.enabled:
            return
        try:
            found = latest_release(self.fetch(self.repo))
        except Exception as exc:  # noqa: BLE001  offline, rate limited, odd JSON: say nothing, keep the last answer
            log.debug("update check failed: %s", exc)
            return
        if found is not None:
            self.latest = found

    def start(self) -> None:
        if not self.enabled or self._thread is not None:
            return

        def loop() -> None:
            while True:
                self.check_now()
                if self._stop.wait(self.every):
                    return

        self._thread = threading.Thread(target=loop, name="sutra-vsm-update-check", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def status(self) -> dict[str, Any]:
        latest, url = self.latest if self.latest else (None, None)
        newer = latest is not None and is_newer(latest, self.current)
        return {"current": self.current, "latest": latest, "newer": newer, "release_url": url or None,
                "upgrade_command": upgrade_command(self.platform, self.repo) if newer else None}


# ------------------------------------------------------------------ setup (the Claude CLI)

def setup_steps(installed: bool, logged_in: bool | None, platform: str | None = None) -> list[str]:
    platform = platform or sys.platform
    steps: list[str] = []
    if not installed:
        if platform.startswith("win"):
            steps.append("Install Claude Code: open PowerShell and run  irm https://claude.ai/install.ps1 | iex")
        else:
            steps.append("Install Claude Code: open a terminal and run  curl -fsSL https://claude.ai/install.sh | bash")
    if not installed or not logged_in:
        shell = "PowerShell" if platform.startswith("win") else "a terminal"
        steps.append(f"Log in: run  claude  in {shell} and follow the sign-in, then type /exit")
    if steps:
        steps.append("Come back here and reload the page.")
    return steps


async def setup_status(health: Callable[[], Any], platform: str | None = None) -> dict[str, Any]:
    h = await health()
    installed = bool(h.claude_cli_found)
    logged_in = bool(h.logged_in) if installed else None
    return {"claude_installed": installed, "claude_version": (h.claude_cli_version or None) if installed else None,
            "logged_in": logged_in, "ready": installed and bool(logged_in),
            "steps": setup_steps(installed, logged_in, platform)}


def release_router(services: Any) -> APIRouter:
    router = APIRouter()
    checker = getattr(services, "update", None) or UpdateChecker(enabled=False)

    @router.get("/api/version")
    async def version():
        return {"version": __version__}

    @router.get("/api/setup")
    async def setup():
        return await setup_status(services.health)

    @router.get("/api/update")
    async def update():
        return checker.status()

    return router
