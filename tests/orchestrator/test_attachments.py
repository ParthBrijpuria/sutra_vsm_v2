"""Attachments (docs/attachments.md): Office conversion, staging and copying into inputs/, and the sandbox rule."""

from __future__ import annotations

import csv
import io
from datetime import datetime

import pytest

from sutra.core.documents import AttachmentKind
from sutra.orchestrator.attachments import UploadError, UploadStore, convert_office
from sutra.workspace.sandbox import check_command, check_tool_call

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32


def _docx(path):
    import docx

    d = docx.Document()
    d.add_heading("Brief", level=1)
    d.add_paragraph("Make it blue.")
    d.add_paragraph("First point", style="List Bullet")
    t = d.add_table(rows=2, cols=2)
    t.cell(0, 0).text, t.cell(0, 1).text, t.cell(1, 0).text, t.cell(1, 1).text = "Page", "Owner", "Home", "Ann"
    d.save(path)


def _xlsx(path):
    import openpyxl

    wb = openpyxl.Workbook()
    wb.active.title = "Prices"
    wb.active.append(["item", "price"])
    wb.active.append(["tea", 2.5])
    wb.create_sheet("Staff list").append(["name"])
    wb.save(path)


def _pptx(path):
    import pptx

    deck = pptx.Presentation()
    slide = deck.slides.add_slide(deck.slide_layouts[1])
    slide.shapes.title.text = "Plan"
    slide.placeholders[1].text = "Ship by Friday"
    slide.notes_slide.notes_text_frame.text = "Say it slowly"
    deck.save(path)


def test_docx_becomes_markdown(tmp_path):
    src = tmp_path / "brief.docx"
    _docx(src)
    [md], note = convert_office(src)
    text = md.read_text(encoding="utf-8")
    assert note == "" and md.name == "brief.md"
    assert "# Brief" in text and "Make it blue." in text and "- First point" in text
    assert "| Page | Owner |" in text and "| Home | Ann |" in text


def test_xlsx_becomes_one_csv_per_sheet(tmp_path):
    src = tmp_path / "menu.xlsx"
    _xlsx(src)
    files, note = convert_office(src)
    assert note == "" and [f.name for f in files] == ["menu.Prices.csv", "menu.Staff-list.csv"]
    assert list(csv.reader(io.StringIO(files[0].read_text(encoding="utf-8")))) == [["item", "price"], ["tea", "2.5"]]


def test_pptx_becomes_markdown_per_slide_with_notes(tmp_path):
    src = tmp_path / "deck.pptx"
    _pptx(src)
    [md], _ = convert_office(src)
    text = md.read_text(encoding="utf-8")
    assert "## Slide 1: Plan" in text and "- Ship by Friday" in text and "Speaker notes: Say it slowly" in text


def test_a_broken_office_file_stays_attached_with_a_note(tmp_path):
    store = UploadStore(tmp_path / "home")
    info = store.stage("broken.docx", b"not a zip")
    assert info.kind == AttachmentKind.OFFICE and info.converted == [] and "Couldn't convert broken.docx" in info.note


def test_stage_checks_type_and_size_then_take_copies_into_inputs(tmp_path):
    store = UploadStore(tmp_path / "home")
    with pytest.raises(UploadError) as err:
        store.stage("tool.exe", b"MZ\x00\x00")
    assert err.value.status == 415
    with pytest.raises(UploadError) as err:
        store.stage("big.txt", b"a" * (20 * 1024 * 1024 + 1))
    assert err.value.status == 413
    src = tmp_path / "sheet.xlsx"
    _xlsx(src)
    sheet = store.stage("sheet.xlsx", src.read_bytes())
    shot = store.stage("C:\\Users\\me\\shot.png", PNG)
    assert shot.name == "shot.png" and shot.kind == AttachmentKind.IMAGE
    annotated = store.stage("x.png", PNG, annotates=shot.upload_id)
    assert annotated.upload_id == shot.upload_id and annotated.annotated == "shot.annotated.png"
    note = store.stage("notes.md", "# héllo".encode())
    assert note.kind == AttachmentKind.TEXT

    ws = tmp_path / "ws"
    files = store.take([shot.upload_id, sheet.upload_id, note.upload_id], ws, now=datetime(2026, 12, 18, 10, 15))
    base = "inputs/2026-12-18-101500"
    assert [(f.path, f.annotated_of) for f in files] == [
        (f"{base}/shot.png", None), (f"{base}/shot.annotated.png", f"{base}/shot.png"),
        (f"{base}/sheet.xlsx", None), (f"{base}/notes.md", None)]
    assert files[2].converted == [f"{base}/sheet.Prices.csv", f"{base}/sheet.Staff-list.csv"]
    assert all((ws / f.path).is_file() for f in files)
    with pytest.raises(UploadError):  # the staged copies are gone once sent
        store.info(shot.upload_id)
    with pytest.raises(UploadError) as err:
        store.check(["up-000000000000"] * 11)
    assert err.value.status == 422


def test_inputs_are_readable_by_every_unit_and_writable_by_none(tmp_path):
    root = str(tmp_path / "ws")
    unit = str(tmp_path / "ws" / "units" / "root")
    pic = str(tmp_path / "ws" / "inputs" / "2026-12-18-101500" / "mockup.png")
    assert check_tool_call("Read", {"file_path": pic}, root, write_roots=[unit]) is None
    assert check_command(f'cat "{pic}"', root, cwd=unit, write_roots=[unit]) is None
    for name, args in (("Write", {"file_path": pic, "content": "x"}), ("Edit", {"file_path": pic})):
        assert "inputs/" in check_tool_call(name, args, root, write_roots=[unit])
    # not even a unit whose write roots cover the whole workspace
    assert "inputs/" in check_tool_call("Write", {"file_path": pic, "content": "x"}, root)
    assert "inputs/" in check_command(f'rm "{pic}"', root, cwd=unit, write_roots=[root])
