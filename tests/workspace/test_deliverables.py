import asyncio
import json
import sys
import urllib.request

import pytest

from sutra.core.documents import DeliverableItem
from sutra.workspace.deliverables import (
    DeliverableHosting, DeliverableRunner, ManifestError, entry_path, read_manifest, show_in_folder_command,
)


def item(**kw):
    base = {"name": "App", "type": "static_site", "entry_point": "output/site/index.html"}
    return DeliverableItem.model_validate({**base, **kw})


def test_read_manifest(tmp_path):
    assert read_manifest(tmp_path) is None
    (tmp_path / "output").mkdir()
    m = tmp_path / "output" / "deliverable.json"
    m.write_text(json.dumps({"items": [item().model_dump(mode="json")], "summary": "s"}))
    assert read_manifest(tmp_path).items[0].name == "App"
    m.write_text("{not json")
    with pytest.raises(ManifestError, match="not valid JSON"):
        read_manifest(tmp_path)
    m.write_text(json.dumps({"items": [{"name": "x"}], "summary": "s"}))
    with pytest.raises(ManifestError, match="format"):
        read_manifest(tmp_path)


def test_entry_point_must_stay_inside(tmp_path):
    with pytest.raises(ManifestError):
        entry_path(tmp_path, item(entry_point="../evil.html"))
    with pytest.raises(ManifestError):
        entry_path(tmp_path, item(entry_point=".sutra/sutra.db"))


def test_hosting_serves_on_localhost(tmp_path):
    site = tmp_path / "output" / "site"
    site.mkdir(parents=True)
    (site / "index.html").write_text("<h1>hello</h1>")
    hosting = DeliverableHosting()
    try:
        url = hosting.host(tmp_path, item())
        assert url.startswith("http://127.0.0.1:") and url.endswith("/index.html")
        assert b"hello" in urllib.request.urlopen(url, timeout=5).read()
        assert hosting.host(tmp_path, item()) == url  # reused
        assert not hosting.can_host(tmp_path, item(type="document", entry_point="output/r.md"))
        with pytest.raises(ManifestError):
            hosting.host(tmp_path, item(type="script", entry_point="output/run.py"))
    finally:
        hosting.stop_all()


def test_show_in_folder_command(tmp_path):
    f = tmp_path / "a.txt"
    f.write_text("x")
    cmd = show_in_folder_command(f)
    if sys.platform == "win32":
        assert cmd == ["explorer", f"/select,{f}"]
    assert show_in_folder_command(tmp_path)[-1] == str(tmp_path)


PY = f'"{sys.executable}"'
P = "p-1"


def runner_env():
    from sutra.runner.memory_store import InMemoryEventStore

    store, chunks = InMemoryEventStore(), []
    n = iter(range(1, 100))
    r = DeliverableRunner(store, on_output=chunks.append, new_id=lambda prefix: f"{prefix}-{next(n)}")
    return r, store, chunks


async def test_run_requires_the_users_click(tmp_path):
    r, store, _ = runner_env()
    with pytest.raises(PermissionError):
        await r.start(tmp_path, item(type="script", run_command="echo hi"), user_initiated=False, project_id=P)
    with pytest.raises(ManifestError):
        await r.start(tmp_path, item(type="script"), user_initiated=True, project_id=P)
    assert store.all(P) == []


async def test_run_events_chunks_and_log(tmp_path):
    r, store, chunks = runner_env()
    it = item(type="script", setup_steps=[f'{PY} -c "print(\'setup ok\')"'],
              run_command=f'{PY} -c "import os, sys; print(\'run in\', os.getcwd()); print(\'oops\', file=sys.stderr)"')
    h = await r.start(tmp_path, it, user_initiated=True, project_id=P, index=2)
    assert await h.wait() == 0
    started, finished = store.all(P)
    assert started.type == "deliverable_run_started" and started.run_id == "run-1" and started.index == 2
    assert started.command == it.run_command
    assert finished.type == "deliverable_run_finished" and finished.exit_code == 0
    assert finished.log_path == ".sutra/runs/run-1.log"
    assert all(c.run_id == "run-1" for c in chunks)
    assert any(c.stream == "stdout" and c.text == "setup ok\n" for c in chunks)
    assert any(c.stream == "stderr" and c.text == "oops\n" for c in chunks)
    assert any(c.stream == "stdout" and c.text.startswith("run in") and str(tmp_path) in c.text for c in chunks)
    log = DeliverableRunner.read_log(tmp_path, "run-1")
    assert log == "".join(c.text for c in chunks) and log.startswith("$ ")
    with pytest.raises(ValueError):
        DeliverableRunner.read_log(tmp_path, "../x")


async def test_failed_setup_stops_the_run(tmp_path):
    r, store, chunks = runner_env()
    it = item(type="script", setup_steps=[f'{PY} -c "import sys; sys.exit(3)"'], run_command=f'{PY} -c "print(1)"')
    h = await r.start(tmp_path, it, user_initiated=True, project_id=P)
    assert await h.wait() == 3
    assert store.all(P)[-1].exit_code == 3
    assert len([c for c in chunks if c.text.startswith("$ ")]) == 1


async def test_stop_kills_the_tree_and_reports_none(tmp_path):
    r, store, chunks = runner_env()
    code = ("import subprocess, sys, time; "
            "c = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)']); "
            "print('child', c.pid, flush=True); time.sleep(60)")
    it = item(type="web_app", serve_command=f'{PY} -c "{code}"')
    h = await r.start(tmp_path, it, user_initiated=True, project_id=P, kind="serve")
    for _ in range(200):
        if any(c.text.startswith("child ") for c in chunks):
            break
        await asyncio.sleep(0.05)
    child = int(next(c.text.split()[1] for c in chunks if c.text.startswith("child ")))
    await asyncio.wait_for(r.stop(h.run_id), 20)
    finished = store.all(P)[-1]
    assert finished.type == "deliverable_run_finished" and finished.exit_code is None
    assert chunks[-1].text == "[stopped]\n"
    await asyncio.sleep(0.5)
    from runner_alive import alive
    assert not alive(child)
