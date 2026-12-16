"""Comprehensive unit and integration tests for OcrEngine."""

from __future__ import annotations

import threading
from pathlib import Path

import pymupdf
import pytest
from PIL import Image, ImageDraw

from altconvert.engines import ConversionError
from altconvert.engines.ocr_engine import OcrEngine, OcrWord
from altconvert.registry import CONVERSION_RULES, create_default_registry


def test_ocr_engine_properties():
    eng = OcrEngine()
    assert eng.id == "ocr"
    assert eng.display_name == "OCR (Optik Karakter Tanıma)"
    assert eng.installable is True


def test_ocr_supported_conversions():
    eng = OcrEngine()
    pairs = eng.supported_conversions()
    # Image to TXT
    assert ("png", "txt") in pairs
    assert ("jpg", "txt") in pairs
    assert ("jpeg", "txt") in pairs
    assert ("webp", "txt") in pairs
    assert ("bmp", "txt") in pairs
    assert ("tiff", "txt") in pairs
    assert ("heic", "txt") in pairs

    # Image to PDF
    assert ("png", "pdf") in pairs
    assert ("jpg", "pdf") in pairs
    assert ("webp", "pdf") in pairs

    # PDF conversions
    assert ("pdf", "txt") in pairs
    assert ("pdf", "pdf") in pairs


def test_ocr_availability_detection(monkeypatch):
    eng = OcrEngine()
    assert isinstance(eng.is_available(), bool)

    # When WinRT, Tesseract, and Ollama are all unavailable
    monkeypatch.setattr(eng, "_check_winrt_ocr", lambda: False)
    monkeypatch.setattr(eng, "_check_tesseract", lambda: False)
    monkeypatch.setattr(eng, "_check_ollama_ocr", lambda: False)
    OcrEngine._availability_cache = None
    assert eng.is_available() is False

    # When only Ollama Vision is available in auto mode
    monkeypatch.setattr(eng, "_check_ollama_ocr", lambda: True)
    OcrEngine._availability_cache = None
    assert eng.is_available() is True

    # When WinRT is available
    monkeypatch.setattr(eng, "_check_ollama_ocr", lambda: False)
    monkeypatch.setattr(eng, "_check_winrt_ocr", lambda: True)
    OcrEngine._availability_cache = None
    assert eng.is_available() is True


def test_ocr_extract_text_with_mocked_backend(tmp_path: Path, monkeypatch):
    src = tmp_path / "sample.png"
    Image.new("RGB", (100, 50), "white").save(src)
    dst = tmp_path / "sample.txt"

    eng = OcrEngine()
    fake_words = [
        OcrWord(text="AltConvert", x=10, y=10, width=50, height=20),
        OcrWord(text="OCRTest", x=70, y=10, width=30, height=20),
    ]
    monkeypatch.setattr(eng, "is_available", lambda: True)
    monkeypatch.setattr(eng, "_recognize_words", lambda _path: fake_words)

    eng.convert(src, dst)
    assert dst.is_file()
    content = dst.read_text(encoding="utf-8")
    assert "AltConvert" in content
    assert "OCRTest" in content

    # Test extract_text helper method
    extracted = eng.extract_text(src)
    assert "AltConvert" in extracted


def test_ocr_image_to_searchable_pdf_with_mocked_backend(tmp_path: Path, monkeypatch):
    src = tmp_path / "doc.png"
    Image.new("RGB", (200, 100), (240, 240, 240)).save(src)
    dst = tmp_path / "doc.pdf"

    eng = OcrEngine()
    fake_words = [
        OcrWord(text="SearchableText123", x=20, y=20, width=80, height=20),
    ]
    monkeypatch.setattr(eng, "is_available", lambda: True)
    monkeypatch.setattr(eng, "_recognize_words", lambda _path: fake_words)

    eng.convert(src, dst)
    assert dst.is_file() and dst.stat().st_size > 0

    with pymupdf.open(dst) as doc:
        assert len(doc) == 1
        page_text = doc[0].get_text("text")
        assert "SearchableText123" in page_text


def test_ocr_pdf_to_txt_with_mocked_backend(tmp_path: Path, monkeypatch):
    pdf_path = tmp_path / "scanned.pdf"
    doc = pymupdf.open()
    p1 = doc.new_page()
    p1.insert_text((50, 50), "P1")
    p2 = doc.new_page()
    p2.insert_text((50, 50), "P2")
    doc.save(pdf_path)
    doc.close()

    dst = tmp_path / "scanned.txt"
    eng = OcrEngine()

    call_count = [0]

    def _mock_recognize(page_pix):
        call_count[0] += 1
        return [OcrWord(text=f"Page{call_count[0]}Text", x=10, y=10, width=50, height=20)]

    monkeypatch.setattr(eng, "is_available", lambda: True)
    monkeypatch.setattr(eng, "_recognize_words_from_image", _mock_recognize)

    progresses: list[int] = []
    eng.convert_cancellable(pdf_path, dst, progress_callback=progresses.append)
    assert dst.is_file()
    text = dst.read_text(encoding="utf-8")
    assert "Page1Text" in text
    assert "Page2Text" in text
    assert 100 in progresses


def test_ocr_pdf_to_searchable_pdf_with_mocked_backend(tmp_path: Path, monkeypatch):
    pdf_path = tmp_path / "input.pdf"
    doc = pymupdf.open()
    p = doc.new_page(width=300, height=300)
    p.draw_rect(pymupdf.Rect(10, 10, 100, 100), color=(1, 0, 0), fill=(0, 1, 0))
    doc.save(pdf_path)
    doc.close()

    dst_pdf = tmp_path / "searchable_out.pdf"
    eng = OcrEngine()
    fake_words = [OcrWord(text="LayeredText", x=20, y=20, width=60, height=15)]
    monkeypatch.setattr(eng, "is_available", lambda: True)
    monkeypatch.setattr(eng, "_recognize_words", lambda _path: fake_words)

    eng.make_searchable_pdf(pdf_path, dst_pdf)
    assert dst_pdf.is_file()

    with pymupdf.open(dst_pdf) as out_doc:
        assert len(out_doc) == 1
        assert "LayeredText" in out_doc[0].get_text("text")


def test_ocr_cancellation_cleans_up_destination(tmp_path: Path, monkeypatch):
    src = tmp_path / "sample.png"
    Image.new("RGB", (50, 50), "white").save(src)
    dst = tmp_path / "cancelled.pdf"

    eng = OcrEngine()
    monkeypatch.setattr(eng, "is_available", lambda: True)

    cancel_ev = threading.Event()
    cancel_ev.set()  # Pre-cancelled

    with pytest.raises(ConversionError, match="iptal"):
        eng.convert_cancellable(src, dst, cancel_event=cancel_ev)

    assert not dst.exists()


def test_ocr_corrupt_file_raises_conversion_error(tmp_path: Path, monkeypatch):
    corrupt = tmp_path / "corrupt.png"
    corrupt.write_bytes(b"NOT_A_VALID_IMAGE_DATA")
    dst = tmp_path / "out.txt"

    eng = OcrEngine()
    monkeypatch.setattr(eng, "is_available", lambda: True)

    with pytest.raises(ConversionError):
        eng.convert(corrupt, dst)


def test_ocr_registry_resolution():
    reg = create_default_registry()
    ocr_eng = reg.get_engine("ocr")
    assert ocr_eng is not None
    assert isinstance(ocr_eng, OcrEngine)

    candidates = CONVERSION_RULES.get("png", {}).get("txt", ())
    assert candidates == ("ocr",)
    resolved = reg.resolve_engine("png", "txt", candidate_ids=candidates)
    if reg.is_available("ocr"):
        assert resolved is not None and resolved.id == "ocr"


def test_turkish_characters_in_searchable_pdf(tmp_path: Path, monkeypatch):
    src = tmp_path / "turkish_input.png"
    Image.new("RGB", (300, 100), "white").save(src)
    dst = tmp_path / "turkish_out.pdf"

    eng = OcrEngine()
    turkish_text = "Türkçe: ç, ğ, ı, ö, ş, ü, Ç, Ğ, İ, Ö, Ş, Ü"
    fake_words = [OcrWord(text=turkish_text, x=10, y=20, width=200, height=20)]
    monkeypatch.setattr(eng, "is_available", lambda: True)
    monkeypatch.setattr(eng, "_recognize_words", lambda _path: fake_words)

    eng.convert(src, dst)
    assert dst.is_file()

    with pymupdf.open(dst) as doc:
        extracted = doc[0].get_text("text")
        # Ensure Turkish characters are intact and not replaced with bullets
        for char in ["ç", "ğ", "ı", "ö", "ş", "ü", "Ç", "Ğ", "İ", "Ö", "Ş", "Ü"]:
            assert char in extracted


def test_ocr_live_windows_media_ocr_if_available(tmp_path: Path):
    eng = OcrEngine()
    if not eng._check_winrt_ocr():
        pytest.skip("Windows Media OCR not available on this host")

    img_path = tmp_path / "test_ocr_live.png"
    img = Image.new("RGB", (320, 80), "white")
    draw = ImageDraw.Draw(img)
    draw.text((20, 30), "TEST OCR", fill="black")
    img.save(img_path)

    txt_path = tmp_path / "test_ocr_live.txt"
    eng.convert(img_path, txt_path)
    assert txt_path.is_file() and txt_path.stat().st_size > 0
    content = txt_path.read_text(encoding="utf-8")
    assert "TEST" in content or "OCR" in content
