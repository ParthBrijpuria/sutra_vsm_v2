"""Open any output file in its default app, or show it in its folder; the deliverable Open falls back to it.
The opener is injected, so nothing really opens."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from sutra.core import documents as d
from sutra.core import events as e
from sutra.workspace import deliverables
from sutra.workspace.deliverables import WOULD_RUN_REASON, WouldRunError, open_with_default_app, would_run

from .test_api import base, create, env, inject, make_app  # noqa: F401  (env is a fixture)


def setup(tmp_path: Path, home: Path):
    app, services, _, revealed = make_app(tmp_path, home)
    opened: list[Path] = []
    services.open_file = opened.append
    return app, services, opened, revealed


def write(path: Path, text: str = "x") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path.resolve()


def test_paths_resolve_against_the_unit_folder_or_the_workspace(env):
    tmp_path, home = env
    app, services, opened, revealed = setup(tmp_path, home)
    with TestClient(app) as client:
        pid = create(client, tmp_path)["id"]
        ws = tmp_path / "ws"
        leaf = write(ws / "units" / "root" / "output" / "quiz.md", "# Quiz")
        published = write(ws / "output" / "quiz.md", "# Quiz")
        r = client.post(f"/api/projects/{pid}/files/open", json={"path": "output/quiz.md", "unit_id": "u-root"})
        assert (r.status_code, r.json()) == (200, {"ok": True})
        assert client.post(f"/api/projects/{pid}/files/open", json={"path": "output/quiz.md"}).json() == {"ok": True}
        assert client.post(f"/api/projects/{pid}/files/open", json={"path": "output\\quiz.md", "unit_id": None}
                           ).status_code == (200 if sys.platform == "win32" else 404)
        assert opened[:2] == [leaf, published]
        r = client.post(f"/api/projects/{pid}/files/reveal", json={"path": "output/quiz.md", "unit_id": "u-root"})
        assert (r.status_code, r.json()) == (200, {"ok": True})
        assert revealed == [leaf]
        # a folder opens in the file manager
        assert client.post(f"/api/projects/{pid}/files/open", json={"path": "output"}).status_code == 200
        assert opened[-1] == (ws / "output").resolve()


@pytest.mark.parametrize(("path", "unit_id", "status"), [
    ("../outside.md", None, 409),
    ("../../../outside.md", "u-root", 409),
    (".sutra/sutra.db", None, 409),
    ("../../.sutra/sutra.db", "u-root", 409),
    ("output/missing.md", None, 404),
    ("output/quiz.md", "u-nope", 404),
    ("  ", None, 422),
])
def test_paths_outside_the_workspace_in_sutra_or_missing_are_refused(env, path, unit_id, status):
    tmp_path, home = env
    app, services, opened, revealed = setup(tmp_path, home)
    with TestClient(app) as client:
        pid = create(client, tmp_path)["id"]
        write(tmp_path / "outside.md")
        write(tmp_path / "ws" / "output" / "quiz.md")
        for route in ("open", "reveal"):
            r = client.post(f"/api/projects/{pid}/files/{route}", json={"path": path, "unit_id": unit_id})
            assert r.status_code == status, (route, r.text)
            assert isinstance(r.json()["detail"], str)
        assert opened == [] and revealed == []


@pytest.mark.parametrize("name", ["setup.bat", "run.CMD", "go.ps1", "x.vbs", "a.js", "b.wsf", "tool.exe", "i.msi",
                                  "c.com", "s.scr", "l.lnk", "m.py", "n.pyw", "o.sh", "p.exe. "])
def test_files_that_would_run_are_refused(env, name):
    tmp_path, home = env
    app, services, opened, revealed = setup(tmp_path, home)
    with TestClient(app) as client:
        pid = create(client, tmp_path)["id"]
        write(tmp_path / "ws" / "output" / name.rstrip(". "))
        r = client.post(f"/api/projects/{pid}/files/open", json={"path": f"output/{name.rstrip('. ')}"})
        assert (r.status_code, r.json()["detail"]) == (409, WOULD_RUN_REASON)
        assert opened == []
        # Show in folder is always fine
        assert client.post(f"/api/projects/{pid}/files/reveal",
                           json={"path": f"output/{name.rstrip('. ')}"}).status_code == 200
    assert would_run(name)


def test_documents_and_folders_would_not_run(tmp_path):
    for name in ["quiz.md", "data.csv", "report.pdf", "notes.txt", "page.html", "img.png", "archive.tar.gz"]:
        assert not would_run(write(tmp_path / name)), name
    assert not would_run(tmp_path)


def test_windows_pathext_counts(tmp_path, monkeypatch):
    monkeypatch.setattr(deliverables.sys, "platform", "win32")
    monkeypatch.setenv("PATHEXT", ".COM;.EXE;.XYZ")
    assert would_run(write(tmp_path / "thing.xyz"))
    assert not would_run(write(tmp_path / "thing.md"))


def test_the_helper_opens_without_a_shell_and_refuses_what_would_run(tmp_path, monkeypatch):
    started: list = []
    monkeypatch.setattr(deliverables.os, "startfile", lambda p: started.append(("startfile", p)), raising=False)
    monkeypatch.setattr(deliverables.subprocess, "Popen", lambda cmd, **kw: started.append((cmd, kw)))
    doc = write(tmp_path / "quiz.md")
    with pytest.raises(WouldRunError):
        open_with_default_app(write(tmp_path / "setup.bat"))
    with pytest.raises(FileNotFoundError):
        open_with_default_app(tmp_path / "missing.md")
    assert started == []
    for platform, expected in [("win32", ("startfile", str(doc))), ("darwin", ["open", str(doc)]),
                               ("linux", ["xdg-open", str(doc)])]:
        monkeypatch.setattr(deliverables.sys, "platform", platform)
        started.clear()
        open_with_default_app(doc)
        [call] = started
        if platform == "win32":
            assert call == expected
        else:
            cmd, kw = call
            assert cmd == expected and "shell" not in kw
            assert kw["stdin"] == kw["stdout"] == kw["stderr"] == subprocess.DEVNULL


def test_unhostable_deliverables_open_in_the_default_app(env):
    tmp_path, home = env
    app, services, opened, revealed = setup(tmp_path, home)
    with TestClient(app) as client:
        pid = create(client, tmp_path)["id"]
        ws = tmp_path / "ws"
        quiz = write(ws / "output" / "quiz.md")
        write(ws / "output" / "s.py")
        manifest = d.DeliverableManifest(summary="s", items=[
            d.DeliverableItem(name="App", type=d.DeliverableType.WEB_APP, entry_point="output/app",
                              serve_command="npm run dev"),
            d.DeliverableItem(name="Quiz", type=d.DeliverableType.DOCUMENT, entry_point="output/quiz.md"),
            d.DeliverableItem(name="Script", type=d.DeliverableType.SCRIPT, entry_point="output/s.py",
                              run_command="python output/s.py"),
            d.DeliverableItem(name="Gone", type=d.DeliverableType.DOCUMENT, entry_point="output/gone.md"),
            d.DeliverableItem(name="Escape", type=d.DeliverableType.OTHER, entry_point="../outside.md")])
        inject(client, services, pid, e.DeliverableManifestWritten(**base(client, services, pid), unit_id="u-root",
                                                                   manifest=manifest))
        url = f"/api/projects/{pid}/deliverables"
        assert client.post(f"{url}/0/open").json() == {"url": "http://127.0.0.1:5555/"}  # hosted, as before
        assert client.post(f"{url}/1/open").json() == {"url": None, "opened": True}
        assert opened == [quiz]
        r = client.post(f"{url}/2/open")
        assert (r.status_code, r.json()["detail"]) == (409, WOULD_RUN_REASON)
        assert client.post(f"{url}/3/open").status_code == 404
        write(tmp_path / "outside.md")
        assert client.post(f"{url}/4/open").status_code == 409
        assert opened == [quiz]
