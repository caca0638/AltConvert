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

**AltConvert**, Windows masaüstünüzdeki dosyaları **buluta yüklemeden, API anahtarsız, reklamsız ve tamamen çevrimdışı** şekilde saniyeler içinde dönüştürür.
Dosya Gezgini veya Masaüstünde dosya seçip **`Sol Alt` tuşuna (~300 ms) basılı tutarak** açılan radyal menüyle anında dönüştürebilir, ya da masaüstü arayüzünü, **Araçlar ve Otomasyon Merkezi**ni, sağ tık menüsünü ve CLI'yı kullanabilirsiniz.

<p align="center">
  <img src="docs/images/demo_radial.gif" alt="AltConvert Canlı Demo" width="84%" />
</p>
<p align="center">
  <img src="docs/images/main_dark.png" alt="AltConvert Koyu Tema" width="49%" />
  <img src="docs/images/main_light.png" alt="AltConvert Açık Tema" width="49%" />
</p>
<p align="center">
  <img src="docs/images/tools_hub.png" alt="AltConvert Araçlar ve Otomasyon" width="49%" />
  <img src="docs/images/ocr_studio.png" alt="AltConvert OCR Stüdyosu" width="49%" />
</p>

---

## Öne Çıkan Özellikler

- **Sol Alt Radyal Menü:** Windows 10/11 (çok sekmeli Gezgin dahil) veya Masaüstünde seçili dosyalar üzerinde `Sol Alt` ile tek hamlede dönüştürme, `PDF+` birleştirme, ses ayıklama ve sıkıştırma.
- **Araçlar ve Otomasyon Merkezi (`Ctrl+3`):**
  - **PDF Araçları:** PDF bölme (sayfa başı, sabit paket veya aralık), sayfa sıralama/silme, AES-256 şifreleme/şifre kaldırma ve tam Türkçe Unicode destekli çapraz filigran ekleme.
  - **Görsel ve Gizlilik Araçları:** EXIF/GPS/XMP/PNG üst verisi tarama ve pikseli koruyarak temizleme, en-boy oranı korumalı toplu boyutlandırma.
  - **Özel Profiller / Boru Hatları (Pipelines):** Çok adımlı çevrimdışı zincirler (EXIF temizle → boyutlandır → dönüştür → PDF sıkıştır/filigranla) oluşturup dosyalara veya aktif kuyruğa uygulayın.
  - **İzlenen Klasörler (Watch Folders):** Seçili klasöre düşen yeni dosyaları yazma kararlılığı kontrolüyle otomatik dönüştürün.
- **47 Kaynak Format / 316 Dönüşüm Çifti:** Görseller (`HEIC`/`AVIF`/`SVG`/`JFIF` dahil), `PDF`, `EPUB → PDF`, Ofis belgeleri (`DOCX`/`XLSX`/`PPTX`/`ODT`/`RTF`), Markdown, veri (`CSV`/`XLSX`/`JSON`) ve FFmpeg ile tüm video/ses formatları.
- **Çevrimdışı OCR Stüdyosu ve Ekran Yakalama (`Alt+Shift+T`):** Her Windows PC'de kurulumsuz çalışan **0 MB Windows Media OCR** + isteğe bağlı **Tesseract** ve **Yerel Ollama Vision**, OpenCV gölge/eğim düzeltme, alan seçimi, aranabilir PDF üretimi ve çok dilli yerel AI yazım toparlama (yan yana Fark görünümüyle).
- **Web Link → PDF ve MP3:** Tarayıcı linklerini veya `.url` kısayollarını sürükleyip yerel Edge/Chrome ile temiz A4 PDF veya `yt-dlp` + FFmpeg ile MP3 dosyasına çevirin.
- **Kalite ve Sıkıştırma Kontrolleri:** Ayarlanabilir JPEG/WebP kalitesi, MP3 bit hızı (`128`/`192`/`256`/`320 kbps`), video sıkıştırma profili (`CRF 30/26/21`) ve PDF sıkıştırma DPI (`96/150/220`).
- **Canlı Çoklu Dil Desteği (`TR` / `EN` / `ES`):** Türkçe, İngilizce ve İspanyolca tam arayüz desteği (tüm sekmelerde, kuyrukta, diyaloglarda ve sistem tepsisinde anında geçiş).
- **Gizlilik Odaklı:** Sıfır telemetri, sıfır bulut API anahtarı. İsteğe bağlı araç indirmelerinde yalnızca resmi HTTPS kaynakları, arşiv güvenlik denetimi ve SHA-256 doğrulaması uygulanır.

---

## Kurulum

Hazır Windows paketleri Python kurulumu gerektirmez — her Windows 10/11 bilgisayarda doğrudan çalışır:

| Paket | Kimler İçin | Özellikler |
|---|---|---|
| **Windows Kurulum (`AltConvert-v1.6.2-win64-setup.exe`)** | Günlük kullanıcılar | Hızlı açılış (`--onedir`), Başlat Menüsü & Masaüstü kısayolu, opsiyonel sağ tık menüsü ve temiz kaldırma |
| **Taşınabilir ZIP (`AltConvert-v1.6.2-win64-portable.zip`)** | Kurulumsuz / USB kullanım | Klasöre çıkarıp doğrudan `AltConvert.exe` çalıştırın |
| **Tek Dosya EXE (`AltConvert-v1.6.2-win64.exe`)** | Tek dosya taşınabilirlik | Bağımsız tek çalıştırılabilir dosya |

> **Windows SmartScreen Notu:** AltConvert bağımsız bir açık kaynak projedir; ticari kod imzalama sertifikası henüz bulunmadığı için ilk çalıştırmada *"Windows bilgisayarınızı korudu"* uyarısı çıkabilir. İndirdiğiniz dosyanın SHA-256 özetini `SHA256SUMS.txt` ile doğruladıktan sonra **Ek bilgi → Yine de çalıştır** seçebilirsiniz:
> ```powershell
> Get-FileHash .\AltConvert-v1.6.2-win64-setup.exe -Algorithm SHA256
> ```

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
AltConvert.exe pdf-tools watermark rapor.pdf --text "GİZLİ" --output filigranli.pdf
AltConvert.exe image-tools foto.jpg --strip-metadata --max-width 1920 --target webp
AltConvert.exe pipeline run web_webp foto.jpg --output-dir .\cikti
AltConvert.exe formats --json
AltConvert.exe doctor --json
AltConvert.exe context-menu install
AltConvert.exe --version
```

---

## Lisans ve Geliştirici

Telif Hakkı © 2026 **Çağatay Kendir**.
**GNU Affero General Public License v3.0 veya üzeri (`AGPL-3.0-or-later`)** ile lisanslanmıştır — ayrıntılar için [LICENSE](LICENSE) ve [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
