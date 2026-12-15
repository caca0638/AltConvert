"""Tests for conversion registry, multi-file intersection, Pillow, and worker (Step 4)."""

from PIL import Image

from altconvert.engines.pillow_engine import PillowEngine
from altconvert.registry import create_default_registry, get_target_slices
from altconvert.worker import unique_output_path


def test_pillow_image_conversions(tmp_path):
    src = tmp_path / "sample.png"
    img = Image.new("RGBA", (64, 64), (255, 0, 0, 128))
    img.save(src, format="PNG")

    eng = PillowEngine()
    assert eng.is_available() is True

    jpg_dst = tmp_path / "sample.jpg"
    eng.convert(src, jpg_dst)
    assert jpg_dst.is_file() and jpg_dst.stat().st_size > 0

    webp_dst = tmp_path / "sample.webp"
    eng.convert(src, webp_dst)
    assert webp_dst.is_file() and webp_dst.stat().st_size > 0

    pdf_dst = tmp_path / "sample.pdf"
    eng.convert(src, pdf_dst)
    assert pdf_dst.is_file() and pdf_dst.stat().st_size > 0


def test_unique_output_path_avoids_overwrite(tmp_path):
    src = tmp_path / "report.docx"
    src.write_text("dummy", encoding="utf-8")

    first = unique_output_path(src, "pdf")
    assert first == tmp_path / "report.pdf"
    first.write_text("pdf1", encoding="utf-8")

    second = unique_output_path(src, "pdf")
    assert second == tmp_path / "report (1).pdf"
    second.write_text("pdf2", encoding="utf-8")

    third = unique_output_path(src, "pdf")
    assert third == tmp_path / "report (2).pdf"


def test_multi_file_common_target_intersection(tmp_path):
    p1 = tmp_path / "a.png"
    p2 = tmp_path / "b.jpg"
    reg = create_default_registry()

    slices = get_target_slices([p1, p2], reg)
    exts = [s.ext for s in slices]
    # png and jpg should NOT appear as common targets if one of them already has that ext,
    # while webp, pdf, ico, bmp, tiff are common to both.
    assert "webp" in exts
    assert "pdf" in exts
    assert "png" not in exts
    assert "jpg" not in exts
