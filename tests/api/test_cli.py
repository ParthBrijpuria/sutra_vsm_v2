"""The `sutra` command's startup check and the ~/.sutra files."""

from __future__ import annotations

import asyncio

from sutra import cli
from sutra.api import health
from sutra.api.home import ProjectEntry, ProjectRegistry, load_settings, save_settings
from sutra.core.api import HealthStatus
from sutra.core.settings import Settings


def test_missing_cli_is_reported(monkeypatch):
    monkeypatch.setattr(health.shutil, "which", lambda name: None)
    status = asyncio.run(health.check_claude_cli())
    assert not status.claude_cli_found and not status.logged_in and "not found" in status.detail


def test_logged_in_detection(monkeypatch, tmp_path):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("CLAUDE_CODE_OAUTH_TOKEN", raising=False)
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "cfg"))
    monkeypatch.setattr(health.Path, "home", lambda: tmp_path)
    assert not health._has_credentials()
    (tmp_path / "cfg").mkdir()
    (tmp_path / "cfg" / ".credentials.json").write_text("{}")
    assert health._has_credentials()
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "other"))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "x")
    assert health._has_credentials()


def test_main_starts_with_claude_missing(monkeypatch, capsys, tmp_path):
    """No Claude Code: the steps go to the terminal and the server starts anyway (the UI's setup screen takes over)."""
    async def missing():
        return HealthStatus(claude_cli_found=False, logged_in=False, detail="The Claude Code CLI was not found.")

    served = {}

    class FakeServices:
        ui_dir = None
        update = None

        def __init__(self):
            self.on_shutdown = []

    monkeypatch.setenv("SUTRA_VSM_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("SUTRA_VSM_NO_UPDATE_CHECK", "1")
    monkeypatch.setattr(cli, "check_claude_cli", missing)
    monkeypatch.setattr(cli, "build_services", lambda home=None, fake_script=None: FakeServices())
    import uvicorn

    monkeypatch.setattr(uvicorn, "run", lambda app, **k: served.update(k))
    monkeypatch.setattr("sutra.api.app.create_app", lambda services: "app")
    assert cli.main(["--no-browser", "--port", "8399"]) == 0
    assert served["port"] == 8399
    err = capsys.readouterr().err
    assert "Install Claude Code" in err and "starts anyway" in err


def test_settings_and_registry_files(tmp_path):
    assert load_settings(tmp_path) == Settings()
    s = Settings(max_depth=2)
    save_settings(s, tmp_path)
    assert load_settings(tmp_path).max_depth == 2
    reg = ProjectRegistry(tmp_path)
    reg.add(ProjectEntry(id="p-1", name="One", workspace="C:/w/one"))
    reg.add(ProjectEntry(id="p-2", name="Two", workspace="C:/w/two"))
    reg.remove("p-1")
    assert list(ProjectRegistry(tmp_path).entries) == ["p-2"]
    assert not list(tmp_path.glob("*.tmp"))


def test_build_services_wires_the_real_pieces(tmp_path):
    services = cli.build_services(tmp_path)
    from sutra.runner.claude import ClaudeCodeRunner

    assert isinstance(services.engine.runner, ClaudeCodeRunner)
    assert services.engine.runner.store is services.engine.hub
    ws = services.engine.workspace_factory(str(tmp_path / "w"), "p-1")
    assert type(ws).__name__ == "GitWorkspaceManager"


def test_build_services_fake_mode_uses_the_scripted_runner(tmp_path):
    from sutra.runner.fake import FakeRunner

    services = cli.build_services(tmp_path, fake_script="small")
    runner = services.engine.runner
    assert isinstance(runner, FakeRunner) and not runner.check_sessions
    assert runner.tool_handlers.store is services.engine.hub  # fake tool calls land in the engine's stores
    assert len(services.engine.drivers) > 0


def test_fake_mode_skips_the_cli_check(monkeypatch, tmp_path):
    async def never():
        raise AssertionError("the CLI check must not run in fake mode")

    started = {}

    class FakeServices:
        ui_dir = None
        update = None

        def __init__(self):
            self.on_shutdown = []

    def build(home=None, fake_script=None):
        started["fake"] = fake_script
        started["home"] = home
        return FakeServices()

    monkeypatch.setenv("SUTRA_VSM_HOME", str(tmp_path / "home"))  # never the real ~/.sutra-vsm
    monkeypatch.setenv("SUTRA_VSM_NO_UPDATE_CHECK", "1")

    monkeypatch.setattr(cli, "check_claude_cli", never)
    monkeypatch.setattr(cli, "build_services", build)
    import uvicorn

    monkeypatch.setattr(uvicorn, "run", lambda *a, **k: None)
    monkeypatch.setattr("sutra.api.app.create_app", lambda services: None)
    assert cli.main(["--no-browser", "--fake"]) == 0
    assert started["fake"] == "demo" and started["home"] == tmp_path / "home"


def test_bare_fake_uses_the_demo_runner(tmp_path):
    from sutra.orchestrator.demo import DemoRunner

    services = cli.build_services(tmp_path, fake_script=cli.DEMO)
    assert isinstance(services.engine.runner, DemoRunner)
    assert services.engine.runner.store is services.engine.hub
