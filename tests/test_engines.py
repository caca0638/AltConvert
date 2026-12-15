"""Tests for engine priority, passive slices, PyMuPDF, and Pandas engines (Step 5)."""

import pandas as pd
import pymupdf
from PIL import Image

from altconvert.engines import BaseEngine, EngineRegistry
from altconvert.engines.pandas_engine import PandasEngine
from altconvert.engines.pillow_engine import PillowEngine
from altconvert.engines.pymupdf_engine import PyMuPDFEngine
from altconvert.registry import DOC_ENGINES, get_target_slices
from altconvert.worker import unique_output_path


class _FakeDocEngine(BaseEngine):
    def __init__(self, eng_id: str, display_name: str, available: bool, installable: bool = False):
        self.id = eng_id
        self.display_name = display_name
        self._available = available
        self.installable = installable

    def is_available(self) -> bool:
        return self._available

    def supported_conversions(self) -> set[tuple[str, str]]:
        return {
            ("docx", "pdf"),
            ("docx", "odt"),
            ("docx", "txt"),
            ("docx", "html"),
            ("docx", "rtf"),
        }

    def convert(self, src, dst):
        dst.write_bytes(b"fake")


def test_doc_engine_priority_chain_prefers_office_then_wps_then_lo():
    reg = EngineRegistry(
        [
            _FakeDocEngine("office_com", "Microsoft Office", available=True),
            _FakeDocEngine("wps_com", "WPS Office", available=True),
            _FakeDocEngine("libreoffice", "LibreOffice", available=True, installable=True),
        ]
    )
    assert reg.resolve_engine("docx", "pdf", DOC_ENGINES).id == "office_com"
    preferred = reg.resolve_engine(
        "docx", "pdf", DOC_ENGINES, preferred_doc_engine="libreoffice"
    )
    assert preferred is not None and preferred.id == "libreoffice"


def test_missing_doc_engines_produce_passive_installable_slices(tmp_path):
    reg = EngineRegistry(
        [
            _FakeDocEngine("office_com", "Microsoft Office", available=False),
            _FakeDocEngine("wps_com", "WPS Office", available=False),
            _FakeDocEngine("libreoffice", "LibreOffice", available=False, installable=True),
        ]
    )
    docx = tmp_path / "doc.docx"
    slices = get_target_slices([docx], reg)
    assert len(slices) > 0
    assert all(not s.enabled for s in slices)
    assert all(s.missing_engine == "libreoffice" for s in slices)


def test_pymupdf_pdf_to_png_and_txt(tmp_path):
    pdf_path = tmp_path / "test.pdf"
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 72), "AltConvert PDF Test")
    doc.save(pdf_path)
    doc.close()

    eng = PyMuPDFEngine()
    assert eng.is_available() is True

    png_out = tmp_path / "test.png"
    eng.convert(pdf_path, png_out)
    assert png_out.is_file() and png_out.stat().st_size > 0

    txt_out = tmp_path / "test.txt"
    eng.convert(pdf_path, txt_out)
    assert "AltConvert PDF Test" in txt_out.read_text(encoding="utf-8")


def test_pandas_csv_xlsx_json_roundtrip(tmp_path):
    csv_path = tmp_path / "data.csv"
    csv_path.write_text("name,score\nAli,95\nAyse,98\n", encoding="utf-8")

    eng = PandasEngine()
    assert eng.is_available() is True

    xlsx_path = tmp_path / "data.xlsx"
    eng.convert(csv_path, xlsx_path)
    assert xlsx_path.is_file()

    json_path = tmp_path / "data.json"
    eng.convert(xlsx_path, json_path)
    assert json_path.is_file()
    df = pd.read_json(json_path)
    assert list(df["name"]) == ["Ali", "Ayse"]


def test_pillow_exif_transpose_applied(tmp_path):
    src = tmp_path / "rot.jpg"
    im = Image.new("RGB", (40, 20), "green")
    exif = im.getexif()
    exif[0x0112] = 6  # Rotate 90 CW
    im.save(src, exif=exif)

    dst = tmp_path / "rot.png"
    PillowEngine().convert(src, dst)
    with Image.open(dst) as out:
        assert out.size == (20, 40)


def test_pandas_cp1254_semicolon_csv_to_json(tmp_path):
    src = tmp_path / "tr.csv"
    src.write_bytes("ad;not\nŞükrü;100\nÇağla;95\n".encode("cp1254"))

    dst = tmp_path / "tr.json"
    PandasEngine().convert(src, dst)
    df = pd.read_json(dst)
    assert list(df["ad"]) == ["Şükrü", "Çağla"]
    assert list(df["not"]) == [100, 95]


def test_unique_output_path_avoids_multipage_pdf_collision(tmp_path):
    pdf = tmp_path / "multi.pdf"
    pdf.write_bytes(b"%PDF")
    (tmp_path / "multi_s1.png").write_bytes(b"png1")

    next_dst = unique_output_path(pdf, "png")
    assert next_dst == tmp_path / "multi (1).png"
