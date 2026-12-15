# Security Policy

## Privacy & Offline-First Guarantee

AltConvert is designed as a **local, offline-first** Windows application:

- **Zero telemetry or analytics:** AltConvert does not collect usage analytics, file names, or document contents.
- **Local conversions:** Image, PDF, EPUB, Office, Markdown, Data, Audio/Video, and OCR conversions run entirely on your machine.
- **Explicit network operations only:** Network access occurs only when you explicitly:
  1. Convert a web URL (`Link → PDF` or `Link → MP3`),
  2. Click **Install** for optional tools (`FFmpeg`, `yt-dlp`, `LibreOffice`, `Tesseract`), or
  3. Click **Check for Updates** in Settings (queries GitHub Releases API).
- **Download integrity:** Optional tool downloads enforce HTTPS on official hosts, archive safety checks (zip-slip & size limits), and SHA-256 verification where published upstream.

## Supported Versions

| Version | Supported |
|---|---|
| `1.5.x` | Yes |
| `< 1.5` | No |

## Reporting a Vulnerability

If you discover a security vulnerability, please do **not** open a public issue with exploit details.

Please report it privately via **GitHub Security Advisories**:
`https://github.com/caca0638/AltConvert/security/advisories/new`

Please include steps to reproduce, affected version, and Windows version.
We aim to acknowledge reports within 72 hours.
