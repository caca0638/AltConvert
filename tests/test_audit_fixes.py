"""Comprehensive regression tests verifying all fixes from the full AltConvert audit."""

from __future__ import annotations

import json
import subprocess
import sys
import threading
import time
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pymupdf
import pytest
from PIL import Image
from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtWidgets import QApplication, QScrollArea

from altconvert.cli import run_cli
from altconvert.config import AppConfig, HistoryStore, _sanitize_subfolder_name
from altconvert.engines import ConversionError
from altconvert.engines._proc import run_cancellable_process, safe_temp_dir
from altconvert.engines.markdown_engine import MarkdownEngine
from altconvert.engines.ocr_engine import OcrEngine, OcrWord
from altconvert.engines.ocr_postprocess import clean_ocr_text
from altconvert.engines.ocr_providers import pick_best_ollama_text_model
from altconvert.engines.pandas_engine import PandasEngine
from altconvert.engines.pillow_engine import IMAGE_INPUTS, PillowEngine
from altconvert.engines.pymupdf_engine import PyMuPDFEngine, epub_to_pdf
from altconvert.engines.web_audio_engine import WebAudioEngine
from altconvert.engines.web_pdf_engine import parse_url_inputs
from altconvert.hotkey import VK_CONTROL, VK_LMENU, VK_MENU, VK_O, VK_RMENU, GlobalAltWatcher
from altconvert.ipc import SingleInstanceServer, send_files_to_running_instance
from altconvert.registry import CONVERSION_RULES, create_default_registry
from altconvert.ui.main_window import MainWindow
from altconvert.ui.ocr_tab import OcrStudioWidget
from altconvert.ui.preview import PreviewPanel
from altconvert.ui.queue_table import ConversionQueueTable
from altconvert.ui.screen_ocr import ScreenCaptureOverlay
from altconvert.worker import ConversionWorker


def test_proc_runner_drains_large_output_and_cancels_cleanly() -> None:
    # > 32 KB on both stdout & stderr would deadlock Windows 4 KB pipes without concurrent drain
    res = run_cancellable_process(
        [
            sys.executable,
            "-c",
            "import sys; sys.stdout.write('A'*32768); sys.stderr.write('B'*32768)",
        ],
        timeout=15.0,
    )
    assert res.returncode == 0
    assert not res.cancelled and not res.timed_out
    assert len(res.stdout) == 32768
    assert len(res.stderr) == 32768

    cancel = threading.Event()
    t0 = time.monotonic()

    def _trigger() -> None:
        time.sleep(0.25)
        cancel.set()

    threading.Thread(target=_trigger, daemon=True).start()
    c_res = run_cancellable_process(
        [sys.executable, "-c", "import time; time.sleep(20)"],
        timeout=15.0,
        cancel_event=cancel,
    )
    elapsed = time.monotonic() - t0
    assert c_res.cancelled is True
    assert elapsed < 5.0

    with safe_temp_dir(prefix="altconvert_test_safe_") as td:
        assert td.is_dir()
    assert not td.exists()


def test_config_sanitization_sync_atomic_history_and_lazy_cv2(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert _sanitize_subfolder_name('bad:name*?"<>|/') == "badname"

    cfg_path = tmp_path / "settings.json"
    cfg_path.write_text(
        json.dumps({"output_mode": "same", "output_to_subfolder": True}),
        encoding="utf-8",
    )
    monkeypatch.setattr("altconvert.config.get_settings_path", lambda: cfg_path)
    loaded = AppConfig.load()
    assert loaded.output_mode == "same"
    assert loaded.output_to_subfolder is False

    # HistoryStore.append_many preserves pre-captured source sizes even after source is deleted
    hist_path = tmp_path / "history.json"
    dst = tmp_path / "out.pdf"
    dst.write_bytes(b"%PDF-1.7\n1234567890")
    HistoryStore.append_many(
        [(tmp_path / "deleted_src.png", dst, True, "", 4096)],
        path=hist_path,
    )
    entries = HistoryStore.load(path=hist_path)
    assert len(entries) == 1
    assert entries[0].src_size == 4096
    assert entries[0].dst_size == dst.stat().st_size

    # Verify importing altconvert.config does NOT import cv2 (keeps CLI/IPC startup fast)
    probe = subprocess.run(
        [
            sys.executable,
            "-c",
            "import sys, altconvert.config; print('cv2' in sys.modules)",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    assert probe.stdout.strip() == "False"


def test_ocr_postprocess_arrows_and_text_model_selection() -> None:
    cleaned = clean_ocr_text(r"$A \rightarrow B \leftarrow C$ ve $\left(x + y\right)$")
    assert "→" in cleaned
    assert "←" in cleaned
    assert "arrow" not in cleaned.lower()
    assert "(x + y)" in cleaned

    # Vision-only OCR models must not be picked as text cleanup fallback
    assert pick_best_ollama_text_model(["glm-ocr:latest", "deepseek-ocr:latest"]) is None
    assert pick_best_ollama_text_model(["glm-ocr:latest", "qwen2.5:3b"]) == "qwen2.5:3b"


def test_ocr_engine_isolation_cache_reset_and_searchable_pdf_color(tmp_path: Path) -> None:
    reg = create_default_registry()
    ocr_eng = reg.get_engine("ocr")
    assert isinstance(ocr_eng, OcrEngine)

    # Refresh clears _availability_cache
    OcrEngine._availability_cache = False
    with patch.object(OcrEngine, "_check_winrt_ocr", return_value=True):
        reg.refresh()
        assert reg.is_available("ocr") is True

    # with_config isolates settings without mutating shared singleton
    ocr_eng.language = "auto"
    ocr_eng.provider = "auto"
    cloned = ocr_eng.with_config(language="en", provider="winrt", region_crop=True)
    assert cloned.language == "en"
    assert cloned.provider == "winrt"
    assert cloned._active_region_crop is True
    assert ocr_eng.language == "auto"
    assert ocr_eng.provider == "auto"
    assert ocr_eng._active_region_crop is False

    # Image -> Searchable PDF embeds original color image and caps huge dimensions to <= 842pt
    big_color = tmp_path / "color_big.png"
    Image.new("RGB", (2400, 1200), (20, 140, 220)).save(big_color)
    out_pdf = tmp_path / "color_big.pdf"

    eng = OcrEngine(provider="winrt")
    eng._recognize_words = lambda _p: [  # type: ignore[method-assign]
        OcrWord(text="Merhaba", x=100, y=100, width=160, height=40)
    ]
    eng.convert(big_color, out_pdf)
    with pymupdf.open(out_pdf) as doc:
        assert max(doc[0].rect.width, doc[0].rect.height) <= 843.0
        assert "Merhaba" in doc[0].get_text()
        pix = doc[0].get_pixmap(dpi=36)
        # Verify blue channel stays strong (color preserved, not B&W preprocessed)
        arr = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n)
        assert float(arr[:, :, 2].mean()) > float(arr[:, :, 0].mean()) + 80.0


def test_web_url_commas_and_direct_mp3_rejects_html(tmp_path: Path) -> None:
    maps_url = "https://www.google.com/maps/@41.0082,28.9784,15z"
    parsed = parse_url_inputs(f"{maps_url}\nhttps://example.com/a, https://example.com/b")
    assert parsed == [maps_url, "https://example.com/a", "https://example.com/b"]

    class _HtmlHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            return

        def do_GET(self) -> None:
            body = b"<!DOCTYPE html><html><body>Not an MP3</body></html>"
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), _HtmlHandler)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        dst = tmp_path / "fake.mp3"
        with pytest.raises(ConversionError):
            WebAudioEngine()._download_direct_mp3(f"http://127.0.0.1:{port}/track.mp3", dst)
        assert not dst.exists()
    finally:
        srv.shutdown()
        srv.server_close()


def test_cli_overwrite_same_file_does_not_delete_source_on_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pdf = tmp_path / "important.pdf"
    doc = pymupdf.open()
    doc.new_page()
    doc.save(str(pdf))
    doc.close()
    orig_bytes = pdf.read_bytes()

    def _boom(self, src: Path, dst: Path) -> None:
        raise ConversionError("Simulated failure")

    monkeypatch.setattr(OcrEngine, "convert", _boom)
    monkeypatch.setattr(OcrEngine, "is_available", lambda self: True)
    rc = run_cli(["convert", str(pdf), "--target", "pdf", "--overwrite"])
    assert rc == 1
    assert pdf.is_file()
    assert pdf.read_bytes() == orig_bytes


def test_scanned_pdf_to_txt_without_ocr_fails_cleanly_and_merge_emits_status(
    tmp_path: Path,
) -> None:
    _ = QApplication.instance() or QApplication([])
    scanned = tmp_path / "scanned_only.pdf"
    doc = pymupdf.open()
    for _ in range(2):
        page = doc.new_page()
        page.draw_rect(pymupdf.Rect(20, 20, 120, 80), color=(0, 0, 0), fill=(0.9, 0.9, 0.9))
    doc.save(str(scanned))
    doc.close()

    reg = create_default_registry()
    with patch.object(OcrEngine, "is_available", return_value=False):
        worker = ConversionWorker(files=[scanned], target_ext="txt", registry=reg)
        done = []
        loop = QEventLoop()
        worker.finished_batch.connect(lambda res: (done.append(res), loop.quit()))
        QTimer.singleShot(8000, loop.quit)
        worker.start()
        loop.exec()
        worker.wait(2000)
        assert len(done) == 1
        assert len(done[0].succeeded) == 0
        assert len(done[0].failed) == 1
        assert not (tmp_path / "scanned_only.txt").exists()

    # merge_pdf emits item_status_changed for all merged files
    p1 = tmp_path / "m1.png"
    p2 = tmp_path / "m2.png"
    Image.new("RGB", (40, 40), "red").save(p1)
    Image.new("RGB", (40, 40), "blue").save(p2)
    m_worker = ConversionWorker(
        files=[p1, p2], target_ext="pdf", registry=reg, action="merge_pdf"
    )
    statuses: list[tuple[str, str]] = []
    m_loop = QEventLoop()
    m_worker.item_status_changed.connect(lambda path, st, _pct: statuses.append((path, st)))
    m_worker.finished_batch.connect(lambda _res: m_loop.quit())
    QTimer.singleShot(8000, m_loop.quit)
    m_worker.start()
    m_loop.exec()
    m_worker.wait(2000)
    assert (str(p1), "Tamamlandı") in statuses
    assert (str(p2), "Tamamlandı") in statuses


def test_pandas_pillow_markdown_and_epub_edge_cases(tmp_path: Path) -> None:
    # 1. Pandas: single JSON object + wrapped list + tz-aware datetime -> XLSX
    single_json = tmp_path / "single.json"
    single_json.write_text('{"id": 1, "ts": "2026-01-01T10:00:00Z"}', encoding="utf-8")
    xlsx_out = tmp_path / "single.xlsx"
    PandasEngine().convert(single_json, xlsx_out)
    assert xlsx_out.is_file() and xlsx_out.stat().st_size > 0

    wrapped_json = tmp_path / "wrapped.json"
    wrapped_json.write_text('{"items": [{"a": 1}, {"a": 2}]}', encoding="utf-8")
    csv_out = tmp_path / "wrapped.csv"
    PandasEngine().convert(wrapped_json, csv_out)
    assert "a" in csv_out.read_text(encoding="utf-8-sig")

    # 2. Pillow: 16-bit grayscale image preserves mid-gray (not clipped to 255 white) + jfif rule
    assert "jfif" in IMAGE_INPUTS
    assert "jfif" in CONVERSION_RULES
    img16_path = tmp_path / "gray16.png"
    arr16 = np.full((32, 32), 16384, dtype=np.uint16)  # ~64 in 8-bit
    Image.fromarray(arr16).save(img16_path)
    jpg_out = tmp_path / "gray16.jpg"
    PillowEngine().convert(img16_path, jpg_out)
    with Image.open(jpg_out) as converted:
        mean_val = float(np.array(converted).mean())
        assert 40.0 < mean_val < 95.0

    # 3. Markdown -> TXT strips markdown formatting
    md = tmp_path / "sample.md"
    md.write_text("# Baslik\n\nMerhaba **AltConvert**!", encoding="utf-8")
    txt = tmp_path / "sample.txt"
    MarkdownEngine().convert(md, txt)
    txt_content = txt.read_text(encoding="utf-8")
    assert "AltConvert" in txt_content
    assert "**" not in txt_content

    # 4. EPUB with skipped TOC heading levels (level 2 -> level 5) still writes valid TOC
    epub_path = tmp_path / "weird_toc.epub"
    with zipfile.ZipFile(epub_path, "w") as zf:
        zf.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        zf.writestr(
            "META-INF/container.xml",
            '<?xml version="1.0"?><container version="1.0" '
            'xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles>'
            '<rootfile full-path="OEBPS/content.opf" '
            'media-type="application/oebps-package+xml"/></rootfiles></container>',
        )
        zf.writestr(
            "OEBPS/content.opf",
            '<?xml version="1.0" encoding="utf-8"?><package xmlns="http://www.idpf.org/2007/opf" '
            'version="2.0" unique-identifier="id"><metadata '
            'xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>TOC Test</dc:title></metadata>'
            '<manifest><item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>'
            '<item id="c1" href="c1.xhtml" media-type="application/xhtml+xml"/></manifest>'
            '<spine toc="ncx"><itemref idref="c1"/></spine></package>',
        )
        zf.writestr(
            "OEBPS/toc.ncx",
            '<?xml version="1.0" encoding="utf-8"?><ncx xmlns="http://www.daisy.org/z3986/2005/ncx/"'
            ' version="2005-1"><navMap><navPoint id="n1" playOrder="1"><navLabel><text>Giris'
            '</text></navLabel><content src="c1.xhtml"/></navPoint></navMap></ncx>',
        )
        zf.writestr(
            "OEBPS/c1.xhtml",
            '<?xml version="1.0" encoding="utf-8"?><html xmlns="http://www.w3.org/1999/xhtml">'
            "<body><p>Icerik</p></body></html>",
        )
    epub_pdf = tmp_path / "weird_toc.pdf"
    epub_to_pdf(epub_path, epub_pdf)
    with pymupdf.open(epub_pdf) as d:
        assert len(d) >= 1
        assert [t[1] for t in d.get_toc()] == ["Giris"]
    assert ("epub", "pdf") in PyMuPDFEngine().supported_conversions()


def test_hotkey_altgr_does_not_trigger_ctrl_alt_o() -> None:
    watcher = GlobalAltWatcher(screen_ocr_hotkey="Ctrl+Alt+O")

    class _FakeUser32:
        def __init__(self, pressed: set[int]) -> None:
            self.pressed = pressed

        def GetAsyncKeyState(self, vk: int) -> int:
            return 0x8000 if vk in self.pressed else 0

    # AltGr synthesizes VK_CONTROL + VK_MENU + VK_RMENU (with VK_LMENU up) -> must NOT match
    altgr_fake = _FakeUser32({VK_CONTROL, VK_MENU, VK_RMENU})
    with patch("altconvert.hotkey.ctypes.windll.user32", altgr_fake):
        assert watcher._matches_screen_ocr_hotkey(VK_O) is False

    # Genuine LeftCtrl + LeftAlt + O -> MUST match
    real_fake = _FakeUser32({VK_CONTROL, VK_MENU, VK_LMENU})
    with patch("altconvert.hotkey.ctypes.windll.user32", real_fake):
        assert watcher._matches_screen_ocr_hotkey(VK_O) is True


def test_ipc_large_payload_framing_and_ack(tmp_path: Path) -> None:
    _ = QApplication.instance() or QApplication([])
    srv_name = f"AltConvert_AuditIPC_{int(time.time() * 1000)}"
    server = SingleInstanceServer()
    assert server.start(srv_name)
    received: list[list[Path]] = []
    server.files_received.connect(lambda fl: received.append(fl))
    try:
        many_files = [tmp_path / f"uzun_dosya_adi_ornek_{i:04d}.png" for i in range(180)]
        ok = send_files_to_running_instance(
            many_files, action="open", server_name=srv_name, server_ref=server
        )
        assert ok is True
        assert len(received) == 1
        assert len(received[0]) == 180
    finally:
        server.close()


def test_ui_fixes_scroll_preview_ocr_tab_overlay_queue_and_settings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _ = QApplication.instance() or QApplication([])
    cfg_path = tmp_path / "settings.json"
    monkeypatch.setattr("altconvert.config.get_settings_path", lambda: cfg_path)

    cfg = AppConfig()
    reg = create_default_registry()

    # 1. MainWindow Engines tab has QScrollArea & Turkish status maps %pct cleanly
    win = MainWindow(cfg, reg)
    try:
        engines_page = win._stack.widget(MainWindow.TAB_ENGINES)
        assert engines_page.findChild(QScrollArea) is not None

        sample_pdf = tmp_path / "doc.pdf"
        d = pymupdf.open()
        d.new_page()
        d.save(str(sample_pdf))
        d.close()

        win.add_to_queue([sample_pdf])
        # Smart default target for PDF must not be PDF->PDF
        overrides = win._queue_table.get_target_overrides()
        assert overrides[str(sample_pdf)] != "pdf"

        win.update_queue_item_status(str(sample_pdf), "Dönüştürülüyor", 45)
        assert win._queue_table.item(0, 4).text() == "İşleniyor (%45)"

        # PreviewPanel uses stacked layout and show_output updates after_box
        panel = PreviewPanel()
        panel.show_output(sample_pdf, source_label="https://example.com")
        assert panel.before_box._content.text() == "https://example.com"
        panel.shutdown()
    finally:
        win.prepare_force_quit()
        win.close()

    # 2. OcrStudioWidget: deduplicated "auto" lang & Ctrl+V pastes text when editor focused
    studio = OcrStudioWidget(cfg, reg)
    try:
        studio._on_languages_ready(
            [("auto", "Otomatik (Sistem Dili)"), ("tr-TR", "Türkçe (tr-TR)")]
        )
        auto_count = sum(
            1
            for i in range(studio._lang_combo.count())
            if studio._lang_combo.itemData(i) == "auto"
        )
        assert auto_count == 1

        # Verify sync_from_config doesn't clobber config via signals
        cfg.ocr_provider = "winrt"
        cfg.ocr_enhance_contrast = True
        studio.sync_from_config()
        assert cfg.ocr_provider == "winrt"
        assert cfg.ocr_enhance_contrast is True
    finally:
        studio.shutdown()
        studio.close()

    # 3. ScreenCaptureOverlay emits capture_cancelled on Alt+F4 / close()
    overlay = ScreenCaptureOverlay()
    cancelled: list[bool] = []
    overlay.capture_cancelled.connect(lambda: cancelled.append(True))
    overlay.close()
    assert cancelled == [True]

    # 4. MainWindow Settings tab persists output_mode="subfolder" & output_to_subfolder=True
    win = MainWindow(cfg, reg)
    try:
        sub_idx = win._output_mode_combo.findData("subfolder")
        assert sub_idx >= 0
        win._output_mode_combo.setCurrentIndex(sub_idx)
        win._save_settings()
        assert cfg.output_mode == "subfolder"
        assert cfg.output_to_subfolder is True
    finally:
        win._ocr_page.shutdown()
        win.close()

    # 5. ConversionQueueTable standalone PDF smart target check
    qtbl = ConversionQueueTable()
    qtbl.add_files([sample_pdf], default_target="pdf")
    assert qtbl.get_target_overrides()[str(sample_pdf)] != "pdf"


def test_modern_ui_toast_dropzone_icons_history_filter_preview_delta_and_ocr_diff(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from PySide6.QtGui import QPixmap

    from altconvert.ui.radial_menu import RadialMenu, RadialSlice
    from altconvert.ui.theme import build_app_stylesheet, create_nav_icon, get_format_accent
    from altconvert.ui.toast import InAppToast

    _ = QApplication.instance() or QApplication([])
    monkeypatch.setattr("altconvert.config.get_settings_path", lambda: tmp_path / "settings.json")
    hist_path = tmp_path / "history.json"
    monkeypatch.setattr("altconvert.config.get_history_path", lambda: hist_path)

    # 1. Theme helpers & custom scrollbars
    assert get_format_accent("pdf") == "#EF4444"
    assert get_format_accent("mp3") == "#A855F7"
    assert get_format_accent("png", action="searchable_pdf") == "#22C55E"
    for name in ("convert", "ocr", "history", "settings", "engines", "folder", "close"):
        assert not create_nav_icon(name, "#ffffff").isNull()
    qss = build_app_stylesheet("dark")
    assert "QScrollBar:vertical" in qss
    assert "QToolTip" in qss

    # 2. MainWindow: vector nav icons, collapsible DropZone, Toast action, History search/filter
    cfg = AppConfig()
    reg = create_default_registry()
    src_img = tmp_path / "photo.png"
    dst_img = tmp_path / "photo.webp"
    Image.new("RGB", (120, 120), "navy").save(src_img)
    dst_img.write_bytes(b"x" * 200)
    HistoryStore.append_many(
        [
            (src_img, dst_img, True, "", 1000),
            (tmp_path / "broken.doc", None, False, "Bozuk dosya", 500),
        ],
        path=hist_path,
    )

    win = MainWindow(cfg, reg)
    try:
        for btn in win._nav_buttons:
            assert not btn.icon().isNull()

        # DropZone collapses when queue gets a file and expands on clear
        assert win._drop_zone._compact is False
        win.add_to_queue([src_img])
        assert win._drop_zone._compact is True
        win._queue_table.set_row_output(str(src_img), dst_img)
        win._queue_table.remove_by_path(src_img)
        assert win._drop_zone._compact is False

        # InAppToast callback
        clicked: list[bool] = []
        toast = InAppToast(win)
        toast.show_toast(
            "Dönüştürüldü",
            kind="success",
            action_text="Aç",
            action_callback=lambda: clicked.append(True),
            duration_ms=0,
        )
        assert not toast.isHidden()
        toast._action_btn.click()
        assert clicked == [True]

        # PreviewPanel savings delta badge
        win._preview_panel.show_pair(src_img, dst_img, src_size_override=1000)
        assert "küçüldü" in win._preview_panel._delta_lbl.text()

        # History search & status filter
        win.reload_history()
        assert win._history_list.count() == 2
        win._history_search.setText("broken")
        assert win._history_list.count() == 1
        win._history_search.clear()
        idx_ok = win._history_filter.findData("ok")
        win._history_filter.setCurrentIndex(idx_ok)
        assert win._history_list.count() == 1
        assert "küçüldü" in win._history_list.item(0).text()

        # OCR Studio collapsible advanced panel & AI cleanup diff button
        tab = win._ocr_page
        assert not tab._advanced_panel.isHidden()
        tab._toggle_advanced_panel()
        assert tab._advanced_panel.isHidden()
        tab._toggle_advanced_panel()
        assert not tab._advanced_panel.isHidden()

        tab._raw_ocr_text = "Merhaba Dunya\nIkinci satir"
        tab._on_cleanup_ready("Merhaba Dünya\nİkinci satır")
        assert not tab._diff_btn.isHidden()
        assert "2/2" in tab._status_lbl.text()
    finally:
        win.prepare_force_quit()
        win.close()

    # 3. RadialMenu paints cleanly with category accent & live EPUB -> PDF hub label
    rm = RadialMenu()
    rm._slices = [
        RadialSlice(ext="pdf", enabled=True, engine_name="PyMuPDF"),
        RadialSlice(ext="mp3", enabled=False, missing_engine="ffmpeg"),
    ]
    rm._center_label = "kitap.epub"
    rm._hovered_index = 0
    rm._anim_progress = 1.0
    pm = QPixmap(rm.size())
    rm.render(pm)
    assert not pm.isNull()

