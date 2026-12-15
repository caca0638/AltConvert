"""Release-readiness, i18n (TR/EN/ES), quality wiring, CLI, security, and hygiene tests."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pymupdf
import pytest
from PIL import Image
from PySide6.QtWidgets import QApplication

from altconvert import __author__, __license__, __version__
from altconvert.cli import run_cli
from altconvert.config import AppConfig
from altconvert.crash_report import (
    anonymize_text,
    collect_diagnostics,
    format_diagnostics_text,
    parse_semver,
)
from altconvert.engines.ffmpeg_engine import FFmpegEngine
from altconvert.engines.pymupdf_engine import compress_pdf
from altconvert.i18n import (
    SUPPORTED_LANGUAGES,
    load_catalog,
    set_language,
    t,
)
from altconvert.registry import create_default_registry
from altconvert.ui.downloader import _parse_sha256_sums, _validate_download_url
from altconvert.ui.main_window import MainWindow, _collect_supported_files_from_dir
from altconvert.ui.onboarding import OnboardingDialog


@pytest.fixture(scope="session")
def qapp():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    return QApplication.instance() or QApplication([])


def test_i18n_tr_en_es_key_parity_and_switching(qapp) -> None:
    catalogs = {lang: load_catalog(lang) for lang in SUPPORTED_LANGUAGES}
    assert set(catalogs.keys()) == {"tr", "en", "es"}
    base_keys = set(catalogs["en"].keys())
    assert len(base_keys) >= 50
    for lang, cat in catalogs.items():
        assert set(cat.keys()) == base_keys, f"Locale key mismatch in {lang}"
        for k, v in cat.items():
            assert v.strip(), f"Empty translation for {lang}:{k}"

    reg = create_default_registry()
    cfg = AppConfig(ui_language="en", first_run_completed=True)
    win = MainWindow(cfg, reg)
    try:
        assert win._nav_convert_btn.text() == "Convert"
        assert win._nav_settings_btn.text() == "Settings"
        assert win._convert_header_lbl.text() == "Convert Files"
        assert win._pick_files_btn.text() == "Add Files..."
        assert win._history_header_lbl.text() == "Conversion History"
        assert win._engines_header_lbl.text() == "Engines & Format Support"
        assert win._queue_table.horizontalHeaderItem(0).text() == "File"

        cfg.ui_language = "es"
        win.apply_language()
        assert win._nav_convert_btn.text() == "Convertir"
        assert win._nav_settings_btn.text() == "Ajustes"
        assert win._convert_header_lbl.text() == "Convertir Archivos"
        assert win._pick_files_btn.text() == "Archivos..."
        assert win._history_header_lbl.text() == "Historial de Conversiones"
        assert win._engines_header_lbl.text() == "Motores y Formatos Compatibles"
        assert win._queue_table.horizontalHeaderItem(0).text() == "Archivo"

        cfg.ui_language = "tr"
        win.apply_language()
        assert win._nav_convert_btn.text() == "Dönüştür"
        assert win._nav_settings_btn.text() == "Ayarlar"
        assert win._convert_header_lbl.text() == "Dosya Dönüştür"
        assert win._queue_table.horizontalHeaderItem(0).text() == "Dosya"
    finally:
        set_language("tr")
        win.prepare_force_quit()
        win.close()


@pytest.mark.parametrize("lang", ["tr", "en", "es"])
def test_main_window_buttons_not_clipped_in_all_three_languages(qapp, lang: str) -> None:
    reg = create_default_registry()
    cfg = AppConfig(ui_language=lang, first_run_completed=True)
    set_language(lang)
    win = MainWindow(cfg, reg)
    try:
        win.resize(980, 680)
        win.show()
        qapp.processEvents()
        is_offscreen = qapp.platformName().lower() == "offscreen"
        for btn in (
            win._nav_convert_btn,
            win._nav_ocr_btn,
            win._nav_history_btn,
            win._nav_settings_btn,
            win._nav_engines_btn,
            win._pick_files_btn,
            win._add_folder_btn,
            win._start_queue_btn,
            win._url_to_pdf_btn,
            win._url_to_mp3_btn,
        ):
            assert btn.text().strip()
            assert btn.width() > 0 and btn.height() > 0
            if not is_offscreen:
                text_w = btn.fontMetrics().horizontalAdvance(btn.text())
                assert btn.width() >= text_w, (
                    f"[{lang}] Button clipped: {btn.text()!r} width={btn.width()} < text_w={text_w}"
                )
                assert btn.width() >= btn.sizeHint().width(), (
                    f"[{lang}] Layout clipped: {btn.text()!r} "
                    f"width={btn.width()} < hint={btn.sizeHint().width()}"
                )
    finally:
        set_language("tr")
        win.prepare_force_quit()
        win.close()


def test_config_export_import_and_quality_fields(tmp_path: Path) -> None:
    cfg = AppConfig(
        ui_language="es",
        audio_bitrate="320k",
        video_quality_preset="high",
        pdf_compress_dpi=96,
        first_run_completed=True,
    )
    backup = tmp_path / "settings_backup.json"
    cfg.export_to(backup)
    loaded = AppConfig.import_from(backup)
    assert loaded.ui_language == "es"
    assert loaded.audio_bitrate == "320k"
    assert loaded.video_quality_preset == "high"
    assert loaded.pdf_compress_dpi == 96
    assert loaded.first_run_completed is True


def test_quality_controls_wired_into_engines(tmp_path: Path) -> None:
    ff = FFmpegEngine()
    cmd_320 = ff.build_command(tmp_path / "in.wav", tmp_path / "out.mp3", audio_bitrate="320k")
    assert "-b:a" in cmd_320
    assert cmd_320[cmd_320.index("-b:a") + 1] == "320k"

    captured_extra: list[list[str]] = []
    ff._run_ffmpeg = lambda src, dst, extra_args, *a, **kw: captured_extra.append(  # type: ignore[method-assign]
        list(extra_args or [])
    )
    ff.compress_video(tmp_path / "v.mp4", tmp_path / "small.mp4", quality_preset="small")
    ff.compress_video(tmp_path / "v.mp4", tmp_path / "high.mp4", quality_preset="high")
    assert captured_extra[0][captured_extra[0].index("-crf") + 1] == "30"
    assert captured_extra[1][captured_extra[1].index("-crf") + 1] == "21"

    # Real PDF compression with DPI parameter
    src_pdf = tmp_path / "sample.pdf"
    dst_pdf = tmp_path / "compressed.pdf"
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 72), "AltConvert 1.5.0 compression test")
    doc.save(str(src_pdf))
    doc.close()

    compress_pdf(src_pdf, dst_pdf, dpi=96)
    assert dst_pdf.is_file() and dst_pdf.stat().st_size > 0


def test_downloader_security_allowlist_and_checksum_parser() -> None:
    _validate_download_url("https://github.com/yt-dlp/yt-dlp/releases/latest/download/yt-dlp.exe")
    _validate_download_url("https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip")
    with pytest.raises(ValueError):
        _validate_download_url("http://github.com/yt-dlp/yt-dlp/releases/latest/download/yt-dlp.exe")
    with pytest.raises(ValueError):
        _validate_download_url("https://evil.example.com/yt-dlp.exe")

    digest = "a" * 64
    sums_text = f"{'b' * 64}  yt-dlp\n{digest}  yt-dlp.exe\n"
    assert _parse_sha256_sums(sums_text, "yt-dlp.exe") == digest
    assert _parse_sha256_sums(digest, "anything.zip") == digest


def test_crash_diagnostics_anonymization_and_semver() -> None:
    masked = anonymize_text(r"Traceback in C:\Users\secret_person\Desktop\file.pdf")
    assert "secret_person" not in masked
    assert r"C:\Users\<USER>\Desktop\file.pdf" in masked

    reg = create_default_registry()
    diag = collect_diagnostics(AppConfig(), reg)
    assert diag["version"] == __version__
    assert "pillow" in diag["engines"]
    text = format_diagnostics_text(AppConfig(), reg)
    assert f"AltConvert v{__version__}" in text

    assert parse_semver("v1.6.0") > parse_semver("1.5.0")
    assert parse_semver("1.5.0") == parse_semver("v1.5.0")


def test_cli_version_formats_doctor_and_merge_json(tmp_path: Path, capsys) -> None:
    assert run_cli(["--version"]) == 0
    ver_out = capsys.readouterr().out
    assert __version__ in ver_out
    assert __author__ in ver_out

    assert run_cli(["formats", "--json"]) == 0
    fmt_payload = json.loads(capsys.readouterr().out)
    assert fmt_payload["source_count"] >= 45
    assert "epub" in fmt_payload["formats"]

    assert run_cli(["doctor", "--json"]) == 0
    doc_payload = json.loads(capsys.readouterr().out)
    assert doc_payload["version"] == __version__
    assert "engines" in doc_payload

    # Regression: non-Turkish cp1252 Windows piped stdout must never raise UnicodeEncodeError
    import io
    import sys

    from altconvert.cli import _ensure_utf8_streams

    raw_buf = io.BytesIO()
    cp1252_stream = io.TextIOWrapper(raw_buf, encoding="cp1252", errors="strict")
    orig_stdout = sys.stdout
    try:
        sys.stdout = cp1252_stream
        _ensure_utf8_streams()
        assert run_cli(["--version"]) == 0
        assert run_cli(["doctor", "--json"]) == 0
        cp1252_stream.flush()
    finally:
        sys.stdout = orig_stdout
    decoded = raw_buf.getvalue().decode("utf-8")
    assert __author__ in decoded

    img1 = tmp_path / "p1.png"
    img2 = tmp_path / "p2.png"
    Image.new("RGB", (32, 32), "navy").save(img1)
    Image.new("RGB", (32, 32), "teal").save(img2)
    out_dir = tmp_path / "out"
    rc = run_cli(
        ["convert", str(img1), str(img2), "--merge", "--output-dir", str(out_dir), "--json"]
    )
    assert rc == 0
    merge_payload = json.loads(capsys.readouterr().out)
    assert merge_payload["ok"] is True
    merged_path = Path(merge_payload["results"][0]["output"])
    assert merged_path.is_file()
    with pymupdf.open(merged_path) as d:
        assert len(d) == 2


def test_recursive_folder_drop_scan_and_onboarding_dialog(qapp, tmp_path: Path) -> None:
    nested = tmp_path / "sub" / "deep"
    nested.mkdir(parents=True)
    f_ok = nested / "note.md"
    f_ok.write_text("# hi", encoding="utf-8")
    f_skip = nested / "ignore.unknownext"
    f_skip.write_text("x", encoding="utf-8")

    found = _collect_supported_files_from_dir(tmp_path)
    assert str(f_ok) in found
    assert str(f_skip) not in found

    set_language("en")
    dlg = OnboardingDialog(AppConfig(ui_language="en"), create_default_registry())
    assert t("onboarding.title") in dlg.windowTitle()
    dlg.close()
    set_language("tr")


def test_github_release_files_and_version_consistency() -> None:
    root = Path(".")
    required = [
        "LICENSE",
        "THIRD_PARTY_NOTICES.md",
        "SECURITY.md",
        "CONTRIBUTING.md",
        "CHANGELOG.md",
        "README.md",
        "README.tr.md",
        "README.es.md",
        "CODE_OF_CONDUCT.md",
        ".gitignore",
        ".gitattributes",
        ".github/dependabot.yml",
        ".github/workflows/ci.yml",
        ".github/workflows/release.yml",
        "packaging/AltConvert.iss",
        "assets/version_info.txt",
        "docs/images/main_dark.png",
        "docs/images/main_light.png",
        "docs/images/radial_menu.png",
        "docs/images/ocr_studio.png",
    ]
    for rel in required:
        assert (root / rel).is_file(), f"Missing release artifact: {rel}"

    assert not (root / "altconvert/ui/drop_window.py").exists()
    assert not (root / "ALTCONVERT_OZET.txt").exists()

    assert f'version = "{__version__}"' in (root / "pyproject.toml").read_text(encoding="utf-8")
    assert f"'{__version__}'" in (root / "assets/version_info.txt").read_text(encoding="utf-8")
    assert f'#define MyAppVersion "{__version__}"' in (
        root / "packaging/AltConvert.iss"
    ).read_text(encoding="utf-8")
    assert __license__ == "AGPL-3.0-or-later"


def test_no_personal_email_or_local_paths_in_repo() -> None:
    """Guard against accidentally leaking personal emails, tokens, or local user paths."""
    root = Path(".")
    forbidden = (
        "@gmail.com",
        "@hotmail.com",
        "@outlook.com",
        r"C:\Users\user",
        "C:/Users/user",
        "ghp_",
        "github_pat_",
    )
    scan_exts = {".py", ".md", ".toml", ".yml", ".yaml", ".ps1", ".iss", ".txt", ".json", ".spec"}
    skip_dirs = {".git", ".venv", "build", "dist", "__pycache__", ".pytest_cache", ".mypy_cache"}
    for path in root.rglob("*"):
        if not path.is_file() or path.suffix.lower() not in scan_exts:
            continue
        if any(part in skip_dirs for part in path.parts):
            continue
        if path.name == "test_release_readiness.py":
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        for needle in forbidden:
            assert needle.lower() not in text.lower(), f"Forbidden PII/secret {needle!r} in {path}"


def test_ui_consistency_shortcuts_dnd_and_all_tabs_i18n(
    qapp, tmp_path: Path, monkeypatch
) -> None:
    """Verify Ctrl+1..6 visual order, Tools DnD routing, theme propagation, and 3-lang UI."""
    import subprocess
    import sys

    import pymupdf
    from PIL import Image
    from PySide6.QtCore import QMimeData, QPointF, Qt, QUrl
    from PySide6.QtGui import QDropEvent, QKeySequence

    save_calls: list[tuple[str, str]] = []
    monkeypatch.setattr(
        AppConfig, "save", lambda self: save_calls.append((self.ui_language, self.theme))
    )

    cfg = AppConfig(ui_language="en", theme="light")
    reg = create_default_registry()
    win = MainWindow(cfg, reg)
    settings_emits: list[bool] = []
    win.settings_changed.connect(lambda: settings_emits.append(True))
    try:
        # 1. Ctrl+1..6 match visual sidebar order: Convert, OCR, Tools, History, Settings, Engines
        sc_map = {
            sc.key().toString(QKeySequence.SequenceFormat.PortableText): sc
            for sc in win._shortcuts
        }
        expected_order = [
            ("Ctrl+1", win.TAB_CONVERT),
            ("Ctrl+2", win.TAB_OCR),
            ("Ctrl+3", win.TAB_TOOLS),
            ("Ctrl+4", win.TAB_HISTORY),
            ("Ctrl+5", win.TAB_SETTINGS),
            ("Ctrl+6", win.TAB_ENGINES),
        ]
        for key, tab_idx in expected_order:
            sc_map[key].activated.emit()
            assert win._stack.currentIndex() == tab_idx, f"{key} did not select tab {tab_idx}"

        # 2. Dropping a PDF or image while on TAB_TOOLS stays on TAB_TOOLS and populates Tools
        sample_pdf = tmp_path / "doc.pdf"
        doc = pymupdf.open()
        doc.new_page()
        doc.save(str(sample_pdf))
        doc.close()

        sample_img = tmp_path / "pic.png"
        Image.new("RGB", (32, 32), "blue").save(sample_img)

        win.switch_tab(win.TAB_TOOLS)
        mime_pdf = QMimeData()
        mime_pdf.setUrls([QUrl.fromLocalFile(str(sample_pdf))])
        win.dropEvent(
            QDropEvent(
                QPointF(10, 10),
                Qt.DropAction.CopyAction,
                mime_pdf,
                Qt.MouseButton.LeftButton,
                Qt.KeyboardModifier.NoModifier,
            )
        )
        assert win._stack.currentIndex() == win.TAB_TOOLS
        assert win._tools_page._pdf_path == sample_pdf
        assert win._tools_page._tabs.currentIndex() == 0

        mime_img = QMimeData()
        mime_img.setUrls([QUrl.fromLocalFile(str(sample_img))])
        win.dropEvent(
            QDropEvent(
                QPointF(10, 10),
                Qt.DropAction.CopyAction,
                mime_img,
                Qt.MouseButton.LeftButton,
                Qt.KeyboardModifier.NoModifier,
            )
        )
        assert win._stack.currentIndex() == win.TAB_TOOLS
        assert win._tools_page._tabs.currentIndex() == 1
        assert sample_img in win._tools_page._img_files

        # 3. Live theme combo propagates to PreviewPanel, QueueTable, saves config & emits signal
        assert win._preview_panel._theme == "light"
        assert win._queue_table._theme == "light"
        before_emits = len(settings_emits)
        before_saves = len(save_calls)
        win._theme_combo.setCurrentIndex(win._theme_combo.findData("dark"))
        assert win._preview_panel._theme == "dark"
        assert win._queue_table._theme == "dark"
        assert len(settings_emits) == before_emits + 1
        assert len(save_calls) == before_saves + 1

        # 4. Live combo language switch updates Settings, OCR, Tools, Queue rows & summary stats
        fail_img = tmp_path / "pic2.png"
        Image.new("RGB", (16, 16), "red").save(fail_img)
        win.add_to_queue([sample_img, fail_img])
        win.update_queue_item_status(str(sample_img), "done")
        win.update_queue_item_status(str(fail_img), "error")
        out_img = tmp_path / "pic_small.webp"
        out_img.write_bytes(b"x" * 10)
        win._queue_table.set_row_output(str(sample_img), out_img)
        win._preview_panel.show_pair(sample_img, out_img, src_size_override=100)
        for lang, expected_settings, expected_ocr, expected_tools, expected_done, expected_sum in (
            (
                "tr",
                "Ayarlar",
                "Fotoğraftan Metin Çek (OCR)",
                "Araçlar ve Otomasyon",
                "Tamamlandı",
                "1 başarılı, 1 başarısız",
            ),
            (
                "en",
                "Settings",
                "Extract Text from Image (OCR)",
                "Tools & Automation",
                "Done",
                "1 succeeded, 1 failed",
            ),
            (
                "es",
                "Ajustes",
                "Extraer Texto de Imagen (OCR)",
                "Herramientas y Automatización",
                "Completado",
                "1 completados, 1 fallidos",
            ),
        ):
            win._lang_combo.setCurrentIndex(win._lang_combo.findData(lang))
            assert win._settings_header_lbl.text() == expected_settings
            assert win._ocr_page._header_lbl.text() == expected_ocr
            assert win._tools_page._header_lbl.text() == expected_tools
            assert win._s_c1_head.text() == t("settings.card_general")
            assert win._tools_page._pipe_queue_btn.text() == t("tools.pipe_run_queue")
            assert win._queue_table.item(0, 4).text() == expected_done
            assert win._queue_table.get_summary_stats() == expected_sum
        win._queue_table.clear_completed()
        assert win._queue_table.rowCount() == 1

        # 5. python -m altconvert --help works cleanly
        res = subprocess.run(
            [sys.executable, "-m", "altconvert", "--help"],
            capture_output=True,
            text=True,
            timeout=15,
        )
        assert res.returncode == 0
        assert "AltConvert" in res.stdout
    finally:
        set_language("tr")
        win._ocr_page.shutdown()
        win.close()
