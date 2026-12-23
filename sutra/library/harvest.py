"""A finished project's events and files, turned into library items. Code only: no LLM call.

- one `artifact` per deliverable in the manifest: what it is, how to run it, and its files;
- one `method`: the structure, main axis, models, cost, time, rework, and the scripts the units wrote;
- one `lesson` item: criteria that failed an audit and what fixed them, questions whose answers mattered, the cause of
  a failure.
A failed project gives lessons only. Ids come from the project and the item, so the same project again updates.
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

from sutra.core import events as ev
from sutra.core.documents import DeliverableItem, DeliverableType
from sutra.core.domain import ProjectStatus
from sutra.library.models import Draft, Item
from sutra.library.safe import MAX_ITEM_BYTES, MAX_ITEM_FILES, clean, refused, walk
from sutra.vsm.render import first_sentence
from sutra.vsm.summary import collect

SCRIPT_EXT = {".py", ".js", ".mjs", ".cjs", ".ts", ".sh", ".ps1", ".bat", ".rb", ".pl", ".r", ".sql"}
MAX_SCRIPTS = 20
HEAD_CHARS = 4000  # where a script says how to run it
_USAGE = re.compile(r"(?im)^[\s#/*;\"'-]*usage\s*:?[ \t]*(.*(?:\n[ \t#/*;-]+\S.*)?)")
_MAIN = re.compile(r"^#!|if __name__ == [\"']__main__[\"']")


def item_id(project_id: str, *parts: str) -> str:
    return "lib-" + hashlib.sha256("\0".join([project_id, *parts]).encode()).hexdigest()[:12]


def harvest(history: list, workspace: str | Path) -> list[Draft]:
    """The items a project leaves behind, judged by its status at the end of `history`."""
    created = next((e for e in history if isinstance(e, ev.ProjectCreated)), None)
    if created is None:
        return []
    f = collect(history)
    identity = f.identity
    summary = (identity.summary or first_sentence(identity.statement)) if identity else ""
    common = {"project_id": created.project_id, "project_name": clean(created.name, 120),
              "goal": clean(created.goal, 2000), "summary": clean(summary, 300)}
    lessons = _lessons(history, created.project_id, common)
    if f.status != ProjectStatus.READY:
        return lessons
    root = Path(workspace).resolve()
    items = f.manifest.manifest.items if f.manifest else []
    return [*(_artifact(root, i, common) for i in items), _method(history, root, f, common), *lessons]


def _count(n: int, one: str, many: str = "") -> str:
    return f"{n} {one if n == 1 else many or one + 's'}"


# ---------------------------------------------------------------- deliverables
def _artifact(root: Path, item: DeliverableItem, common: dict) -> Draft:
    entry = item.entry_point.replace("\\", "/").removeprefix("./")
    files, skipped = _allowed(_files_of(root, item, entry))
    data = {"type": item.type.value, "entry_point": entry, "run_command": clean(item.run_command),
            "serve_command": clean(item.serve_command), "setup_steps": [clean(s) for s in item.setup_steps],
            "skipped": skipped}
    return Draft(Item(id=item_id(common["project_id"], "artifact", entry), kind="artifact",
                      title=clean(item.name, 120), what=clean(item.description, 400), data=data, **common), files)


def _files_of(root: Path, item: DeliverableItem, entry: str) -> list[tuple[Path, str]]:
    """The deliverable's files, by their path from the workspace: a folder as a whole; an app, a site or a script
    with everything beside it; a document or data file alone, with the files beside it that it names."""
    base = next((b for b in (root, root / "units" / "root") if (b / entry).exists()), None)
    if base is None or not (base / entry).resolve().is_relative_to(root):
        return []
    target = base / entry
    if target.is_dir():
        found = walk(target)
    elif item.type in (DeliverableType.DOCUMENT, DeliverableType.DATA):
        beside = walk(target.parent)
        text = target.read_text(encoding="utf-8", errors="ignore") if target.stat().st_size < 2_000_000 else ""
        found = [target, *(p for p in beside if p != target and p.name in text)]
    else:
        found = walk(target.parent)
    return [(p, p.relative_to(base).as_posix()) for p in found if p.name != "deliverable.json"]


def _allowed(files: list[tuple[Path, str]]) -> tuple[list[tuple[Path, str]], list[str]]:
    """Files fit to store, and what was left out with the reason."""
    keep, skipped, size = [], [], 0
    for path, rel in files:
        why = refused(path)
        if not why:
            size += path.stat().st_size
            if size > MAX_ITEM_BYTES or len(keep) >= MAX_ITEM_FILES:
                why = "the item is too big"
                size -= path.stat().st_size
        if why:
            skipped.append(f"{rel}: {why}")
        else:
            keep.append((path, rel))
    return keep, skipped[:20]


# ---------------------------------------------------------------- the method
def _axis(design: ev.DesignProposed | None) -> str:
    """The axis the work was split along (empty when one unit did it all)."""
    return clean(str(design.structure.driver), 120) if design is not None and design.structure is not None else ""


def _method(history: list, root: Path, f, common: dict) -> Draft:
    design = next((e for e in reversed(history) if isinstance(e, ev.DesignProposed)), None)
    units = [{"title": clean(u.title, 80), "goal": clean(u.goal, 200)}
             for u in f.tree.units.values() if u.id != f.tree.root_id]
    models = {e.role.value: e.model for e in history if isinstance(e, ev.AgentCallStarted)}
    cost = sum(b.cost_usd for b in f.spent.values())
    seconds, started = 0.0, None
    for e in history:  # running time only: not the days between two change requests
        if isinstance(e, ev.ProjectStatusChanged):
            if e.status == ProjectStatus.RUNNING:
                started = started or e.ts
            elif started is not None:
                seconds, started = seconds + (e.ts - started).total_seconds(), None
    scripts, files = _scripts(root)
    axis = _axis(design)
    shape = (f"{len(units)} units ({', '.join(u['title'] for u in units)})" + (f", split by {axis}" if axis else "")
             if units else "One unit did it all")
    what = (f"{shape}; ${cost:.2f}, {round(seconds / 60)} min, {_count(len(f.reworks), 'rework')}"
            + (f"; {_count(len(scripts), 'script')} kept" if scripts else ""))
    data = {"units": units, "axis": axis, "models": models, "cost_usd": round(cost, 4), "seconds": round(seconds),
            "rework": len(f.reworks), "scripts": scripts}
    return Draft(Item(id=item_id(common["project_id"], "method"), kind="method",
                      title=f"How “{common['project_name']}” was done", what=what, data=data, **common), files)


def usage_of(text: str, name: str) -> str | None:
    """How a script says it is run; "" when it can be run but doesn't say; None when it isn't a script to run."""
    head = text[:HEAD_CHARS]
    if m := _USAGE.search(head):
        return clean(re.sub(r"\n[\s#/*;-]+", " ", m.group(1)), 300) or ""
    return "" if _MAIN.search(text) or name.endswith((".sh", ".ps1", ".bat")) else None


def _scripts(root: Path) -> tuple[list[dict], list[tuple[Path, str]]]:
    """Scripts the units wrote that can be run again: in a scripts/ folder, or saying how to run them."""
    scripts, files, seen = [], [], set()
    for p in walk(root / "units"):
        if p.suffix.lower() not in SCRIPT_EXT or re.match(r"(test_|conftest)|.*(_test|\.test|\.spec)\.", p.name) \
                or refused(p):
            continue
        data = p.read_bytes()
        key = hashlib.sha256(data).digest()
        usage = usage_of(data.decode("utf-8", errors="replace"), p.name.lower())
        if usage is None and p.parent.name != "scripts" or key in seen:
            continue  # a module of an app, or a child's script the root copied into its own output
        seen.add(key)
        rel, n = f"scripts/{p.name}", 1
        while any(rel == r for _, r in files):
            n += 1
            rel = f"scripts/{p.stem}-{n}{p.suffix}"
        scripts.append({"path": rel, "usage": usage or ""})
        files.append((p, rel))
        if len(files) == MAX_SCRIPTS:
            break
    return scripts, files


# ---------------------------------------------------------------- the lessons
def _failed_criteria(history: list) -> list[dict]:
    """Each criterion that failed an audit: how often, what the auditor saw last, and what came right before it
    passed (the resubmission or the integration after the failure, or a changed contract)."""
    titles: dict[tuple[str, str], str] = {}
    found: dict[tuple[str, str], dict] = {}
    for e in history:
        match e:
            case ev.ContractSigned(contract=c):
                titles |= {(e.unit_id, a.id): a.title or first_sentence(a.description, 12) for a in c.acceptance}
                for (uid, _), x in found.items():
                    if uid == e.unit_id and not x["passed"]:
                        x["last"] = "The contract was changed"
            case ev.DeliverableSubmitted(summary=text) | ev.IntegrationCompleted(summary=text):
                for (uid, _), x in found.items():
                    if not x["passed"] and (e.unit_id == uid or e.unit_id in x["sent_to"]):
                        x["last"] = text
            case ev.ReworkRouted():
                for (uid, _), x in found.items():
                    if not x["passed"] and (e.from_unit_id == uid or e.from_unit_id in x["sent_to"]):
                        x["sent_to"].add(e.to_unit_id)
            case ev.AuditCompleted(result=r):
                for c in r.results:
                    key = (r.unit_id, c.criterion_id)
                    if not c.passed:
                        x = found.setdefault(key, {"times": 0, "sent_to": set()})
                        x |= {"times": x["times"] + 1, "saw": c.evidence, "passed": False, "last": ""}
                    elif key in found:
                        found[key]["passed"] = True
    return [{"criterion": clean(titles.get(k, k[1]), 160), "times": x["times"], "saw": clean(x["saw"], 300),
             "fixed_by": clean(x["last"], 300) if x["passed"] else ""} for k, x in found.items()]


def _answers(history: list) -> list[dict]:
    """Intake questions whose answer mattered: the user chose something else than what Sutra would have assumed."""
    asked = next((e.questions.questions for e in reversed(history) if isinstance(e, ev.IntakeQuestionsAsked)), [])
    answers = next((e.answers for e in reversed(history) if isinstance(e, ev.IntakeAnswered)), [])
    return [{"question": clean(q.question, 200), "answer": clean(a, 300)} for q, a in zip(asked, answers, strict=False)
            if a.strip() and not a.startswith("(no preference") and a.strip().lower() != q.default.strip().lower()]


def _lessons(history: list, project_id: str, common: dict) -> list[Draft]:
    criteria, answers = _failed_criteria(history), _answers(history)
    status = next((e.status for e in reversed(history) if isinstance(e, ev.ProjectStatusChanged)), None)
    cause = next((clean(e.analysis.cause, 300) for e in reversed(history) if isinstance(e, ev.FailureAnalysed)), "")
    cause = cause if status == ProjectStatus.FAILED else ""
    if not (criteria or cause or (answers and status == ProjectStatus.READY)):
        return []
    parts = [f"it failed: {cause}" if cause else "",
             f"{_count(len(criteria), 'criterion', 'criteria')} failed an audit first: " + "; ".join(c["criterion"] for c in criteria[:3])
             if criteria else "", f"{_count(len(answers), 'answer')} changed the plan" if answers else ""]
    what = "; ".join(p for p in parts if p)
    return [Draft(Item(id=item_id(project_id, "lesson"), kind="lesson",
                       title=f"What “{common['project_name']}” taught", what=clean(what[0].upper() + what[1:], 400),
                       data={"criteria": criteria[:12], "answers": answers, "cause": cause}, **common))]
