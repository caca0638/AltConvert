"""Tests for AltConvert v0.3 features (MainWindow, themes, history, SVG/HEIF/MD, presets)."""

import os

import pymupdf
import pytest
from PIL import Image
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import QApplication

from altconvert.config import AppConfig, HistoryStore
from altconvert.engines.markdown_engine import MarkdownEngine
from altconvert.engines.pillow_engine import PillowEngine, _ensure_heif_registered
from altconvert.engines.pymupdf_engine import compress_pdf
from altconvert.registry import create_default_registry, get_preset_slices, get_target_slices
from altconvert.ui.main_window import MainWindow
from altconvert.worker import BatchResult, ConversionWorker


@pytest.fixture(scope="session")
def qapp():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    return QApplication.instance() or QApplication([])


def test_markdown_engine_conversions(tmp_path):
    md_file = tmp_path / "notes.md"
    md_file.write_text("# Baslik\n\nMerhaba **AltConvert**!\n\n- Madde 1\n", encoding="utf-8")

    eng = MarkdownEngine()
    assert eng.is_available() is True

    html_out = tmp_path / "notes.html"
    eng.convert(md_file, html_out)
    assert "<strong>AltConvert</strong>" in html_out.read_text(encoding="utf-8")

    pdf_out = tmp_path / "notes.pdf"
    eng.convert(md_file, pdf_out)
    assert pdf_out.is_file() and pdf_out.stat().st_size > 0
    with pymupdf.open(pdf_out) as doc:
        assert len(doc) >= 1

    txt_out = tmp_path / "notes.txt"
    eng.convert(md_file, txt_out)
    assert "AltConvert" in txt_out.read_text(encoding="utf-8")


def test_pillow_svg_and_avif_and_compress_image(qapp, tmp_path):
    svg = tmp_path / "icon.svg"
    svg.write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" width="120" height="120">'
        '<circle cx="60" cy="60" r="50" fill="#0ea5e9"/></svg>',
        encoding="utf-8",
    )
    eng = PillowEngine()
    png_out = tmp_path / "icon.png"
    eng.convert(svg, png_out)
    assert png_out.is_file() and png_out.stat().st_size > 0
    with Image.open(png_out) as im:
        assert im.width >= 120 and im.height >= 120

    # Test AVIF input via pillow-heif
    _ensure_heif_registered()
    avif_in = tmp_path / "pic.avif"
    Image.new("RGB", (64, 64), "purple").save(avif_in, format="AVIF")
    webp_out = tmp_path / "pic.webp"
    eng.convert(avif_in, webp_out)
    assert webp_out.is_file() and webp_out.stat().st_size > 0

    # Test compress_image
    big_jpg = tmp_path / "photo.jpg"
    Image.new("RGB", (200, 200), (40, 120, 200)).save(big_jpg, format="JPEG", quality=100)
    small_jpg = tmp_path / "photo_kucuk.jpg"
    eng.compress_image(big_jpg, small_jpg, quality=60)
    assert small_jpg.is_file() and small_jpg.stat().st_size <= big_jpg.stat().st_size


def test_compress_pdf_and_worker_custom_dir_and_progress(qapp, tmp_path):
    pdf_path = tmp_path / "raw.pdf"
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((50, 50), "Compression Test " * 20)
    doc.save(pdf_path, deflate=False)
    doc.close()

    comp_out = tmp_path / "raw_kucuk.pdf"
    compress_pdf(pdf_path, comp_out)
    assert comp_out.is_file() and comp_out.stat().st_size > 0

    custom_dir = tmp_path / "Exported"
    reg = create_default_registry()
    worker = ConversionWorker(
        files=[pdf_path],
        target_ext="pdf",
        registry=reg,
        output_mode="custom",
        custom_output_dir=str(custom_dir),
        action="compress_pdf",
    )
    progress_events: list[tuple[int, int, str, int]] = []
    results: list[BatchResult] = []
    worker.progress_changed.connect(
        lambda done, total, name, pct: progress_events.append((done, total, name, pct))
    )
    worker.finished_batch.connect(results.append)
    worker.run()

    assert len(progress_events) >= 2
    assert len(results) == 1
    assert results[0].succeeded == [custom_dir / "raw_kucuk.pdf"]
    assert results[0].pairs == [(pdf_path, custom_dir / "raw_kucuk.pdf")]


def test_presets_detected_for_pdf_and_image(tmp_path):
    reg = create_default_registry()
    pdf = tmp_path / "a.pdf"
    pdf_presets = get_preset_slices([pdf], reg)
    assert any(s.action == "compress_pdf" for s in pdf_presets)

    img = tmp_path / "a.png"
    img_slices = get_target_slices([img], reg)
    assert any(s.action == "compress_image" for s in img_slices)


def test_history_store_roundtrip(tmp_path):
    hist_path = tmp_path / "history.json"
    src = tmp_path / "a.txt"
    dst = tmp_path / "a.pdf"
    src.write_text("hello", encoding="utf-8")
    dst.write_bytes(b"%PDF-1.4")

    HistoryStore.append(src, dst, ok=True, path=hist_path)
    HistoryStore.append(src, None, ok=False, message="Hata", path=hist_path)

    loaded = HistoryStore.load(path=hist_path)
    assert len(loaded) == 2
    assert loaded[0].ok is False and loaded[0].message == "Hata"
    assert loaded[1].ok is True and loaded[1].dst == str(dst)

    HistoryStore.clear(path=hist_path)
    assert HistoryStore.load(path=hist_path) == []


def test_main_window_close_policy_and_settings_and_conversion(qapp, tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "appdata"))
    cfg = AppConfig()
    reg = create_default_registry()
    win = MainWindow(cfg, reg)

    src = tmp_path / "sample.md"
    src.write_text("# Merhaba", encoding="utf-8")
    win.set_files([src])

    emitted: list[object] = []
    win.conversion_requested.connect(lambda files, sl: emitted.append((files, sl)))

    # Close event with minimize_to_tray_on_close=True ignores close and emits minimized_to_tray
    minimized: list[bool] = []
    win.minimized_to_tray.connect(lambda: minimized.append(True))
    win.show()
    ev = QCloseEvent()
    win.closeEvent(ev)
    assert ev.isAccepted() is False
    assert minimized == [True]

    # Switch to settings, flip theme to light and save
    win.switch_tab(MainWindow.TAB_SETTINGS)
    idx_light = win._theme_combo.findData("light")
    assert idx_light >= 0
    win._theme_combo.setCurrentIndex(idx_light)
    win._minimize_tray_check.setChecked(False)
    win._save_settings()
    assert cfg.theme == "light"
    assert cfg.minimize_to_tray_on_close is False

    # Close event now quits directly
    quits: list[bool] = []
    win.quit_requested.connect(lambda: quits.append(True))
    ev2 = QCloseEvent()
    win.closeEvent(ev2)
    assert ev2.isAccepted() is True
    assert quits == [True]
    win.deleteLater()


def test_pdf_to_docx_and_cancellation(qapp, tmp_path):
    import threading

    import docx

    from altconvert.engines import ConversionError
    from altconvert.engines.pymupdf_engine import pdf_to_docx

    pdf_path = tmp_path / "sample.pdf"
    doc = pymupdf.open()
    p1 = doc.new_page()
    p1.insert_text((72, 72), "AltConvert PDF to Word Test")
    p2 = doc.new_page()
    p2.insert_text((72, 72), "Second Page Content")
    doc.save(pdf_path)
    doc.close()

    # Verify docx target is advertised for PDF files
    reg = create_default_registry()
    slices = get_target_slices([pdf_path], reg)
    assert any(s.ext == "docx" and s.enabled for s in slices)

    # Real PDF -> DOCX conversion via worker
    worker = ConversionWorker(
        files=[pdf_path],
        target_ext="docx",
        registry=reg,
    )
    progress: list[int] = []
    results: list[BatchResult] = []
    worker.progress_changed.connect(lambda _d, _t, _n, pct: progress.append(pct))
    worker.finished_batch.connect(results.append)
    worker.run()

    assert len(results) == 1
    assert results[0].failed == []
    out_docx = results[0].succeeded[0]
    assert out_docx == tmp_path / "sample.docx" and out_docx.is_file()
    assert 100 in progress

    parsed = docx.Document(str(out_docx))
    full_text = "\n".join(p.text for p in parsed.paragraphs)
    assert "AltConvert PDF to Word Test" in full_text
    assert "Second Page Content" in full_text

    # Pre-cancelled run leaves no partial docx
    cancel_ev = threading.Event()
    cancel_ev.set()
    cancelled_out = tmp_path / "cancelled.docx"
    with pytest.raises(ConversionError, match="iptal"):
        pdf_to_docx(pdf_path, cancelled_out, cancel_event=cancel_ev)
    assert not cancelled_out.exists()
