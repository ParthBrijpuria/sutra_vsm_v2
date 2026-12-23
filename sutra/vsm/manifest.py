"""The deliverable manifest (Q45, Q50) and where a project's output lives.

Every unit's output lives in its own folder (its session's working directory): `<unit folder>/output/`.
The root's is `units/root/output/`, with the manifest at `units/root/output/deliverable.json`. Every
entry point is relative to the root's folder and lies inside `output/`. When the root passes its
audit (Final, and again after each change request), `publish_output` copies `units/root/output/`
to `<workspace>/output/`, the user-facing copy: there the same `output/...` entry points resolve
relative to the workspace, which is what the Run button and the manifest links use.

Transitional: a project whose root wrote `<workspace>/output/deliverable.json` directly (older
fixtures and Engine's demo runner) is still read from there, entry points relative to the workspace.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
from pathlib import Path

from pydantic import ValidationError

from sutra.core.documents import DeliverableItem, DeliverableManifest, DeliverableType
from sutra.vsm.structured import schema_of

MANIFEST_PATH = "output/deliverable.json"  # relative to the root unit's folder
MANIFEST_FIELDS = frozenset(DeliverableManifest.model_fields) | frozenset(DeliverableItem.model_fields)
OUTPUT_DIR = "output"
ROOT_DIR = "units/root"  # the root unit's folder in the workspace (Engine's ROOT_PATH)
SKIP_DIRS = frozenset({".git", ".venv", "__pycache__", ".pytest_cache", "node_modules"})  # made again by a setup step

# Generated from the model (validated at import), so the prompt can't drift from what Sutra checks.
EXAMPLE = DeliverableManifest(
    summary="A short research report comparing three databases",
    items=[DeliverableItem(name="Research report", type=DeliverableType.DOCUMENT, entry_point="output/report.md",
                           description="Open it in any Markdown viewer")],
)


# The path rule in one paragraph, for whoever writes root criteria or audits a manifest.
MANIFEST_RULE = (
    "The deliverable manifest lives at output/deliverable.json inside the root unit's folder (units/root). Its entry "
    "points are relative to that folder and start with output/. run_command and serve_command run from the folder "
    "that contains output/ (the root unit's folder; after the root passes, Sutra copies output/ to the workspace, so "
    "<workspace>/output/ only exists from then on). The schema has exactly these fields and no others (there is no "
    "cwd or working-directory field): " + ", ".join(sorted(MANIFEST_FIELDS)) + "."
)


def manifest_help(root_folder: str | Path | None = None) -> str:
    """What a unit writing the manifest must know: where, the exact JSON schema and a minimal valid example."""
    # core's entry_point description predates the root-folder layout; say what Sutra checks
    schema = json.dumps(schema_of(DeliverableManifest)).replace(
        '"Path relative to the workspace"', f'"Path relative to the root unit\'s folder, starting with {OUTPUT_DIR}/"')
    example = json.dumps(EXAMPLE.model_dump(mode="json"), indent=1)
    types = ", ".join(t.value for t in DeliverableType)
    where = f" (absolute path: {Path(root_folder) / MANIFEST_PATH})" if root_folder else ""
    return (f"The deliverable manifest: write {MANIFEST_PATH} inside your folder{where}. Paths are relative to "
            f"your folder, which is your working directory. Put every deliverable file inside {OUTPUT_DIR}/ (copy or "
            f"build it there); each entry_point is relative to your folder, starts with {OUTPUT_DIR}/ and must exist. "
            f"The JSON must match exactly this schema (no other fields; type is one of {types}; web apps give "
            f"serve_command, scripts give run_command, both run from the folder that contains {OUTPUT_DIR}/; "
            "run_command, serve_command and each setup step must be a single line, with every extra step as its own "
            "setup_steps entry):\n"
            f"{schema}\n\nA minimal valid example:\n{example}\n\n"
            "Call the check_manifest tool and fix every problem it reports before you call submit_deliverable.")


def validation_errors(e: ValidationError) -> list[str]:
    """Every error with its field path, e.g. `items.0.type: Input should be 'web_app', ... (got 'pdf')`."""
    out = []
    for err in e.errors():
        loc = ".".join(str(p) for p in err["loc"]) or "(top level)"
        got = err.get("input")
        shown = "" if err["type"] == "missing" or isinstance(got, (dict, list)) else f" (got {json.dumps(got)})"
        out.append(f"{loc}: {err['msg']}{shown}")
    return out


def manifest_location(workspace: str | Path, unit_path: str = ROOT_DIR) -> tuple[Path, Path]:
    """(manifest file, folder its entry points are relative to): the root unit's folder. (The transitional
    `<workspace>/output/deliverable.json` fallback is gone: every writer uses the root's folder now.)"""
    base = Path(workspace) / unit_path
    return base / MANIFEST_PATH, base


def read_manifest(workspace: str | Path, unit_path: str = ROOT_DIR) -> tuple[DeliverableManifest | None, list[str]]:
    """The manifest and the problems with it (missing file, bad JSON, wrong shape, entry points)."""
    path, base = manifest_location(workspace, unit_path)
    shown = f"{unit_path}/{MANIFEST_PATH}"
    if not path.is_file():
        return None, [f"{shown} does not exist (write it inside the root unit's folder, {Path(workspace) / unit_path})"]
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as e:
        return None, [f"{shown} is not valid JSON: {e}"]
    try:
        manifest = DeliverableManifest.model_validate(raw)
    except ValidationError as e:
        return None, [f"{shown} doesn't match the manifest schema: {err}" for err in validation_errors(e)]
    problems = []
    if not manifest.items:
        problems.append(f"{shown} lists no deliverables")
    for item in manifest.items:
        # Windows cmd.exe stops at the first newline, so Engine's Run refuses multi-line commands.
        for field, value in (("run_command", item.run_command), ("serve_command", item.serve_command),
                             *((f"setup_steps.{i}", step) for i, step in enumerate(item.setup_steps))):
            if "\n" in value.strip() or "\r" in value.strip():
                problems.append(f"{field} of '{item.name}' must be a single line; put each step in setup_steps")
        entry = item.entry_point.replace("\\", "/").removeprefix("./")
        if not (entry == OUTPUT_DIR or entry.startswith(OUTPUT_DIR + "/")):
            problems.append(f"entry point of '{item.name}' must be inside {OUTPUT_DIR}/ (got {item.entry_point}); "
                            f"put the file under {OUTPUT_DIR}/ and point to it there")
        elif not (base / entry).exists():
            problems.append(f"entry point of '{item.name}' not found: {item.entry_point}")
    return manifest, problems


def publish_output(workspace: str | Path, unit_path: str = ROOT_DIR) -> list[str]:
    """Copy the root's `output/` to `<workspace>/output/` (overwriting). Returns the copied paths, relative
    to the workspace; none when the root has no output folder (the transitional layout)."""
    ws = Path(workspace)
    src = ws / unit_path / OUTPUT_DIR
    if not src.is_dir():
        return []
    dst = ws / OUTPUT_DIR
    copied = []
    for f in sorted(p for p in src.rglob("*") if p.is_file()):
        target = dst / f.relative_to(src)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(f, target)
        copied.append(target.relative_to(ws).as_posix())
    return copied


def resolve(workspace: str | Path, unit_path: str, path: str) -> Path | None:
    """A submitted path: relative to the unit's folder (its working directory), else to the workspace."""
    ws = Path(workspace)
    for base in (ws / unit_path, ws):
        p = base / path
        if p.exists():
            return p
    return None


def digest(path: Path) -> str:
    """Hash of a file, or of everything in a folder."""
    h = hashlib.sha256()
    if path.is_dir():
        for f in files_in(path):
            h.update(f.relative_to(path).as_posix().encode() + b"\0" + f.read_bytes())
    else:
        h.update(path.read_bytes())
    return h.hexdigest()[:16]


def files_in(folder: Path) -> list[Path]:
    """Every file below `folder`, installed and generated folders left out."""
    out: list[Path] = []
    for at, dirs, names in os.walk(folder):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
        out += [Path(at) / n for n in sorted(names)]
    return out


def fingerprint(workspace: str | Path, unit_path: str, paths: list[str], *, with_manifest: bool) -> str:
    """A short hash of the submitted files' contents (directories recursively, missing paths as such; output/ when
    none are named) and, at the root, of the manifest. Equal fingerprints mean byte-identical files."""
    h = hashlib.sha256()
    items = list(paths) or [OUTPUT_DIR]
    if with_manifest:
        items.append(str(manifest_location(workspace, unit_path)[0]))
    for p in sorted(set(items)):
        found = resolve(workspace, unit_path, p) if not Path(p).is_absolute() else (Path(p) if Path(p).exists()
                                                                                       else None)
        h.update(p.encode() + b"\0")
        if found is None:
            h.update(b"<missing>")
        elif found.is_dir():
            for f in files_in(found):
                h.update(f.relative_to(found).as_posix().encode() + b"\0" + f.read_bytes())
        else:
            h.update(found.read_bytes())
    return h.hexdigest()[:12]
