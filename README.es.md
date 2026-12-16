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

**AltConvert** convierte tus archivos en Windows al formato que necesites — **100% en local, sin subidas a la nube, sin claves API, sin anuncios y sin marcas de agua.**
Selecciona archivos en el Explorador o Escritorio y **mantén pulsado `Alt Izquierdo` (~300 ms)** para abrir el menú radial, o utiliza la aplicación de escritorio, el **Centro de Herramientas y Automatización**, el menú contextual o la CLI.

<p align="center">
  <img src="docs/images/demo_radial.gif" alt="AltConvert Demo Interactiva" width="84%" />
</p>
<p align="center">
  <img src="docs/images/main_dark.png" alt="AltConvert Tema Oscuro" width="49%" />
  <img src="docs/images/main_light.png" alt="AltConvert Tema Claro" width="49%" />
</p>
<p align="center">
  <img src="docs/images/tools_hub.png" alt="AltConvert Herramientas y Automatización" width="49%" />
  <img src="docs/images/ocr_studio.png" alt="AltConvert OCR Studio" width="49%" />
</p>

---

## Características Principales

- **Menú Radial con Alt Izquierdo:** Mantén `Alt Izquierdo` sobre archivos seleccionados en Windows Explorer (incluidas pestañas de Windows 11) o Escritorio para convertir al instante, combinar `PDF+`, extraer audio y comprimir.
- **Herramientas y Automatización (`Ctrl+3`):**
  - **Herramientas PDF:** Dividir PDF (por página, bloques o rangos), reordenar/eliminar páginas, cifrar/descifrar AES-256 y añadir marcas de agua diagonales con soporte Unicode completo.
  - **Imagen y Privacidad:** Inspeccionar y eliminar metadatos EXIF/GPS/XMP/PNG y redimensionar lotes conservando la proporción.
  - **Perfiles Personalizados (Pipelines):** Cadenas multipaso sin conexión (limpiar EXIF → redimensionar → convertir → comprimir/marca de agua PDF) aplicables a archivos o a la cola activa.
  - **Carpetas Vigiladas (Watch Folders):** Conversión automática en segundo plano con verificación de estabilidad de escritura.
- **47 Formatos de Origen / 316 Pares de Conversión:** Imágenes (`HEIC`/`AVIF`/`SVG`/`JFIF`), `PDF`, `EPUB → PDF`, documentos Office (`DOCX`/`XLSX`/`PPTX`/`ODT`/`RTF`), Markdown, datos (`CSV`/`XLSX`/`JSON`) y Video/Audio completo con FFmpeg.
- **OCR Studio Sin Conexión y Captura de Pantalla (`Alt+Shift+T`):** **Windows Media OCR (0 MB)** integrado y listo en cualquier PC, con **Tesseract** y **Ollama Vision local** opcionales, preprocesamiento OpenCV, PDF buscable y corrección multilingüe con IA local.
- **Enlace Web → PDF y MP3:** Arrastra o pega enlaces web (o accesos directos `.url`) para generar PDF A4 limpio o extraer MP3 con `yt-dlp` + FFmpeg locales.
- **Controles de Calidad y Compresión:** Calidad JPEG/WebP, tasa de bits MP3 (`128`/`192`/`256`/`320 kbps`), perfiles de video H.264/VP9 (`CRF 30/26/21`) y DPI de compresión PDF (`96/150/220`).
- **Interfaz Multilingüe en Vivo (`EN` / `TR` / `ES`):** Detecta automáticamente el idioma de Windows con cambio instantáneo en todas las pestañas, diálogos y bandeja.
- **Privacidad y Seguridad:** Cero telemetría y cero claves API en la nube. Las descargas opcionales verifican HTTPS oficial, seguridad de archivos y suma SHA-256.

---

## Instalación

Los paquetes de Windows no requieren instalar Python:

| Paquete | Ideal Para | Notas |
|---|---|---|
| **Instalador Windows (`AltConvert-v1.6.2-win64-setup.exe`)** | Uso diario | Inicio rápido (`--onedir`), accesos directos, menú contextual opcional y desinstalación limpia |
| **ZIP Portátil (`AltConvert-v1.6.2-win64-portable.zip`)** | USB / sin instalación | Descomprime y ejecuta `AltConvert.exe` |
| **Ejecutable Único (`AltConvert-v1.6.2-win64.exe`)** | Portabilidad en un solo archivo | Ejecutable autónomo sin dependencias |

> **Nota sobre Windows SmartScreen:** Al ser un proyecto independiente de código abierto sin certificado comercial de firma, Windows SmartScreen puede mostrar *"Windows protegió su PC"*. Verifica el hash con `SHA256SUMS.txt` y pulsa **Más información → Ejecutar de todas formas**:
> ```powershell
> Get-FileHash .\AltConvert-v1.6.2-win64-setup.exe -Algorithm SHA256
> ```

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
AltConvert.exe pdf-tools watermark informe.pdf --text "CONFIDENCIAL" --output marcado.pdf
AltConvert.exe image-tools foto.jpg --strip-metadata --max-width 1920 --target webp
AltConvert.exe pipeline run web_webp foto.jpg --output-dir .\salida
AltConvert.exe formats --json
AltConvert.exe doctor --json
AltConvert.exe --version
```

---

## Licencia y Autor

Copyright © 2026 **Çağatay Kendir**.
Licenciado bajo **GNU Affero General Public License v3.0 o posterior (`AGPL-3.0-or-later`)** — consulta [LICENSE](LICENSE) y [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
