"""Tests for OCR Studio tab, Screen Capture OCR, radial OCR presets, and PDF->DOCX fix."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from unittest.mock import patch

import pymupdf
from PIL import Image, ImageDraw
from PySide6.QtCore import QEventLoop, QPoint, QRect, Qt, QTimer
from PySide6.QtGui import QImage, QKeyEvent, QMouseEvent, QPixmap
from PySide6.QtWidgets import QApplication

from altconvert.config import AppConfig
from altconvert.engines.ocr_engine import OcrEngine, OcrWord, run_windows_ocr_batch
from altconvert.engines.pymupdf_engine import pdf_to_docx
from altconvert.hotkey import VK_O, VK_T, GlobalAltWatcher
from altconvert.registry import create_default_registry, get_target_slices
from altconvert.ui.main_window import MainWindow
from altconvert.ui.ocr_tab import OcrStudioWidget
from altconvert.ui.screen_ocr import ScreenCaptureOverlay
from altconvert.worker import BatchResult, ConversionWorker


def test_pdf_to_docx_progress_exceeds_90_and_fallback_works(tmp_path: Path) -> None:
    pdf_path = tmp_path / "doc.pdf"
    doc = pymupdf.open()
    p1 = doc.new_page()
    p1.insert_text((72, 72), "Birinci sayfa metni")
    p2 = doc.new_page()
    p2.insert_text((72, 72), "Ikinci sayfa metni")
    doc.save(pdf_path)
    doc.close()

    pcts: list[int] = []
    out_docx = tmp_path / "doc.docx"
    pdf_to_docx(pdf_path, out_docx, progress_callback=pcts.append)
    assert out_docx.is_file()
    assert 100 in pcts
    assert any(90 < p < 100 for p in pcts)

    # Simulate pdf2docx failing to finalize any page -> fallback builder produces valid DOCX
    fb_docx = tmp_path / "fallback.docx"
    fb_pcts: list[int] = []
    with patch("pdf2docx.Converter.parse_document", return_value=None):
        with patch("pdf2docx.page.Page.Page.parse", side_effect=RuntimeError("mock parse bug")):
            pdf_to_docx(pdf_path, fb_docx, progress_callback=fb_pcts.append)
    assert fb_docx.is_file() and fb_docx.stat().st_size > 0
    assert 100 in fb_pcts


def test_windows_ocr_preserves_newlines_and_preprocess(tmp_path: Path) -> None:
    img = tmp_path / "small.png"
    Image.new("RGB", (200, 100), color=(255, 255, 255)).save(img)

    fake_payload = json.dumps(
        [
            {
                "path": str(img),
                "text": "Satir1 Satir2",
                "success": True,
                "lines": [
                    {"text": "Satir 1 Turkce", "words": []},
                    {"text": "Satir 2 Devam", "words": []},
                ],
            }
        ]
    )
    fake_proc = subprocess.CompletedProcess(args=[], returncode=0, stdout=fake_payload, stderr="")
    with patch("altconvert.engines.ocr_engine.subprocess.run", return_value=fake_proc):
        results = run_windows_ocr_batch([img], language="tr")
    assert len(results) == 1
    assert results[0].text == "Satir 1 Turkce\nSatir 2 Devam"

    eng = OcrEngine(language="tr", enhance_contrast=True)
    norm_path, orig_w, orig_h, scale = eng._normalize_image(img, tmp_path)
    assert norm_path.is_file()
    assert (orig_w, orig_h) == (200, 100)
    assert scale >= 2.0
    assert "avif" in eng.IMAGE_INPUTS and "jfif" in eng.IMAGE_INPUTS


def test_radial_ocr_presets_and_worker_clipboard_and_spdf(qapp, tmp_path: Path) -> None:
    photo = tmp_path / "note.png"
    im = Image.new("RGB", (320, 120), color=(255, 255, 255))
    ImageDraw.Draw(im).text((20, 40), "ALTCONVERT OCR", fill=(0, 0, 0))
    im.save(photo)

    reg = create_default_registry()
    ocr = reg.get_engine("ocr")
    assert isinstance(ocr, OcrEngine)

    with patch.object(ocr, "is_available", return_value=True):
        slices = get_target_slices([photo], reg)
        actions = {s.action for s in slices}
        assert "extract_text_clipboard" in actions
        assert "searchable_pdf" in actions
        assert "compress_image" in actions

    with patch.object(
        ocr,
        "_recognize_words",
        return_value=[OcrWord("Merhaba", 10, 10, 80, 20), OcrWord("Dunya", 100, 10, 60, 20)],
    ):
        worker_clip = ConversionWorker(
            files=[photo],
            target_ext="txt",
            registry=reg,
            action="extract_text_clipboard",
        )
        res_clip: list[BatchResult] = []
        loop1 = QEventLoop()
        worker_clip.finished_batch.connect(lambda r: (res_clip.append(r), loop1.quit()))
        worker_clip.start()
        QTimer.singleShot(4000, loop1.quit)
        loop1.exec()
        worker_clip.wait(2000)

        assert res_clip and res_clip[0].action == "extract_text_clipboard"
        assert "Merhaba Dunya" in res_clip[0].extracted_text

        worker_pdf = ConversionWorker(
            files=[photo],
            target_ext="pdf",
            registry=reg,
            action="searchable_pdf",
        )
        res_pdf: list[BatchResult] = []
        loop2 = QEventLoop()
        worker_pdf.finished_batch.connect(lambda r: (res_pdf.append(r), loop2.quit()))
        worker_pdf.start()
        QTimer.singleShot(4000, loop2.quit)
        loop2.exec()
        worker_pdf.wait(2000)

        assert res_pdf and (tmp_path / "note_ocr.pdf").is_file()


def test_screen_capture_overlay_and_ocr_studio_clipboard(qapp, tmp_path: Path) -> None:
    backdrop = QPixmap(300, 200)
    backdrop.fill(Qt.GlobalColor.darkBlue)

    overlay = ScreenCaptureOverlay(backdrop=backdrop, virtual_rect=QRect(0, 0, 300, 200))
    captured: list[Image.Image] = []
    overlay.region_captured.connect(captured.append)

    overlay.mousePressEvent(
        QMouseEvent(
            QMouseEvent.Type.MouseButtonPress,
            QPoint(20, 20),
            Qt.MouseButton.LeftButton,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )
    )
    overlay.mouseMoveEvent(
        QMouseEvent(
            QMouseEvent.Type.MouseMove,
            QPoint(120, 90),
            Qt.MouseButton.NoButton,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )
    )
    overlay.mouseReleaseEvent(
        QMouseEvent(
            QMouseEvent.Type.MouseButtonRelease,
            QPoint(120, 90),
            Qt.MouseButton.LeftButton,
            Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.NoModifier,
        )
    )
    assert len(captured) == 1
    assert captured[0].size[0] >= 90 and captured[0].size[1] >= 60

    cancelled: list[bool] = []
    ov2 = ScreenCaptureOverlay(backdrop=backdrop, virtual_rect=QRect(0, 0, 300, 200))
    ov2.capture_cancelled.connect(lambda: cancelled.append(True))
    esc_ev = QKeyEvent(
        QKeyEvent.Type.KeyPress,
        Qt.Key.Key_Escape,
        Qt.KeyboardModifier.NoModifier,
    )
    ov2.keyPressEvent(esc_ev)
    assert cancelled == [True]

    # Test OcrStudioWidget + MainWindow TAB_OCR + hotkey matching
    cfg = AppConfig()
    reg = create_default_registry()
    studio = OcrStudioWidget(cfg, reg)
    try:
        cb = QApplication.clipboard()
        qimg = QImage(80, 40, QImage.Format.Format_RGBA8888)
        qimg.fill(Qt.GlobalColor.white)
        cb.setImage(qimg)
        with patch.object(studio, "run_ocr"):
            studio.paste_from_clipboard()
            assert studio._current_pil is not None
        studio.display_result("Deneme Satir", label="Test")
        studio._copy_text_to_clipboard()
        assert cb.text() == "Deneme Satir"
    finally:
        studio.shutdown()
        studio.close()

    win = MainWindow(cfg, reg)
    try:
        win.switch_tab(MainWindow.TAB_SETTINGS)
        idx = win._screen_ocr_combo.findData("Ctrl+Alt+O")
        win._screen_ocr_combo.setCurrentIndex(idx)
        with patch("altconvert.ui.main_window.is_context_menu_installed", return_value=False):
            win._save_settings()
        assert cfg.screen_ocr_hotkey == "Ctrl+Alt+O"
    finally:
        win.prepare_force_quit()
        win.close()

    watcher = GlobalAltWatcher(screen_ocr_hotkey="Alt+Shift+T")
    with patch("altconvert.hotkey.ctypes.windll.user32.GetAsyncKeyState") as mock_aks:
        # Control=0, Shift=0x8000, Menu=0x8000
        mock_aks.side_effect = lambda vk: 0x8000 if vk in (0x10, 0x12) else 0
        assert watcher._matches_screen_ocr_hotkey(VK_T) is True
        watcher.set_screen_ocr_hotkey("Ctrl+Alt+O")
        watcher._last_screen_trigger = 0.0
        mock_aks.side_effect = lambda vk: 0x8000 if vk in (0x11, 0x12) else 0
        assert watcher._matches_screen_ocr_hotkey(VK_O) is True
