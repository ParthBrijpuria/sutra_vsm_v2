"""Files the user attached to a message (docs/attachments.md, "Agents (VSM)").

Engine records each sent message's files on one `AttachmentsAdded {message_ref, files: [{path, name, kind, converted,
annotated_of}]}` event, with the files copied under `<workspace>/inputs/<stamp>/` (readable by every unit). Here:
- `files(history, ...)`: the attached files, optionally only those of one message;
- `block(files)`: the turn-prompt text for the role that receives the message (it opens what it needs; an annotated
  image is looked at first, the original only if the markings hide something);
- `safety_line(history)`: one short line naming every project attachment, added to every agent turn, so a file S3
  forgot to assign is still found.
Read duck-typed (by the event's `type`), so this works before and after the event lands in core.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

TYPE = "attachments_added"


@dataclass(frozen=True)
class File:
    path: str
    name: str = ""
    kind: str = ""
    converted: tuple[str, ...] = ()
    annotated_of: str | None = None
    message_ref: str = ""
    seq: int = 0
    note: str = ""
    extra: dict = field(default_factory=dict, compare=False, hash=False)


def _get(obj, key, default=None):
    return obj.get(key, default) if isinstance(obj, dict) else getattr(obj, key, default)


def _events(history):
    return [e for e in history if _get(e, "type") == TYPE]


def files(history, refs: tuple[str, ...] | list[str] = (), *, before: int | None = None,
          after: int | None = None) -> list[File]:
    """Attached files in event order. With `refs`, only those of a message whose message_ref names one of them
    (equal, or containing it); with `before`/`after`, only those recorded in that seq window."""
    out: list[File] = []
    for e in _events(history):
        seq = _get(e, "seq", 0) or 0
        if before is not None and seq > before:
            continue
        if after is not None and seq <= after:
            continue
        ref = str(_get(e, "message_ref", "") or "")
        if refs and not any(r and (r == ref or r in ref) for r in refs):
            continue
        for f in _get(e, "files", []) or []:
            out.append(File(path=str(_get(f, "path", "")), name=str(_get(f, "name", "") or ""),
                            kind=str(_get(f, "kind", "") or ""), converted=tuple(_get(f, "converted", []) or []),
                            annotated_of=_get(f, "annotated_of"), message_ref=ref, seq=seq,
                            note=str(_get(f, "note", "") or "")))
    return out


def from_view(view) -> list[File]:
    """Every attached file: the view's projection (UnitView.attachments) when present, else the event log."""
    groups = getattr(view, "attachments", None) or []
    if not groups:
        return files(view.history)
    out = []
    for g in groups:
        ref = str(_get(g, "message_ref", "") or "")
        for f in _get(g, "files", []) or []:
            out.append(File(path=str(_get(f, "path", "")), name=str(_get(f, "name", "") or ""),
                            kind=str(_get(f, "kind", "") or ""), converted=tuple(_get(f, "converted", []) or []),
                            annotated_of=_get(f, "annotated_of"), message_ref=ref, note=str(_get(f, "note", "") or "")))
    return out


def absolute(workspace: str | Path | None, path: str) -> str:
    """Agents run in their unit's folder: give them a path they can open."""
    return str(Path(workspace) / path) if workspace else path


def for_message(history, refs: tuple[str, ...] | list[str], seq: int, since: int = 0) -> list[File]:
    """The files sent with one message: by its message_ref if Engine named it, else those recorded between the
    previous message (`since`) and this one (`seq`: Engine records AttachmentsAdded just before the message)."""
    named = files(history, refs)
    return named or files(history, before=seq, after=since)


def _describe(f: File, annotated: set[str], workspace=None) -> str:
    name = f.name or f.path.rsplit("/", 1)[-1]
    line = f"- {absolute(workspace, f.path)}" + (f" ({f.kind})" if f.kind else "")
    if f.annotated_of:
        line += f": the user's markings on {f.annotated_of}. Look at this one first; open the original only if the " \
                "markings hide something"
    elif f.path in annotated:
        line += ": the original of an annotated image above"
    if f.converted:
        line += f"; converted for reading: {', '.join(absolute(workspace, c) for c in f.converted)}"
    if f.note:
        line += f" (note: {f.note})"
    return line if name in line else f"{line} [{name}]"


def block(fs: list[File], intro: str = "The user attached these files to this message", workspace=None) -> str:
    """The files for the role that receives the message (empty when there are none)."""
    if not fs:
        return ""
    annotated = {f.annotated_of for f in fs if f.annotated_of}
    ordered = sorted(fs, key=lambda f: (f.annotated_of is None, f.seq))  # annotated images first
    return (f"\n\n{intro} (read-only; open the ones you need with your tools, images and PDF pages included):\n"
            + "\n".join(_describe(f, annotated, workspace) for f in ordered))


def safety_line(view) -> str:
    """One short line naming every project attachment and the message it came with (empty without attachments)."""
    fs = from_view(view)
    if not fs:
        return ""
    ws = view.project.workspace
    return ("\n\nAll files the user attached to this project (read-only; read any that bear on your work): "
            + "; ".join(absolute(ws, f.path) + (f" (with the {f.message_ref} message)" if f.message_ref else "")
                        for f in fs) + ".")


def assignable(view) -> str:
    """For S3 handing files to children: every attached file, by its workspace path (what a child's inputs name)."""
    fs = from_view(view)
    if not fs:
        return "(none)"
    return block(fs, "Files the user attached (name these workspace paths in a child's inputs)").strip()


__all__ = ["File", "TYPE", "absolute", "assignable", "block", "files", "for_message", "from_view", "safety_line"]
