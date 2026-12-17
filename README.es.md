# AltConvert

[![CI](https://github.com/caca0638/AltConvert/actions/workflows/ci.yml/badge.svg)](https://github.com/caca0638/AltConvert/actions/workflows/ci.yml)
[![Versión](https://img.shields.io/github/v/release/caca0638/AltConvert?label=versi%C3%B3n)](https://github.com/caca0638/AltConvert/releases)
[![Licencia: AGPL-3.0](https://img.shields.io/badge/Licencia-AGPL--3.0-blue.svg)](LICENSE)
[![Windows 10/11](https://img.shields.io/badge/Plataforma-Windows%2010%2F11-0078D6.svg)](#instalaci%C3%B3n)

[English](README.md) | [Türkçe](README.tr.md) | [Español](README.es.md)

**[Descargar AltConvert para Windows](https://github.com/caca0638/AltConvert/releases/latest)**

AltConvert es un conversor de archivos local para Windows hecho con Python y PySide6. Selecciona archivos en el Explorador o el Escritorio, mantén pulsado `Alt Izquierdo` (~300 ms) y elige el formato de salida en el menú radial. Todo se procesa en tu equipo, sin subir archivos ni pedir cuentas.

También incluye una ventana de escritorio con cola por lotes, pestaña de OCR sin conexión, herramientas de PDF e imagen, carpetas vigiladas, entrada en el menú contextual de Windows y una CLI.

<p align="center">
  <img src="docs/images/demo_radial.gif" alt="Demo del menú radial de AltConvert" width="84%" />
</p>
<p align="center">
  <img src="docs/images/main_dark.png" alt="AltConvert tema oscuro" width="49%" />
  <img src="docs/images/main_light.png" alt="AltConvert tema claro" width="49%" />
</p>
<p align="center">
  <img src="docs/images/tools_hub.png" alt="Pestaña de herramientas de AltConvert" width="49%" />
  <img src="docs/images/ocr_studio.png" alt="Pestaña OCR de AltConvert" width="49%" />
</p>

## Qué incluye

- Menú radial con `Alt Izquierdo` en el Explorador (incluidas pestañas de Windows 11) o Escritorio para convertir, unir PDFs (`PDF+`), extraer audio o comprimir archivos.
- 47 formatos de entrada (318 pares): imágenes (`PNG`, `JPG`, `WEBP`, `HEIC`, `AVIF`, `SVG`, `ICO`, `GIF`, `TIFF`, `BMP`), `PDF`, `EPUB`, documentos Office (`DOCX`, `XLSX`, `PPTX`, `ODT`, `RTF`), Markdown, datos (`CSV`, `XLSX`, `JSON`) y video/audio con FFmpeg.
- Pestaña Herramientas (`Ctrl+3`): dividir, reordenar, cifrar/descifrar AES-256 y poner marca de agua en PDFs; eliminar EXIF/GPS/XMP y redimensionar imágenes por lotes; perfiles multipaso reutilizables y carpetas vigiladas en segundo plano.
- OCR y captura de pantalla (`Alt+Shift+T`) listos sin descargas extra gracias a Windows Media OCR, con soporte opcional para Tesseract y Ollama local (`glm-ocr`, `qwen3-vl`).
- Conversión de enlaces web y accesos `.url` a PDF A4 (Edge/Chrome headless) o MP3 (`yt-dlp` + FFmpeg).
- Ajustes de calidad JPEG/WebP, tasa de bits MP3 (`128` a `320 kbps`), perfiles CRF de video y DPI de compresión PDF.
- Interfaz en inglés, turco y español con cambio en vivo desde Ajustes.

## Instalación

Los paquetes de Windows no requieren Python. Disponibles en [Releases](https://github.com/caca0638/AltConvert/releases):

| Paquete | Notas |
|---|---|
| `AltConvert-v1.6.3-win64-setup.exe` | Instalador estándar (`--onedir`, inicio rápido, accesos directos, menú contextual opcional y desinstalación limpia) |
| `AltConvert-v1.6.3-win64-portable.zip` | Descomprimir y ejecutar `AltConvert.exe` |
| `AltConvert-v1.6.3-win64.exe` | Ejecutable único sin dependencias |

Como el proyecto aún no cuenta con certificado comercial de firma de código, Windows SmartScreen puede mostrar un aviso la primera vez. Puedes comprobar el hash en `SHA256SUMS.txt` y pulsar **Más información -> Ejecutar de todas formas**:

```powershell
Get-FileHash .\AltConvert-v1.6.3-win64-setup.exe -Algorithm SHA256
```

### Ejecutar desde el código fuente

Requiere Windows 10/11, Python 3.11+ y [`uv`](https://docs.astral.sh/uv/).

```powershell
git clone https://github.com/caca0638/AltConvert.git
cd AltConvert
uv sync --extra dev
uv run python main.py
```

## Ejemplos de CLI

```powershell
AltConvert.exe convert libro.epub notas.md --target pdf --output-dir .\salida
AltConvert.exe convert pista.wav --target mp3 --bitrate 320k --json
AltConvert.exe convert pag1.png pag2.pdf --merge
AltConvert.exe pdf-tools watermark informe.pdf --text "CONFIDENCIAL" --output marcado.pdf
AltConvert.exe image-tools foto.jpg --strip-metadata --max-width 1920 --target webp
AltConvert.exe pipeline run web_webp foto.jpg --output-dir .\salida
AltConvert.exe formats --json
AltConvert.exe doctor --json
AltConvert.exe --version
```

## Licencia

Copyright (c) 2026 Çağatay Kendir. Publicado bajo [AGPL-3.0-or-later](LICENSE). Las licencias de terceros se detallan en [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
