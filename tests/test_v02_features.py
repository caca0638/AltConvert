"""Tests for AltConvert v0.2 features (pinned targets, quality, subfolder, trash, PDF merge)."""

import os

import pymupdf
import pytest
from PIL import Image
from PySide6.QtCore import QPoint
from PySide6.QtWidgets import QApplication, QPushButton

from altconvert import worker as worker_mod
from altconvert.config import AppConfig
from altconvert.engines.pillow_engine import PillowEngine
from altconvert.registry import create_default_registry, get_target_slices
from altconvert.ui.main_window import MainWindow
from altconvert.ui.radial_menu import RadialMenu, RadialSlice
from altconvert.worker import BatchResult, ConversionWorker


@pytest.fixture(scope="session")
def qapp():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    return QApplication.instance() or QApplication([])


def test_pinned_targets_order_and_merge_pdf_slice(tmp_path):
    p1 = tmp_path / "a.png"
    p2 = tmp_path / "b.jpg"
    reg = create_default_registry()

    slices = get_target_slices(
        [p1, p2],
        reg,
        pinned_targets=["tiff", "webp"],
    )
    exts = [s.ext for s in slices if s.action == "convert"]
    assert exts[:2] == ["tiff", "webp"]
    merge_slices = [s for s in slices if s.action == "merge_pdf"]
    assert len(merge_slices) == 1
    assert merge_slices[0].display_label == "PDF+"
    assert merge_slices[0].enabled is True


def test_pillow_quality_parameter_affects_jpg_size(tmp_path):
    src = tmp_path / "gradient.png"
    img = Image.new("RGB", (240, 240))
    for x in range(240):
        for y in range(240):
            img.putpixel((x, y), ((x * 3) % 256, (y * 5) % 256, (x + y) % 256))
    img.save(src)

    low_q = tmp_path / "low.jpg"
    high_q = tmp_path / "high.jpg"
    eng = PillowEngine()
    eng.convert(src, low_q, quality=60)
    eng.convert(src, high_q, quality=98)
    assert low_q.stat().st_size < high_q.stat().st_size


def test_worker_subfolder_and_trash_only_on_success(qapp, tmp_path, monkeypatch):
    good = tmp_path / "ok.png"
    Image.new("RGB", (20, 20), "red").save(good)
    bad = tmp_path / "bad.png"
    bad.write_bytes(b"corrupt")

    trashed: list[str] = []
    monkeypatch.setattr(worker_mod, "_move_to_trash", lambda p: trashed.append(str(p)))

    reg = create_default_registry()
    worker = ConversionWorker(
        files=[bad, good],
        target_ext="webp",
        registry=reg,
        output_to_subfolder=True,
        subfolder_name="Cikti",
        trash_original=True,
    )
    results: list[BatchResult] = []
    worker.finished_batch.connect(results.append)
    worker.run()

    assert len(results) == 1
    assert results[0].succeeded == [tmp_path / "Cikti" / "ok.webp"]
    assert (tmp_path / "Cikti" / "ok.webp").is_file()
    assert trashed == [str(good)]


def test_merge_files_to_pdf_combines_image_and_pdf(qapp, tmp_path):
    img_path = tmp_path / "pic.png"
    Image.new("RGB", (80, 60), "blue").save(img_path)

    pdf_path = tmp_path / "doc.pdf"
    d = pymupdf.open()
    d.new_page().insert_text((40, 40), "Page 1")
    d.save(pdf_path)
    d.close()

    reg = create_default_registry()
    worker = ConversionWorker(
        files=[img_path, pdf_path],
        target_ext="pdf",
        registry=reg,
        action="merge_pdf",
    )
    results: list[BatchResult] = []
    worker.finished_batch.connect(results.append)
    worker.run()

    assert len(results) == 1 and len(results[0].succeeded) == 1
    merged = results[0].succeeded[0]
    assert merged.name == "birlestirilmis.pdf"
    with pymupdf.open(merged) as out_doc:
        assert len(out_doc) == 2


def test_main_window_populates_merge_pdf_and_emits(qapp, tmp_path):
    p1 = tmp_path / "a.png"
    p2 = tmp_path / "b.png"
    Image.new("RGB", (10, 10), "red").save(p1)
    Image.new("RGB", (10, 10), "green").save(p2)

    win = MainWindow(AppConfig(), create_default_registry())
    win.set_files([p1, p2])
    buttons = win._targets_host.findChildren(QPushButton)
    labels = [b.text() for b in buttons]
    assert any("PDF+" in lbl for lbl in labels)

    emitted: list[tuple[list, RadialSlice]] = []
    win.conversion_requested.connect(lambda f, s: emitted.append((f, s)))
    buttons[0].click()
    assert len(emitted) == 1
    assert emitted[0][0] == [p1, p2]
    win.prepare_force_quit()
    win.close()


def test_radial_menu_renders_long_center_filename(qapp):
    menu = RadialMenu()
    slices = [RadialSlice(ext="pdf", enabled=True, engine_name="Word")]
    menu.show_at(
        QPoint(400, 400),
        slices,
        center_label="cok_uzun_mali_rapor_belgesi_2026_final.docx",
    )
    menu._anim_progress = 1.0
    menu.repaint()
    menu.hide_menu()
