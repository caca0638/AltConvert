# AltConvert

[![CI](https://github.com/caca0638/AltConvert/actions/workflows/ci.yml/badge.svg)](https://github.com/caca0638/AltConvert/actions/workflows/ci.yml)
[![Sürüm](https://img.shields.io/github/v/release/caca0638/AltConvert?label=s%C3%BCr%C3%BCm)](https://github.com/caca0638/AltConvert/releases)
[![Lisans: AGPL-3.0](https://img.shields.io/badge/Lisans-AGPL--3.0-blue.svg)](LICENSE)
[![Windows 10/11](https://img.shields.io/badge/Platform-Windows%2010%2F11-0078D6.svg)](#kurulum)

[English](README.md) | [Türkçe](README.tr.md) | [Español](README.es.md)

**[Windows için AltConvert’i indir](https://github.com/caca0638/AltConvert/releases/latest)**

AltConvert, Python ve PySide6 ile yazılmış yerel bir Windows dosya dönüştürücüsüdür. Dosya Gezgini'nde veya Masaüstünde dosyaları seçip `Sol Alt` tuşuna ~300 ms basılı tuttuğunuzda açılan radyal menüden hedef formatı seçebilirsiniz. Dönüşümler tamamen bilgisayarınızda çalışır; dosya yükleme, hesap ya da reklam yoktur.

Radyal menüye ek olarak toplu kuyruk arayüzü, çevrimdışı OCR sekmesi, PDF/görsel araçları, izlenen klasörler, Explorer sağ tık menüsü ve komut satırı (CLI) içerir.

<p align="center">
  <img src="docs/images/demo_radial.gif" alt="AltConvert radyal menü demosu" width="84%" />
</p>
<p align="center">
  <img src="docs/images/main_dark.png" alt="AltConvert koyu tema" width="49%" />
  <img src="docs/images/main_light.png" alt="AltConvert açık tema" width="49%" />
</p>
<p align="center">
  <img src="docs/images/tools_hub.png" alt="AltConvert araçlar sekmesi" width="49%" />
  <img src="docs/images/ocr_studio.png" alt="AltConvert OCR sekmesi" width="49%" />
</p>

## Neler yapabilir?

- Dosya Gezgini'nde (Windows 11 sekmeleri dahil) veya Masaüstünde seçili dosyalarda `Sol Alt` basılı tutup anında format dönüştürme, tek PDF'te birleştirme (`PDF+`), ses ayıklama veya sıkıştırma yapabilirsiniz.
- 47 kaynak format (318 dönüşüm çifti): görseller (`PNG`, `JPG`, `WEBP`, `HEIC`, `AVIF`, `SVG`, `ICO`, `GIF`, `TIFF`, `BMP`), `PDF`, `EPUB`, Ofis belgeleri (`DOCX`, `XLSX`, `PPTX`, `ODT`, `RTF`), Markdown, tablo verileri (`CSV`, `XLSX`, `JSON`) ve FFmpeg ile video/ses formatları.
- Araçlar sekmesi (`Ctrl+3`) ile PDF bölme, sayfa sıralama/silme, AES-256 şifreleme/çözme, filigran ekleme, görsellerden EXIF/GPS/XMP temizleme, toplu boyutlandırma, çok adımlı özel profiller ve izlenen klasörler (Watch Folders) tek yerde toplanır.
- OCR sekmesi ve ekran yakalama (`Alt+Shift+T`) ek indirme gerektirmeden Windows Media OCR ile çalışır. İsterseniz el yazısı, aranabilir PDF veya yerel yazım düzeltme için Tesseract ya da yerel Ollama (`glm-ocr`, `qwen3-vl`) açabilirsiniz.
- Web linkleri ve `.url` dosyaları yerel Edge/Chrome ile A4 PDF'e, `yt-dlp` + FFmpeg ile MP3'e çevrilebilir.
- JPEG/WebP kalitesi, MP3 bit hızı (`128`-`320 kbps`), video CRF ayarı ve PDF sıkıştırma DPI değerleri Ayarlar'dan değiştirilebilir.
- Arayüz Türkçe, İngilizce ve İspanyolca destekler; dil değişimi yeniden başlatma gerektirmez.

## Kurulum

Hazır Windows paketleri Python gerektirmez. [Releases](https://github.com/caca0638/AltConvert/releases) sayfasından indirebilirsiniz:

| Paket | Açıklama |
|---|---|
| `AltConvert-v1.6.3-win64-setup.exe` | Standart Windows kurulumu (`--onedir`, hızlı açılış, kısayollar, opsiyonel sağ tık menüsü, temiz kaldırma) |
| `AltConvert-v1.6.3-win64-portable.zip` | Klasöre çıkarıp doğrudan `AltConvert.exe` çalıştırın |
| `AltConvert-v1.6.3-win64.exe` | Tek dosya taşınabilir EXE |

Uygulama henüz ticari kod imzalama sertifikasına sahip olmadığı için ilk açılışta Windows SmartScreen uyarısı çıkabilir. İndirdiğiniz dosyayı `SHA256SUMS.txt` ile doğruladıktan sonra **Ek bilgi -> Yine de çalıştır** diyebilirsiniz:

```powershell
Get-FileHash .\AltConvert-v1.6.3-win64-setup.exe -Algorithm SHA256
```

### Kaynaktan çalıştırma

Windows 10/11, Python 3.11+ ve [`uv`](https://docs.astral.sh/uv/) gerekir.

```powershell
git clone https://github.com/caca0638/AltConvert.git
cd AltConvert
uv sync --extra dev
uv run python main.py
```

Yerel test ve paketleme:

```powershell
uv run ruff check .
uv run mypy altconvert main.py
uv run pytest -v
.\build_exe.ps1 -Mode all
```

## CLI örnekleri

```powershell
AltConvert.exe convert belge.epub rapor.md --target pdf --output-dir .\cikti
AltConvert.exe convert ses.wav --target mp3 --bitrate 320k --json
AltConvert.exe convert sayfa1.png sayfa2.pdf --merge
AltConvert.exe pdf-tools watermark rapor.pdf --text "GİZLİ" --output filigranli.pdf
AltConvert.exe image-tools foto.jpg --strip-metadata --max-width 1920 --target webp
AltConvert.exe pipeline run web_webp foto.jpg --output-dir .\cikti
AltConvert.exe formats --json
AltConvert.exe doctor --json
AltConvert.exe context-menu install
AltConvert.exe --version
```

## Lisans

Telif Hakkı (c) 2026 Çağatay Kendir. [AGPL-3.0-or-later](LICENSE) ile lisanslanmıştır. Üçüncü parti lisansları [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) dosyasındadır.
