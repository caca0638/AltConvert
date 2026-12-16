# Changelog

All notable changes to **AltConvert** are documented in this file.
Format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and [Semantic Versioning](https://semver.org/).

## [1.6.2] - 2026-12-16

### Security
- **WinRT OCR PowerShell Injection Hardening:** Replaced inline PowerShell `-Command` string interpolation with subprocess environment variable passing (`ALTCONVERT_OCR_LANG` / `ALTCONVERT_OCR_PATHS`) and strict `ocr_language` allowlist validation (`^[A-Za-z0-9_+-]{1,32}$`), preventing PowerShell 5.1 Unicode curly-quote command injection.
- **Local Ollama Loopback Enforcement:** Restricted `ollama_base_url` to loopback hosts (`127.0.0.1`, `localhost`, `::1`) by default so imported/untrusted config files cannot redirect OCR images or text to remote servers.

### Fixed
- **Dark & Light Theme Rendering:** Added `build_app_palette()` and explicit stylesheet rules for `QScrollArea > QWidget > QWidget`, `QDialog`, `QMessageBox`, `QProgressDialog`, `QTextBrowser`, and `QSplitter::handle`, eliminating Light Mode black scroll areas and unreadable Dark Mode dialogs/AI diffs.
- **Frozen CLI Pipe Output & Argument Safety:** Fixed `--windowed` `AltConvert.exe` stdout/stderr redirection (`GetFileType` + `msvcrt.open_osfhandle`) so piped CLI calls (`$out = & .\AltConvert.exe --version`) capture full UTF-8 output; prevented missing local files (e.g. `missing.docx`) from being misparsed as web URLs; added `--merge --overwrite` input-collision guard and validated `image-tools` numeric flags.
- **Engines & Pipelines Reliability:** Fixed 64-bit Win32 `ctypes` signatures (`GetFileAttributesW`, `FindWindowExW`, `CreateMutexW`), Pandas 3 `StringDtype` + duplicate-column Excel XML sanitization, Image Tools EXIF double-rotation and `"P"`/`"I;16"` handling, PDF 220 DPI compression + alpha preservation, FFmpeg odd-dimension H.264 scaling + handle cleanup, multi-page PDF→image pipeline outputs, and `split_pdf` filename collisions.
- **OCR Studio, Tools Hub & Queue UX:** Fixed multi-region OCR overwriting previous regions when Append is unchecked, in-place Custom Profile updates (with a dedicated **New Profile** action) to stop profile duplication, queue row-delete preview ordering and completed-row `show_pair` preservation, Qt `&` mnemonic escaping (`Save & Apply Settings`, `Image & Privacy`), `900×620` narrow-window layouts, confirmation prompts for Clear History / Reset Settings, and Watch Folder overlap/cancellation/missing-profile guards.
- **3-Language Localization & Packaging:** Localized engine downloader dialogs and Explorer context-menu registration across `tr`/`en`/`es`, fixed EN/ES button-message mismatches, added `AppMutex` and unconditional autostart uninstall cleanup in `AltConvert.iss`, and isolated `LOCALAPPDATA`/`APPDATA` automatically in `tests/conftest.py`.

## [1.6.1] - 2026-12-16

### Fixed
- **WatchFolder & ToolsHub Thread Lifecycle:** Connected worker cleanup strictly to `QThread.finished` (instead of mid-`run()` custom signals) and ensured `WatchFolderService.stop()` drains retired workers cleanly, eliminating intermittent `QThread` shutdown crashes on multi-core Windows CI runners.

### Changed
- **Smaller Windows Installers & Portable Bundles:** Updated `AltConvert.spec` and `build_exe.ps1` to strip unused `pymupdf/layout` ONNX models, `pymupdf/mupdf-devel` headers, and unused Qt6 QML/Quick/Pdf/Multimedia DLLs & translations from packaged builds.
- **Updated Multilingual Docs & Visuals:** Refreshed `README.md`, `README.tr.md`, and `README.es.md` with Tools & Automation Hub documentation, SmartScreen SHA-256 verification guidance, interactive `demo_radial.gif`, `tools_hub.png`, and `social_preview.png`.

## [1.6.0] - 2026-12-16

### Added
- **Tools & Automation Hub (`Ctrl+3`):** New tabbed workspace bundling 4 offline productivity suites:
  - **PDF Toolkit (`pdf_tools.py`):** Split PDFs (each page, fixed N-page chunks, or custom ranges), reorder/delete pages, AES-256 encrypt/decrypt with password visibility toggle, and centered diagonal watermark stamping with full Unicode / TrueType font support.
  - **Image & Privacy Tools (`image_tools.py`):** EXIF/GPS/XMP/PNG metadata inspection & pixel-clean stripping (excluding structural TIFF IFD tags) and aspect-ratio batch resizing (`scale%`, `max_width`, `max_height`) with format conversion.
  - **Custom Conversion Profiles / Pipelines (`pipelines.py`):** Reusable multi-step conversion chains (strip EXIF → resize → convert → compress/watermark PDF) applicable to picked files or directly to the active Convert queue, with same-drive atomic staging and cross-device (`EXDEV`) fallback.
  - **Watch Folders (`watch_folder.py`):** Background folder automation service with file-write stability gating, optional pipeline binding, overlapping source/output directory protection, and activity log.
- **Expanded CLI & Module Entrypoint:** Added `pdf-tools`, `image-tools`, and `pipeline` CLI subcommands, plus `python -m altconvert` entrypoint (`altconvert/__main__.py`).

### Changed
- **Complete 3-Language Live Localization (`tr`, `en`, `es`):** Instant, auto-persisted language and theme switching across all 6 tabs, Tools Hub sub-tabs, populated queue rows/summaries, preview deltas, OCR Studio, Radial Menu, dialogs, and system tray notifications.
- **UI Consistency & Layout Polish:** Aligned `Ctrl+1..6` shortcuts with visual sidebar order, routed drag-and-drop PDFs/images directly inside Tools Hub, improved Light Mode contrast (queue badges, preview delta, OCR AI diff), and eliminated button clipping across all 3 languages down to `900×620`.
- **FFmpeg & Ollama Reliability:** Wired `video_quality_preset` CRF settings into Pipelines and Watch Folders; upgraded local Ollama AI cleanup prompt to preserve source language (multilingual TR/EN/ES) and raised default cleanup timeout from `60s` to `120s` for cold model swaps.
- **Partial Batch Resilience:** Tools Hub batch image and pipeline runs continue processing remaining files when a single file fails and report per-file results in History.

### Removed
- Removed unused legacy `SettingsDialog` from `altconvert/ui/tray.py`.

## [1.5.0] - 2026-12-15

### Added
- **Multi-language UI (i18n):** Full Turkish (`tr`), English (`en`), and Spanish (`es`) support with automatic Windows locale detection (`auto`) and instant switching in Settings.
- **First-Run Onboarding:** 3-step welcome guide introducing the `Left Alt` radial menu, one-click Explorer context menu & startup setup, and local engine status.
- **Quality & Compression Controls:** Configurable MP3 bitrate (`128`/`192`/`320 kbps`), video compression quality preset (`small`/`balanced`/`high`), and PDF compression DPI wired end-to-end into FFmpeg, WebAudio, and PyMuPDF engines.
- **Folder Drag & Drop:** Dropping folders onto the Convert tab recursively scans and queues supported files with safety limits.
- **Keyboard Shortcuts:** `Ctrl+O` (add files), `Ctrl+L` (focus URL bar), `Ctrl+1..5` (switch tabs), `Delete` (remove selected queue rows), `F5` (refresh engines), `Ctrl+,` (Settings).
- **About, Diagnostics & Update Check:** Anonymized diagnostic report copy, one-click log folder access, JSON settings export/import & reset, and optional manual GitHub Releases update check.
- **Crash Resilience:** Global `sys.excepthook` and `threading.excepthook` crash handler with anonymized crash report dialog.
- **Expanded CLI:** `--version`, `formats [--json]`, `doctor [--json]`, `convert --merge --quality --bitrate --json`.
- **Packaging & Release Automation:** Optimized PyInstaller exclusions, Windows PE Version Info, `build_exe.ps1` supporting `onefile`, `portable` (`--onedir` ZIP), and `installer` (Inno Setup `packaging/AltConvert.iss`) modes with `SHA256SUMS.txt`, plus GitHub Actions CI & Release workflows.
- **EPUB → PDF Engine:** Offline reflowable A4 EPUB-to-PDF conversion with TOC bookmarks, metadata, and Turkish Unicode support.
- **Open-Source Release Foundations:** AGPL-3.0 license, `THIRD_PARTY_NOTICES.md`, `SECURITY.md`, `CONTRIBUTING.md`, issue/PR templates, and bilingual `README.md` / `README.tr.md`.

### Changed
- Modernized Desktop UI with Windows 11 immersive dark/light titlebar, vector sidebar icons, category-accented target buttons and radial slices, live `SRC → DST` hub preview, preview lightbox & size-savings delta, colored queue status with inline actions, history search/filter, and OCR Studio collapsible options + AI diff viewer.
- Hardened optional tool downloads (`downloader.py`) with official HTTPS host allowlists, archive traversal/size checks, and SHA-256 verification.
- Hardened `WebAudioEngine` direct downloads with size cap and HTTP/HTTPS redirect scheme enforcement.

### Removed
- Removed unused legacy `altconvert/ui/drop_window.py` module and stale `ALTCONVERT_OZET.txt`.
- Removed machine-specific hardcoded paths from test files.
