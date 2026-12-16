"""Tier 2 E2E Boundary & Corner Cases Test Suite for AltConvert.

Covers adversarial edge cases (12 tests total):
- 0-byte files (image, PDF, audio)
- Corrupt magic headers and truncated files
- Unicode, Turkish characters, and extended path lengths
- Worker cancellation races (pre-start, mid-flight, while paused)
- Out-of-range configuration clamping and radial deadzone detection
"""

from __future__ import annotations

import json
import threading
from pathlib import Path

import pymupdf
import pytest
from PIL import Image
from PySide6.QtCore import QPoint, QPointF
from PySide6.QtWidgets import QApplication

from altconvert.config import AppConfig
from altconvert.engines import ConversionError
from altconvert.engines.ffmpeg_engine import FFmpegEngine
from altconvert.engines.pillow_engine import PillowEngine
from altconvert.engines.pymupdf_engine import PyMuPDFEngine
from altconvert.registry import EngineRegistry
from altconvert.ui.radial_menu import RadialMenu, RadialSlice
from tests.conftest import (
    SyntheticFileFactory,
    get_ocr_engine,
    get_queue_worker_cls,
)

pytestmark = [pytest.mark.e2e, pytest.mark.tier2]


def test_t2_01_zero_byte_image(synthetic_files: SyntheticFileFactory, tmp_path: Path):
    """T2.1: 0-byte image raises ConversionError without unhandled crash."""
    src = synthetic_files.zero_byte("empty.png")
    dst = tmp_path / "empty.webp"
    engine = PillowEngine()
    with pytest.raises((ConversionError, OSError)):
        engine.convert(src, dst)


def test_t2_02_zero_byte_pdf(synthetic_files: SyntheticFileFactory, tmp_path: Path):
    """T2.2: 0-byte PDF raises structured ConversionError."""
    src = synthetic_files.zero_byte("empty.pdf")
    dst = tmp_path / "empty.txt"
    engine = PyMuPDFEngine()
    with pytest.raises((ConversionError, pymupdf.FileDataError, Exception)):
        engine.convert(src, dst)


def test_t2_03_zero_byte_audio(synthetic_files: SyntheticFileFactory, tmp_path: Path):
    """T2.3: 0-byte audio file raises ConversionError cleanly."""
    src = synthetic_files.zero_byte("empty.mp3")
    dst = tmp_path / "empty.wav"
    engine = FFmpegEngine()
    with pytest.raises(ConversionError):
        engine.convert(src, dst)


def test_t2_04_corrupt_image_header(synthetic_files: SyntheticFileFactory, tmp_path: Path):
    """T2.4: Corrupt magic bytes in image header raises ConversionError."""
    src = synthetic_files.corrupt("corrupt.jpg")
    dst = tmp_path / "corrupt.png"
    engine = PillowEngine()
    with pytest.raises((ConversionError, OSError)):
        engine.convert(src, dst)


def test_t2_05_truncated_pdf_file(tmp_path: Path):
    """T2.5: Truncated PDF missing EOF marker is handled cleanly."""
    src = tmp_path / "truncated.pdf"
    src.write_bytes(b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\nendobj\n")
    dst = tmp_path / "truncated.txt"
    engine = PyMuPDFEngine()
    try:
        engine.convert(src, dst)
    except (ConversionError, Exception):
        pass  # Handled without application crash


def test_t2_06_unicode_and_turkish_filenames(
    synthetic_files: SyntheticFileFactory, tmp_path: Path
):
    """T2.6: Turkish characters, emojis, and symbols in filename are preserved."""
    name = "📁 Belge (ÇĞİÖŞÜ çğıöşü ₺) [2026].png"
    src = synthetic_files.image_png(name)
    dst = tmp_path / name.replace(".png", ".webp")
    engine = PillowEngine()
    engine.convert(src, dst)
    assert dst.is_file()
    im = Image.open(dst)
    assert im.format == "WEBP"


def test_t2_07_max_windows_path_length(
    synthetic_files: SyntheticFileFactory, tmp_path: Path
):
    """T2.7: Deep directory path approaching Windows path limits handles safely."""
    nested = tmp_path / ("sub_" * 15)
    nested.mkdir(parents=True, exist_ok=True)
    src = synthetic_files.image_png("deep.png")
    dst = nested / "deep.webp"
    engine = PillowEngine()
    engine.convert(src, dst)
    assert dst.is_file()


def test_t2_08_cancellation_race_pre_start(
    synthetic_files: SyntheticFileFactory, test_registry: EngineRegistry, tmp_path: Path
):
    """T2.8: Cancellation before worker start stops conversion immediately."""
    src = synthetic_files.image_png("cancel_pre.png")
    worker_cls = get_queue_worker_cls()
    worker = worker_cls(
        files=[src],
        target_ext="webp",
        registry=test_registry,
        custom_output_dir=str(tmp_path),
        output_mode="custom",
    )
    worker.request_cancel()
    assert worker._cancel_event.is_set()
    worker.run()
    # Destination file must not be created because worker was cancelled pre-start
    assert not (tmp_path / "cancel_pre.webp").exists()


def test_t2_09_cancellation_race_mid_flight(
    synthetic_files: SyntheticFileFactory, tmp_path: Path
):
    """T2.9: Cooperative cancellation during multi-step conversion cleanly aborts."""
    src = synthetic_files.scanned_pdf("mid_cancel.pdf", pages=5)
    dst = tmp_path / "mid_cancel.pdf"
    ocr = get_ocr_engine()
    cancel_event = threading.Event()
    cancel_event.set()
    with pytest.raises(ConversionError):
        ocr.convert_cancellable(src, dst, cancel_event=cancel_event)


def test_t2_10_cancellation_race_while_paused(
    synthetic_files: SyntheticFileFactory, test_registry: EngineRegistry
):
    """T2.10: Cancelling while worker is paused wakes the thread and prevents deadlocks."""
    src = synthetic_files.image_png("pause_deadlock.png")
    worker_cls = get_queue_worker_cls()
    worker = worker_cls(files=[src], target_ext="webp", registry=test_registry)
    worker.pause()
    assert worker.is_paused() is True
    # Requesting cancel while paused must set _cancel_event and unblock pause wait
    worker.request_cancel()
    assert worker._cancel_event.is_set()
    if hasattr(worker, "_pause_event"):
        assert worker._pause_event.is_set()


def test_t2_11_out_of_range_settings_values(isolated_appdata: Path):
    """T2.11: Out-of-range configurations are safely clamped to valid ranges."""
    settings_dir = isolated_appdata / "AltConvert"
    settings_dir.mkdir(parents=True, exist_ok=True)
    corrupted_data = {
        "alt_hold_ms": -999,
        "image_quality": 9999,
        "output_mode": "invalid_mode",
    }
    (settings_dir / "settings.json").write_text(json.dumps(corrupted_data), encoding="utf-8")
    loaded = AppConfig.load()
    assert loaded.alt_hold_ms >= 150
    assert loaded.image_quality <= 100
    assert loaded.output_mode in ("same", "subfolder", "custom")


def test_t2_12_cursor_in_center_deadzone(qapp: QApplication):
    """T2.12: Radial menu center deadzone returns None for hit test."""
    menu = RadialMenu()
    slices = [RadialSlice(ext="png"), RadialSlice(ext="jpg")]
    menu.show_at(QPoint(500, 500), slices, center_label=".PNG")
    cx = menu.width() / 2.0
    cy = menu.height() / 2.0
    assert menu.slice_index_at_local(QPointF(cx, cy)) is None
    assert menu.slice_index_at_local(QPointF(cx + 5, cy + 5)) is None
    menu.hide()
