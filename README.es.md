<div align="center">

# AltConvert

**Conversor de Archivos para Windows 100% Sin Conexión, Menú Radial (`Alt Izquierdo`), OCR Studio y Web → PDF/MP3**

[![CI](https://github.com/caca0638/AltConvert/actions/workflows/ci.yml/badge.svg)](https://github.com/caca0638/AltConvert/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/caca0638/AltConvert?include_prereleases&label=versi%C3%B3n)](https://github.com/caca0638/AltConvert/releases)
[![Licencia: AGPL-3.0](https://img.shields.io/badge/Licencia-AGPL--3.0-blue.svg)](LICENSE)
[![Plataforma: Windows 10/11](https://img.shields.io/badge/Plataforma-Windows%2010%2F11-0078D6.svg)](#instalaci%C3%B3n)
[![Idiomas: EN | TR | ES](https://img.shields.io/badge/Interfaz-EN%20%7C%20TR%20%7C%20ES-2ea44f.svg)](#interfaz-multiling%C3%BCe)

[English](README.md) • [Türkçe](README.tr.md) • [Español](README.es.md)

</div>

---

**AltConvert** convierte tus archivos en Windows al formato que necesites — **100% en local, sin subidas a la nube, sin anuncios y sin marcas de agua.**
Selecciona archivos en el Explorador o Escritorio y **mantén pulsado `Alt Izquierdo` (~300 ms)** para abrir el menú radial, o utiliza la aplicación de escritorio, el menú contextual del Explorador o la CLI.

<p align="center">
  <img src="docs/images/main_dark.png" alt="AltConvert Tema Oscuro" width="49%" />
  <img src="docs/images/main_light.png" alt="AltConvert Tema Claro" width="49%" />
</p>
<p align="center">
  <img src="docs/images/radial_menu.png" alt="AltConvert Menú Radial" width="38%" />
  <img src="docs/images/ocr_studio.png" alt="AltConvert OCR Studio" width="59%" />
</p>

---

## Características Principales

- **Menú Radial con Alt Izquierdo:** Mantén `Alt Izquierdo` sobre archivos seleccionados en Windows Explorer (incluidas pestañas de Windows 11) o Escritorio para convertir al instante, combinar `PDF+`, extraer audio y comprimir.
- **47 Formatos de Origen / 316 Pares de Conversión:** Imágenes (`HEIC`/`AVIF`/`SVG`/`JFIF`), `PDF`, `EPUB → PDF`, documentos Office (`DOCX`/`XLSX`/`PPTX`/`ODT`/`RTF`), Markdown, datos (`CSV`/`XLSX`/`JSON`) y Video/Audio completo con FFmpeg.
- **OCR Studio Sin Conexión y Captura de Pantalla (`Alt+Shift+T`):** Motor híbrido **Windows Media OCR + Tesseract + Ollama Vision local**, preprocesamiento OpenCV, selección de regiones, PDF buscable y corrección local con IA.
- **Enlace Web → PDF y MP3:** Arrastra o pega enlaces web (o accesos directos `.url`) para generar PDF A4 limpio o extraer MP3 con `yt-dlp` + FFmpeg locales.
- **Controles de Calidad y Compresión:** Calidad JPEG/WebP, tasa de bits MP3 (`128`/`192`/`256`/`320 kbps`), perfiles de video H.264 (`CRF 30/26/21`) y DPI de compresión PDF (`96/150/220`).
- **Interfaz Multilingüe (`EN` / `TR` / `ES`):** Detecta automáticamente el idioma de Windows con cambio instantáneo en Ajustes.
- **Privacidad y Seguridad:** Cero telemetría. Las descargas opcionales de herramientas verifican HTTPS oficial, seguridad de archivos y suma SHA-256.

---

## Instalación

Los paquetes de Windows no requieren instalar Python:

| Paquete | Ideal Para | Notas |
|---|---|---|
| **Instalador Windows (`AltConvert-v1.5.0-win64-setup.exe`)** | Uso diario | Inicio rápido (`--onedir`), accesos directos, menú contextual opcional y desinstalación limpia |
| **ZIP Portátil (`AltConvert-v1.5.0-win64-portable.zip`)** | USB / sin instalación | Descomprime y ejecuta `AltConvert.exe` |
| **Ejecutable Único (`AltConvert-v1.5.0-win64.exe`)** | Portabilidad en un solo archivo | Ejecutable autónomo sin dependencias |

### Ejecutar desde Código Fuente

```powershell
git clone https://github.com/caca0638/AltConvert.git
cd AltConvert
uv sync --extra dev
uv run python main.py
```

---

## Ejemplos de CLI

```powershell
AltConvert.exe convert libro.epub notas.md --target pdf --output-dir .\salida
AltConvert.exe convert pista.wav --target mp3 --bitrate 320k --json
AltConvert.exe convert pag1.png pag2.pdf --merge
AltConvert.exe formats --json
AltConvert.exe doctor --json
AltConvert.exe --version
```

---

## Licencia y Autor

Copyright © 2026 **Çağatay Kendir**.
Licenciado bajo **GNU Affero General Public License v3.0 o posterior (`AGPL-3.0-or-later`)** — consulta [LICENSE](LICENSE) y [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
