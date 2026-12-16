"""End-to-end tests for v1.6 features: PDF Toolkit, Image & Privacy, Pipelines, Watch Folder."""

from __future__ import annotations

import os
from pathlib import Path

import pymupdf
import pytest
from PIL import Image, PngImagePlugin
from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtWidgets import QApplication

from altconvert.cli import run_cli
from altconvert.config import AppConfig
from altconvert.engines import ConversionError
from altconvert.engines.image_tools import (
    inspect_image_metadata_count,
    resize_image,
    strip_image_metadata,
)
from altconvert.engines.pdf_tools import (
    decrypt_pdf,
    encrypt_pdf,
    parse_page_spec,
    reorder_or_delete_pages,
    split_pdf,
    watermark_pdf,
)
from altconvert.i18n import set_language
from altconvert.pipelines import PipelineProfile, default_pipelines, run_pipeline_on_file
from altconvert.registry import create_default_registry
from altconvert.ui.main_window import MainWindow
from altconvert.watch_folder import WatchFolderRule, WatchFolderService


@pytest.fixture(scope="session")
def qapp():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    return QApplication.instance() or QApplication([])


def _make_sample_pdf(path: Path, page_texts: list[str]) -> Path:
    doc = pymupdf.open()
    for text in page_texts:
        page = doc.new_page()
        page.insert_text((72, 100), text, fontsize=18)
    doc.save(str(path))
    doc.close()
    return path


def _make_jpeg_with_exif(path: Path, size: tuple[int, int] = (800, 400)) -> Path:
    img = Image.new("RGB", size, (40, 120, 200))
    exif = img.getexif()
    exif[271] = "SecretCameraMake"
    exif[272] = "Model-X99"
    exif[305] = "GPS-Location-Test"
    img.save(path, format="JPEG", quality=92, exif=exif.tobytes())
    return path


def test_pdf_toolkit_split_reorder_encrypt_decrypt_and_watermark(tmp_path: Path) -> None:
    assert parse_page_spec("1-3, 5", 6) == [0, 1, 2, 4]
    assert parse_page_spec("4, 2-1", 5) == [3, 1, 0]
    with pytest.raises(ConversionError):
        parse_page_spec("1-9", 4)

    src = _make_sample_pdf(
        tmp_path / "book.pdf",
        ["PAGE_ONE", "PAGE_TWO", "PAGE_THREE", "PAGE_FOUR"],
    )

    # Split each page
    split_each = split_pdf(src, tmp_path / "split_each", mode="each")
    assert len(split_each) == 4
    with pymupdf.open(split_each[2]) as d:
        assert "PAGE_THREE" in d[0].get_text("text")

    # Split chunks (2 pages each)
    split_chunks = split_pdf(src, tmp_path / "split_chunks", mode="chunks", chunk_size=2)
    assert len(split_chunks) == 2
    with pymupdf.open(split_chunks[1]) as d:
        assert len(d) == 2

    # Split custom range
    split_range = split_pdf(src, tmp_path / "split_range", mode="range", page_spec="4, 1")
    assert len(split_range) == 1
    with pymupdf.open(split_range[0]) as d:
        assert "PAGE_FOUR" in d[0].get_text("text")
        assert "PAGE_ONE" in d[1].get_text("text")

    # Reorder & Delete
    reordered = tmp_path / "reordered.pdf"
    assert reorder_or_delete_pages(src, reordered, keep_spec="3, 1") == 2
    with pymupdf.open(reordered) as d:
        assert "PAGE_THREE" in d[0].get_text("text")
        assert "PAGE_ONE" in d[1].get_text("text")

    deleted = tmp_path / "deleted.pdf"
    assert reorder_or_delete_pages(src, deleted, delete_spec="2, 4") == 2
    with pymupdf.open(deleted) as d:
        assert len(d) == 2
        assert "PAGE_TWO" not in d[0].get_text("text")
        assert "PAGE_THREE" in d[1].get_text("text")

    with pytest.raises(ConversionError):
        reorder_or_delete_pages(src, tmp_path / "empty.pdf", delete_spec="1-4")

    # Encrypt AES-256 & Decrypt
    locked = tmp_path / "locked.pdf"
    encrypt_pdf(src, locked, user_password="secret123")
    with pymupdf.open(locked) as d:
        assert bool(d.needs_pass) is True
        assert not d.authenticate("wrong")
        assert d.authenticate("secret123")

    unlocked = tmp_path / "unlocked.pdf"
    decrypt_pdf(locked, unlocked, password="secret123")
    with pymupdf.open(unlocked) as d:
        assert not d.needs_pass
        assert len(d) == 4

    # Watermark
    wm_pdf = tmp_path / "watermarked.pdf"
    assert watermark_pdf(src, wm_pdf, text="CONFIDENTIAL", opacity=0.3, angle=45) == 4
    with pymupdf.open(wm_pdf) as d:
        assert "CONFIDENTIAL" in d[0].get_text("text")
        assert "CONFIDENTIAL" in d[3].get_text("text")


def test_image_privacy_strip_exif_png_metadata_and_resize(tmp_path: Path) -> None:
    jpg = _make_jpeg_with_exif(tmp_path / "photo.jpg", size=(800, 400))
    assert inspect_image_metadata_count(jpg) >= 3

    clean_jpg = tmp_path / "photo_clean.jpg"
    w, h = strip_image_metadata(jpg, clean_jpg, quality=90)
    assert (w, h) == (800, 400)
    assert inspect_image_metadata_count(clean_jpg) == 0
    with Image.open(clean_jpg) as im:
        assert len(im.getexif()) == 0

    # PNG text chunk stripping
    png = tmp_path / "meta.png"
    meta = PngImagePlugin.PngInfo()
    meta.add_text("Author", "PrivateUser")
    meta.add_text("GPS", "41.0,29.0")
    Image.new("RGBA", (200, 100), (10, 20, 30, 255)).save(png, pnginfo=meta)
    assert inspect_image_metadata_count(png) >= 2

    clean_png = tmp_path / "meta_clean.png"
    strip_image_metadata(png, clean_png)
    assert inspect_image_metadata_count(clean_png) == 0

    # Aspect-ratio preserving resize (max_width + percentage)
    resized_w = tmp_path / "resized_w.webp"
    rw, rh = resize_image(jpg, resized_w, max_width=200, strip_metadata=True, quality=80)
    assert (rw, rh) == (200, 100)
    assert inspect_image_metadata_count(resized_w) == 0

    resized_pct = tmp_path / "resized_pct.png"
    pw, ph = resize_image(jpg, resized_pct, scale_percent=50)
    assert (pw, ph) == (400, 200)


def test_custom_pipelines_image_chain_and_pdf_watermark_chain(tmp_path: Path) -> None:
    reg = create_default_registry()
    jpg = _make_jpeg_with_exif(tmp_path / "raw_shot.jpg", size=(1000, 500))

    profile_img = PipelineProfile(
        id="web_fast",
        name="Web Fast",
        target_ext="webp",
        strip_metadata=True,
        max_width=400,
        max_height=400,
        quality=80,
    )
    out_webp = run_pipeline_on_file(jpg, profile_img, reg, output_dir=tmp_path / "out")
    assert out_webp.suffix == ".webp" and out_webp.is_file()
    assert inspect_image_metadata_count(out_webp) == 0
    with Image.open(out_webp) as im:
        assert im.size == (400, 200)

    md_file = tmp_path / "spec.md"
    md_file.write_text("# v1.6 Pipeline\n\nEnd-to-end chain test.\n", encoding="utf-8")
    profile_pdf = PipelineProfile(
        id="draft_pdf",
        name="Draft Archive PDF",
        target_ext="pdf",
        compress_pdf=True,
        pdf_dpi=150,
        watermark_text="DRAFT",
    )
    out_pdf = run_pipeline_on_file(md_file, profile_pdf, reg, output_dir=tmp_path / "out")
    assert out_pdf.suffix == ".pdf" and out_pdf.is_file()
    with pymupdf.open(out_pdf) as d:
        txt = d[0].get_text("text")
        assert "v1.6 Pipeline" in txt
        assert "DRAFT" in txt


def test_watch_folder_service_stability_and_auto_conversion(qapp, tmp_path: Path) -> None:
    watch_dir = tmp_path / "incoming"
    out_dir = tmp_path / "converted"
    watch_dir.mkdir()

    # Pre-existing file should be seeded and NOT converted on startup
    old_img = watch_dir / "already_here.png"
    Image.new("RGB", (40, 40), "gray").save(old_img)

    rule = WatchFolderRule(
        id="w1",
        name="AutoWebP",
        source_dir=str(watch_dir),
        output_dir=str(out_dir),
        extensions=["png", "jpg"],
        target_ext="webp",
        pipeline_id="web_webp",
        enabled=True,
    )
    cfg = AppConfig(
        pipelines=[p.to_dict() for p in default_pipelines()],
        watch_folders=[rule.to_dict()],
    )
    reg = create_default_registry()
    svc = WatchFolderService(cfg, reg, poll_interval_ms=5000)
    svc._seed_existing_files()

    # Existing file is ignored
    assert svc.collect_ready_jobs(require_stability=False) == []

    # Drop a new EXIF-laden photo into watched folder
    new_jpg = _make_jpeg_with_exif(watch_dir / "dropped.jpg", size=(600, 300))

    # First stability poll records signature; second poll marks it ready
    assert svc.collect_ready_jobs(require_stability=True) == []
    ready = svc.collect_ready_jobs(require_stability=True)
    assert len(ready) == 1 and ready[0][0] == new_jpg

    # Reset processed to test full async QThread worker execution via scan_now()
    svc._processed.pop((rule.id, str(new_jpg.resolve())), None)
    converted: list[tuple[str, str, str]] = []
    loop = QEventLoop()

    def _on_conv(src_s: str, dst_s: str, rule_name: str) -> None:
        converted.append((src_s, dst_s, rule_name))

    svc.file_converted.connect(_on_conv)
    assert svc.scan_now(require_stability=False) == 1
    if svc._worker is not None:
        svc._worker.finished.connect(loop.quit)
    QTimer.singleShot(5000, loop.quit)
    loop.exec()
    svc.stop()
    qapp.processEvents()

    assert len(converted) == 1
    out_path = Path(converted[0][1])
    assert out_path.is_file() and out_path.suffix == ".webp"
    assert inspect_image_metadata_count(out_path) == 0
    # Second scan must not re-process the same file
    assert svc.collect_ready_jobs(require_stability=False) == []


def test_v16_cli_pdf_tools_image_tools_and_pipeline(tmp_path: Path, capsys) -> None:
    pdf = _make_sample_pdf(tmp_path / "cli.pdf", ["ONE", "TWO", "THREE"])
    wm_out = tmp_path / "cli_wm.pdf"
    assert (
        run_cli(["pdf-tools", "watermark", str(pdf), "--text", "SAMPLE", "--output", str(wm_out)])
        == 0
    )
    assert wm_out.is_file()

    locked = tmp_path / "cli_lock.pdf"
    assert (
        run_cli(["pdf-tools", "encrypt", str(pdf), "--password", "pw1", "--output", str(locked)])
        == 0
    )
    unlocked = tmp_path / "cli_unlock.pdf"
    assert (
        run_cli(
            ["pdf-tools", "decrypt", str(locked), "--password", "pw1", "--output", str(unlocked)]
        )
        == 0
    )
    assert unlocked.is_file()

    jpg = _make_jpeg_with_exif(tmp_path / "cli_img.jpg", size=(500, 250))
    img_out_dir = tmp_path / "img_out"
    assert (
        run_cli(
            [
                "image-tools",
                str(jpg),
                "--strip-metadata",
                "--max-width",
                "200",
                "--target",
                "webp",
                "--output-dir",
                str(img_out_dir),
            ]
        )
        == 0
    )
    out_webp = img_out_dir / "cli_img.webp"
    assert out_webp.is_file()
    assert inspect_image_metadata_count(out_webp) == 0

    assert run_cli(["pipeline", "list"]) == 0
    assert "web_webp" in capsys.readouterr().out
    pipe_out_dir = tmp_path / "pipe_out"
    assert (
        run_cli(["pipeline", "run", "web_webp", str(jpg), "--output-dir", str(pipe_out_dir)]) == 0
    )
    assert (pipe_out_dir / "cli_img.webp").is_file()


def test_tools_hub_ui_three_languages_and_profiles(qapp, tmp_path: Path) -> None:
    reg = create_default_registry()
    cfg = AppConfig(ui_language="en", first_run_completed=True)
    win = MainWindow(cfg, reg)
    try:
        win.switch_tab(win.TAB_TOOLS)
        assert win._nav_tools_btn.text() == "Tools"
        assert win._tools_page._tabs.tabText(0) == "PDF Toolkit"
        assert win._tools_page._tabs.tabText(3) == "Watch Folders"

        cfg.ui_language = "es"
        win.apply_language()
        assert win._nav_tools_btn.text() == "Herramientas"
        assert win._tools_page._tabs.tabText(0) == "Herramientas PDF"

        cfg.ui_language = "tr"
        win.apply_language()
        assert win._nav_tools_btn.text() == "Araçlar"
        assert win._tools_page._tabs.tabText(0) == "PDF Araçları"

        # Verify PDF loader in UI updates page info when language changes
        sample_pdf = _make_sample_pdf(tmp_path / "ui.pdf", ["A", "B"])
        win._tools_page.load_pdf(sample_pdf)
        assert "2 sayfa" in win._tools_page._pdf_info_lbl.text()

        cfg.ui_language = "en"
        win.apply_language()
        assert "2 pages" in win._tools_page._pdf_info_lbl.text()

        cfg.ui_language = "es"
        win.apply_language()
        assert "2 páginas" in win._tools_page._pdf_info_lbl.text()
    finally:
        set_language("tr")
        win.prepare_force_quit()
        win.close()


def test_audit_regression_fixes_watermark_tiff_ffmpeg_watch_and_partial_batch(
    qapp, tmp_path: Path, monkeypatch
) -> None:
    """Cover Unicode PDF watermark, TIFF meta=0, FFmpeg preset, Watch overlap, partial batch."""
    from altconvert.engines.ffmpeg_engine import FFmpegEngine
    from altconvert.engines.image_tools import process_image
    from altconvert.engines.pdf_tools import watermark_pdf
    from altconvert.pipelines import PipelineProfile, _atomic_move_file

    # 1. PDF watermark preserves Turkish / Unicode characters (no '·' garbling)
    pdf = _make_sample_pdf(tmp_path / "uni.pdf", ["Hello"])
    wm_out = tmp_path / "uni_wm.pdf"
    assert watermark_pdf(pdf, wm_out, text="GİZLİ ŞİRKET ÇĞİÖŞÜ") == 1
    with pymupdf.open(wm_out) as doc:
        extracted = doc[0].get_text()
    for ch in ("İ", "Ş", "Ğ", "Ç", "Ö", "Ü"):
        assert ch in extracted, f"Missing Unicode glyph {ch!r} in watermark: {extracted!r}"

    # 2. TIFF strip_metadata=True reports 0 privacy metadata (structural IFD tags ignored)
    rgba = tmp_path / "rgba.png"
    Image.new("RGBA", (32, 32), (10, 20, 30, 200)).save(rgba)
    out_tiff = tmp_path / "clean.tiff"
    process_image(rgba, out_tiff, strip_metadata=True)
    assert inspect_image_metadata_count(out_tiff) == 0

    # 3. FFmpegEngine.build_command applies video_quality_preset CRF when provided
    ff = FFmpegEngine()
    cmd_small = ff.build_command(
        tmp_path / "in.mov", tmp_path / "out.mp4", video_quality_preset="small"
    )
    assert "-crf" in cmd_small and cmd_small[cmd_small.index("-crf") + 1] == "30"
    cmd_high = ff.build_command(
        tmp_path / "in.mov", tmp_path / "out.webm", video_quality_preset="high"
    )
    assert "libvpx-vp9" in cmd_high and cmd_high[cmd_high.index("-crf") + 1] == "21"

    # 4. Cross-device fallback in _atomic_move_file handles WinError 17 / EXDEV cleanly
    src_f = tmp_path / "stage.bin"
    dst_f = tmp_path / "final.bin"
    src_f.write_bytes(b"payload-123")
    real_replace = __import__("os").replace

    def _fake_exdev(a, b):
        if Path(a) == src_f:
            err = OSError("Cross-device link")
            err.errno = __import__("errno").EXDEV
            raise err
        return real_replace(a, b)

    monkeypatch.setattr("altconvert.pipelines.os.replace", _fake_exdev)
    _atomic_move_file(src_f, dst_f)
    assert dst_f.read_bytes() == b"payload-123"
    assert not src_f.exists()

    # 5. WatchFolderRule detects overlapping output_dir == source_dir or parent dir
    watch_dir = tmp_path / "watched"
    watch_dir.mkdir()
    r_same = WatchFolderRule(source_dir=str(watch_dir), output_dir=str(watch_dir))
    r_parent = WatchFolderRule(source_dir=str(watch_dir), output_dir=str(tmp_path))
    r_sub = WatchFolderRule(source_dir=str(watch_dir), output_dir=str(watch_dir / "out"))
    assert r_same.has_overlapping_output_dir() is True
    assert r_parent.has_overlapping_output_dir() is True
    assert r_sub.has_overlapping_output_dir() is False

    # 6. ToolsHub partial-batch resilience: 1 bad image + 1 good image still converts good one
    good_img = _make_jpeg_with_exif(tmp_path / "good.jpg", size=(100, 80))
    bad_img = tmp_path / "broken.jpg"
    bad_img.write_bytes(b"not-a-valid-jpeg")
    cfg = AppConfig(ui_language="en", first_run_completed=True)
    monkeypatch.setattr(AppConfig, "save", lambda self: None)
    reg = create_default_registry()
    win = MainWindow(cfg, reg)
    try:
        # WatchFolder UI rejects same source/output dir with warning status
        win._tools_page._watch_src_edit.setText(str(watch_dir))
        win._tools_page._watch_dst_edit.setText(str(watch_dir))
        before_rules = len(cfg.watch_folders)
        win._tools_page._add_watch_rule()
        assert len(cfg.watch_folders) == before_rules

        # Partial batch on image tools
        win._tools_page.add_images([bad_img, good_img])
        loop = QEventLoop()
        toasts: list[tuple[str, str]] = []

        def _on_toast(msg: str, kind: str, _out: object) -> None:
            toasts.append((msg, kind))
            if kind in ("success", "error"):
                loop.quit()

        win._tools_page.toast_requested.connect(_on_toast)
        win._tools_page._run_image_batch()
        QTimer.singleShot(5000, loop.quit)
        loop.exec()
        assert (tmp_path / "good_clean.jpg").is_file()
        assert any("1 done, 1 failed" in msg for msg, _ in toasts), toasts

        # Pipeline profile partial batch
        prof = PipelineProfile(id="p_test", name="PTest", target_ext="webp", strip_metadata=True)
        toasts.clear()
        loop2 = QEventLoop()
        win._tools_page.toast_requested.disconnect(_on_toast)

        def _on_toast2(msg: str, kind: str, _out: object) -> None:
            toasts.append((msg, kind))
            if kind in ("success", "error"):
                loop2.quit()

        win._tools_page.toast_requested.connect(_on_toast2)
        win._tools_page._run_pipeline_paths(prof, [bad_img, good_img])
        QTimer.singleShot(5000, loop2.quit)
        loop2.exec()
        assert (tmp_path / "good.webp").is_file()
        assert any("1 done, 1 failed" in msg for msg, _ in toasts), toasts
    finally:
        set_language("tr")
        win.prepare_force_quit()
        win.close()
