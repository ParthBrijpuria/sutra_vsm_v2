"""Attachments (docs/attachments.md): uploads staged under `<SUTRA_HOME>/uploads/<upload_id>/`, Office files converted
at upload, then copied into `<workspace>/inputs/<stamp>/` when the message is sent."""

from __future__ import annotations

import csv
import re
import shutil
import uuid
from datetime import datetime
from pathlib import Path

from sutra.core.api import UploadInfo
from sutra.core.documents import AttachedFile, AttachmentKind

MAX_BYTES = 20 * 1024 * 1024
MAX_FILES = 10
INPUTS_DIR = "inputs"
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".webp", ".gif"}
OFFICE_EXT = {".docx", ".xlsx", ".pptx"}
_META = "upload.json"


class UploadError(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status


def safe_name(name: str) -> str:
    base = Path(name.replace("\\", "/")).name.strip()
    base = re.sub(r'[<>:"|?*\x00-\x1f]', "_", base).strip(". ")
    return base[:120] or "file"


def _slug(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "-", text).strip("-") or "sheet"


def is_text(data: bytes) -> bool:
    head = data[:65536]
    if b"\x00" in head:
        return False
    try:
        head.decode("utf-8")
    except UnicodeDecodeError as exc:  # a multi-byte character cut at the end of the sample is fine
        return exc.start >= len(head) - 3
    return True


def kind_of(name: str, data: bytes) -> AttachmentKind | None:
    ext = Path(name).suffix.lower()
    if ext in IMAGE_EXT:
        return AttachmentKind.IMAGE
    if ext == ".pdf":
        return AttachmentKind.PDF
    if ext in OFFICE_EXT:
        return AttachmentKind.OFFICE
    return AttachmentKind.TEXT if is_text(data) else None


# ------------------------------------------------------------------ Office conversion
def _md_cell(text: str) -> str:
    return " ".join(text.split()).replace("|", "\\|")


def _md_table(rows: list[list[str]]) -> list[str]:
    if not rows:
        return []
    width = max(len(r) for r in rows)
    rows = [r + [""] * (width - len(r)) for r in rows]
    out = ["| " + " | ".join(_md_cell(c) for c in rows[0]) + " |", "|" + " --- |" * width]
    out += ["| " + " | ".join(_md_cell(c) for c in r) + " |" for r in rows[1:]]
    return out


def docx_to_markdown(path: Path) -> str:
    import docx
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    doc = docx.Document(str(path))
    lines: list[str] = []
    for block in doc.element.body.iterchildren():
        tag = block.tag.rsplit("}", 1)[-1]
        if tag == "p":
            p = Paragraph(block, doc)
            text = p.text.strip()
            if not text:
                continue
            style = (p.style.name if p.style is not None else "") or ""
            if m := re.match(r"Heading (\d)", style):
                lines += ["#" * int(m.group(1)) + " " + text, ""]
            elif style == "Title":
                lines += ["# " + text, ""]
            elif "List Number" in style:
                lines.append("1. " + text)
            elif "List" in style:
                lines.append("- " + text)
            else:
                lines += [text, ""]
        elif tag == "tbl":
            table = Table(block, doc)
            lines += _md_table([[c.text for c in row.cells] for row in table.rows]) + [""]
    return "\n".join(lines).strip() + "\n"


def xlsx_to_csvs(path: Path, out_dir: Path) -> list[Path]:
    import openpyxl

    wb = openpyxl.load_workbook(str(path), read_only=True, data_only=True)
    written: list[Path] = []
    try:
        for ws in wb.worksheets:
            target = out_dir / f"{path.stem}.{_slug(ws.title)}.csv"
            with target.open("w", newline="", encoding="utf-8") as f:
                w = csv.writer(f)
                for row in ws.iter_rows(values_only=True):
                    w.writerow(["" if v is None else v for v in row])
            written.append(target)
    finally:
        wb.close()
    return written


def pptx_to_markdown(path: Path) -> str:
    import pptx

    deck = pptx.Presentation(str(path))
    lines: list[str] = []
    for n, slide in enumerate(deck.slides, 1):
        title = slide.shapes.title.text.strip() if slide.shapes.title is not None and slide.shapes.title.text else ""
        lines += [f"## Slide {n}" + (f": {title}" if title else ""), ""]
        for shape in slide.shapes:
            if shape == slide.shapes.title:
                continue
            if shape.has_text_frame:
                for para in shape.text_frame.paragraphs:
                    text = "".join(r.text for r in para.runs).strip()
                    if text:
                        lines.append("  " * para.level + "- " + text)
            elif getattr(shape, "has_table", False) and shape.has_table:
                lines += [""] + _md_table([[c.text for c in row.cells] for row in shape.table.rows])
        if slide.has_notes_slide:
            notes = slide.notes_slide.notes_text_frame.text.strip() if slide.notes_slide.notes_text_frame else ""
            if notes:
                lines += ["", "Speaker notes: " + " ".join(notes.split())]
        lines.append("")
    return "\n".join(lines).strip() + "\n"


def convert_office(path: Path) -> tuple[list[Path], str]:
    """The readable conversions written next to `path`, and a note when conversion failed."""
    ext = path.suffix.lower()
    try:
        if ext == ".docx":
            target = path.with_name(path.stem + ".md")
            target.write_text(docx_to_markdown(path), encoding="utf-8")
            return [target], ""
        if ext == ".xlsx":
            return xlsx_to_csvs(path, path.parent), ""
        if ext == ".pptx":
            target = path.with_name(path.stem + ".md")
            target.write_text(pptx_to_markdown(path), encoding="utf-8")
            return [target], ""
    except Exception as exc:  # noqa: BLE001 - any failure leaves the original attached, with a note
        return [], f"Couldn't convert {path.name} ({type(exc).__name__}: {exc}); the original is attached"
    return [], ""


# ------------------------------------------------------------------ staging
class UploadStore:
    def __init__(self, home: Path) -> None:
        self.root = Path(home) / "uploads"

    def _dir(self, upload_id: str) -> Path:
        if not re.fullmatch(r"up-[0-9a-f]{12}", upload_id):
            raise UploadError(404, f"unknown upload {upload_id}")
        d = self.root / upload_id
        if not (d / _META).exists():
            raise UploadError(404, f"unknown upload {upload_id}")
        return d

    def info(self, upload_id: str) -> UploadInfo:
        return UploadInfo.model_validate_json((self._dir(upload_id) / _META).read_text(encoding="utf-8"))

    def _save(self, d: Path, info: UploadInfo) -> UploadInfo:
        (d / _META).write_text(info.model_dump_json(), encoding="utf-8")
        return info

    def stage(self, name: str, data: bytes, annotates: str | None = None) -> UploadInfo:
        if len(data) > MAX_BYTES:
            raise UploadError(413, f"{name} is larger than 20 MB")
        if annotates:
            d = self._dir(annotates)
            info = self.info(annotates)
            if info.kind != AttachmentKind.IMAGE:
                raise UploadError(415, "only images can be annotated")
            if not data.startswith(b"\x89PNG"):
                raise UploadError(415, "an annotated image must be a PNG")
            annotated = f"{Path(info.name).stem}.annotated.png"
            (d / annotated).write_bytes(data)
            return self._save(d, info.model_copy(update={"annotated": annotated}))
        name = safe_name(name)
        if name == _META:
            name = "_" + name
        kind = kind_of(name, data)
        if kind is None:
            raise UploadError(415, f"Sutra can't read {name}: use an image, a PDF, a text file or a Word, Excel or "
                                   "PowerPoint file")
        upload_id = f"up-{uuid.uuid4().hex[:12]}"
        d = self.root / upload_id
        d.mkdir(parents=True)
        (d / name).write_bytes(data)
        converted, note = convert_office(d / name) if kind == AttachmentKind.OFFICE else ([], "")
        return self._save(d, UploadInfo(upload_id=upload_id, name=name, kind=kind, size=len(data),
                                        converted=[p.name for p in converted], note=note))

    def check(self, upload_ids: list[str]) -> list[UploadInfo]:
        if len(upload_ids) > MAX_FILES:
            raise UploadError(422, f"at most {MAX_FILES} files per message")
        return [self.info(u) for u in dict.fromkeys(upload_ids)]

    def take(self, upload_ids: list[str], workspace: Path, now: datetime | None = None) -> list[AttachedFile]:
        """Copy the uploads into `<workspace>/inputs/<stamp>/` and remove the staged copies."""
        infos = self.check(upload_ids)
        if not infos:
            return []
        stamp = (now or datetime.now()).strftime("%Y-%m-%d-%H%M%S")
        target, n = Path(workspace) / INPUTS_DIR / stamp, 1
        while target.exists():
            n += 1
            target = Path(workspace) / INPUTS_DIR / f"{stamp}-{n}"
        target.mkdir(parents=True)
        rel = f"{INPUTS_DIR}/{target.name}"
        files: list[AttachedFile] = []
        taken: set[str] = set()
        for info in infos:
            src = self.root / info.upload_id

            def place(file_name: str) -> str:
                stem, ext, k = Path(file_name).stem, Path(file_name).suffix, 1
                out = file_name
                while out.lower() in taken:
                    k += 1
                    out = f"{stem}-{k}{ext}"
                taken.add(out.lower())
                shutil.copy2(src / file_name, target / out)
                return f"{rel}/{out}"

            path = place(info.name)
            files.append(AttachedFile(path=path, name=info.name, kind=info.kind,
                                      converted=[place(c) for c in info.converted], note=info.note))
            if info.annotated:
                files.append(AttachedFile(path=place(info.annotated), name=info.annotated, kind=AttachmentKind.IMAGE,
                                          annotated_of=path))
        for info in infos:
            shutil.rmtree(self.root / info.upload_id, ignore_errors=True)
        return files

