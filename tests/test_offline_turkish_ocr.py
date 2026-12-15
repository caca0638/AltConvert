"""Tests for offline Turkish handwriting preprocessing, Ollama Vision OCR, and postprocessing."""

from __future__ import annotations

import json
import threading
import unicodedata
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pymupdf
from PIL import Image, ImageDraw
from PySide6.QtCore import QEventLoop, QRect, Qt, QTimer
from PySide6.QtGui import QMouseEvent

from altconvert.config import AppConfig
from altconvert.engines import ConversionError
from altconvert.engines.ocr_engine import OcrEngine, OcrPageResult
from altconvert.engines.ocr_postprocess import clean_ocr_text
from altconvert.engines.ocr_preprocess import (
    VLM_DEFAULT_MAX_DIM,
    apply_preprocessing_pil,
    prepare_region_crop_pil,
    preprocess_image_file,
    resolve_preprocess_mode,
    split_two_column_page_pil,
    upscale_vlm_block_pil,
)
from altconvert.engines.ocr_providers import (
    collapse_repetition_loops,
    pick_best_ollama_text_model,
    pick_best_ollama_vision_model,
    run_ollama_turkish_cleanup,
    run_ollama_vision_ocr,
    strip_model_wrappers,
)
from altconvert.registry import create_default_registry
from altconvert.ui.main_window import MainWindow
from altconvert.ui.ocr_tab import OcrStudioWidget
from altconvert.ui.theme import build_app_stylesheet


def _start_mock_ollama_server(response_map: dict[str, object]) -> tuple[ThreadingHTTPServer, str]:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            return

        def do_GET(self) -> None:
            payload = response_map.get(self.path)
            if payload is None:
                self.send_response(404)
                self.end_headers()
                return
            body = json.dumps(payload).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0") or "0")
            raw_req = self.rfile.read(length) if length > 0 else b"{}"
            req_json = json.loads(raw_req.decode("utf-8"))
            response_map["_last_post_path"] = self.path
            response_map["_last_post_body"] = req_json

            handler_fn = response_map.get(f"POST:{self.path}")
            if callable(handler_fn):
                status, payload = handler_fn(req_json)
            else:
                status = 200
                payload = response_map.get(self.path, {"message": {"content": "Deneme ÇĞIİÖŞÜ"}})

            body = json.dumps(payload).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, f"http://127.0.0.1:{port}"


def test_turkish_postprocess_nfc_hyphenation_and_whitespace() -> None:
    raw = "Türkçe ya-\nzısı öğrencisi\r\n\r\n\r\n\u200bİstanbul "
    decomposed = unicodedata.normalize("NFD", raw)
    cleaned = clean_ocr_text(decomposed, language="tr")
    assert unicodedata.is_normalized("NFC", cleaned)
    assert "yazısı" in cleaned
    assert "\u200b" not in cleaned
    assert "\n\n\n" not in cleaned
    assert cleaned.endswith("İstanbul")


def test_opencv_preprocess_profiles_and_exif_and_shadow_cleanup(tmp_path: Path) -> None:
    # Build synthetic ruled/shadowed large notebook page image (2200x1600)
    w, h = 2200, 1600
    arr = np.full((h, w, 3), 235, dtype=np.uint8)
    # Uneven camera shadow across left half
    shadow = np.linspace(110, 240, w, dtype=np.uint8)[None, :, None]
    arr = np.minimum(arr, shadow)
    img = Image.fromarray(arr)
    draw = ImageDraw.Draw(img)
    for y in range(200, 1400, 120):
        draw.line((80, y, 2120, y), fill=(150, 170, 210), width=2)
    draw.rectangle((400, 350, 900, 410), fill=(25, 25, 40))

    src = tmp_path / "notebook.png"
    img.save(src)

    vlm_out = preprocess_image_file(
        src,
        tmp_path / "out_vlm.png",
        mode="handwriting_vlm",
        provider="ollama_vision",
        keep_preview=True,
    )
    assert vlm_out.resolved_mode == "handwriting_vlm"
    assert vlm_out.preview_image is not None
    assert max(vlm_out.preview_image.size) <= VLM_DEFAULT_MAX_DIM

    classic_out, orig_w, orig_h, _, resolved = apply_preprocessing_pil(
        img, mode="handwriting_classic", provider="winrt", enhance_contrast=True
    )
    assert (orig_w, orig_h) == (w, h)
    assert resolved == "handwriting_classic"
    assert classic_out.mode == "RGB"
    # Lighting should be normalized across left vs right sides after shadow removal
    out_arr = np.array(classic_out)
    left_mean = float(out_arr[:, :400].mean())
    right_mean = float(out_arr[:, -400:].mean())
    assert abs(left_mean - right_mean) < 35.0

    assert (
        resolve_preprocess_mode(
            "auto", provider="ollama_vision", orig_w=1600, orig_h=1200, enhance_contrast=False
        )
        == "handwriting_vlm"
    )


def test_ollama_provider_selection_wrappers_and_mock_http(tmp_path: Path) -> None:
    models = ["qwen2.5:3b", "qwen3-vl:2b", "deepseek-ocr:latest"]
    assert pick_best_ollama_vision_model(models, preferred="qwen3-vl:2b") == "qwen3-vl:2b"
    assert (
        pick_best_ollama_vision_model(["qwen3-vl:2b", "glm-ocr:latest"], preferred="llava")
        == "glm-ocr:latest"
    )
    assert pick_best_ollama_vision_model(["qwen2.5:3b"]) is None
    assert pick_best_ollama_text_model(models, preferred="qwen2.5:3b") == "qwen2.5:3b"
    assert (
        strip_model_wrappers("<think>hidden</think>\n```\nMerhaba\nDünya\n```")
        == "Merhaba\nDünya"
    )
    looped = "Başlık\n" + "\n".join(["Kanum\nDerkleneli"] * 25)
    assert collapse_repetition_loops(looped) == "Başlık\nKanum\nDerkleneli"
    assert collapse_repetition_loops("a\nb\nc\na\nb") == "a\nb\nc\na\nb"

    state: dict[str, object] = {
        "/api/version": {"version": "0.40.16"},
        "/api/tags": {
            "models": [{"name": "glm-ocr:latest"}, {"name": "qwen3-vl:2b"}, {"name": "qwen2.5:3b"}]
        },
    }

    def handle_chat(req: dict[str, object]) -> tuple[int, dict[str, object]]:
        if req.get("model") in {"glm-ocr", "glm-ocr:latest", "qwen3-vl:2b"}:
            return 200, {"message": {"content": "<think>ok</think>El yazısı: Çağrı ve Şule"}}
        return 200, {"message": {"content": "Düzeltilmiş Türkçe Metin"}}

    state["POST:/api/chat"] = handle_chat
    server, url = _start_mock_ollama_server(state)
    try:
        img_path = tmp_path / "handwriting.png"
        Image.new("RGB", (600, 300), "white").save(img_path)

        ocr_txt = run_ollama_vision_ocr(
            img_path, model="glm-ocr", language="tr", base_url=url
        )
        assert ocr_txt == "El yazısı: Çağrı ve Şule"
        last_body = state["_last_post_body"]
        assert isinstance(last_body, dict)
        assert "think" not in last_body
        assert last_body["messages"][0]["content"] == "Text Recognition:"
        assert last_body["options"]["num_ctx"] == 4096
        assert last_body["options"]["repeat_penalty"] >= 1.05

        cleaned = run_ollama_turkish_cleanup(
            "Duzeltilmis Turkce Metin", model="qwen2.5:3b", base_url=url
        )
        assert cleaned == "Düzeltilmiş Türkçe Metin"
    finally:
        server.shutdown()
        server.server_close()


def test_ocr_engine_ollama_txt_and_searchable_pdf_fallback(tmp_path: Path) -> None:
    state: dict[str, object] = {
        "/api/tags": {"models": [{"name": "qwen3-vl:2b"}]},
        "/api/chat": {
            "message": {
                "content": "Bugün hava çok güzel.\nÖğrenciler deftere yazıyor."
            }
        },
    }
    server, url = _start_mock_ollama_server(state)
    try:
        src = tmp_path / "note_hw.png"
        Image.new("RGB", (1400, 1000), "white").save(src)
        eng = OcrEngine(
            language="tr",
            provider="ollama_vision",
            preprocess_mode="handwriting_vlm",
            ollama_base_url=url,
            ollama_vision_model="qwen3-vl:2b",
        )
        txt = eng.extract_text(src)
        assert "Bugün hava çok güzel." in txt
        assert "Öğrenciler deftere yazıyor." in txt

        pdf_out = tmp_path / "note_hw_ocr.pdf"
        eng.make_searchable_pdf(src, pdf_out)
        assert pdf_out.is_file()
        doc = pymupdf.open(pdf_out)
        try:
            page_text = doc[0].get_text().replace("\xa0", " ")
            assert "Bugün hava" in page_text
        finally:
            doc.close()

        # Verify auto escalation when WinRT returns near-empty text on a large photo
        auto_eng = OcrEngine(
            language="auto",
            provider="auto",
            preprocess_mode="auto",
            ollama_base_url=url,
            ollama_vision_model="qwen3-vl:2b",
        )
        with patch(
            "altconvert.engines.ocr_engine.run_windows_ocr_batch",
            return_value=[OcrPageResult(text=".")],
        ):
            escalated = auto_eng.extract_text(src)
            assert "Bugün hava çok güzel." in escalated

        # Also verify garbled WinRT misreads like "ÇağUU 2026" escalate cleanly
        with patch(
            "altconvert.engines.ocr_engine.run_windows_ocr_batch",
            return_value=[OcrPageResult(text="ÇağUU 2026")],
        ):
            escalated2 = auto_eng.extract_text(src)
            assert "Bugün hava çok güzel." in escalated2

        # Verify clear error when Ollama vision requested without daemon
        bad_eng = OcrEngine(
            provider="ollama_vision", ollama_base_url="http://127.0.0.1:9"
        )
        try:
            bad_eng.extract_text(src)
            raise AssertionError("Expected ConversionError when Ollama unavailable")
        except ConversionError as exc:
            assert "Ollama" in str(exc)
    finally:
        server.shutdown()
        server.server_close()


def test_app_config_and_ocr_studio_ui_controls(
    qapp, tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    cfg = AppConfig(
        ocr_provider="ollama_vision",
        ocr_preprocess_mode="handwriting_vlm",
        ollama_base_url="http://127.0.0.1:11434/",
        ollama_vision_model="qwen3-vl:2b",
        ollama_text_model="qwen2.5:3b",
    )
    cfg.save()
    loaded = AppConfig.load()
    assert loaded.ocr_provider == "ollama_vision"
    assert loaded.ocr_preprocess_mode == "handwriting_vlm"
    assert loaded.ollama_base_url == "http://127.0.0.1:11434"
    assert loaded.ollama_vision_model == "qwen3-vl:2b"

    reg = create_default_registry()
    studio = OcrStudioWidget(loaded, reg)
    try:
        img_file = tmp_path / "sample.png"
        Image.new("RGB", (600, 300), "white").save(img_file)
        with patch.object(studio, "run_ocr"):
            studio.load_file(img_file, auto_extract=False)
        studio._show_preprocessed_check.setChecked(True)
        studio._update_preview_pixmap()
        assert "Ön İşlenmiş" in studio._preview_box._src_lbl.text()

        # AI cleanup + revert flow
        state: dict[str, object] = {
            "/api/tags": {"models": [{"name": "qwen2.5:3b"}]},
            "/api/chat": {"message": {"content": "Düzeltilmiş sonuç"}},
        }
        server, url = _start_mock_ollama_server(state)
        try:
            studio._config.ollama_base_url = url
            studio.display_result("Ham bozuk metin", label="Test")
            loop = QEventLoop()
            studio.run_ai_cleanup()
            assert studio._cleanup_worker is not None
            studio._cleanup_worker.finished.connect(loop.quit)
            QTimer.singleShot(3000, loop.quit)
            loop.exec()
            assert studio._text_edit.toPlainText() == "Düzeltilmiş sonuç"
            assert not studio._revert_raw_btn.isHidden()
            studio._revert_raw_text()
            assert studio._text_edit.toPlainText() == "Ham bozuk metin"
            assert studio._revert_raw_btn.isHidden()
        finally:
            server.shutdown()
            server.server_close()
    finally:
        studio.shutdown()
        studio.close()

    win = MainWindow(loaded, reg)
    try:
        win.switch_tab(MainWindow.TAB_SETTINGS)
        win._ollama_vision_edit.setText("qwen3-vl:4b")
        with patch("altconvert.ui.main_window.is_context_menu_installed", return_value=False):
            win._save_settings()
        assert loaded.ollama_vision_model == "qwen3-vl:4b"
    finally:
        win.prepare_force_quit()
        win.close()


def test_region_crop_padding_and_auto_vlm_routing() -> None:
    crop = Image.new("RGB", (500, 120), (242, 238, 230))
    padded = prepare_region_crop_pil(crop)
    assert padded.width >= crop.width + 48
    assert padded.height >= crop.height + 48

    # Medium region crop under ollama_vision uses handwriting_vlm without 2x WinRT bloat
    assert (
        resolve_preprocess_mode(
            "auto",
            provider="ollama_vision",
            orig_w=crop.width,
            orig_h=crop.height,
            enhance_contrast=False,
            region_crop=True,
        )
        == "handwriting_vlm"
    )
    pre_crop, _, _, _, pre_mode = apply_preprocessing_pil(
        crop, mode="auto", provider="ollama_vision", region_crop=True
    )
    assert pre_mode == "handwriting_vlm"
    assert pre_crop.width <= 600

    # Substantial multi-line region crop (min>=180, max<1100) upscales crisply for VLM
    para_crop = Image.new("RGB", (420, 300), (242, 238, 230))
    pre_para, _, _, para_scale, _ = apply_preprocessing_pil(
        para_crop, mode="auto", provider="ollama_vision", region_crop=True
    )
    assert para_scale > 1.4
    assert pre_para.width >= 750

    # Single-column page stays unified; two-column page with central gutter splits into blocks
    single_col = Image.new("RGB", (900, 1200), "white")
    d1 = ImageDraw.Draw(single_col)
    for y in range(100, 1100, 45):
        d1.line([(80, y), (820, y)], fill="black", width=3)
    assert len(split_two_column_page_pil(single_col)) == 1

    two_col = Image.new("RGB", (900, 1200), "white")
    d2 = ImageDraw.Draw(two_col)
    for y in range(80, 260, 40):
        d2.line([(80, y), (820, y)], fill="black", width=3)
    for y in range(420, 1100, 35):
        d2.line([(60, y), (380, y)], fill="black", width=4)
        d2.line([(500, y), (840, y)], fill="black", width=4)
    blocks = split_two_column_page_pil(two_col)
    assert len(blocks) == 3
    up_blk = upscale_vlm_block_pil(blocks[1], target_max_dim=1750)
    assert up_blk.size[0] >= blocks[1].size[0]

    state: dict[str, object] = {
        "/api/tags": {"models": [{"name": "qwen3-vl:2b"}]},
        "/api/chat": {"message": {"content": "El yazısı seçili alan: Şemsiye"}},
    }
    server, url = _start_mock_ollama_server(state)
    try:
        eng = OcrEngine(
            language="auto",
            provider="auto",
            preprocess_mode="auto",
            ollama_base_url=url,
            ollama_vision_model="qwen3-vl:2b",
        )
        # Region crop with available offline VLM goes directly to VLM without calling WinRT
        with patch(
            "altconvert.engines.ocr_engine.run_windows_ocr_batch",
            side_effect=AssertionError("WinRT should not run when VLM handles crop"),
        ):
            out = eng.extract_text_from_image(crop, region_crop=True)
        assert "Şemsiye" in out

        # Context truncation with empty content raises clear error instead of silent empty string
        state["/api/chat"] = {"done_reason": "length", "message": {"content": ""}}
        try:
            eng.extract_text_from_image(crop, region_crop=True)
            raise AssertionError("Expected ConversionError on empty done_reason=length")
        except ConversionError as exc:
            assert "bağlam" in str(exc)
    finally:
        server.shutdown()
        server.server_close()


def test_ocr_studio_interactive_canvas_regions_append_rotate_and_pdf(
    qapp, tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    cfg = AppConfig(ocr_provider="auto", ocr_preprocess_mode="auto")
    reg = create_default_registry()
    studio = OcrStudioWidget(cfg, reg)
    try:
        img_file = tmp_path / "notebook.png"
        Image.new("RGB", (400, 240), (245, 245, 240)).save(img_file)

        # Opening a photo must NOT auto-run full-page OCR
        with patch.object(studio, "run_ocr") as mock_full:
            studio.load_file(img_file)
            assert mock_full.call_count == 0
        assert studio._preview_box.view.has_image()
        assert studio._preview_box.view.source_size() == (400, 240)

        # Single selection draws immediately trigger region OCR and append by default
        ocr_eng = reg.get_engine("ocr")
        assert isinstance(ocr_eng, OcrEngine)

        calls: list[tuple[tuple[int, int], bool]] = []

        def _fake_crop_ocr(pil_img: Image.Image, **kwargs) -> str:
            calls.append((pil_img.size, bool(kwargs.get("region_crop"))))
            return f"Parça {len(calls)}"

        with patch.object(ocr_eng, "extract_text_from_image", side_effect=_fake_crop_ocr):
            loop1 = QEventLoop()
            studio._preview_box.region_drawn.emit(QRect(10, 10, 140, 50))
            assert studio._worker is not None
            studio._worker.finished.connect(loop1.quit)
            QTimer.singleShot(3000, loop1.quit)
            loop1.exec()
            assert studio._text_edit.toPlainText() == "Parça 1"
            assert len(studio._preview_box.view._completed_rects) == 1

            # Second region appends with blank line
            loop2 = QEventLoop()
            studio._preview_box.region_drawn.emit(QRect(10, 90, 140, 50))
            assert studio._worker is not None
            studio._worker.finished.connect(loop2.quit)
            QTimer.singleShot(3000, loop2.quit)
            loop2.exec()
            assert studio._text_edit.toPlainText() == "Parça 1\n\nParça 2"

            # Uncheck append -> next region replaces text
            studio._append_mode_check.setChecked(False)
            loop3 = QEventLoop()
            studio._preview_box.region_drawn.emit(QRect(200, 20, 120, 60))
            assert studio._worker is not None
            studio._worker.finished.connect(loop3.quit)
            QTimer.singleShot(3000, loop3.quit)
            loop3.exec()
            assert studio._text_edit.toPlainText() == "Parça 3"

            # Multi-selection mode: queue 2 regions via mouse drag and run sequentially
            studio._append_mode_check.setChecked(True)
            studio._multi_region_check.setChecked(True)
            view = studio._preview_box.view
            view.setFixedSize(440, 280)
            view.fit_to_view()
            for r in (QRect(20, 20, 100, 40), QRect(20, 110, 100, 40)):
                p1 = view.mapFromScene(r.topLeft())
                p2 = view.mapFromScene(r.bottomRight())
                view.mousePressEvent(
                    QMouseEvent(
                        QMouseEvent.Type.MouseButtonPress,
                        p1,
                        Qt.MouseButton.LeftButton,
                        Qt.MouseButton.LeftButton,
                        Qt.KeyboardModifier.NoModifier,
                    )
                )
                view.mouseMoveEvent(
                    QMouseEvent(
                        QMouseEvent.Type.MouseMove,
                        p2,
                        Qt.MouseButton.NoButton,
                        Qt.MouseButton.LeftButton,
                        Qt.KeyboardModifier.NoModifier,
                    )
                )
                view.mouseReleaseEvent(
                    QMouseEvent(
                        QMouseEvent.Type.MouseButtonRelease,
                        p2,
                        Qt.MouseButton.LeftButton,
                        Qt.MouseButton.NoButton,
                        Qt.KeyboardModifier.NoModifier,
                    )
                )

            assert len(studio._preview_box.queued_regions()) == 2
            assert "(2)" in studio._extract_regions_btn.text()

            loop4 = QEventLoop()
            studio.run_queued_regions_ocr()
            assert studio._worker is not None
            studio._worker.finished.connect(loop4.quit)
            QTimer.singleShot(3000, loop4.quit)
            loop4.exec()
            assert "Parça 4\n\nParça 5" in studio._text_edit.toPlainText()
            assert all(flag is True for _, flag in calls)

        # Rotate 90 degrees swaps dimensions cleanly
        studio._rotate_source(90)
        assert studio._preview_box.view.source_size() == (240, 400)

        # Multi-page PDF preview + page navigation + region selection
        pdf_path = tmp_path / "notes.pdf"
        doc = pymupdf.open()
        for idx in range(2):
            page = doc.new_page(width=300, height=400)
            page.insert_text(pymupdf.Point(40, 80), f"Sayfa {idx + 1}", fontsize=18)
        doc.save(pdf_path)
        doc.close()

        studio.load_file(pdf_path)
        assert not studio._preview_box._pdf_bar.isHidden()
        assert studio._preview_box._page_lbl.text() == "Sayfa 1 / 2"
        studio._change_pdf_page(1)
        assert studio._preview_box._page_lbl.text() == "Sayfa 2 / 2"
        assert studio._preview_box.view.has_image()
    finally:
        studio.shutdown()
        studio.close()


def test_ocr_studio_buttons_not_clipped_at_default_and_min_sizes() -> None:
    """Verify OCR toolbar and output buttons fit without clipping at 980x680 and 900x620."""
    from PySide6.QtWidgets import QApplication, QCheckBox, QPushButton

    app = QApplication.instance()
    assert app is not None
    if app.platformName().lower() == "offscreen":
        return

    prev_qss = app.styleSheet() if hasattr(app, "styleSheet") else ""
    if hasattr(app, "setStyleSheet"):
        app.setStyleSheet(build_app_stylesheet("dark"))
    cfg = AppConfig()
    win = MainWindow(cfg, create_default_registry())
    try:
        win.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
        win._nav_ocr_btn.click()
        tab = win._ocr_page
        tab._multi_region_check.setChecked(True)
        tab._revert_raw_btn.setVisible(True)
        tab._cancel_ocr_btn.setVisible(True)
        for width, height in ((980, 680), (900, 620)):
            win.resize(width, height)
            win.show()
            app.processEvents()
            clipped: list[tuple[str, int, int]] = []
            for btn in tab.findChildren(QPushButton):
                if btn.isVisibleTo(tab) and btn.width() < btn.sizeHint().width():
                    clipped.append((btn.text(), btn.width(), btn.sizeHint().width()))
            for chk in tab.findChildren(QCheckBox):
                if chk.isVisibleTo(tab) and chk.width() < chk.sizeHint().width():
                    clipped.append((chk.text(), chk.width(), chk.sizeHint().width()))
            assert clipped == [], f"Clipped OCR controls at {width}x{height}: {clipped}"
    finally:
        win._ocr_page.shutdown()
        win.close()
        if hasattr(app, "setStyleSheet"):
            app.setStyleSheet(prev_qss)


def test_postprocess_latex_and_unicode_normalization() -> None:
    raw = (
        "Hız\xa0ve\xa0ivme;\n"
        r"$\omega = \frac{d\theta}{dt}$ (rad/s), $\theta_{2} = 120^{\circ}$"
        "\n"
        "Fiyat: $150 ve $25.50"
    )
    cleaned = clean_ocr_text(raw, language="tr")
    assert "\xa0" not in cleaned
    assert "\u037e" not in cleaned
    assert "Hız ve ivme;" in cleaned
    assert "ω = dθ/dt" in cleaned
    assert "θ₂ = 120°" in cleaned
    assert "$150" in cleaned and "$25.50" in cleaned


def test_ai_cleanup_guardrails_prevent_truncation_and_bullet_drift() -> None:
    raw = (
        "Başlık\n"
        "g) konum denklemlerini yazınız.\n"
        "h) hız değerlerini bulunuz.\n"
        "i) ivme denklemlerini yazınız.\n"
        "j) sonucu kontrol ediniz."
    )
    # 1. Server returns aggressively truncated 1-line summary -> must fall back to raw
    server_trunc, url_trunc = _start_mock_ollama_server(
        {"/api/chat": {"message": {"content": "Özet tek satır."}}}
    )
    try:
        out_trunc = run_ollama_turkish_cleanup(raw, base_url=url_trunc, model="qwen2.5:3b")
        assert out_trunc == raw
    finally:
        server_trunc.shutdown()
        server_trunc.server_close()

    # 2. Server shifts bullet labels (i -> j, j -> k) -> original bullet labels restored
    drifted = (
        "Başlık\n"
        "g) Konum denklemlerini yazınız.\n"
        "h) Hız değerlerini bulunuz.\n"
        "j) İvme denklemlerini yazınız.\n"
        "k) Sonucu kontrol ediniz."
    )
    server_bullet, url_bullet = _start_mock_ollama_server(
        {"/api/chat": {"message": {"content": drifted}}}
    )
    try:
        out_fixed = run_ollama_turkish_cleanup(raw, base_url=url_bullet, model="qwen2.5:3b")
        assert "i) İvme denklemlerini yazınız." in out_fixed
        assert "j) Sonucu kontrol ediniz." in out_fixed
    finally:
        server_bullet.shutdown()
        server_bullet.server_close()

    # 3. Default timeout accommodates cold model swap (>=120s) and prompt preserves source language
    import inspect

    from altconvert.engines.ocr_providers import _CLEANUP_SYSTEM_PROMPT_TR

    sig = inspect.signature(run_ollama_turkish_cleanup)
    assert float(sig.parameters["timeout"].default) >= 120.0
    assert "NEVER translate" in _CLEANUP_SYSTEM_PROMPT_TR
    assert "Spanish" in _CLEANUP_SYSTEM_PROMPT_TR and "English" in _CLEANUP_SYSTEM_PROMPT_TR


def test_scanned_pdf_to_txt_fallback_in_worker_and_cli(
    qapp, tmp_path: Path, monkeypatch
) -> None:
    from altconvert.cli import run_cli
    from altconvert.worker import BatchResult, ConversionWorker

    pdf_path = tmp_path / "scanned.pdf"
    doc = pymupdf.open()
    page = doc.new_page(width=300, height=200)
    page.draw_rect(pymupdf.Rect(20, 20, 260, 120), color=(0, 0, 0), fill=(0.95, 0.95, 0.95))
    doc.save(pdf_path)
    doc.close()

    state: dict[str, object] = {
        "/api/tags": {"models": [{"name": "glm-ocr"}]},
        "/api/chat": {"message": {"content": "Taranmış PDF Metni"}},
    }
    server, url = _start_mock_ollama_server(state)
    try:
        reg = create_default_registry()
        ocr_eng = reg.get_engine("ocr")
        assert isinstance(ocr_eng, OcrEngine)
        vlm_eng = OcrEngine(
            provider="ollama_vision",
            ollama_base_url=url,
            ollama_vision_model="glm-ocr",
        )
        assert vlm_eng.is_available()

        worker = ConversionWorker(
            files=[pdf_path],
            target_ext="txt",
            registry=reg,
            ocr_provider="ollama_vision",
            ollama_base_url=url,
            ollama_vision_model="glm-ocr",
        )
        res_list: list[BatchResult] = []
        loop = QEventLoop()
        worker.finished_batch.connect(lambda r: (res_list.append(r), loop.quit()))
        worker.start()
        QTimer.singleShot(5000, loop.quit)
        loop.exec()
        worker.wait(2000)

        assert res_list and len(res_list[0].succeeded) == 1
        out_txt = res_list[0].succeeded[0]
        assert "Taranmış PDF Metni" in out_txt.read_text(encoding="utf-8")

        # Also test CLI fallback on scanned PDF -> txt
        monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "appdata"))
        cfg = AppConfig(
            ocr_provider="ollama_vision",
            ollama_base_url=url,
            ollama_vision_model="glm-ocr",
        )
        cfg.save()
        cli_out_dir = tmp_path / "cli_out"
        rc = run_cli(
            ["convert", str(pdf_path), "--target", "txt", "--output-dir", str(cli_out_dir)]
        )
        assert rc == 0
        cli_txt = cli_out_dir / "scanned.txt"
        assert cli_txt.is_file()
        assert "Taranmış PDF Metni" in cli_txt.read_text(encoding="utf-8")
    finally:
        server.shutdown()
        server.server_close()


def test_pdf_ocr_midrun_cancel_and_async_rotated_searchable_pdf_ui(
    qapp, tmp_path: Path, monkeypatch
) -> None:
    pdf_path = tmp_path / "two_page.pdf"
    doc = pymupdf.open()
    for _ in range(2):
        p = doc.new_page(width=280, height=360)
        p.draw_rect(pymupdf.Rect(20, 20, 200, 120), color=(0, 0, 0))
    doc.save(pdf_path)
    doc.close()

    # 1. Verify cancel_event interrupts _convert_pdf_to_txt cleanly between Ollama pages
    cancel_ev = threading.Event()
    calls = 0

    def _chat_then_cancel(req_json: dict[str, object]) -> tuple[int, dict[str, object]]:
        nonlocal calls
        calls += 1
        if calls == 1:
            cancel_ev.set()
        return 200, {"message": {"content": "Sayfa metni"}}

    server, url = _start_mock_ollama_server(
        {"/api/tags": {"models": [{"name": "glm-ocr"}]}, "POST:/api/chat": _chat_then_cancel}
    )
    try:
        eng = OcrEngine(
            provider="ollama_vision",
            ollama_base_url=url,
            ollama_vision_model="glm-ocr",
        )
        dst_txt = tmp_path / "cancelled.txt"
        try:
            eng.convert_cancellable(pdf_path, dst_txt, cancel_event=cancel_ev)
            raise AssertionError("Expected ConversionError upon cancellation")
        except ConversionError as exc:
            assert "iptal" in str(exc).lower()
        assert not dst_txt.exists()
        assert calls == 1

        # 2. Verify UI async _save_as_searchable_pdf respects rotation and restores buttons
        monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "ui_appdata"))
        cfg = AppConfig(
            ocr_provider="ollama_vision",
            ollama_base_url=url,
            ollama_vision_model="glm-ocr",
        )
        studio = OcrStudioWidget(cfg, create_default_registry())
        try:
            # Restore deterministic non-cancelling response for UI export test
            state_ok_out = tmp_path / "exported_rot.pdf"
            studio.load_file(pdf_path, auto_extract=False)
            studio._rotate_source(90)
            assert studio._rotation_deg == 90

            calls = -99  # prevent cancel_ev set inside _chat_then_cancel
            with patch(
                "altconvert.ui.ocr_tab.QFileDialog.getSaveFileName",
                return_value=(str(state_ok_out), "PDF"),
            ):
                loop = QEventLoop()
                studio._save_as_searchable_pdf()
                pdf_worker = studio._pdf_worker
                assert pdf_worker is not None
                assert not studio._save_pdf_btn.isEnabled()
                assert not studio._cancel_ocr_btn.isHidden()
                pdf_worker.finished.connect(loop.quit)
                QTimer.singleShot(5000, loop.quit)
                loop.exec()
                qapp.processEvents()
                from shiboken6 import isValid

                if isValid(pdf_worker):
                    pdf_worker.wait(1000)

            assert studio._save_pdf_btn.isEnabled()
            assert studio._cancel_ocr_btn.isHidden()
            assert state_ok_out.is_file()
            with pymupdf.open(state_ok_out) as out_doc:
                assert len(out_doc) == 2
                assert out_doc[0].rotation == 90
                assert "Sayfa metni" in out_doc[0].get_text("text").replace("\xa0", " ")
        finally:
            studio.shutdown()
            studio.close()
    finally:
        server.shutdown()
        server.server_close()
