"""Build a throwaway SUTRA_HOME holding copies of kept real runs, to replay them in the UI with no spend.

    uv run python scripts/replay_home.py OUT_DIR [--run NAME=WORKSPACE ...] [--serve --port 8790]

For each run, its workspace is copied to OUT_DIR/ws/NAME (without node_modules) and registered in
OUT_DIR/home/projects.json. The originals and ~/.sutra are only read. Each copy is made inert, so opening
it with `sutra --fake` (no Claude CLI) only shows it and never restarts work:
- jobs left pending are marked done and the dispatch cursor is set to the last event, so no role driver
  runs again (a pending failure analysis would otherwise run on the demo runner and write made-up events);
- the project's workspace in its first event points at the copy, so anything that writes to the workspace
  (a snapshot, a rollback) lands in the copy, never in the original.
A call left open by a crash is still closed on open with one "interrupted: Sutra restarted" event, as the
engine always does; it is the copy's last event.

Then start Sutra on it (prints the command; --serve starts it):
    SUTRA_HOME=OUT_DIR/home sutra --skip-check --fake --no-browser --port 8790
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sqlite3
import stat
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
DEFAULT_RUNS = {
    "study-kit": REPO / ".sutra/real-runs/s3c/test_scenario_live_real_s3_mid0/ws",
    "cafe-site": REPO / ".sutra/real-runs/s34d/test_scenario_live_real_s4_rej0/ws",
    "kanban": Path.home() / "Sutra/build-a-single-page-kanban-project-manag",
}
TRIGGER = ("CREATE TRIGGER events_no_update BEFORE UPDATE ON events "
           "BEGIN SELECT RAISE(ABORT, 'the event log is append-only'); END")


def _writable_then_retry(func, path, _exc) -> None:
    os.chmod(path, stat.S_IWRITE)
    func(path)


def copy_workspace(src: Path, dst: Path) -> None:
    if dst.exists():
        shutil.rmtree(dst, onexc=_writable_then_retry)  # git's objects are read-only
    shutil.copytree(src, dst, ignore=shutil.ignore_patterns("node_modules", "*.db-wal", "*.db-shm"))
    # A live WAL holds committed events not yet in the main file: copy the database consistently.
    src_db, dst_db = src / ".sutra" / "sutra.db", dst / ".sutra" / "sutra.db"
    dst_db.unlink(missing_ok=True)
    with sqlite3.connect(f"file:{src_db}?mode=ro", uri=True) as s, sqlite3.connect(dst_db) as d:
        s.backup(d)


def make_inert(db: Path, workspace: Path) -> list[tuple[str, str, int]]:
    """Mark pending jobs done, move the dispatch cursor to the end, point the project at the copy.
    Returns (project_id, name, events) for each project in the database."""
    out = []
    with sqlite3.connect(db) as c:
        for (pid,) in c.execute("SELECT DISTINCT project_id FROM events").fetchall():
            last = c.execute("SELECT MAX(seq) FROM events WHERE project_id = ?", (pid,)).fetchone()[0]
            c.execute("UPDATE jobs SET status = 'done' WHERE project_id = ? AND status = 'pending'", (pid,))
            c.execute("INSERT INTO dispatch_cursor (project_id, seq) VALUES (?, ?) "
                      "ON CONFLICT(project_id) DO UPDATE SET seq = excluded.seq", (pid, last))
            data = json.loads(c.execute("SELECT data FROM events WHERE project_id = ? AND type = 'project_created'",
                                        (pid,)).fetchone()[0])
            data["workspace"] = str(workspace)
            c.execute("DROP TRIGGER IF EXISTS events_no_update")  # this copy only, restored at once
            c.execute("UPDATE events SET data = ? WHERE project_id = ? AND type = 'project_created'",
                      (json.dumps(data), pid))
            c.execute(TRIGGER)
            out.append((pid, data.get("name") or pid, last))
    return out


def build(out: Path, runs: dict[str, Path]) -> Path:
    out = out.resolve()
    real_home = (Path.home() / ".sutra").resolve()
    if out == real_home or real_home in out.parents or any(out == p.resolve() or p.resolve() in out.parents
                                                           for p in runs.values()):
        sys.exit(f"refusing to build in {out}: it is ~/.sutra or inside an original workspace")
    home = out / "home"
    home.mkdir(parents=True, exist_ok=True)
    entries = []
    for name, src in runs.items():
        if not (src / ".sutra" / "sutra.db").exists():
            print(f"skipped {name}: no .sutra/sutra.db in {src}", file=sys.stderr)
            continue
        dst = out / "ws" / name
        copy_workspace(src, dst)
        for pid, title, events in make_inert(dst / ".sutra" / "sutra.db", dst):
            entries.append({"id": pid, "name": title, "workspace": str(dst)})
            print(f"{name}: {pid} ({events} events) {title!r} -> {dst}")
    (home / "projects.json").write_text(json.dumps({"projects": entries}, indent=2), encoding="utf-8")
    return home


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("out", type=Path, help="a scratch folder for the throwaway home and the copies")
    ap.add_argument("--run", action="append", default=[], metavar="NAME=WORKSPACE",
                    help="a run to copy (default: the study kit, the café site and the Kanban app)")
    ap.add_argument("--serve", action="store_true", help="then start `sutra --skip-check --fake` on it")
    ap.add_argument("--port", type=int, default=8790)
    args = ap.parse_args(argv)
    runs = dict(r.split("=", 1) for r in args.run) if args.run else DEFAULT_RUNS
    home = build(args.out, {k: Path(v) for k, v in runs.items()})
    cmd = [sys.executable, "-m", "sutra.cli", "--skip-check", "--fake", "--no-browser", "--port", str(args.port)]
    print(f"\nSUTRA_HOME={home} {' '.join(cmd[1:])}")
    if args.serve:
        return subprocess.call(cmd, env={**os.environ, "SUTRA_HOME": str(home)})
    return 0


if __name__ == "__main__":
    sys.exit(main())
