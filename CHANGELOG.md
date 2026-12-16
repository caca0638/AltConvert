# Changelog

Notable changes to AltConvert are listed here. Format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and [Semantic Versioning](https://semver.org/).

## [1.6.3] - 2026-12-16

### Fixed
- Preserve existing PDF and image outputs when browser or PDF rendering fails. Report incomplete Markdown PDFs as conversion failures.
- Retry failed Watch Folder jobs on demand. Reject empty PDF OCR output and keep the source.
- Synchronize OCR configuration across conversion paths and improve PDF tool argument validation.
- Reset queue controls after concurrent conversions, disable row removal during a batch, and fix localized status recognition.

## [1.6.2] - 2026-12-16

### Security
- Pass WinRT OCR language and file paths via subprocess environment variables (`ALTCONVERT_OCR_LANG`, `ALTCONVERT_OCR_PATHS`) and validate `ocr_language` against `^[A-Za-z0-9_+-]{1,32}$` to block PowerShell 5.1 curly-quote injection.
- Restrict `ollama_base_url` to loopback addresses (`127.0.0.1`, `localhost`, `::1`) by default so imported configs cannot redirect OCR data externally.

### Fixed
- Added `build_app_palette()` and explicit `QScrollArea > QWidget > QWidget`, `QDialog`, `QMessageBox`, `QProgressDialog`, `QTextBrowser`, and `QSplitter::handle` rules to fix black scroll areas in Light Mode and low-contrast dialogs in Dark Mode.
- Fixed `--windowed` `AltConvert.exe` stdout/stderr redirection (`GetFileType` + `msvcrt.open_osfhandle`) so piped CLI calls return UTF-8 output; stopped missing local paths like `missing.docx` from being parsed as URLs; added `--merge --overwrite` input-collision protection and integer validation in `image-tools`.
- Fixed 64-bit Win32 `ctypes` signatures (`GetFileAttributesW`, `FindWindowExW`, `CreateMutexW`), Pandas 3 `StringDtype` and duplicate-column Excel XML sanitization, Image Tools EXIF double-rotation and `P`/`I;16` handling, PDF 220 DPI compression with alpha preservation, FFmpeg odd-dimension scaling and pipe cleanup, multi-page PDF-to-image pipeline outputs, and `split_pdf` filename collisions.
- Fixed multi-region OCR overwriting prior regions when Append is off, in-place Custom Profile edits (plus a New Profile button), queue row-delete preview ordering and completed-row `show_pair` preservation, Qt `&` escaping (`Save & Apply Settings`, `Image & Privacy`), `900x620` narrow layouts, Clear History / Reset Settings confirmations, and Watch Folder overlap/cancellation checks.
- Localized engine downloader dialogs and Explorer context menu labels across `tr`/`en`/`es`, fixed EN/ES button wording mismatches, added `AppMutex` and unconditional autostart cleanup in `AltConvert.iss`, and enabled automatic `LOCALAPPDATA`/`APPDATA` isolation in `tests/conftest.py`.

## [1.6.1] - 2026-12-16

### Fixed
- Connected WatchFolder and ToolsHub worker cleanup strictly to `QThread.finished` and drained retired workers in `WatchFolderService.stop()` to resolve intermittent shutdown crashes on CI runners.

### Changed
- Excluded unused `pymupdf/layout` ONNX models, `pymupdf/mupdf-devel` headers, and unused Qt6 QML/Quick/Pdf/Multimedia modules in `AltConvert.spec` to cut installer/bundle size by ~30%.
- Updated TR/EN/ES documentation, SmartScreen SHA-256 instructions, and release visuals.

## [1.6.0] - 2026-12-16

### Added
- Tools & Automation tab (`Ctrl+3`) with four offline sub-tabs:
  - PDF Toolkit (`pdf_tools.py`): split by page/chunk/range, reorder/delete pages, AES-256 encrypt/decrypt, and Unicode diagonal watermarks.
  - Image & Privacy (`image_tools.py`): EXIF/GPS/XMP/PNG metadata inspection, pixel-clean metadata removal, and aspect-ratio batch resizing.
  - Custom Profiles / Pipelines (`pipelines.py`): reusable multi-step chains usable on picked files or the active queue, with same-drive staging and cross-device fallback.
  - Watch Folders (`watch_folder.py`): background folder watcher with write-stability checks, optional profile binding, and overlapping-directory guard.
- `pdf-tools`, `image-tools`, and `pipeline` CLI subcommands, plus `python -m altconvert`.

### Changed
- Full live switching across `tr`, `en`, and `es` for all tabs, queue rows, preview deltas, dialogs, and tray notifications.
- Aligned `Ctrl+1..6` shortcuts with sidebar order, added drag-and-drop handling inside Tools, and tuned Light Mode contrast.
- Wired `video_quality_preset` CRF settings into Pipelines and Watch Folders, updated local Ollama cleanup prompt for multilingual text, and raised cleanup timeout to 120s.
- Continued batch processing in Tools when one file fails and logged per-file outcomes in History.

### Removed
- Removed legacy `SettingsDialog` from `altconvert/ui/tray.py`.

## [1.5.0] - 2026-12-15

### Added
- Turkish (`tr`), English (`en`), and Spanish (`es`) UI with Windows locale auto-detection.
- First-run 3-step onboarding dialog with optional Explorer context menu and startup setup.
- Configurable MP3 bitrate (`128`/`192`/`256`/`320 kbps`), video quality presets (`small`/`balanced`/`high`), and PDF compression DPI.
- Recursive folder drag-and-drop into the Convert queue.
- Keyboard shortcuts (`Ctrl+O`, `Ctrl+L`, `Ctrl+1..5`, `Delete`, `F5`, `Ctrl+,`).
- Anonymized diagnostic report export, log folder shortcut, settings import/export/reset, and manual GitHub Releases update check.
- Global `sys.excepthook` and `threading.excepthook` crash handler.
- Expanded CLI (`--version`, `formats`, `doctor`, `convert --merge --quality --bitrate --json`).
- PyInstaller onefile/portable builds, Inno Setup installer (`packaging/AltConvert.iss`), `SHA256SUMS.txt`, and GitHub Actions CI/Release workflows.
