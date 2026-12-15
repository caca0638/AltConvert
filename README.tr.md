<div align="center">

# AltConvert

**%100 Çevrimdışı Windows Dosya Dönüştürücü, Radyal Menü (`Sol Alt`), OCR Stüdyosu ve Link → PDF/MP3 Aracı**

[![CI](https://github.com/caca0638/AltConvert/actions/workflows/ci.yml/badge.svg)](https://github.com/caca0638/AltConvert/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/caca0638/AltConvert?include_prereleases&label=s%C3%BCr%C3%BCm)](https://github.com/caca0638/AltConvert/releases)
[![Lisans: AGPL-3.0](https://img.shields.io/badge/Lisans-AGPL--3.0-blue.svg)](LICENSE)
[![Platform: Windows 10/11](https://img.shields.io/badge/Platform-Windows%2010%2F11-0078D6.svg)](#kurulum)
[![Diller: TR | EN | ES](https://img.shields.io/badge/Aray%C3%BCz-TR%20%7C%20EN%20%7C%20ES-2ea44f.svg)](#%C3%A7oklu-dil-deste%C4%9Fi)

[English](README.md) • [Türkçe](README.tr.md) • [Español](README.es.md)

</div>

---

**AltConvert**, Windows masaüstünüzdeki dosyaları **buluta yüklemeden, reklamsız ve tamamen çevrimdışı** şekilde saniyeler içinde dönüştürür.
Dosya Gezgini veya Masaüstünde dosya seçip **`Sol Alt` tuşuna (~300 ms) basılı tutarak** açılan radyal menüyle anında dönüştürebilir, ya da masaüstü arayüzünü, sağ tık menüsünü ve CLI'yı kullanabilirsiniz.

<p align="center">
  <img src="docs/images/main_dark.png" alt="AltConvert Koyu Tema" width="49%" />
  <img src="docs/images/main_light.png" alt="AltConvert Açık Tema" width="49%" />
</p>
<p align="center">
  <img src="docs/images/radial_menu.png" alt="AltConvert Radyal Menü" width="38%" />
  <img src="docs/images/ocr_studio.png" alt="AltConvert OCR Stüdyosu" width="59%" />
</p>

---

## Öne Çıkan Özellikler

- **Sol Alt Radyal Menü:** Windows 10/11 (çok sekmeli Gezgin dahil) veya Masaüstünde seçili dosyalar üzerinde `Sol Alt` ile tek hamlede dönüştürme, `PDF+` birleştirme, ses ayıklama ve sıkıştırma.
- **47 Kaynak Format / 316 Dönüşüm Çifti:** Görseller (`HEIC`/`AVIF`/`SVG`/`JFIF` dahil), `PDF`, `EPUB → PDF`, Ofis belgeleri (`DOCX`/`XLSX`/`PPTX`/`ODT`/`RTF`), Markdown, veri (`CSV`/`XLSX`/`JSON`) ve FFmpeg ile tüm video/ses formatları.
- **Çevrimdışı OCR Stüdyosu ve Ekran Yakalama (`Alt+Shift+T`):** Hibrit **Windows Media OCR + Tesseract + Yerel Ollama Vision**, OpenCV gölge/eğim düzeltme, alan seçimi, aranabilir PDF üretimi ve yerel AI Türkçe yazım toparlama (yan yana Fark görünümüyle).
- **Web Link → PDF ve MP3:** Tarayıcı linklerini veya `.url` kısayollarını sürükleyip yerel Edge/Chrome ile temiz A4 PDF veya `yt-dlp` + FFmpeg ile MP3 dosyasına çevirin.
- **Kalite ve Sıkıştırma Kontrolleri:** Ayarlanabilir JPEG/WebP kalitesi, MP3 bit hızı (`128`/`192`/`256`/`320 kbps`), video sıkıştırma profili (`CRF 30/26/21`) ve PDF sıkıştırma DPI (`96/150/220`).
- **Çoklu Dil Desteği (`TR` / `EN` / `ES`):** Türkçe, İngilizce ve İspanyolca tam arayüz desteği.
- **Gizlilik Odaklı:** Sıfır telemetri. İsteğe bağlı araç indirmelerinde yalnızca resmi HTTPS kaynakları, arşiv güvenlik denetimi ve SHA-256 doğrulaması uygulanır.

---

## Kurulum

Hazır Windows paketleri Python kurulumu gerektirmez — her Windows 10/11 bilgisayarda doğrudan çalışır:

| Paket | Kimler İçin | Özellikler |
|---|---|---|
| **Windows Kurulum (`AltConvert-v1.5.0-win64-setup.exe`)** | Günlük kullanıcılar | Hızlı açılış (`--onedir`), Başlat Menüsü & Masaüstü kısayolu, opsiyonel sağ tık menüsü ve temiz kaldırma |
| **Taşınabilir ZIP (`AltConvert-v1.5.0-win64-portable.zip`)** | Kurulumsuz / USB kullanım | Klasöre çıkarıp doğrudan `AltConvert.exe` çalıştırın |
| **Tek Dosya EXE (`AltConvert-v1.5.0-win64.exe`)** | Tek dosya taşınabilirlik | Bağımsız tek çalıştırılabilir dosya |

### Kaynaktan Çalıştırma (Geliştiriciler)

```powershell
git clone https://github.com/caca0638/AltConvert.git
cd AltConvert
uv sync --extra dev
uv run python main.py
```

### Paketleme & Doğrulama

```powershell
# Kalite kontrolleri ve testler
uv run ruff check .
uv run mypy altconvert main.py
uv run pytest -v

# Tek EXE, Taşınabilir ZIP ve Kurulum üretimi
.\build_exe.ps1 -Mode all
```

---

## CLI Örnekleri

```powershell
AltConvert.exe convert belge.epub rapor.md --target pdf --output-dir .\cikti
AltConvert.exe convert ses.wav --target mp3 --bitrate 320k --json
AltConvert.exe convert sayfa1.png sayfa2.pdf --merge
AltConvert.exe formats --json
AltConvert.exe doctor --json
AltConvert.exe context-menu install
AltConvert.exe --version
```

---

## Lisans ve Geliştirici

Telif Hakkı © 2026 **Çağatay Kendir**.
**GNU Affero General Public License v3.0 veya üzeri (`AGPL-3.0-or-later`)** ile lisanslanmıştır — ayrıntılar için [LICENSE](LICENSE) ve [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
