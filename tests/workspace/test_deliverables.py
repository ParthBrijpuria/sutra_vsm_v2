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


async def test_run_requires_the_users_click(tmp_path):
    with pytest.raises(PermissionError):
        await DeliverableRunner().start(tmp_path, item(type="script", run_command="echo hi"), user_initiated=False)
    with pytest.raises(ManifestError):
        await DeliverableRunner().start(tmp_path, item(type="script"), user_initiated=True)


async def test_run_streams_setup_then_command(tmp_path):
    it = item(type="script", setup_steps=[f'{PY} -c "print(\'setup ok\')"'],
              run_command=f'{PY} -c "import os; print(\'run in\', os.getcwd())"')
    h = await DeliverableRunner().start(tmp_path, it, user_initiated=True)
    lines = [l async for l in h.lines()]
    assert await h.wait() == 0
    assert "setup ok" in lines and any(l.startswith("run in") and str(tmp_path) in l for l in lines)
    assert lines[0].startswith("$ ")


async def test_failed_setup_stops_the_run(tmp_path):
    it = item(type="script", setup_steps=[f'{PY} -c "import sys; sys.exit(3)"'], run_command=f'{PY} -c "print(1)"')
    h = await DeliverableRunner().start(tmp_path, it, user_initiated=True)
    lines = [l async for l in h.lines()]
    assert await h.wait() == 3 and len([l for l in lines if l.startswith("$ ")]) == 1


async def test_cancel_stops_a_long_run(tmp_path):
    it = item(type="web_app", serve_command=f'{PY} -c "import time; print(\'serving\', flush=True); time.sleep(60)"')
    h = await DeliverableRunner().start(tmp_path, it, user_initiated=True, kind="serve")
    got = []
    async def read():
        async for l in h.lines():
            got.append(l)
            if l == "serving":
                await h.cancel()
    await asyncio.wait_for(read(), 20)
    assert h.cancelled and got[-1] == "[stopped]"
