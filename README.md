# AltConvert

[![CI](https://github.com/caca0638/AltConvert/actions/workflows/ci.yml/badge.svg)](https://github.com/caca0638/AltConvert/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/caca0638/AltConvert?label=release)](https://github.com/caca0638/AltConvert/releases)
[![License: AGPL-3.0](https://img.shields.io/badge/License-AGPL--3.0-blue.svg)](LICENSE)
[![Windows 10/11](https://img.shields.io/badge/Platform-Windows%2010%2F11-0078D6.svg)](#installation)

[English](README.md) | [Türkçe](README.tr.md) | [Español](README.es.md)

**[Download AltConvert for Windows](https://github.com/caca0638/AltConvert/releases/latest)**

AltConvert is a local Windows file converter built with Python and PySide6. Select files in Explorer or on the Desktop, hold `Left Alt` for ~300 ms, and pick the output format from the radial menu. Everything runs on your machine without uploading files or needing accounts.

If you prefer a regular desktop window or scripting, it also includes a batch queue, an offline OCR workspace, PDF/image utilities, watch folders, an Explorer context menu entry, and a headless CLI.

<p align="center">
  <img src="docs/images/demo_radial.gif" alt="AltConvert radial menu demo" width="84%" />
</p>
<p align="center">
  <img src="docs/images/main_dark.png" alt="AltConvert dark theme" width="49%" />
  <img src="docs/images/main_light.png" alt="AltConvert light theme" width="49%" />
</p>
<p align="center">
  <img src="docs/images/tools_hub.png" alt="AltConvert tools tab" width="49%" />
  <img src="docs/images/ocr_studio.png" alt="AltConvert OCR tab" width="49%" />
</p>

## What it does

- Hold `Left Alt` over selected files in File Explorer (Windows 11 tabs supported) or Desktop to convert, merge into one PDF (`PDF+`), extract audio, or compress in place.
- Covers 47 input formats (318 conversion pairs): images (`PNG`, `JPG`, `WEBP`, `HEIC`, `AVIF`, `SVG`, `ICO`, `GIF`, `TIFF`, `BMP`), `PDF`, `EPUB`, Office documents (`DOCX`, `XLSX`, `PPTX`, `ODT`, `RTF`), Markdown, tabular data (`CSV`, `XLSX`, `JSON`), and video/audio through FFmpeg.
- Tools tab (`Ctrl+3`) handles day-to-day PDF and image tasks without extra apps: split/reorder/encrypt/decrypt/watermark PDFs, strip EXIF/GPS/XMP metadata, batch resize, reusable multi-step profiles, and background watch folders.
- Built-in OCR tab and screen snipping (`Alt+Shift+T`) use Windows Media OCR out of the box (no extra download). Optional Tesseract and local Ollama vision models (`glm-ocr`, `qwen3-vl`) can be enabled for handwriting, searchable PDFs, or local text cleanup.
- Web links and `.url` files can be saved as A4 PDFs (via installed Edge/Chrome headless) or extracted to MP3 (via `yt-dlp` + FFmpeg).
- Configurable JPEG/WebP quality, MP3 bitrate (`128` to `320 kbps`), video CRF presets, and PDF compression DPI.
- UI supports English, Turkish, and Spanish with live switching in Settings.

## Installation

Prebuilt Windows binaries do not require Python. Download from the [Releases](https://github.com/caca0638/AltConvert/releases) page:

| Package | Notes |
|---|---|
| `AltConvert-v1.6.3-win64-setup.exe` | Standard Windows installer (`--onedir`, fast startup, shortcuts, optional context menu, clean uninstall) |
| `AltConvert-v1.6.3-win64-portable.zip` | Extract anywhere and run `AltConvert.exe` |
| `AltConvert-v1.6.3-win64.exe` | Single-file standalone executable |

Because the binaries are not code-signed yet, Windows SmartScreen may show a warning on first run. You can verify the download against `SHA256SUMS.txt` before clicking **More info -> Run anyway**:

```powershell
Get-FileHash .\AltConvert-v1.6.3-win64-setup.exe -Algorithm SHA256
```

### Running from source

Requires Windows 10/11, Python 3.11+, and [`uv`](https://docs.astral.sh/uv/).

```powershell
git clone https://github.com/caca0638/AltConvert.git
cd AltConvert
uv sync --extra dev
uv run python main.py
```

To build packages locally:

```powershell
.\build_exe.ps1 -Mode onefile   # single AltConvert.exe
.\build_exe.ps1 -Mode portable  # portable zip
.\build_exe.ps1 -Mode all       # exe + zip + Inno Setup installer + SHA256SUMS.txt
```

## Supported formats

<details>
<summary>Show format and engine matrix (47 sources, 318 pairs)</summary>

| Category | Formats | Engine |
|---|---|---|
| Images | `PNG`, `JPG`, `JPEG`, `JFIF`, `WEBP`, `BMP`, `TIFF`, `GIF`, `ICO`, `HEIC`, `HEIF`, `AVIF`, `SVG` | Pillow, pillow-heif, QtSvg |
| PDF & E-Books | `PDF` -> `PNG`/`JPG`/`TXT`/`DOCX`/Searchable PDF/Compress; `EPUB` -> `PDF`; `PDF+` merge | PyMuPDF, pdf2docx |
| Office | `DOC`, `DOCX`, `XLS`, `XLSX`, `PPT`, `PPTX`, `ODT`, `ODS`, `ODP`, `RTF`, `HTML`, `HTM`, `TXT` | MS Office COM / WPS COM / LibreOffice |
| Markdown | `MD` -> `PDF`, `HTML`, `TXT` | Python-Markdown, PyMuPDF |
| Data | `CSV` <-> `XLSX` <-> `JSON` | pandas, openpyxl |
| Video & Audio | `MP4`, `MKV`, `AVI`, `MOV`, `WEBM`, `WMV`, `FLV`, `GIF`, `MP3`, `WAV`, `FLAC`, `AAC`, `OGG`, `M4A`, `OPUS`, `WMA` | FFmpeg (downloadable from Engines tab) |
| OCR | Images & scanned `PDF` -> `TXT` / Searchable `PDF`, screen capture | Windows Media OCR / Tesseract / local Ollama |
| Web Links | `https://...`, `.url` -> `PDF` or `MP3` | Local Edge/Chrome headless, `yt-dlp` + FFmpeg |

</details>

## CLI usage

```powershell
AltConvert.exe convert photo.heic notes.md --target pdf --output-dir .\out
AltConvert.exe convert track.wav --target mp3 --bitrate 320k --json
AltConvert.exe convert page1.png page2.pdf --merge --output-dir .\out
AltConvert.exe convert https://example.com --target pdf

AltConvert.exe pdf-tools split report.pdf --mode range --pages "1-3, 5" --output-dir .\split
AltConvert.exe pdf-tools encrypt report.pdf --password "secret" --output locked.pdf
AltConvert.exe pdf-tools watermark report.pdf --text "CONFIDENTIAL" --output marked.pdf
AltConvert.exe image-tools photo.jpg --strip-metadata --max-width 1920 --target webp
AltConvert.exe pipeline list
AltConvert.exe pipeline run web_webp photo.jpg --output-dir .\out

AltConvert.exe engines
AltConvert.exe formats --json
AltConvert.exe doctor --json
AltConvert.exe context-menu install
AltConvert.exe --version
```

You can also invoke it via `python -m altconvert --help`.

## Shortcuts

| Shortcut | Action |
|---|---|
| Hold `Left Alt` (Explorer / Desktop) | Open radial menu |
| `Alt + Shift + T` (global, configurable) | Screen region OCR |
| `Ctrl + O` | Pick files (tab-aware) |
| `Ctrl + L` | Focus URL input |
| `Ctrl + 1..6` | Switch tabs |
| `Ctrl + ,` | Open Settings |
| `Delete` | Remove selected row from queue |
| `F5` | Rescan local engines |

## Privacy & testing

No analytics, background pings, or cloud keys. Network calls only happen when you convert a URL, install an optional tool from the Engines tab, or click Check for Updates. Details are in [SECURITY.md](SECURITY.md).

```powershell
uv run ruff check .
uv run mypy altconvert main.py
uv run pytest -v
```

## License

Copyright (c) 2026 Çağatay Kendir. Licensed under [AGPL-3.0-or-later](LICENSE). Third-party licenses are listed in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
