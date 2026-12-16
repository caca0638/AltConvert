"""Regression tests for all Critical/High security, engine, CLI, and UI/UX fixes."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

import pandas as pd
import pymupdf
from PIL import Image
from PySide6.QtCore import QRect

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
