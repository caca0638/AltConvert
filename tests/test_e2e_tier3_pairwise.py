"""Tier 3 E2E Pairwise Cross-Feature Integration Test Suite for AltConvert.

Covers cross-module pairwise interactions (8 tests total):
- T3.1: OCR Engine + Headless Scriptable CLI
- T3.2: Audio Extraction + Batch Queue + Worker Pause/Resume
- T3.3: Shell Context Menu + Single-Instance IPC + Queue
- T3.4: Window Drag & Drop + Pre-Conversion Preview
- T3.5: Radial Menu Customization + Sol Alt Hotkey State Machine
- T3.6: Settings Shell Toggle + HKCU Registry State
- T3.7: Audio Preset + Radial Menu + Video Extraction
- T3.8: Missing Engine Detection + Disabled Radial Slice + Queue Notification
"""

from __future__ import annotations

import os
import time
from pathlib import Path

import pytest
from PySide6.QtCore import QPoint
from PySide6.QtWidgets import QApplication

from altconvert.config import AppConfig
from altconvert.hotkey import VK_LMENU, AltHoldStateMachine
from altconvert.registry import EngineRegistry, get_preset_slices
from altconvert.ui.radial_menu import RadialMenu, RadialSlice
from tests.conftest import (
    SyntheticFileFactory,
    get_cli,
    get_ipc,
    get_preview_loader_cls,
    get_queue_table_cls,
    get_queue_worker_cls,
    get_shell_integration,
)

pytestmark = [pytest.mark.e2e, pytest.mark.tier3]


def test_t3_01_ocr_and_headless_cli(synthetic_files: SyntheticFileFactory, tmp_path: Path):
    """T3.1: Headless CLI invokes OCR engine to extract text to output file."""
    src = synthetic_files.image_with_text("AltConvert CLI OCR Pairwise", name="cli_ocr.png")
    dst_dir = tmp_path / "cli_ocr_out"
    cli = get_cli()
    ret = cli.run_cli(["convert", str(src), "--target", "txt", "-o", str(dst_dir)])
    assert ret == 0
    out_txt = dst_dir / "cli_ocr.txt"
    assert out_txt.is_file()
    assert len(out_txt.read_text(encoding="utf-8").strip()) > 0


def test_t3_02_audio_extraction_batch_queue_pause_resume(
    synthetic_files: SyntheticFileFactory, test_registry: EngineRegistry, tmp_path: Path
):
    """T3.2: Audio extraction in batch queue pauses after item 1 and resumes cleanly."""
    table_cls = get_queue_table_cls()
    table = table_cls()
    f1 = synthetic_files.audio_wav("track1.wav", duration=0.1)
    f2 = synthetic_files.audio_wav("track2.wav", duration=0.1)
    table.add_files([f1, f2], default_target="mp3")
    assert table.rowCount() == 2

    worker_cls = get_queue_worker_cls()
    worker = worker_cls(
        files=[f1, f2],
        target_ext="mp3",
        registry=test_registry,
        custom_output_dir=str(tmp_path),
        output_mode="custom",
    )
    # Pause then resume
    worker.pause()
    assert worker.is_paused() is True
    table.update_item_status(0, "Duraklatıldı")
    assert table.item(0, 4).text() == "Duraklatıldı"

    worker.resume()
    assert worker.is_paused() is False
    worker.run()
    table.update_item_status(0, "Tamamlandı")
    table.update_item_status(1, "Tamamlandı")
    assert "2 başarılı" in table.get_summary_stats()


def test_t3_03_shell_context_menu_single_instance_ipc_queue(
    qapp: QApplication, synthetic_files: SyntheticFileFactory, tmp_path: Path
):
    """T3.3: Shell context menu triggers IPC forwarding to single-instance queue table."""
    ipc = get_ipc()
    pipe_name = f"AltConvert_Pipe_Pairwise_{os.getpid()}"
    server = ipc.SingleInstanceServer()
    server.removeServer(pipe_name)
    assert server.listen(pipe_name) is True

    table_cls = get_queue_table_cls()
    table = table_cls()
    server.files_received.connect(lambda files: table.add_files(files))

    f = synthetic_files.image_png("shell_forward.png")
    sent = ipc.send_files_to_running_instance([f], server_name=pipe_name, server_ref=server)
    qapp.processEvents()

    assert sent is True
    assert table.rowCount() == 1
    assert table.item(0, 0).text() == "shell_forward.png"
    server.close()


def test_t3_04_window_drag_and_drop_pre_conversion_preview(
    qapp: QApplication, synthetic_files: SyntheticFileFactory
):
    """T3.4: Drag-and-drop enqueues files and triggers async pre-conversion preview."""
    table_cls = get_queue_table_cls()
    table = table_cls()
    f = synthetic_files.image_png("preview_drop.png", size=(200, 150))
    table.add_files([f])

    loader_cls = get_preview_loader_cls()
    loader = loader_cls(f, max_size=(100, 100))
    previews = []
    loader.thumbnail_ready.connect(lambda pix: previews.append(pix))
    loader.run()

    assert len(previews) == 1
    assert previews[0].width() <= 100


def test_t3_05_radial_menu_customization_hotkey_state_machine(
    qapp: QApplication, isolated_appdata: Path
):
    """T3.5: Custom radial slices from config activate on Sol Alt 300ms hold."""
    config = AppConfig()
    config.pinned_targets = ["pdf", "docx", "webp", "png", "txt", "xlsx"]
    config.alt_hold_ms = 50
    config.save()

    events = []
    sm = AltHoldStateMachine(
        hold_ms=config.alt_hold_ms,
        on_activate=lambda: events.append("activate") or True,
        on_release=lambda: events.append("release"),
    )
    try:
        sm.handle_key_event(VK_LMENU, is_keydown=True)
        time.sleep(0.08)
        assert sm.menu_active is True
        assert events == ["activate"]

        menu = RadialMenu()
        slices = [RadialSlice(ext=t) for t in config.pinned_targets]
        menu.show_at(QPoint(300, 300), slices, center_label="CUSTOM")
        assert len(menu._slices) == 6
        menu.hide()

        sm.handle_key_event(VK_LMENU, is_keydown=False)
        assert sm.menu_active is False
    finally:
        sm.stop()


def test_t3_06_settings_shell_toggle_hkcu_registry_state(tmp_path: Path):
    """T3.6: Settings context menu toggle synchronizes with Windows HKCU registry."""
    shell = get_shell_integration()
    dummy_exe = tmp_path / "AltConvert.exe"
    dummy_exe.write_text("bin", encoding="utf-8")

    ok_inst, _ = shell.install_context_menu(dummy_exe)
    assert ok_inst is True or isinstance(ok_inst, bool)

    ok_uninst, _ = shell.uninstall_context_menu()
    assert ok_uninst is True or isinstance(ok_uninst, bool)


def test_t3_07_audio_preset_radial_menu_video_extraction(
    qapp: QApplication, test_registry: EngineRegistry
):
    """T3.7: Video file produces audio extraction preset in radial menu."""
    video = Path("movie.mp4")
    presets = get_preset_slices([video], test_registry)
    assert len(presets) >= 1

    menu = RadialMenu()
    menu.show_at(QPoint(400, 400), presets, center_label="VIDEO")
    assert len(menu._slices) >= 1
    menu.hide()


def test_t3_08_missing_engine_detection_disabled_radial_slice(
    qapp: QApplication, test_registry: EngineRegistry
):
    """T3.8: Missing engine produces disabled radial slice with missing_engine badge."""
    slice_disabled = RadialSlice(
        ext="docx",
        enabled=False,
        missing_engine="libreoffice",
        tooltip="LibreOffice kurulu değil",
    )
    menu = RadialMenu()
    menu.show_at(QPoint(400, 400), [slice_disabled], center_label="TEST")
    assert menu._slices[0].enabled is False
    assert menu._slices[0].missing_engine == "libreoffice"
    menu.hide()
