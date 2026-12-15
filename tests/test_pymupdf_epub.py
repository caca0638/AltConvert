"""Tests for EPUB -> PDF conversion across PyMuPDFEngine, registry, preview, worker, and CLI."""

from __future__ import annotations

import threading
import zipfile
from pathlib import Path

import pymupdf
import pytest
from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

from altconvert.cli import run_cli
from altconvert.engines import ConversionError
from altconvert.engines.pymupdf_engine import PyMuPDFEngine, epub_to_pdf
from altconvert.registry import CONVERSION_RULES, create_default_registry, get_target_slices
from altconvert.ui.preview import PreviewLoaderWorker
from altconvert.worker import ConversionWorker


def _write_sample_epub(path: Path, *, title: str = "Türkçe Test Kitabı") -> Path:
    long_para = "<p>" + ("Örnek Türkçe paragraf şğüöçı İŞĞÜÖÇ. " * 90) + "</p>"
    container_xml = (
        '<?xml version="1.0"?>'
        '<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
        "<rootfiles>"
        '<rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/>'
        "</rootfiles></container>"
    )
    content_opf = (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<package xmlns="http://www.idpf.org/2007/opf" version="2.0" unique-identifier="id">'
        '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
        f"<dc:title>{title}</dc:title>"
        "<dc:language>tr</dc:language>"
        "</metadata>"
        "<manifest>"
        '<item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>'
        '<item id="c1" href="ch1.xhtml" media-type="application/xhtml+xml"/>'
        '<item id="c2" href="ch2.xhtml" media-type="application/xhtml+xml"/>'
        "</manifest>"
        '<spine toc="ncx"><itemref idref="c1"/><itemref idref="c2"/></spine>'
        "</package>"
    )
    toc_ncx = (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1">'
        "<navMap>"
        '<navPoint id="n1" playOrder="1"><navLabel><text>Bölüm 1</text></navLabel>'
        '<content src="ch1.xhtml"/></navPoint>'
        '<navPoint id="n2" playOrder="2"><navLabel><text>Bölüm 2</text></navLabel>'
        '<content src="ch2.xhtml"/></navPoint>'
        "</navMap></ncx>"
    )
    ch1 = (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<html xmlns="http://www.w3.org/1999/xhtml">'
        f"<body><h1>Bölüm 1</h1>{long_para}</body></html>"
    )
    ch2 = (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<html xmlns="http://www.w3.org/1999/xhtml">'
        "<body><h1>Bölüm 2</h1><p>İkinci bölüm içeriği: şğüöçı İŞĞÜÖÇ</p></body></html>"
    )

    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        zf.writestr("META-INF/container.xml", container_xml)
        zf.writestr("OEBPS/content.opf", content_opf)
        zf.writestr("OEBPS/toc.ncx", toc_ncx)
        zf.writestr("OEBPS/ch1.xhtml", ch1)
        zf.writestr("OEBPS/ch2.xhtml", ch2)
    return path


def test_epub_rules_and_radial_slices(tmp_path):
    eng = PyMuPDFEngine()
    assert ("epub", "pdf") in eng.supported_conversions()
    assert CONVERSION_RULES["epub"] == {"pdf": ("pymupdf",)}

    epub_file = _write_sample_epub(tmp_path / "roman.epub")
    reg = create_default_registry()
    slices = get_target_slices([epub_file], reg)
    pdf_slices = [s for s in slices if s.ext == "pdf"]
    assert len(pdf_slices) == 1
    assert pdf_slices[0].enabled is True
    assert pdf_slices[0].engine_name == "PyMuPDF"


def test_pymupdf_epub_to_pdf_preserves_text_toc_and_metadata(tmp_path):
    src = _write_sample_epub(tmp_path / "kitap.epub", title="Deneme Türkçe Kitap")
    dst = tmp_path / "kitap.pdf"
    progress: list[int] = []

    PyMuPDFEngine().convert_cancellable(src, dst, progress_callback=progress.append)

    assert dst.is_file()
    assert progress and progress[-1] == 100
    with pymupdf.open(dst) as pdf_doc:
        assert len(pdf_doc) >= 2
        assert round(pdf_doc[0].rect.width) == 595
        assert round(pdf_doc[0].rect.height) == 842
        full_text = "\n".join(pdf_doc[i].get_text() for i in range(len(pdf_doc)))
        assert "Bölüm 1" in full_text
        assert "Bölüm 2" in full_text
        assert "şğüöçı İŞĞÜÖÇ" in full_text
        toc_titles = [entry[1] for entry in pdf_doc.get_toc()]
        assert "Bölüm 1" in toc_titles
        assert "Bölüm 2" in toc_titles
        assert pdf_doc.metadata.get("title") == "Deneme Türkçe Kitap"


def test_epub_to_pdf_cancel_and_corrupt_cleanup(tmp_path):
    src = _write_sample_epub(tmp_path / "iptal.epub")
    dst = tmp_path / "iptal.pdf"
    cancel = threading.Event()
    cancel.set()

    with pytest.raises(ConversionError, match="iptal"):
        epub_to_pdf(src, dst, cancel_event=cancel)
    assert not dst.exists()

    bad = tmp_path / "bozuk.epub"
    bad.write_bytes(b"not-a-valid-epub-archive")
    bad_dst = tmp_path / "bozuk.pdf"
    with pytest.raises(ConversionError):
        PyMuPDFEngine().convert(bad, bad_dst)
    assert not bad_dst.exists()


def test_epub_worker_preview_and_cli(tmp_path):
    _ = QApplication.instance() or QApplication([])
    src = _write_sample_epub(tmp_path / "cli_book.epub")
    reg = create_default_registry()

    # Worker batch execution
    worker = ConversionWorker(
        files=[src],
        target_ext="pdf",
        registry=reg,
        output_mode="custom",
        custom_output_dir=str(tmp_path / "worker_out"),
    )
    results = []
    loop = QEventLoop()
    worker.finished_batch.connect(lambda res: (results.append(res), loop.quit()))
    QTimer.singleShot(10000, loop.quit)
    worker.start()
    loop.exec()
    worker.wait(2000)

    assert len(results) == 1
    res = results[0]
    assert not res.failed
    assert len(res.pairs) == 1 and res.pairs[0][1].suffix == ".pdf" and res.pairs[0][1].is_file()

    # Thumbnail preview support (thread-safe QImage signal off GUI thread)
    thumbs: list[QImage] = []
    prev_worker = PreviewLoaderWorker(src)
    prev_loop = QEventLoop()
    prev_worker.image_ready.connect(lambda qimg: (thumbs.append(qimg), prev_loop.quit()))
    prev_worker.text_ready.connect(lambda _txt: prev_loop.quit())
    QTimer.singleShot(5000, prev_loop.quit)
    prev_worker.start()
    prev_loop.exec()
    prev_worker.wait(2000)
    assert len(thumbs) == 1 and not thumbs[0].isNull()

    # CLI support
    cli_out = tmp_path / "cli_out"
    rc = run_cli(["convert", str(src), "--target", "pdf", "--output-dir", str(cli_out)])
    assert rc == 0
    assert (cli_out / "cli_book.pdf").is_file()
