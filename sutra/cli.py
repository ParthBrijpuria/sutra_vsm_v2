"""The `sutra` command (Q46): check the Claude CLI, start the server, open the browser.

    sutra [--host 127.0.0.1] [--port 8321] [--no-browser] [--skip-check]

Everything runs in one local process: the engine, the API, the Sutra MCP relay and the UI.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys
import threading
import webbrowser
from pathlib import Path

from sutra.api.health import check_claude_cli
from sutra.api.home import ProjectRegistry, load_settings, sutra_home

DEFAULT_PORT = 8321
log = logging.getLogger("sutra")


def find_ui_dir() -> Path | None:
    """The built UI: packaged inside sutra (Phase 3), or the repo's ui/dist while developing."""
    here = Path(__file__).resolve().parent
    for candidate in (here / "api" / "static", here.parent / "ui" / "dist"):
        if (candidate / "index.html").exists():
            return candidate
    return None


def load_drivers() -> list:
    """The VSM role drivers. VSM exposes `sutra.vsm.drivers.default_drivers()`; until then, none."""
    try:
        from sutra.vsm.drivers import default_drivers  # type: ignore[attr-defined]
    except ImportError:
        log.warning("No VSM role drivers found (sutra.vsm.drivers.default_drivers); projects won't progress.")
        return []
    return list(default_drivers())


def build_services(home: Path | None = None):
    """Wire the real pieces: SQLite stores, ClaudeCodeRunner, VSM drivers, git workspaces, deliverables."""
    from sutra.api.app import Services
    from sutra.orchestrator import Engine
    from sutra.runner.claude import ClaudeCodeRunner
    from sutra.store import StoreHub
    from sutra.workspace.deliverables import DeliverableHosting, DeliverableRunner, show_in_folder
    from sutra.workspace.manager import GitWorkspaceManager

    home = home or sutra_home()
    hub = StoreHub()
    runner = ClaudeCodeRunner(hub)  # tool calls relayed from MCP/hook processes land in the engine's stores
    engine = Engine(settings=load_settings(home), runner=runner, drivers=load_drivers(), hub=hub,
                    workspace_factory=lambda folder, project_id: GitWorkspaceManager(folder, project_id))
    hosting, deliverable_runner = DeliverableHosting(), DeliverableRunner()
    services = Services(engine=engine, registry=ProjectRegistry(home), home=home, ui_dir=find_ui_dir(),
                        hosting=hosting, deliverable_runner=deliverable_runner, show_in_folder=show_in_folder)
    services.on_shutdown += [hosting.stop_all, deliverable_runner.cancel_all, runner.aclose]
    return services


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="sutra", description="Run Sutra locally and open it in your browser.")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--no-browser", action="store_true", help="don't open the browser")
    parser.add_argument("--skip-check", action="store_true", help="start even if the Claude CLI check fails")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")

    health = asyncio.run(check_claude_cli())
    if health.claude_cli_found:
        print(f"Claude Code CLI {health.claude_cli_version or '(version unknown)'}")
    if not (health.claude_cli_found and health.logged_in):
        print(f"Sutra can't start: {health.detail}", file=sys.stderr)
        if not args.skip_check:
            return 1

    import uvicorn

    from sutra.api.app import create_app

    services = build_services()
    if services.ui_dir is None:
        print("The UI isn't built (run `npm run build` in ui/); the API still works.", file=sys.stderr)
    url = f"http://{args.host}:{args.port}"
    print(f"Sutra is running at {url}  (Ctrl+C to stop)")
    if not args.no_browser:
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    uvicorn.run(create_app(services), host=args.host, port=args.port, log_level="warning")
    return 0


if __name__ == "__main__":
    sys.exit(main())
