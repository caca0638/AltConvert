"""Tests for Web URL, .url shortcut, and HTML to PDF conversion system."""

from __future__ import annotations

import math
import struct
import threading
import wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

import pymupdf
from PySide6.QtCore import QEventLoop, QMimeData, QPointF, Qt, QTimer, QUrl
from PySide6.QtGui import QDropEvent
from PySide6.QtWidgets import QApplication

from altconvert.cli import run_cli
from altconvert.config import AppConfig, HistoryStore
from altconvert.engines import ConversionError
from altconvert.engines.ffmpeg_engine import find_ffmpeg_executable
from altconvert.engines.web_audio_engine import (
    WebAudioEngine,
    find_ytdlp_executable,
    suggest_mp3_filename_for_url,
)
from altconvert.engines.web_pdf_engine import (
    WebPdfEngine,
    extract_url_from_shortcut,
    find_headless_browser,
    is_web_url,
    normalize_web_url,
    parse_url_inputs,
    suggest_pdf_filename_for_url,
)
from altconvert.registry import create_default_registry, get_target_slices
from altconvert.ui.main_window import MainWindow
from altconvert.worker import UrlConvertWorker, UrlToPdfWorker


def _start_local_html_server(html_body: str) -> tuple[ThreadingHTTPServer, str]:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            return

        def do_GET(self) -> None:
            payload = html_body.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, f"http://127.0.0.1:{port}"


def test_url_validation_normalization_and_filename_helpers(tmp_path: Path) -> None:
    assert normalize_web_url("example.com/makale") == "https://example.com/makale"
    assert normalize_web_url("http://localhost:8080/test") == "http://localhost:8080/test"
    assert is_web_url("https://tr.wikipedia.org/wiki/Fizik")
    assert not is_web_url("javascript:alert(1)")
    assert not is_web_url("file:///C:/Windows/win.ini")
    assert not is_web_url(r"C:\Example\Documents\doc.pdf")

    parsed = parse_url_inputs("example.com/a\nhttps://example.com/b, example.com/a")
    assert parsed == ["https://example.com/a", "https://example.com/b"]

    fname = suggest_pdf_filename_for_url("https://www.example.com/docs/rapor_2026.html")
    assert fname == "example_com_rapor_2026.pdf"

    url_file = tmp_path / "Ornek.url"
    url_file.write_text("[InternetShortcut]\nURL=https://example.com/sayfa\n", encoding="utf-8")
    assert extract_url_from_shortcut(url_file) == "https://example.com/sayfa"

    bad_url_file = tmp_path / "Broken.url"
    bad_url_file.write_text("[InternetShortcut]\nNoUrlHere=1\n", encoding="utf-8")
    try:
        extract_url_from_shortcut(bad_url_file)
        raise AssertionError("Expected ConversionError for broken .url file")
    except ConversionError:
        pass


def test_registry_supports_url_and_html_via_web_pdf(tmp_path: Path) -> None:
    reg = create_default_registry()
    web_eng = reg.get_engine("web_pdf")
    assert isinstance(web_eng, WebPdfEngine)
    assert ("url", "pdf") in web_eng.supported_conversions()
    assert ("html", "pdf") in web_eng.supported_conversions()

    shortcut = tmp_path / "test.url"
    shortcut.write_text("[InternetShortcut]\nURL=https://example.com\n", encoding="utf-8")
    slices = get_target_slices([shortcut], reg)
    assert any(s.ext == "pdf" for s in slices)


def test_live_headless_browser_url_shortcut_and_cli_to_pdf(tmp_path: Path) -> None:
    if find_headless_browser() is None:
        return  # No headless Chromium installed in CI container

    server, base_url = _start_local_html_server(
        "<!doctype html><html><body><h1>AltConvert Web Test</h1>"
        "<p>Türkçe karakterler: ÇĞIİÖŞÜ çğıöşü</p></body></html>"
    )
    try:
        eng = WebPdfEngine()
        assert eng.is_available()

        # 1. Direct URL -> PDF
        dst_pdf = tmp_path / "live_page.pdf"
        eng.convert_url_to_pdf(f"{base_url}/makale", dst_pdf)
        assert dst_pdf.is_file()
        with pymupdf.open(dst_pdf) as doc:
            assert len(doc) >= 1
            text = doc[0].get_text("text")
            assert "AltConvert Web Test" in text

        # 2. Windows .url shortcut -> PDF
        shortcut = tmp_path / "kayitli.url"
        shortcut.write_text(f"[InternetShortcut]\nURL={base_url}/kisayol\n", encoding="utf-8")
        dst_shortcut_pdf = tmp_path / "shortcut.pdf"
        eng.convert(shortcut, dst_shortcut_pdf)
        assert dst_shortcut_pdf.is_file() and dst_shortcut_pdf.stat().st_size > 100

        # 3. Cancelled URL -> PDF cleans up cleanly
        cancel_ev = threading.Event()
        cancel_ev.set()
        dst_cancel = tmp_path / "cancelled.pdf"
        try:
            eng.convert_url_to_pdf(base_url, dst_cancel, cancel_event=cancel_ev)
            raise AssertionError("Expected ConversionError on cancel")
        except ConversionError:
            pass
        assert not dst_cancel.exists()

        # 4. CLI convert URL -> PDF
        cli_out = tmp_path / "cli_out"
        rc = run_cli(["convert", f"{base_url}/cli", "-t", "pdf", "-o", str(cli_out)])
        assert rc == 0
        pdfs = list(cli_out.glob("*.pdf"))
        assert len(pdfs) == 1 and pdfs[0].stat().st_size > 100
    finally:
        server.shutdown()
        server.server_close()


def test_url_to_pdf_worker_ui_drop_and_history(qapp, tmp_path: Path) -> None:
    app = QApplication.instance()
    assert app is not None
    reg = create_default_registry()
    cfg = AppConfig()

    win = MainWindow(cfg, reg)
    try:
        # 1. Drop web link onto drop zone
        mime = QMimeData()
        mime.setUrls([QUrl("https://example.com/haber")])
        ev = QDropEvent(
            QPointF(10, 10),
            Qt.DropAction.CopyAction,
            mime,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )
        win._drop_zone.dropEvent(ev)
        assert "https://example.com/haber" in win._url_input.text()

        # 2. Paste URL from clipboard
        cb = app.clipboard()
        assert cb is not None
        cb.setText("  tr.wikipedia.org/wiki/Bilim  ")
        win._paste_url_from_clipboard()
        assert win._url_input.text() == "https://tr.wikipedia.org/wiki/Bilim"

        # 3. Emit URL conversion request via Save dialog mock
        emitted: list[tuple[object, object, bool]] = []
        win.url_to_pdf_requested.connect(
            lambda urls, target, is_file: emitted.append((urls, target, is_file))
        )
        out_file = tmp_path / "bilim_saved"
        with (
            patch.object(reg, "is_available", return_value=True),
            patch(
                "altconvert.ui.main_window.QFileDialog.getSaveFileName",
                return_value=(str(out_file), "PDF"),
            ),
        ):
            win._emit_url_to_pdf()
        assert len(emitted) == 1
        assert emitted[0][0] == ["https://tr.wikipedia.org/wiki/Bilim"]
        assert emitted[0][1] == out_file.with_suffix(".pdf")
        assert emitted[0][2] is True
    finally:
        win.prepare_force_quit()
        win.close()

    # 4. Worker + HistoryStore integration with mocked WebPdfEngine
    mock_calls: list[tuple[str, Path]] = []

    def _fake_url_pdf(url: str, dst: Path, **_kwargs: object) -> None:
        mock_calls.append((url, dst))
        dst.write_bytes(b"%PDF-1.4\n%fake\n")

    web_eng = reg.get_engine("web_pdf")
    assert isinstance(web_eng, WebPdfEngine)
    with patch.object(web_eng, "convert_url_to_pdf", side_effect=_fake_url_pdf):
        worker = UrlToPdfWorker(
            urls=["https://example.com/1", "https://example.com/2"],
            target_path=tmp_path,
            is_file_target=False,
            registry=reg,
        )
        results: list[tuple[object, object, object]] = []
        loop = QEventLoop()
        worker.finished_urls.connect(lambda p, f, o: (results.append((p, f, o)), loop.quit()))
        worker.start()
        QTimer.singleShot(4000, loop.quit)
        loop.exec()
        worker.wait(1000)

    assert len(results) == 1
    pairs, failed, first_out = results[0]
    assert len(pairs) == 2 and not failed and first_out is not None
    hist_path = tmp_path / "history.json"
    entry = HistoryStore.append("https://example.com/1", first_out, ok=True, path=hist_path)
    assert entry.src == "https://example.com/1"
    assert entry.dst_size > 0


def _build_tiny_wav_bytes(duration_sec: float = 0.25, freq: float = 440.0) -> bytes:
    import io

    buf = io.BytesIO()
    rate = 22050
    frames = int(rate * duration_sec)
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        samples = bytearray()
        for i in range(frames):
            val = int(12000 * math.sin(2.0 * math.pi * freq * (i / rate)))
            samples.extend(struct.pack("<h", val))
        wf.writeframes(bytes(samples))
    return buf.getvalue()


def test_web_audio_registry_live_ytdlp_mp3_and_ui_button(qapp, tmp_path: Path) -> None:
    reg = create_default_registry()
    audio_eng = reg.get_engine("web_audio")
    assert isinstance(audio_eng, WebAudioEngine)
    assert ("url", "mp3") in audio_eng.supported_conversions()
    assert (
        suggest_mp3_filename_for_url("https://www.example.com/track/demo")
        == "example_com_demo.mp3"
    )

    shortcut = tmp_path / "muzik.url"
    shortcut.write_text("[InternetShortcut]\nURL=https://example.com/sarki\n", encoding="utf-8")
    slices = get_target_slices([shortcut], reg)
    assert {s.ext for s in slices} >= {"pdf", "mp3"}

    # Live local HTTP media test with actual yt-dlp.exe + ffmpeg.exe if installed
    if find_ytdlp_executable() is not None and find_ffmpeg_executable() is not None:
        wav_bytes = _build_tiny_wav_bytes()

        class MediaHandler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: object) -> None:
                return

            def do_GET(self) -> None:
                if self.path.endswith(".wav"):
                    self.send_response(200)
                    self.send_header("Content-Type", "audio/wav")
                    self.send_header("Content-Length", str(len(wav_bytes)))
                    self.end_headers()
                    self.wfile.write(wav_bytes)
                    return
                html = (
                    b"<!doctype html><html><body>"
                    b'<audio controls src="/clip.wav"></audio>'
                    b"</body></html>"
                )
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(html)))
                self.end_headers()
                self.wfile.write(html)

        srv = ThreadingHTTPServer(("127.0.0.1", 0), MediaHandler)
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            port = srv.server_address[1]
            media_url = f"http://127.0.0.1:{port}/clip.wav"
            out_mp3 = tmp_path / "live_track.mp3"
            audio_eng.convert_url_to_mp3(media_url, out_mp3)
            assert out_mp3.is_file() and out_mp3.stat().st_size > 500

            # Also verify CLI --target mp3 end-to-end
            cli_out = tmp_path / "cli_mp3"
            rc = run_cli(["convert", media_url, "--target", "mp3", "-o", str(cli_out)])
            assert rc == 0
            mp3s = list(cli_out.glob("*.mp3"))
            assert len(mp3s) == 1 and mp3s[0].stat().st_size > 500
        finally:
            srv.shutdown()
            srv.server_close()

    # Worker + UI MP3 button test
    win = MainWindow(AppConfig(), reg)
    try:
        win._url_input.setText("https://example.com/video")
        emitted: list[tuple[object, object, bool, str]] = []
        win.url_convert_requested.connect(
            lambda urls, target, is_file, ext: emitted.append((urls, target, is_file, ext))
        )
        out_mp3_pick = tmp_path / "secilen"
        with (
            patch.object(reg, "is_available", return_value=True),
            patch(
                "altconvert.ui.main_window.QFileDialog.getSaveFileName",
                return_value=(str(out_mp3_pick), "MP3"),
            ),
        ):
            win._emit_url_to_mp3()
        assert len(emitted) == 1
        assert emitted[0][0] == ["https://example.com/video"]
        assert emitted[0][1] == out_mp3_pick.with_suffix(".mp3")
        assert emitted[0][3] == "mp3"
    finally:
        win.prepare_force_quit()
        win.close()

    with patch.object(audio_eng, "convert_url_to_mp3") as mock_conv:
        def _write_fake(url: str, dst: Path, **_kw: object) -> None:
            dst.write_bytes(b"ID3" + b"\x00" * 200)

        mock_conv.side_effect = _write_fake
        w = UrlConvertWorker(
            urls=["https://example.com/v1"],
            target_path=tmp_path / "v1.mp3",
            is_file_target=True,
            registry=reg,
            target_ext="mp3",
        )
        res: list[tuple[object, object, object]] = []
        loop = QEventLoop()
        w.finished_urls.connect(lambda p, f, o: (res.append((p, f, o)), loop.quit()))
        w.start()
        QTimer.singleShot(3000, loop.quit)
        loop.exec()
        w.wait(1000)
        assert res and len(res[0][0]) == 1
        assert (tmp_path / "v1.mp3").is_file()
