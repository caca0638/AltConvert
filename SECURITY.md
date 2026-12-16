# Security Policy

## Privacy and Network Behavior

AltConvert runs locally on Windows:

- No telemetry, crash uploads, or usage tracking.
- Image, PDF, EPUB, Office, Markdown, tabular data, audio/video, and OCR conversions all run on your machine.
- Network requests only happen when you explicitly convert a web URL (`Link -> PDF` or `Link -> MP3`), install an optional tool from the Engines tab (`FFmpeg`, `yt-dlp`, `LibreOffice`, `Tesseract`), or click **Check for Updates** in Settings.
- Optional tool downloads use HTTPS on official hosts, reject zip-slip paths and oversized payloads, and check SHA-256 hashes where published upstream.
- Local Ollama OCR endpoints default to loopback hosts (`127.0.0.1`, `localhost`, `::1`).

## Supported Versions

| Version | Supported |
|---|---|
| `1.6.x` | Yes |
| `< 1.6` | No |

## Reporting a Vulnerability

Please do not open a public issue with exploit details.

Report vulnerabilities privately through GitHub Security Advisories:
`https://github.com/caca0638/AltConvert/security/advisories/new`

Include reproduction steps, the AltConvert version, and your Windows version. I aim to respond within 72 hours.
