<div align="center">

# AltConvert

**Offline-first Windows File Converter, Radial Menu (`Left Alt`), OCR Studio & Web-to-PDF/MP3 Utility**

[![CI](https://github.com/caca0638/AltConvert/actions/workflows/ci.yml/badge.svg)](https://github.com/caca0638/AltConvert/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/caca0638/AltConvert?include_prereleases&label=release)](https://github.com/caca0638/AltConvert/releases)
[![License: AGPL-3.0](https://img.shields.io/badge/License-AGPL--3.0-blue.svg)](LICENSE)
[![Platform: Windows 10/11](https://img.shields.io/badge/Platform-Windows%2010%2F11-0078D6.svg)](#installation)
[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-3776AB.svg)](pyproject.toml)
[![Languages: EN | TR | ES](https://img.shields.io/badge/UI-EN%20%7C%20TR%20%7C%20ES-2ea44f.svg)](#multilingual-interface)

[English](README.md) • [Türkçe](README.tr.md) • [Español](README.es.md)

</div>

---

**AltConvert** turns any file on your Windows desktop into the format you need—**100% locally, with zero uploads, zero API keys, zero ads, and zero watermarks.**
Select files in File Explorer or Desktop and **hold `Left Alt` (~300 ms)** to trigger a sleek radial menu, or use the full desktop app, **Tools & Automation Hub**, Explorer right-click menu, or scriptable CLI.

<p align="center">
  <img src="docs/images/demo_radial.gif" alt="AltConvert Interactive Demo" width="84%" />
</p>
<p align="center">
  <img src="docs/images/main_dark.png" alt="AltConvert Dark Mode" width="49%" />
  <img src="docs/images/main_light.png" alt="AltConvert Light Mode" width="49%" />
</p>
<p align="center">
  <img src="docs/images/tools_hub.png" alt="AltConvert Tools & Automation Hub" width="49%" />
  <img src="docs/images/ocr_studio.png" alt="AltConvert OCR Studio" width="49%" />
</p>

---

## Highlights

- **Left Alt Radial Menu:** Hold `Left Alt` over selected files in Windows Explorer (including Windows 11 multi-tab Explorer) or Desktop for instant 1-click conversion, PDF merging (`PDF+`), audio extraction, and compression.
- **Tools & Automation Hub (`Ctrl+3`):**
  - **PDF Toolkit:** Split PDFs (per page, fixed chunks, or custom ranges), reorder/delete pages, AES-256 encrypt/decrypt, and add centered diagonal watermarks with full Unicode font support.
  - **Image & Privacy Tools:** Inspect and strip EXIF/GPS/XMP/PNG metadata cleanly and batch-resize images with aspect-ratio protection.
  - **Custom Profiles / Pipelines:** Build multi-step offline conversion chains (strip EXIF → resize → convert → compress/watermark PDF) and run them on files or the active queue.
  - **Watch Folders:** Automatically convert newly dropped files in watched folders with write-stability gating.
- **47 Source Formats / 316 Conversion Pairs:** Images (incl. `HEIC`/`AVIF`/`SVG`/`JFIF`), PDF, `EPUB → PDF`, Office documents (`DOCX`/`XLSX`/`PPTX`/`ODT`/`RTF`), Markdown, structured data (`CSV`/`XLSX`/`JSON`), and full Video/Audio via FFmpeg.
- **Offline OCR Studio & Screen Snipping (`Alt+Shift+T`):** Built-in **0 MB Windows Media OCR** works out-of-the-box on any Windows PC, with optional **Tesseract** and **Local Ollama Vision** (`glm-ocr` / `qwen3-vl`) for handwriting, OpenCV preprocessing, region marking, searchable PDF creation, and multilingual local AI spelling cleanup with side-by-side Diff view.
- **Web Link → PDF & MP3:** Paste or drag browser URLs (or `.url` shortcuts) to render clean A4 PDFs via local Chromium/Edge headless or extract MP3 audio via local `yt-dlp` + FFmpeg.
- **Quality & Compression Controls:** Configurable JPEG/WebP quality, MP3 bitrate (`128` / `192` / `256` / `320 kbps`), H.264/VP9 video quality presets (`CRF 30 / 26 / 21`), and PDF compression DPI (`96 / 150 / 220`).
- **Live Multilingual UI (`EN` / `TR` / `ES`):** Auto-detects Windows language with instant, auto-saved switching across every tab, dialog, queue row, and tray menu.
- **Privacy & Security First:** Zero telemetry, zero cloud AI keys. Optional tool downloads enforce HTTPS host allowlists, archive traversal checks, and SHA-256 verification.

---

## Installation

Choose the option that fits your workflow (no Python installation required for prebuilt Windows packages):

| Package | Best For | Notes |
|---|---|---|
| **Windows Installer (`AltConvert-v1.6.2-win64-setup.exe`)** | Everyday Windows users | Fast startup (`--onedir`), Start Menu & Desktop shortcuts, optional Explorer context menu & clean uninstall |
| **Portable ZIP (`AltConvert-v1.6.2-win64-portable.zip`)** | USB / no-install setups | Unzip anywhere and launch `AltConvert.exe` immediately |
| **Standalone EXE (`AltConvert-v1.6.2-win64.exe`)** | Single-file portability | Zero-dependency self-contained executable |

Download binaries and verify integrity with `SHA256SUMS.txt` on the [**Releases**](https://github.com/caca0638/AltConvert/releases) page.

> **Windows SmartScreen Note:** Because AltConvert is an independent open-source project without a paid commercial code-signing certificate yet, Windows SmartScreen may show *"Windows protected your PC"* on first launch. You can verify the SHA-256 hash against `SHA256SUMS.txt` (or build from source), then click **More info → Run anyway**:
> ```powershell
> Get-FileHash .\AltConvert-v1.6.2-win64-setup.exe -Algorithm SHA256
> ```

### Run from Source (Developers)

Requirements: Windows 10/11, Python 3.11+, [`uv`](https://docs.astral.sh/uv/).

```powershell
git clone https://github.com/caca0638/AltConvert.git
cd AltConvert
uv sync --extra dev
uv run python main.py
```

### Build Windows Packages Locally

```powershell
# Standalone single-file AltConvert.exe (+ Desktop shortcut)
.\build_exe.ps1 -Mode onefile

# Fast-start Portable ZIP
.\build_exe.ps1 -Mode portable

# All release artifacts (Standalone EXE + Portable ZIP + Inno Setup Installer + SHA256SUMS.txt)
.\build_exe.ps1 -Mode all
```

---

## Supported Formats (47 Sources • 316 Pairs)

<details>
<summary><strong>Click to view the complete format & engine matrix</strong></summary>

| Category | Formats | Engine |
|---|---|---|
| **Images** | `PNG`, `JPG`, `JPEG`, `JFIF`, `WEBP`, `BMP`, `TIFF`, `GIF`, `ICO`, `HEIC`, `HEIF`, `AVIF`, `SVG` | Pillow + pillow-heif + QtSvg (Built-in) |
| **PDF & E-Books** | `PDF` → `PNG`/`JPG`/`TXT`/`DOCX`/Searchable PDF/Compress; `EPUB` → `PDF`; Multi-file `PDF+` merge | PyMuPDF + pdf2docx (Built-in) |
| **Office & Documents** | `DOC`, `DOCX`, `XLS`, `XLSX`, `PPT`, `PPTX`, `ODT`, `ODS`, `ODP`, `RTF`, `HTML`, `HTM`, `TXT` | MS Office COM / WPS COM / LibreOffice |
| **Markdown** | `MD` → `PDF`, `HTML`, `TXT` | Python-Markdown + PyMuPDF (Built-in) |
| **Data** | `CSV` ↔ `XLSX` ↔ `JSON` | pandas + openpyxl (Built-in) |
| **Video & Audio** | `MP4`, `MKV`, `AVI`, `MOV`, `WEBM`, `WMV`, `FLV`, `GIF`, `MP3`, `WAV`, `FLAC`, `AAC`, `OGG`, `M4A`, `OPUS`, `WMA` | FFmpeg (1-click install in Engines tab) |
| **OCR** | Images & scanned `PDF` → `TXT` / Searchable `PDF` + Screen Region Capture | Windows Media OCR / Tesseract / Local Ollama Vision |
| **Web Links** | `https://...` & `.url` → `PDF` or `MP3` | Local Edge/Chrome Headless & `yt-dlp` + FFmpeg |

</details>

---

## Command-Line Interface (CLI)

AltConvert works headlessly in scripts, PowerShell, and batch pipelines:

```powershell
# Convert files with custom quality/bitrate
AltConvert.exe convert photo.heic notes.md --target pdf --output-dir .\out
AltConvert.exe convert track.wav --target mp3 --bitrate 320k --json

# Merge images and PDFs into a single PDF
AltConvert.exe convert page1.png page2.pdf --merge --output-dir .\out

# Convert web pages or media links
AltConvert.exe convert https://example.com --target pdf
AltConvert.exe convert https://example.com/audio.mp3 --target mp3

# PDF Toolkit, Image Privacy & Custom Pipelines (v1.6+)
AltConvert.exe pdf-tools split report.pdf --mode range --pages "1-3, 5" --output-dir .\split
AltConvert.exe pdf-tools encrypt report.pdf --password "secret" --output locked.pdf
AltConvert.exe pdf-tools watermark report.pdf --text "CONFIDENTIAL" --output marked.pdf
AltConvert.exe image-tools photo.jpg --strip-metadata --max-width 1920 --target webp
AltConvert.exe pipeline list
AltConvert.exe pipeline run web_webp photo.jpg --output-dir .\out

# Inspect engines, formats, diagnostics, and Explorer context menu
AltConvert.exe engines
AltConvert.exe formats --json
AltConvert.exe doctor --json
AltConvert.exe context-menu install
AltConvert.exe --version
# Also runnable via: python -m altconvert --help
```

---

## Keyboard Shortcuts

| Shortcut | Action |
|---|---|
| `Hold Left Alt` (Explorer / Desktop) | Open Radial Conversion Menu |
| `Alt + Shift + T` (Global, configurable) | Capture Screen Region → OCR |
| `Ctrl + O` | Add files to queue |
| `Ctrl + L` | Focus Web URL bar |
| `Ctrl + 1..6` | Switch tabs (Convert / OCR / Tools / History / Settings / Engines) |
| `Ctrl + ,` | Open Settings |
| `Delete` | Remove selected row from queue |
| `F5` | Rescan local engines |

---

## Multilingual Interface

AltConvert natively supports **English (`en`)**, **Turkish (`tr`)**, and **Spanish (`es`)**.
By default (`auto`), it matches your Windows display language and can be switched anytime in **Settings → Interface Language**.

---

## Privacy & Security

- No analytics, tracking, or background network calls.
- All document, media, and OCR conversions happen strictly on your local computer.
- See [SECURITY.md](SECURITY.md) for our security policy and [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) for component licenses.

---

## Testing & Quality

```powershell
uv run ruff check .
uv run mypy altconvert main.py
uv run pytest -v
```

---

## License & Author

Copyright © 2026 **Çağatay Kendir**.
Licensed under the **GNU Affero General Public License v3.0 or later (`AGPL-3.0-or-later`)** — see [LICENSE](LICENSE) and [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
