"""What a run that ended early leaves the user (bug B12): the files that exist, copied to `output/unfinished/`, with a
short `UNFINISHED.md` saying what is done, what isn't and which criteria failed. Earlier finished results in `output/`
stay as they are."""

from __future__ import annotations

import shutil
from collections.abc import Iterable
from pathlib import Path

from sutra.core import events as ev
from sutra.vsm.history import Tree, UnitRecord
from sutra.vsm.lifecycle import DONE_STATES
from sutra.vsm.manifest import OUTPUT_DIR, files_in
from sutra.vsm.report import write_atomic
from sutra.vsm.summary import Facts, collect

UNFINISHED_DIR = f"{OUTPUT_DIR}/unfinished"
NOTE = "UNFINISHED.md"


def remove_unfinished(workspace: str | Path) -> None:
    shutil.rmtree(Path(workspace) / UNFINISHED_DIR, ignore_errors=True)


def write_unfinished(workspace: str | Path, history: Iterable[ev.EventBase], reason: str) -> str:
    """Copy what exists and write the note. Returns the folder, relative to the workspace; "" when nothing exists."""
    facts, ws = collect(history), Path(workspace)
    remove_unfinished(ws)
    root = facts.tree.units.get(facts.tree.root_id or "")
    if root is None:
        return ""
    places: list[tuple[UnitRecord, str]] = []
    _gather(ws, facts.tree, root, ws / UNFINISHED_DIR, "", places)
    if not places:
        return ""
    write_atomic(ws / UNFINISHED_DIR / NOTE, _note(facts, places, reason))
    return UNFINISHED_DIR


def _gather(ws: Path, tree: Tree, unit: UnitRecord, to: Path, at: str, places: list) -> None:
    """The unit's own output/, and its children's beside it in a folder each when it hasn't joined their latest work."""
    source = ws / unit.path / OUTPUT_DIR
    copied = 0
    for f in files_in(source):
        target = to / f.relative_to(source)
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(f, target)
            copied += 1
        except OSError:  # a process that was just stopped may still hold it
            continue
    if copied:
        places.append((unit, at or "./"))
    kids = tree.children(unit.id)
    if any(k.last_submitted_seq > unit.last_submitted_seq or not k.last_submitted_seq for k in kids):
        for k in sorted(kids, key=lambda u: u.id):
            name = Path(k.path).name
            _gather(ws, tree, k, to / name, f"{at}{name}/", places)


def _note(f: Facts, places: list[tuple[UnitRecord, str]], reason: str) -> str:
    units = [u for u in f.tree.units.values() if u.parent_id is not None] or list(f.tree.units.values())
    done = [u for u in units if u.state in DONE_STATES]
    last = {a.result.unit_id: a.result for a in f.audits}
    failed = [(u, r) for u in f.tree.units.values() if u.id in last and not last[u.id].passed
              for r in last[u.id].results if not r.passed]
    md = ["# Unfinished", "", f"This work ended before it was finished: {reason or 'the run was stopped'}.", "",
          f"Goal: {f.goal}", "", "## Done", ""]
    md += [f"- {u.title}: {f.deliveries[u.id].summary}" if u.id in f.deliveries else f"- {u.title}"
           for u in done] or ["Nothing has passed its check yet."]
    md += ["", "## Not done", ""]
    md += [f"- {u.title}: {u.goal or '(not started)'}" for u in units if u not in done] or [
        "- The final check of the whole result"]
    if failed:
        md += ["", "## Failed criteria", "", *(f"- {u.title}, [{r.criterion_id}]: {r.evidence}" for u, r in failed)]
    md += ["", "## Files here", "", *(f"- `{at}`: {u.title}" for u, at in places)]
    return "\n".join(md).rstrip() + "\n"
