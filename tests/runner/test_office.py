"""Hidden Office programs left open by a unit's script. No Office needed: another program holds the file."""

import subprocess
import sys
import time

import pytest

from sutra.runner import office
from sutra.runner.procs import CallProcesses

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="COM is Windows only")


@pytest.fixture
def holder(tmp_path):
    (tmp_path / "unit" / "output").mkdir(parents=True)
    doc = tmp_path / "unit" / "output" / "plan.docx"
    doc.write_text("x")
    p = subprocess.Popen([sys.executable, "-c", "import sys,time; f=open(sys.argv[1]); print(1,flush=True); time.sleep(60)",
                          str(doc)], stdout=subprocess.PIPE)
    p.stdout.readline()
    yield tmp_path / "unit", p
    p.kill()
    p.wait()


def test_only_a_hidden_automated_office_that_holds_the_units_file_is_closed(holder, tmp_path, monkeypatch):
    folder, p = holder
    (tmp_path / "other").mkdir()
    held = office._holders(office._documents(folder))
    assert p.pid in held or held  # a venv's python.exe starts the real one: either holds the file
    pid = next(iter(held))
    line = '"C:\\Office16\\WINWORD.EXE"'
    monkeypatch.setattr(office, "_command_lines", lambda: [(pid, f"{line} /n plan.docx")])
    assert office.left_open(folder) == []  # the user's own Word
    monkeypatch.setattr(office, "_command_lines", lambda: [(pid, f"{line} /Automation -Embedding")])
    assert office.left_open(tmp_path / "other") == []  # another unit's
    assert office.left_open(folder) == [pid]
    assert CallProcesses("none").left_open(pid, [str(folder)])
    monkeypatch.setattr(office, "_has_window", lambda _: True)
    assert office.left_open(folder) == []  # the user works in it
    monkeypatch.undo()
    monkeypatch.setattr(office, "_command_lines", lambda: [(pid, f"{line} /Automation -Embedding")])
    assert office.close_left_open(folder) == [pid]
    for _ in range(50):
        if not office._holders(office._documents(folder)):
            return
        time.sleep(0.1)
    raise AssertionError("still open")
