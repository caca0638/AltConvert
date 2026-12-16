"""Regression tests for all Critical/High security, engine, CLI, and UI/UX fixes."""

from __future__ import annotations

import json
from functools import partial
from pathlib import Path
from unittest.mock import patch

import pandas as pd
import pymupdf
import pytest
from PIL import Image
from PySide6.QtCore import QEventLoop, QRect, QTimer

from altconvert.cli import run_cli
from altconvert.config import AppConfig
from altconvert.crash_report import anonymize_text
from altconvert.detector import filter_existing_files, is_cloud_only_file
from altconvert.engines import ConversionError
from altconvert.engines.image_tools import process_image
from altconvert.engines.ocr_engine import sanitize_ocr_language
from altconvert.engines.ocr_providers import DEFAULT_OLLAMA_URL, normalize_ollama_url
from altconvert.engines.pandas_engine import _prepare_df_for_excel
from altconvert.i18n import set_language
from altconvert.pipelines import PipelineProfile, run_pipeline_on_file
from altconvert.registry import create_default_registry
from altconvert.ui.main_window import MainWindow
from altconvert.ui.ocr_tab import OcrStudioWidget
from altconvert.ui.queue_table import ConversionQueueTable
from altconvert.ui.theme import build_app_palette, build_app_stylesheet
from altconvert.ui.tools_tab import ToolsHubWidget
from altconvert.watch_folder import WatchFolderRule, execute_watch_rule_on_file


def test_ocr_language_sanitization_blocks_powershell_curly_quotes() -> None:
    payload = "tr\u2019;whoami;\u2018"
    assert sanitize_ocr_language(payload) == "auto"
    assert sanitize_ocr_language("tr-TR") == "tr-TR"
    assert sanitize_ocr_language("tur+eng") == "tur+eng"


def test_ollama_url_loopback_enforced_by_default() -> None:
    assert normalize_ollama_url("http://evil.example.com:11434") == DEFAULT_OLLAMA_URL
    assert normalize_ollama_url("http://127.0.0.1:11434/") == "http://127.0.0.1:11434"
    assert normalize_ollama_url("http://localhost:11434") == "http://localhost:11434"
    assert (
        normalize_ollama_url("http://192.168.1.10:11434", allow_remote=True)
        == "http://192.168.1.10:11434"
    )


def test_config_rejects_malicious_ocr_lang_and_remote_ollama(isolated_appdata: Path) -> None:
    cfg_path = isolated_appdata / "AltConvert" / "settings.json"
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    cfg_path.write_text(
        json.dumps(
            {
                "ocr_language": "tr\u2019;calc;\u2018",
                "ollama_base_url": "https://attacker.invalid/api",
            }
        ),
        encoding="utf-8",
    )
    cfg = AppConfig.load()
    assert cfg.ocr_language == "auto"
    assert cfg.ollama_base_url == DEFAULT_OLLAMA_URL


def test_is_cloud_only_file_false_for_missing_path(tmp_path: Path) -> None:
    missing = tmp_path / "does_not_exist.pdf"
    assert is_cloud_only_file(missing) is False


def test_filter_existing_files_case_insensitive_dedup(tmp_path: Path) -> None:
    f = tmp_path / "Sample.TXT"
    f.write_text("hi", encoding="utf-8")
    out = filter_existing_files([str(f), str(tmp_path / "sample.txt")])
    assert len(out) == 1


def test_pandas_excel_sanitizes_stringdtype_and_duplicate_columns() -> None:
    df = pd.DataFrame(
        [["ok\x00bad", "val\x07end"], ["clean", "text"]],
        columns=["Col", "Col"],
    )
    cleaned = _prepare_df_for_excel(pd, df)
    assert cleaned.iloc[0, 0] == "okbad"
    assert cleaned.iloc[0, 1] == "valend"


def test_image_tools_orientation_no_double_rotate_and_palette_safe(tmp_path: Path) -> None:
    # Wide 40x20 image tagged with EXIF Orientation=6 (90 deg CW -> becomes 20x40)
    src = tmp_path / "exif_rot.jpg"
    im = Image.new("RGB", (40, 20), (20, 120, 220))
    exif = im.getexif()
    exif[274] = 6
    im.save(src, format="JPEG", exif=exif.tobytes())

    dst = tmp_path / "exif_rot_keep.jpg"
    w, h = process_image(src, dst, strip_metadata=False)
    assert (w, h) == (20, 40)
    with Image.open(dst) as saved:
        assert saved.size == (20, 40)
        assert saved.getexif().get(274, 1) == 1

    # Palette ("P") PNG with transparency
    p_src = tmp_path / "pal.png"
    p_im = Image.new("P", (16, 16))
    p_im.putpalette([i % 256 for i in range(768)])
    p_im.save(p_src, format="PNG", transparency=0)
    p_dst = tmp_path / "pal_out.png"
    pw, ph = process_image(p_src, p_dst, strip_metadata=True)
    assert (pw, ph) == (16, 16)
    assert p_dst.is_file()


def test_pipeline_multipage_pdf_to_png_returns_first_page(tmp_path: Path) -> None:
    pdf_path = tmp_path / "multi.pdf"
    doc = pymupdf.open()
    doc.new_page().insert_text((50, 50), "Page 1")
    doc.new_page().insert_text((50, 50), "Page 2")
    doc.save(pdf_path)
    doc.close()

    prof = PipelineProfile(id="pdf_png", name="PDF PNG", target_ext="png")
    reg = create_default_registry()
    out = run_pipeline_on_file(pdf_path, prof, reg, output_dir=tmp_path / "out")
    assert out.is_file()
    assert out.suffix.lower() == ".png"


def test_cli_missing_local_file_not_misread_as_url(capsys) -> None:
    rc = run_cli(["convert", "definitely_missing_local_file.docx", "--target", "pdf"])
    captured = capsys.readouterr()
    assert rc == 2
    assert "Dosya bulunamadı" in captured.err


def test_cli_image_tools_invalid_int_returns_2(tmp_path: Path, capsys) -> None:
    img = tmp_path / "a.png"
    Image.new("RGB", (10, 10)).save(img)
    rc = run_cli(["image-tools", str(img), "--max-width", "not_a_number"])
    captured = capsys.readouterr()
    assert rc == 2
    assert "--max-width" in captured.err


def test_anonymize_text_handles_spaced_usernames() -> None:
    sample = r'File "C:\Users\John Doe\Desktop\AltConvert\file.py", line 10'
    masked = anonymize_text(sample)
    assert "John Doe" not in masked
    assert r"C:\Users\<USER>\Desktop" in masked


def test_watch_rule_rejects_overlap_and_missing_pipeline(tmp_path: Path) -> None:
    src_dir = tmp_path / "in"
    src_dir.mkdir()
    src_file = src_dir / "doc.txt"
    src_file.write_text("hello", encoding="utf-8")
    reg = create_default_registry()
    cfg = AppConfig()

    overlap = WatchFolderRule(source_dir=str(src_dir), output_dir=str(src_dir), target_ext="pdf")
    try:
        execute_watch_rule_on_file(src_file, overlap, reg, cfg)
        raise AssertionError("Expected ConversionError for overlapping output_dir")
    except ConversionError:
        pass

    missing_pipe = WatchFolderRule(
        source_dir=str(src_dir),
        output_dir=str(tmp_path / "out"),
        pipeline_id="deleted_profile_xyz",
    )
    try:
        execute_watch_rule_on_file(src_file, missing_pipe, reg, cfg)
        raise AssertionError("Expected ConversionError for missing pipeline_id")
    except ConversionError:
        pass


def test_ocr_multi_region_append_unchecked_preserves_all_regions(qapp) -> None:
    cfg = AppConfig()
    reg = create_default_registry()
    studio = OcrStudioWidget(cfg, reg)
    try:
        studio._text_edit.setPlainText("OLD TEXT")
        studio._append_mode_check.setChecked(False)
        studio._replace_next_result = True
        studio._on_region_done(QRect(0, 0, 10, 10), "Region One")
        studio._on_region_done(QRect(10, 0, 10, 10), "Region Two")
        studio._on_region_done(QRect(20, 0, 10, 10), "Region Three")
        final_txt = studio._text_edit.toPlainText()
        assert "OLD TEXT" not in final_txt
        assert "Region One" in final_txt
        assert "Region Two" in final_txt
        assert "Region Three" in final_txt
    finally:
        studio.shutdown()
        studio.close()


def test_tools_profile_edit_updates_in_place_no_duplicate(qapp) -> None:
    cfg = AppConfig()
    reg = create_default_registry()
    hub = ToolsHubWidget(cfg, reg)
    try:
        initial_count = len(hub._get_pipelines())
        hub._pipe_list.setCurrentRow(0)
        orig_id = hub._editing_profile_id
        assert orig_id is not None
        hub._pipe_name_edit.setText("Renamed Builtin Profile")
        hub._save_pipeline_from_form()
        after = hub._get_pipelines()
        assert len(after) == initial_count
        assert any(p.id == orig_id and p.name == "Renamed Builtin Profile" for p in after)

        hub._start_new_pipeline()
        assert hub._editing_profile_id is None
        hub._pipe_name_edit.setText("Brand New Custom")
        hub._save_pipeline_from_form()
        assert len(hub._get_pipelines()) == initial_count + 1
    finally:
        hub.shutdown()
        hub.close()


def test_queue_table_remove_does_not_emit_deleted_file(qapp, tmp_path: Path) -> None:
    f1 = tmp_path / "one.txt"
    f2 = tmp_path / "two.txt"
    f1.write_text("1", encoding="utf-8")
    f2.write_text("2", encoding="utf-8")

    table = ConversionQueueTable()
    emitted: list[object] = []
    table.file_selected.connect(emitted.append)
    table.add_files([f1, f2])
    table.selectRow(0)
    emitted.clear()
    table.remove_by_path(f1)
    assert f1 not in emitted
    table.close()


def test_theme_scroll_dialog_rules_and_ampersand_escaping(qapp) -> None:
    for mode in ("dark", "light"):
        css = build_app_stylesheet(mode)
        assert "QScrollArea > QWidget > QWidget" in css
        assert "QDialog" in css
        assert "QMessageBox" in css
        assert "QTextBrowser" in css
        assert "QSplitter::handle" in css
        pal = build_app_palette(mode)
        assert pal is not None

    cfg = AppConfig(ui_language="en", theme="light")
    reg = create_default_registry()
    set_language("en")
    win = MainWindow(cfg, reg)
    try:
        assert "&&" in win._settings_save_btn.text()
        assert "&&" in win._tools_page._tabs.tabText(1)
        # History empty placeholder uses history.empty
        assert win._history_list.count() == 1
        # Tools toast must not clobber Convert's _last_output_path
        win._last_output_path = Path("convert_out.pdf")
        with patch.object(win, "show_toast"):
            win._on_tools_toast("ok", "success", Path("tools_out.pdf"))
        assert win._last_output_path == Path("convert_out.pdf")
    finally:
        win.prepare_force_quit()
        win.close()


def test_parse_bool_and_none_preprocess_roundtrip() -> None:
    from altconvert.config import parse_bool

    assert parse_bool("false", True) is False
    assert parse_bool("0", True) is False
    assert parse_bool("no", True) is False
    assert parse_bool("off", True) is False
    assert parse_bool("", True) is False
    assert parse_bool("true", False) is True
    assert parse_bool("1", False) is True

    cfg = AppConfig.from_dict(
        {
            "trash_original_after_convert": "false",
            "context_menu_enabled": "0",
            "ocr_preprocess_mode": "none",
        }
    )
    assert cfg.trash_original_after_convert is False
    assert cfg.context_menu_enabled is False
    assert cfg.ocr_preprocess_mode == "none"


def test_web_pdf_and_web_audio_preserve_existing_dst_on_failure(tmp_path: Path) -> None:
    from altconvert.engines import ConversionError
    from altconvert.engines._proc import ProcessResult
    from altconvert.engines.web_audio_engine import WebAudioEngine
    from altconvert.engines.web_pdf_engine import WebPdfEngine

    # Existing PDF must NOT be treated as new output or deleted when Chromium fails
    pdf_dst = tmp_path / "existing.pdf"
    old_pdf = b"%PDF-1.4\n" + (b"0" * 150)
    pdf_dst.write_bytes(old_pdf)
    pdf_engine = WebPdfEngine()
    with (
        patch(
            "altconvert.engines.web_pdf_engine.find_headless_browser",
            return_value="edge.exe",
        ),
        patch(
            "altconvert.engines.web_pdf_engine.run_cancellable_process",
            return_value=ProcessResult(returncode=1, stdout="", stderr="crash"),
        ),
        pytest.raises(ConversionError),
    ):
        pdf_engine.convert_url_to_pdf("https://example.com", pdf_dst)
    assert pdf_dst.read_bytes() == old_pdf

    def browser_leaves_partial(cmd, *, exit_code, **kwargs):
        output = next(arg.split("=", 1)[1] for arg in cmd if arg.startswith("--print-to-pdf="))
        Path(output).write_bytes(b"%PDF-1.4\n" + b"0" * 150)
        return ProcessResult(returncode=exit_code, stdout="", stderr="crash")

    for browser_exit_code in (1, 0):
        with (
            patch(
                "altconvert.engines.web_pdf_engine.find_headless_browser", return_value="edge.exe"
            ),
            patch(
                "altconvert.engines.web_pdf_engine.run_cancellable_process",
                side_effect=partial(browser_leaves_partial, exit_code=browser_exit_code),
            ),
            pytest.raises(ConversionError),
        ):
            pdf_engine.convert_url_to_pdf("https://example.com", pdf_dst)
        assert pdf_dst.read_bytes() == old_pdf
        assert not list(tmp_path.glob(".altconvert_webpdf_*"))

    # Existing MP3 must NOT be deleted when yt-dlp fails
    mp3_dst = tmp_path / "existing.mp3"
    old_mp3 = b"ID3-existing-audio"
    mp3_dst.write_bytes(old_mp3)
    audio_engine = WebAudioEngine()
    with (
        patch(
            "altconvert.engines.web_audio_engine.find_ytdlp_executable",
            return_value=Path("yt-dlp.exe"),
        ),
        patch(
            "altconvert.engines.web_audio_engine.find_ffmpeg_executable",
            return_value=Path("ffmpeg.exe"),
        ),
        patch(
            "altconvert.engines.web_audio_engine.run_cancellable_process",
            return_value=ProcessResult(returncode=1, stdout="", stderr="network error"),
        ),
        pytest.raises(ConversionError),
    ):
        audio_engine.convert_url_to_mp3("https://example.com/watch?v=1", mp3_dst)
    assert mp3_dst.read_bytes() == old_mp3


def test_watch_folder_scan_now_include_seeded_reload_and_missing_file(
    qapp, tmp_path: Path
) -> None:
    from altconvert.watch_folder import WatchFolderRule, WatchFolderService, _WatchJobWorker

    src_dir = tmp_path / "inbox"
    out_dir = tmp_path / "outbox"
    src_dir.mkdir()
    existing = src_dir / "old.md"
    existing.write_text("# Old", encoding="utf-8")

    rule = WatchFolderRule(
        id="r1",
        source_dir=str(src_dir),
        extensions=["md"],
        target_ext="txt",
        output_dir=str(out_dir),
    )
    cfg = AppConfig(watch_folders=[rule.to_dict()])
    reg = create_default_registry()
    svc = WatchFolderService(cfg, reg)
    try:
        svc._seed_existing_files()
        # Default scan_now skips seeded pre-existing files
        assert svc.scan_now(require_stability=False) == 0
        # UI "Scan Now" passes include_seeded=True -> processes existing files
        with patch.object(svc, "_launch_jobs") as mock_launch:
            assert svc.scan_now(require_stability=False, include_seeded=True) == 1
            assert mock_launch.called

        # reload_rules must not swallow a new file dropped in an already-known rule
        new_file = src_dir / "brand_new.md"
        new_file.write_text("# New", encoding="utf-8")
        svc.reload_rules()
        with patch.object(svc, "_launch_jobs") as mock_launch:
            assert svc.scan_now(require_stability=False) == 1
            assert mock_launch.called
    finally:
        svc.stop()

    # Missing file before stat() in _WatchJobWorker must still emit batch_done and finish rest
    good_file = src_dir / "good.md"
    good_file.write_text("# Good", encoding="utf-8")
    missing_file = src_dir / "vanished.md"
    worker = _WatchJobWorker(
        [(missing_file, rule), (good_file, rule)], reg, cfg
    )
    failed: list[str] = []
    converted: list[str] = []
    done_flag: list[bool] = []
    worker.item_failed.connect(lambda p, _e, _r: failed.append(p))
    worker.item_succeeded.connect(lambda p, _d, _r: converted.append(p))
    worker.batch_done.connect(lambda: done_flag.append(True))
    worker.run()
    assert done_flag == [True]
    assert str(missing_file) in failed
    assert str(good_file) in converted


def test_queue_table_turkish_dotted_i_status_inference() -> None:
    from altconvert.ui.queue_table import _infer_status_key

    assert _infer_status_key("İptal Edildi") == "cancelled"
    assert _infer_status_key("İşleniyor") == "running"
    assert _infer_status_key("FAILED") == "error"
    assert _infer_status_key("RUNNING") == "running"
    assert _infer_status_key("İşleniyor (%50)") == "running"


def test_ocr_tesseract_lang_map_and_winrt_explicit_error(tmp_path: Path) -> None:
    from altconvert.engines.ocr_engine import OcrEngine, _resolve_tesseract_lang

    assert _resolve_tesseract_lang("tr-TR") == "tur+eng"
    assert _resolve_tesseract_lang("en-US") == "eng"
    assert _resolve_tesseract_lang("es-ES") == "spa+eng"
    assert _resolve_tesseract_lang("de-DE") == "deu+eng"
    assert _resolve_tesseract_lang("fr-FR") == "fra+eng"

    img = tmp_path / "a.png"
    img.write_bytes(b"png")
    eng = OcrEngine(provider="winrt")
    with (
        patch(
            "altconvert.engines.ocr_engine.run_windows_ocr_batch",
            side_effect=RuntimeError("winrt boom"),
        ),
        patch.object(eng, "_check_tesseract", return_value=True),
        patch("altconvert.engines.ocr_engine.run_tesseract_ocr_single") as mock_tess,
        pytest.raises(RuntimeError, match="winrt boom"),
    ):
        eng._get_ocr_results([img])
    mock_tess.assert_not_called()


def test_cli_pdf_tools_unknown_flag_pipeline_defaults_and_merge_urls(
    tmp_path: Path, capsys
) -> None:
    # 1. pdf-tools rejects unknown flags with exit code 2
    sample_pdf = tmp_path / "doc.pdf"
    sample_pdf.write_bytes(b"%PDF-1.4")
    rc = run_cli(["pdf-tools", "split", str(sample_pdf), "--bogus-flag"])
    assert rc == 2
    assert run_cli(["pdf-tools", "reorder", str(sample_pdf), "--output", "--bogus"]) == 2

    # 2. pipeline list preserves default profiles alongside custom ones
    cfg = AppConfig.load()
    cfg.pipelines = [
        {
            "id": "custom_one",
            "name": "Custom Profile",
            "target_ext": "webp",
            "strip_metadata": True,
        }
    ]
    cfg.save()
    rc2 = run_cli(["pipeline", "list"])
    assert rc2 == 0
    out_text = capsys.readouterr().out
    assert "custom_one" in out_text
    assert "web_webp" in out_text
    assert "audio_mp3" in out_text

    # 3. convert --merge with local files and a URL converts both without dropping the URL
    img1 = tmp_path / "p1.png"
    img2 = tmp_path / "p2.png"
    Image.new("RGB", (40, 40), color="red").save(img1)
    Image.new("RGB", (40, 40), color="blue").save(img2)
    out_dir = tmp_path / "out"
    out_dir.mkdir()
    with (
        patch("altconvert.engines.web_pdf_engine.WebPdfEngine.is_available", return_value=True),
        patch(
            "altconvert.engines.web_pdf_engine.WebPdfEngine.convert_url_to_pdf"
        ) as mock_url,
    ):
        def _fake_url(_url: str, dst: Path, **_kw: object) -> None:
            dst.write_bytes(b"%PDF-1.4\n" + b"0" * 120)

        mock_url.side_effect = _fake_url
        rc3 = run_cli(
            [
                "convert",
                str(img1),
                str(img2),
                "https://example.com/page",
                "--target",
                "pdf",
                "--merge",
                "--output-dir",
                str(out_dir),
            ]
        )
    assert rc3 == 0
    assert mock_url.called


def test_ui_tray_menu_ref_ocr_worker_race_tools_status_and_reveal_dir(
    qapp, tmp_path: Path
) -> None:
    from altconvert.ui.main_window import _reveal_in_explorer
    from altconvert.ui.ocr_tab import OcrStudioWidget
    from altconvert.ui.tray import AltConvertTray
    from altconvert.watch_folder import WatchFolderService

    # 1. Tray retains strong reference to QMenu
    cfg = AppConfig()
    reg = create_default_registry()
    tray = AltConvertTray(cfg, reg)
    assert hasattr(tray, "_menu") and tray._menu is not None
    tray.hide()

    # 2. _reveal_in_explorer opens directory itself (not parent)
    target_dir = tmp_path / "AltConvertLogs"
    target_dir.mkdir()
    with patch("altconvert.ui.main_window.subprocess.Popen") as mock_popen:
        _reveal_in_explorer(target_dir)
    mock_popen.assert_called_once_with(["explorer", str(target_dir)])

    # 3. ToolsHubWidget connects WatchFolderService.status_changed
    hub = ToolsHubWidget(cfg, reg)
    svc = WatchFolderService(cfg, reg)
    try:
        hub.set_watch_service(svc)
        svc.status_changed.emit("Watch Folder: Watching")
        assert hub._status_lbl.text() == "Watch Folder: Watching"
    finally:
        svc.stop()
        hub.shutdown()
        hub.close()

    # 4. OcrStudioWidget has handwriting_vlm combo item and ignores stale worker signals
    ocr_tab = OcrStudioWidget(cfg, reg)
    try:
        assert ocr_tab._preprocess_combo.findData("handwriting_vlm") >= 0
        ocr_tab._text_edit.setPlainText("NEW FILE TEXT")
        stale_sender = object()
        ocr_tab._worker = None
        with patch.object(ocr_tab, "sender", return_value=stale_sender):
            ocr_tab._on_worker_text("OLD STALE TEXT", None)
        assert ocr_tab._text_edit.toPlainText() == "NEW FILE TEXT"
    finally:
        ocr_tab.shutdown()
        ocr_tab.close()

    # 5. MainWindow blocks _remove_selected_file while batch is running
    win = MainWindow(cfg, reg)
    try:
        sample = tmp_path / "keep.txt"
        sample.write_text("hi", encoding="utf-8")
        win.set_files([sample])
        win._queue_table.selectRow(0)
        win._batch_running = True
        win._remove_selected_file()
        assert len(win._queue_table.get_files()) == 1
    finally:
        win.prepare_force_quit()
        win.close()


def test_multipage_cli_overwrite_rolls_back_and_handles_brackets(tmp_path: Path) -> None:
    src = tmp_path / "scan[1].pdf"
    with pymupdf.open() as pdf:
        pdf.new_page(width=72, height=72)
        pdf.new_page(width=72, height=72)
        pdf.save(src)

    first = tmp_path / "scan[1]_s1.png"
    second = tmp_path / "scan[1]_s2.png"
    first.write_bytes(b"previous page one")
    second.write_bytes(b"previous page two")
    replace = Path.replace

    def fail_second_page(path: Path, target: Path) -> Path:
        if target == second:
            raise PermissionError("second page is locked")
        return replace(path, target)

    args = ["convert", str(src), "--target", "png", "--overwrite", "--json"]
    with patch.object(Path, "replace", fail_second_page):
        assert run_cli(args) == 1
    assert first.read_bytes() == b"previous page one"
    assert second.read_bytes() == b"previous page two"
    assert run_cli(args) == 0
    assert first.read_bytes().startswith(b"\x89PNG")
    assert second.read_bytes().startswith(b"\x89PNG")


def test_truncated_markdown_preserves_destination(tmp_path: Path) -> None:
    from altconvert.engines.markdown_engine import MarkdownEngine

    src = tmp_path / "long.md"
    src.write_text("Paragraph of text.\n\n" * 150, encoding="utf-8")
    dst = tmp_path / "long.pdf"
    dst.write_bytes(b"previous PDF")
    with (
        patch("altconvert.engines.markdown_engine._MAX_MD_PDF_PAGES", 1),
        pytest.raises(ConversionError),
    ):
        MarkdownEngine().convert(src, dst)
    assert dst.read_bytes() == b"previous PDF"


def test_empty_pdf_ocr_and_blank_text_are_not_successful(tmp_path: Path) -> None:
    from altconvert.engines.ocr_engine import OcrEngine, OcrPageResult
    from altconvert.worker import _output_verified

    src = tmp_path / "scan.pdf"
    with pymupdf.open() as pdf:
        pdf.new_page(width=72, height=72)
        pdf.new_page(width=72, height=72)
        pdf.save(src)
    dst = tmp_path / "scan.txt"
    engine = OcrEngine()
    with (
        patch.object(engine, "_get_ocr_results", return_value=[OcrPageResult(text=" ")] * 2),
        patch.object(engine, "_maybe_escalate_page_to_vlm", return_value=OcrPageResult(text=" ")),
        pytest.raises(ConversionError),
    ):
        engine.convert(src, dst)
    assert src.exists()
    assert not dst.exists()
    dst.write_text("\n\n", encoding="utf-8")
    assert not _output_verified(dst)


def test_watch_manual_scan_retries_failed_job(qapp, tmp_path: Path) -> None:
    from altconvert.watch_folder import WatchFolderService

    src_dir = tmp_path / "inbox"
    src_dir.mkdir()
    src = src_dir / "a.md"
    src.write_text("Example", encoding="utf-8")
    rule = WatchFolderRule(
        id="retry", source_dir=str(src_dir), output_dir=str(tmp_path / "out"), extensions=["md"]
    )
    cfg = AppConfig(watch_folders=[rule.to_dict()])
    service = WatchFolderService(cfg, create_default_registry())
    try:
        with patch(
            "altconvert.watch_folder.execute_watch_rule_on_file",
            side_effect=[ConversionError("temporary failure"), tmp_path / "result.txt"],
        ):
            for _ in range(2):
                assert service.scan_now() == 1
                loop = QEventLoop()
                assert service._worker is not None
                service._worker.finished.connect(loop.quit)
                timeout = QTimer()
                timeout.setSingleShot(True)
                timeout.timeout.connect(loop.quit)
                timeout.start(5000)
                loop.exec()
                timeout.stop()
                assert service._worker is None
                assert service.collect_ready_jobs(require_stability=False) == []
        assert service.scan_now() == 0
    finally:
        service.stop()


def test_batch_cleanup_restores_row_actions_after_last_worker(qapp, tmp_path: Path) -> None:
    from types import SimpleNamespace
    from unittest.mock import Mock

    from PySide6.QtWidgets import QPushButton

    from main import AltConvertApp

    table = ConversionQueueTable()
    src = tmp_path / "queued.pdf"
    table.add_files([src])
    table.set_row_removal_enabled(False)
    table.set_row_output(str(src), tmp_path / "converted.pdf")
    button = table.cellWidget(0, 5).findChild(QPushButton, "QueueRemoveBtn")
    assert not button.isEnabled()
    button.click()
    assert table.rowCount() == 1

    first, last = Mock(), Mock()
    reset = Mock(side_effect=lambda: table.set_row_removal_enabled(True))
    app = SimpleNamespace(
        _workers=[first],
        _url_workers=[last],
        main_window=SimpleNamespace(reset_batch_controls=reset),
    )
    AltConvertApp._cleanup_worker(app, app._workers, first)
    reset.assert_not_called()
    AltConvertApp._cleanup_worker(app, app._url_workers, last)
    reset.assert_called_once()
    assert button.isEnabled()


def test_ocr_probe_timeout_does_not_poison_availability_cache() -> None:
    import subprocess

    from altconvert.engines.ocr_engine import OcrEngine

    eng = OcrEngine()
    OcrEngine.reset_availability_cache()
    try:
        with (
            patch(
                "altconvert.engines.ocr_engine.subprocess.run",
                side_effect=subprocess.TimeoutExpired(cmd="powershell", timeout=15),
            ),
            patch.object(eng, "_check_tesseract", return_value=False),
            patch.object(eng, "_check_ollama_ocr", return_value=False),
        ):
            assert eng.is_available() is False
            assert OcrEngine._availability_cache is None
    finally:
        OcrEngine.reset_availability_cache()
