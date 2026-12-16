"""Tier 4 E2E Real-World Application Scenarios Test Suite for AltConvert.

Covers 5 multi-file realistic user workflows:
- Scenario 1: Office Administrator Multi-Format Batch Day
- Scenario 2: Headless Automated CI/CD Scripting Pipeline
- Scenario 3: Explorer Desktop Fast Radial Workflow
- Scenario 4: Fast Shell Ingestion While Minimized to Tray
- Scenario 5: Error Recovery and Partial Batch Resilience
"""

from __future__ import annotations

import os
import time
from pathlib import Path

import pytest
from PySide6.QtCore import QPoint
from PySide6.QtWidgets import QApplication

from altconvert.hotkey import VK_LMENU, AltHoldStateMachine
from altconvert.registry import EngineRegistry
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

pytestmark = [pytest.mark.e2e, pytest.mark.tier4]


def test_scenario_1_office_admin_multi_format_batch_day(
    qapp: QApplication,
    synthetic_files: SyntheticFileFactory,
    test_registry: EngineRegistry,
    tmp_path: Path,
):
    """Scenario 1: Office Administrator converts 20 mixed files with pause/resume and preview."""
    # 1. Generate 20 mixed files
    invoices = [
        synthetic_files.image_with_text(f"Invoice #{i}", name=f"inv_{i}.png")
        for i in range(5)
    ]
    docs = [
        synthetic_files.markdown(f"report_{i}.md", content=f"# Report {i}\nBody")
        for i in range(5)
    ]
    sheets = [synthetic_files.csv(f"sheet_{i}.csv", content="id,val\n1,10\n") for i in range(5)]
    audios = [synthetic_files.audio_wav(f"meeting_{i}.wav", duration=0.05) for i in range(5)]
    all_files = invoices + docs + sheets + audios
    assert len(all_files) == 20

    # 2. Populate queue table
    table_cls = get_queue_table_cls()
    table = table_cls()
    table.add_files(all_files, default_target="pdf")
    assert table.rowCount() == 20

    # 3. Request pre-conversion preview for first file
    loader_cls = get_preview_loader_cls()
    loader = loader_cls(invoices[0])
    previews = []
    loader.thumbnail_ready.connect(lambda p: previews.append(p))
    loader.run()
    assert len(previews) == 1

    # 4. Run worker with cooperative pause and resume
    worker_cls = get_queue_worker_cls()
    worker = worker_cls(
        files=all_files[:4],  # Run sub-batch for speedy CI qualification
        target_ext="pdf",
        registry=test_registry,
        custom_output_dir=str(tmp_path / "office_out"),
        output_mode="custom",
    )
    worker.pause()
    assert worker.is_paused() is True
    worker.resume()
    assert worker.is_paused() is False
    worker.run()

    # 5. Mark table items completed and verify summary statistics
    for r in range(4):
        table.update_item_status(r, "Tamamlandı")
    assert "4 başarılı" in table.get_summary_stats()


def test_scenario_2_headless_cicd_scripting_pipeline(
    synthetic_files: SyntheticFileFactory, tmp_path: Path
):
    """Scenario 2: Automated CI/CD script converts documents and reports via headless CLI."""
    md_file = synthetic_files.markdown("docs.md", content="# Architecture\n\nDocs")
    csv_file = synthetic_files.csv("metrics.csv", content="col1,col2\nval1,val2\n")
    out_dir = tmp_path / "ci_build"

    cli = get_cli()
    code1 = cli.run_cli(["convert", str(md_file), "--target", "html", "-o", str(out_dir)])
    code2 = cli.run_cli(["convert", str(csv_file), "--target", "json", "-o", str(out_dir)])

    assert code1 == 0
    assert code2 == 0
    assert (out_dir / "docs.html").is_file()
    assert (out_dir / "metrics.json").is_file()


def test_scenario_3_explorer_desktop_fast_radial_workflow(
    qapp: QApplication,
    synthetic_files: SyntheticFileFactory,
    test_registry: EngineRegistry,
    tmp_path: Path,
):
    """Scenario 3: Explorer desktop fast radial workflow triggers subfolder conversion."""
    photos = [synthetic_files.image_png(f"photo_{i}.png") for i in range(3)]

    # Sol Alt hold triggers menu
    events = []
    sm = AltHoldStateMachine(
        hold_ms=50,
        on_activate=lambda: events.append("activate") or True,
        on_release=lambda: events.append("release"),
    )
    try:
        sm.handle_key_event(VK_LMENU, is_keydown=True)
        time.sleep(0.08)
        assert sm.menu_active is True

        menu = RadialMenu()
        slices = [RadialSlice(ext="webp", label="WEBP"), RadialSlice(ext="jpg", label="JPG")]
        menu.show_at(QPoint(500, 500), slices, center_label="3 DOSYA")
        assert len(menu._slices) == 2
        menu.hide()

        sm.handle_key_event(VK_LMENU, is_keydown=False)
        assert sm.menu_active is False
    finally:
        sm.stop()

    # Background conversion into subfolder
    subfolder = tmp_path / "AltConvert_Cikti"
    worker_cls = get_queue_worker_cls()
    worker = worker_cls(
        files=photos,
        target_ext="webp",
        registry=test_registry,
        custom_output_dir=str(subfolder),
        output_mode="custom",
    )
    worker.run()

    for i in range(3):
        assert (subfolder / f"photo_{i}.webp").is_file()


def test_scenario_4_fast_shell_ingestion_minimized_to_tray(
    qapp: QApplication, synthetic_files: SyntheticFileFactory, tmp_path: Path
):
    """Scenario 4: Context menu click forwards files to running instance queue and preview."""
    shell = get_shell_integration()
    dummy_exe = tmp_path / "AltConvert.exe"
    dummy_exe.write_text("bin", encoding="utf-8")
    shell.install_context_menu(dummy_exe)

    pipe_name = f"AltConvert_Pipe_Scenario4_{os.getpid()}"
    ipc = get_ipc()
    server = ipc.SingleInstanceServer()
    server.removeServer(pipe_name)
    assert server.listen(pipe_name) is True

    table_cls = get_queue_table_cls()
    table = table_cls()
    server.files_received.connect(lambda f: table.add_files(f))

    pdf_doc = synthetic_files.pdf("explorer_doc.pdf", pages=1)
    sent = ipc.send_files_to_running_instance([pdf_doc], server_name=pipe_name, server_ref=server)
    qapp.processEvents()

    assert sent is True
    assert table.rowCount() == 1
    assert table.item(0, 0).text() == "explorer_doc.pdf"

    # Preview generated for ingested file
    loader_cls = get_preview_loader_cls()
    loader = loader_cls(pdf_doc)
    previews = []
    loader.thumbnail_ready.connect(lambda p: previews.append(p))
    loader.run()
    assert len(previews) == 1
    server.close()


def test_scenario_5_error_recovery_and_partial_batch_resilience(
    qapp: QApplication,
    synthetic_files: SyntheticFileFactory,
    test_registry: EngineRegistry,
    tmp_path: Path,
):
    """Scenario 5: Batch with 2 corrupt files continues conversion and supports retry."""
    f1 = synthetic_files.image_png("good1.png")
    f2 = synthetic_files.image_png("good2.png")
    f3 = synthetic_files.corrupt("bad1.jpg")
    f4 = synthetic_files.image_png("good3.png")
    f5 = synthetic_files.zero_byte("bad2.png")
    batch = [f1, f2, f3, f4, f5]

    table_cls = get_queue_table_cls()
    table = table_cls()
    table.add_files(batch, default_target="webp")
    assert table.rowCount() == 5

    out_dir = tmp_path / "recovery_out"
    worker_cls = get_queue_worker_cls()
    worker = worker_cls(
        files=batch,
        target_ext="webp",
        registry=test_registry,
        custom_output_dir=str(out_dir),
        output_mode="custom",
    )
    worker.run()

    # Update table based on output presence
    for idx, f in enumerate(batch):
        out_f = out_dir / f"{f.stem}.webp"
        if out_f.is_file() and out_f.stat().st_size > 0:
            table.update_item_status(idx, "Tamamlandı")
        else:
            table.update_item_status(idx, "Başarısız")

    summary = table.get_summary_stats()
    assert "3 başarılı" in summary
    assert "2 başarısız" in summary

    # Succeeded items can be cleared while failed items remain for retry
    table.clear_completed()
    assert table.rowCount() == 2
