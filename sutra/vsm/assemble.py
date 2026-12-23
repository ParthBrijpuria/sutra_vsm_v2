"""Joining operational units' work by code (bug B10): S3 has no shell, so it used to retype finished files by hand.

An integration is a copy list (`CopyStep`: a file, a whole folder or a glob, and where it goes). `assemble` carries it
out: byte for byte, only from the unit's own folder into its `output/`, and it says what it couldn't do instead of
guessing. Rules:

- nothing leaves the unit's folder: absolute paths, `..`, drive letters and links that point outside are refused;
- two different files for the same place are a clash, and a list with any problem copies nothing;
- a file this unit wrote or edited itself in `output/` is never overwritten. When the unit below then changes its
  version, that is reported, so S3 can merge the two;
- a file copied earlier that is no longer on the list is removed, unless it was edited here.

`copied` (each file's path and hash, recorded on IntegrationCompleted) is what tells Sutra's copies from edits.
"""

from __future__ import annotations

import json
import shutil
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath, PureWindowsPath

from sutra.core.documents import CopyStep, DeliverableItem, DeliverableManifest, DeliverableType
from sutra.vsm.manifest import MANIFEST_PATH, OUTPUT_DIR, SKIP_DIRS, digest, files_in

MAX_PLAIN_ITEMS = 12  # more files than this need someone to say what the reader should open


@dataclass
class Assembled:
    copied: dict[str, str] = field(default_factory=dict)  # target (from output/) -> hash of the source
    sources: dict[str, str] = field(default_factory=dict)  # target -> source, both relative to the unit's folder
    problems: list[str] = field(default_factory=list)


def _clean(path: str) -> str | None:
    """`path` with forward slashes, or None when it could point outside the folder it is relative to."""
    p = path.strip().replace("\\", "/")
    while p.startswith("./"):
        p = p[2:]
    if not p or ":" in p or PureWindowsPath(p).is_absolute() or p.startswith("/") or ".." in PurePosixPath(p).parts:
        return None
    return p


def _expand(folder: Path, source: str) -> list[tuple[Path, str]]:
    """The files a source names, each with its path below the named folder (or below a glob's fixed part)."""
    if any(c in source for c in "*?["):
        parts = PurePosixPath(source).parts
        fixed = next(i for i, part in enumerate(parts) if any(c in part for c in "*?["))
        base = folder.joinpath(*parts[:fixed])
        found = sorted(p for p in base.glob("/".join(parts[fixed:])) if p.is_file()) if base.is_dir() else []
        return [(p, p.relative_to(base).as_posix()) for p in found if not SKIP_DIRS & set(p.relative_to(base).parts)]
    at = folder / source
    if at.is_dir():
        return [(p, p.relative_to(at).as_posix()) for p in files_in(at)]
    return [(at, at.name)] if at.is_file() else []


def plan(folder: Path, unit_path: str, steps: Iterable[CopyStep], *, root: bool) -> tuple[dict[str, Path], list[str]]:
    """Which file goes where for a copy list, and everything wrong with the list."""
    home, wanted, problems = folder.resolve(), {}, []
    places: dict[str, str] = {}  # without letter case: Windows and macOS see one file
    for step in steps:
        source = _clean(step.source)
        source = source.removeprefix(unit_path.strip("/") + "/") if source else None
        to = _clean(step.to)
        if source is None or PurePosixPath(source).parts[0] == OUTPUT_DIR:
            problems.append(f"source {step.source!r} must be a path inside your folder, below an operational unit's")
            continue
        if to is None or PurePosixPath(to).parts[0] != OUTPUT_DIR:
            problems.append(f"target {step.to!r} must be a path inside {OUTPUT_DIR}/")
            continue
        found = _expand(folder, source)
        if not found:
            problems.append(f"{source} has no files")
        single = len(found) == 1 and found[0][0] == folder / source and not to.endswith("/") and to != OUTPUT_DIR
        for path, below in found:
            target = to if single else f"{to.rstrip('/')}/{below}"
            if not path.resolve().is_relative_to(home) or not (folder / target).resolve().is_relative_to(
                    home / OUTPUT_DIR):
                problems.append(f"{path.relative_to(folder).as_posix()} points outside your folder")
                continue
            if root and target == MANIFEST_PATH:
                continue  # the project's manifest is the root's own; a unit's private one isn't part of the result
            other = places.setdefault(target.casefold(), target)
            if other in wanted and wanted[other] != path and (other != target or digest(wanted[other]) != digest(path)):
                problems.append(f"{wanted[other].relative_to(folder).as_posix()} and "
                                f"{path.relative_to(folder).as_posix()} both go to {target}")
                continue
            wanted[target] = path
    return wanted, problems


def assemble(folder: Path, unit_path: str, steps: Iterable[CopyStep], before: dict[str, str], *,
             root: bool) -> Assembled:
    """Carry out a copy list. `before` is what earlier integrations of this unit copied (`copied`)."""
    wanted, problems = plan(folder, unit_path, steps, root=root)
    if problems:
        return Assembled(copied=dict(before), problems=problems)
    out = Assembled(copied={k: v for k, v in before.items() if k == MANIFEST_PATH})
    for target, source in wanted.items():
        to, new, old = folder / target, digest(source), before.get(target)
        out.copied[target] = new
        out.sources[target] = source.relative_to(folder).as_posix()
        if to.is_dir():
            out.problems.append(f"{target} is a folder, so {out.sources[target]} can't go there")
            continue
        here = digest(to) if to.is_file() else None
        if here is None or here == old:
            if here != new:
                to.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source, to)
        elif here != new and old != new:
            out.problems.append(f"{target} was written or edited here and differs from {out.sources[target]}; yours "
                                "was kept: merge the two if the unit's version matters")
    for target in before.keys() - out.copied.keys():
        gone = folder / target
        if gone.is_file() and digest(gone) == before[target]:
            gone.unlink()
            for d in gone.relative_to(folder).parents:  # and the folders this leaves empty: the manager can't remove one
                if len(d.parts) < 2 or any((folder / d).iterdir()):
                    break
                (folder / d).rmdir()
    return out


def top_level(folder: Path) -> list[str]:
    """What the unit submits: the entries directly in its output/."""
    out = folder / OUTPUT_DIR
    return [f"{OUTPUT_DIR}/{p.name}" + ("/" if p.is_dir() else "") for p in sorted(out.iterdir())] if out.is_dir() else []


# ---------------------------------------------------------------- a manifest for files that only need opening
_KINDS = {
    **dict.fromkeys((".md", ".txt", ".pdf", ".docx", ".doc", ".odt", ".rtf", ".pptx", ".epub"), DeliverableType.DOCUMENT),
    **dict.fromkeys((".csv", ".tsv", ".json", ".xlsx", ".xml", ".yaml", ".yml"), DeliverableType.DATA),
    **dict.fromkeys((".html", ".htm"), DeliverableType.STATIC_SITE),
}
_PARTS = frozenset({".css", ".js", ".mjs", ".map", ".svg", ".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".woff",
                    ".woff2", ".ttf"})  # belong to a page or a document


def plain_manifest(summary: str, parts: list[tuple[str, str, list[str]]]) -> DeliverableManifest | None:
    """The manifest for (title, description, files) per operational unit, when every file only has to be opened.
    None when something must be run, or it isn't clear what to open: then S3 writes it."""
    items: list[DeliverableItem] = []
    for title, description, files in parts:
        suffixes = {PurePosixPath(f).suffix.lower() for f in files}
        pages = [f for f in files if PurePosixPath(f).suffix.lower() in (".html", ".htm")]
        if not files or suffixes - _KINDS.keys() - _PARTS or (".js" in suffixes and not pages):
            return None
        index = min((f for f in pages if PurePosixPath(f).name.lower() == "index.html"), key=len, default=None)
        shown = [f for f in files if f == index or (  # a site's own data and readme aren't separate results
            _KINDS.get(PurePosixPath(f).suffix.lower()) == DeliverableType.DOCUMENT
            and PurePosixPath(f).stem.lower() != "readme" if index else PurePosixPath(f).suffix.lower() in _KINDS)]
        if not shown:
            return None
        items += [DeliverableItem(name=title if len(shown) == 1 else f"{title}: {PurePosixPath(f).name}",
                                  type=_KINDS[PurePosixPath(f).suffix.lower()], entry_point=f,
                                  description=description if len(shown) == 1 else "") for f in shown]
    return DeliverableManifest(summary=summary, items=items) if 0 < len(items) <= MAX_PLAIN_ITEMS else None


def write_manifest(folder: Path, manifest: DeliverableManifest, copied: dict[str, str]) -> None:
    path = folder / MANIFEST_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(manifest.model_dump(mode="json"), indent=2, ensure_ascii=False) + "\n", encoding="utf-8",
                    newline="\n")
    copied[MANIFEST_PATH] = digest(path)


__all__ = ["Assembled", "assemble", "plain_manifest", "plan", "top_level", "write_manifest"]
