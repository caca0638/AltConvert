# Changelog

All notable changes to **AltConvert** are documented in this file.
Format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and [Semantic Versioning](https://semver.org/).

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
