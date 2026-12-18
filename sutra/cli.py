"""The `sutra-vsm` command (Q46, docs/packaging.md): check the Claude CLI, start the server, open the browser.

    sutra-vsm [--version] [--host 127.0.0.1] [--port N] [--no-browser] [--skip-check] [--fake [SCRIPT]]

If Claude Code is missing or logged out it prints the setup steps and starts anyway: the UI's setup screen takes over.

Without --port it listens on 8321, or the next free port if that one is taken, and prints the URL.
Data lives in ~/.sutra-vsm (SUTRA_VSM_HOME overrides); the first start copies ~/.sutra into it.

Everything runs in one local process: the engine, the API, the Sutra MCP relay and the UI.
`--fake` replaces the Claude CLI, for UI development and the e2e tests. On its own it uses the
`DemoRunner`, which completes any goal typed in the UI. `--fake SCRIPT` replays Runtime's scripted
`FakeRunner` instead (a JSON script path, or a name under fixtures/fake_cli/scripts/). Either way
tool calls go through the same Sutra tool handlers as real ones.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import socket
import sys
import threading
import webbrowser
from pathlib import Path

from sutra.api.health import check_claude_cli
from sutra import __version__
from sutra.api.home import ProjectRegistry, copy_legacy_home, load_settings, sutra_home

DEFAULT_PORT = 8321
PORT_TRIES = 50
DEMO = "demo"  # `--fake` with no script: the DemoRunner
log = logging.getLogger("sutra")


def port_is_free(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET6 if ":" in host else socket.AF_INET, socket.SOCK_STREAM) as s:
        try:
            s.bind((host, port))
        except OSError:
            return False
    return True


def pick_port(host: str, start: int = DEFAULT_PORT, tries: int = PORT_TRIES) -> int:
    """`start`, or the next free port after it."""
    for port in range(start, start + tries):
        if port_is_free(host, port):
            return port
    raise SystemExit(f"No free port between {start} and {start + tries - 1}; pass --port.")


def find_ui_dir(package_dir: Path | None = None) -> Path | None:
    """The built UI to serve. One rule: a source checkout's `ui/dist` wins; `sutra/api/static` is only for the wheel.

    In a checkout `ui/dist` is what `npm run build` keeps current, while `sutra/api/static` is a gitignored copy
    that a local wheel build can leave behind (stale the next day). An installed wheel has no `ui/dist` beside the
    package, so there the packaged copy is used.
    """
    here = (package_dir or Path(__file__).resolve().parent)
    for candidate in (here.parent / "ui" / "dist", here / "api" / "static"):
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


def build_runner(hub, fake_script: str | None):
    """The agent runner: the real Claude Code CLI, or the scripted fake. Returns (runner, close)."""
    if fake_script is None:
        from sutra.runner.claude import ClaudeCodeRunner

        runner = ClaudeCodeRunner(hub)  # tool calls relayed from MCP/hook processes land in the engine's stores
        return runner, runner.aclose
    from sutra.mcp.handlers import SutraToolHandlers

    async def close() -> None:
        return None

    if fake_script == DEMO:
        from sutra.orchestrator.demo import DemoRunner

        return DemoRunner(hub), close
    from sutra.runner.fake import FakeRunner

    # Sessions aren't checked: after a restart the fake has forgotten the sessions the engine resumes.
    runner = FakeRunner(fake_script, tool_handlers=SutraToolHandlers(hub), check_sessions=False)
    return runner, close


def build_services(home: Path | None = None, fake_script: str | None = None):
    """Wire the real pieces: SQLite stores, the runner, VSM drivers, git workspaces, deliverables."""
    from sutra.api.app import Services
    from sutra.orchestrator import Engine
    from sutra.store import StoreHub
    from sutra.workspace.deliverables import DeliverableHosting, DeliverableRunner, open_with_default_app, show_in_folder
    from sutra.workspace.manager import GitWorkspaceManager

    home = home or sutra_home()
    hub = StoreHub()
    runner, close_runner = build_runner(hub, fake_script)
    engine = Engine(settings=load_settings(home), runner=runner, drivers=load_drivers(), hub=hub,
                    workspace_factory=lambda folder, project_id: GitWorkspaceManager(folder, project_id))
    hosting, deliverable_runner = DeliverableHosting(), DeliverableRunner(hub)  # run start/finish go in the log
    services = Services(engine=engine, registry=ProjectRegistry(home), home=home, ui_dir=find_ui_dir(),
                        hosting=hosting, deliverable_runner=deliverable_runner, show_in_folder=show_in_folder,
                        open_file=open_with_default_app)
    deliverable_runner.on_output = services.publish_run_output  # chunks go to the live streams
    # live steps (docs/vsm-view.md): the real runner records them; the demo's go to the same recorder
    from sutra.runner.steps import StepRecorder

    recorder = getattr(runner, "steps", None)  # FakeRunner.steps is its script, not a recorder
    services.steps = recorder if isinstance(recorder, StepRecorder) else StepRecorder.for_event_store(hub)
    if hasattr(runner, "step_sink"):
        runner.step_sink = services.steps
    if not isinstance(recorder, StepRecorder):
        services.on_shutdown.append(services.steps.aclose)
    services.on_shutdown += [hosting.stop_all, deliverable_runner.cancel_all, close_runner]
    # the observer (docs/observer.md): its own CLI calls, outside the metered runner; none with a fake runner
    from sutra.observer.runner import ClaudeObserverRunner
    from sutra.observer.service import Observer

    observer_runner = None if fake_script else ClaudeObserverRunner(claude_projects_dir=services.claude_projects_dir)
    services.observer = Observer(engine, observer_runner, claude_projects_dir=services.claude_projects_dir)
    return services


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="sutra-vsm", description="Run Sutra VSM locally and open it in your browser.")
    parser.add_argument("--version", action="version", version=f"sutra-vsm {__version__}")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=None,
                        help=f"the port to listen on (default {DEFAULT_PORT}, or the next free one)")
    parser.add_argument("--no-browser", action="store_true", help="don't open the browser")
    parser.add_argument("--skip-check", action="store_true",
                        help="don't print the Claude Code setup steps (Sutra starts either way)")
    parser.add_argument("--fake", nargs="?", const=DEMO, default=None, metavar="SCRIPT",
                        help="no Claude CLI: a demo runner that completes any goal, or a FakeRunner script")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")

    if args.fake is not None:
        source = "the demo runner" if args.fake == DEMO else f"the script {args.fake!r}"
        print(f"Fake mode: agent turns come from {source}; the Claude CLI isn't used.")
    else:
        health = asyncio.run(check_claude_cli())
        if health.claude_cli_found:
            print(f"Claude Code CLI {health.claude_cli_version or '(version unknown)'}")
        if not (health.claude_cli_found and health.logged_in) and not args.skip_check:
            # Start anyway: the browser opens on the setup screen (/api/setup), which walks through the same steps.
            from sutra.api.release import setup_steps

            installed = health.claude_cli_found
            print(f"Claude Code isn't ready: {health.detail}", file=sys.stderr)
            for i, step in enumerate(setup_steps(installed, bool(health.logged_in) if installed else None), 1):
                print(f"  {i}. {step}", file=sys.stderr)
            print("Sutra starts anyway and shows these steps in the browser; agents run once Claude Code is ready.",
                  file=sys.stderr)

    import uvicorn

    from sutra.api.app import create_app

    home = sutra_home()
    overridden = bool(os.environ.get("SUTRA_VSM_HOME") or os.environ.get("SUTRA_HOME"))
    if not overridden and copy_legacy_home(home):  # a chosen home starts as it is
        print(f"Copied your Sutra data from {Path.home() / '.sutra'} to {home} (the old folder is untouched).")
    port = args.port if args.port is not None else pick_port(args.host)
    services = build_services(home, fake_script=args.fake)
    if services.ui_dir is None:
        print("The UI isn't built (run `npm run build` in ui/); the API still works.", file=sys.stderr)
    from sutra.api.release import UpdateChecker

    services.update = UpdateChecker()
    services.update.start()  # at start, then every 6 hours; silent when offline
    services.on_shutdown.append(services.update.stop)
    url = f"http://{args.host}:{port}"
    print(f"Sutra is running at {url}  (Ctrl+C to stop)")
    if not args.no_browser:
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    uvicorn.run(create_app(services), host=args.host, port=port, log_level="warning")
    return 0


if __name__ == "__main__":
    sys.exit(main())
