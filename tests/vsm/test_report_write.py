"""Real s3 run 3 reached Ready, but the harness read output/run-report.md right after Ready and found no
"**Status:** ready". The root's passing audit writes "ready" before the engine records Ready (event 156 before
159), but `ReportDriver` then rewrote the file in place (truncate, then write) at 160, and the read landed in
between. Writes are now atomic, and an identical rewrite is skipped."""

import threading

from sutra.core import events as ev
from sutra.core.domain import ProjectStatus
from sutra.vsm.drivers.report_driver import ReportDriver
from sutra.vsm.report import REPORT_PATH, write_atomic, write_run_report

from vsm_helpers import FIXED_TS, History, ScriptedRunner, make_view, unit


def test_the_root_pass_writes_ready_before_the_engine_records_it(tmp_path):
    h = History()
    h.unit(unit("u-root", title="Root"))
    assert not any(isinstance(e, ev.ProjectStatusChanged) for e in h.events)
    write_run_report(tmp_path, h.events, status=ProjectStatus.READY)
    assert "**Status:** ready" in (tmp_path / REPORT_PATH).read_text(encoding="utf-8")


def test_readers_never_see_a_partial_report(tmp_path):
    path = tmp_path / "output" / "run-report.md"
    path.parent.mkdir()
    write_atomic(path, "# Run report\n\n**Status:** ready\n")
    seen: list[str] = []
    stop = threading.Event()

    def reader():
        while not stop.is_set():
            try:
                seen.append(path.read_text(encoding="utf-8"))
            except PermissionError:  # Windows, mid-rename: the next read sees the new file
                pass

    t = threading.Thread(target=reader)
    t.start()
    try:
        for i in range(40):
            write_atomic(path, f"# Run report\n\n**Status:** ready\n\n{'x' * (i * 50)}\n")
    finally:
        stop.set()
        t.join()
    assert seen and all("**Status:** ready" in s for s in seen)
    assert [p.name for p in path.parent.iterdir()] == ["run-report.md"]  # no temp files left


def test_an_identical_report_is_not_rewritten(tmp_path):
    path = tmp_path / "r.md"
    write_atomic(path, "same")
    before = path.stat().st_mtime_ns
    write_atomic(path, "same")
    assert path.stat().st_mtime_ns == before
    write_atomic(path, "new")
    assert path.read_text(encoding="utf-8") == "new"


async def test_the_rewrite_after_ready_keeps_ready(tmp_path):
    h = History()
    root = unit("u-root", title="Root")
    h.unit(root)
    write_run_report(tmp_path, h.events, status=ProjectStatus.READY)
    h.add(ev.RunReportWritten, None, path=REPORT_PATH)
    ready = h.add(ev.ProjectStatusChanged, None, status=ProjectStatus.READY)
    (out,) = await ReportDriver(now=lambda: FIXED_TS).handle(
        ready, make_view(root, history=h.events, workspace=str(tmp_path), status=ProjectStatus.READY), ScriptedRunner())
    assert isinstance(out, ev.RunReportWritten)
    assert "**Status:** ready" in (tmp_path / REPORT_PATH).read_text(encoding="utf-8")
