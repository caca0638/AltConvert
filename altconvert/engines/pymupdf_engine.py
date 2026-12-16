"""PyMuPDF-based document conversion engine (PDF -> PNG/JPG/TXT/DOCX, EPUB -> PDF)."""

from __future__ import annotations

import io
import re
import shutil
import tempfile
import threading
import warnings
from collections.abc import Callable
from pathlib import Path

from altconvert.engines import BaseEngine, ConversionError
from altconvert.engines.pillow_engine import _ensure_heif_registered

_XML_ILLEGAL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")


def merge_files_to_pdf(sources: list[Path], dst: Path) -> None:
    """Merge multiple PDF and/or image files into a single PDF document."""
    try:
        import pymupdf
        from PIL import Image, ImageOps
    except ImportError as exc:
        raise ConversionError("Birleştirme için PyMuPDF ve Pillow gereklidir.") from exc

    if len(sources) < 2:
        raise ConversionError("Birleştirme için en az 2 dosya seçilmelidir.")

    _ensure_heif_registered()
    out_doc = pymupdf.open()
    try:
        for src in sources:
            ext = src.suffix.lower().lstrip(".")
            if ext == "pdf":
                with pymupdf.open(src) as in_doc:
                    if getattr(in_doc, "needs_pass", False):
                        raise ConversionError(
                            f"Şifreli PDF dosyası birleştirilemiyor: {src.name}"
                        )
                    out_doc.insert_pdf(in_doc)
            else:
                with Image.open(src) as opened:
                    img = ImageOps.exif_transpose(opened)
                    if img.mode in ("RGBA", "LA", "P"):
                        bg = Image.new("RGB", img.size, (255, 255, 255))
                        rgba = img.convert("RGBA")
                        bg.paste(rgba, mask=rgba.split()[3])
                        rgb = bg
                    elif img.mode != "RGB":
                        rgb = img.convert("RGB")
                    else:
                        rgb = img
                    buf = io.BytesIO()
                    rgb.save(buf, format="PNG")
                with pymupdf.open("png", buf.getvalue()) as img_doc:
                    pdf_bytes = img_doc.convert_to_pdf()
                with pymupdf.open("pdf", pdf_bytes) as img_pdf:
                    out_doc.insert_pdf(img_pdf)

        out_doc.save(str(dst))
    except ConversionError:
        dst.unlink(missing_ok=True)
        raise
    except Exception as exc:
        dst.unlink(missing_ok=True)
        raise ConversionError(f"PDF birleştirme hatası: {exc}") from exc
    finally:
        out_doc.close()


class PyMuPDFEngine(BaseEngine):
    id = "pymupdf"
    display_name = "PyMuPDF"
    installable = False

    def is_available(self) -> bool:
        try:
            import pymupdf  # noqa: F401

            return True
        except ImportError:
            return False

    def supported_conversions(self) -> set[tuple[str, str]]:
        pairs = {
            ("pdf", "png"),
            ("pdf", "jpg"),
            ("pdf", "txt"),
            ("epub", "pdf"),
        }
        try:
            with warnings.catch_warnings():
                warnings.filterwarnings("ignore", category=FutureWarning, module="fitz")
                import pdf2docx  # noqa: F401

            pairs.add(("pdf", "docx"))
        except ImportError:
            pass
        return pairs

    def convert(self, src: Path, dst: Path) -> None:
        self.convert_cancellable(src, dst, cancel_event=None)

    def convert_cancellable(
        self,
        src: Path,
        dst: Path,
        cancel_event: threading.Event | None = None,
        progress_callback: Callable[[int], None] | None = None,
    ) -> None:
        src_ext = src.suffix.lower().lstrip(".")
        dst_ext = dst.suffix.lower().lstrip(".")
        if src_ext == "epub" and dst_ext == "pdf":
            epub_to_pdf(src, dst, cancel_event=cancel_event, progress_callback=progress_callback)
            return

        if dst_ext == "docx":
            pdf_to_docx(src, dst, cancel_event=cancel_event, progress_callback=progress_callback)
            return

        if src_ext != "pdf":
            raise ConversionError(f"Desteklenmeyen dönüşüm: {src_ext} -> {dst_ext}")

        try:
            import pymupdf
        except ImportError as exc:
            raise ConversionError("PyMuPDF kütüphanesi yüklü değil.") from exc

        try:
            doc = pymupdf.open(src)
            try:
                if getattr(doc, "needs_pass", False):
                    raise ConversionError(f"Şifreli PDF dosyası dönüştürülemiyor: {src.name}")

                if dst_ext == "txt":
                    pages_text: list[str] = []
                    for i in range(len(doc)):
                        if cancel_event is not None and cancel_event.is_set():
                            raise ConversionError("PDF dönüşümü iptal edildi.")
                        pages_text.append(doc[i].get_text("text"))
                    with tempfile.TemporaryDirectory(
                        prefix=".altconvert_pdf_", dir=dst.parent
                    ) as tmp:
                        staged = Path(tmp) / "output.txt"
                        staged.write_text("\n\n".join(pages_text), encoding="utf-8")
                        _check_pdf_cancelled(cancel_event)
                        staged.replace(dst)
                    return

                if dst_ext in ("png", "jpg"):
                    total = len(doc)
                    if total == 0:
                        raise ConversionError("PDF boş, sayfa bulunamadı.")
                    with tempfile.TemporaryDirectory(
                        prefix=".altconvert_pdf_", dir=dst.parent
                    ) as tmp:
                        stage = Path(tmp)
                        pages: list[Path] = []
                        for i in range(total):
                            _check_pdf_cancelled(cancel_event)
                            page = stage / f"page_{i + 1}{dst.suffix}"
                            doc[i].get_pixmap(dpi=150).save(str(page))
                            pages.append(page)
                            if total > 1 and progress_callback is not None:
                                progress_callback(int(((i + 1) / total) * 100))
                        _check_pdf_cancelled(cancel_event)
                        if total == 1:
                            pages[0].replace(dst)
                        else:
                            publish_pdf_page_images(pages, dst)
                    return

                raise ConversionError(f"Desteklenmeyen hedef format: {dst_ext}")
            finally:
                doc.close()
        except ConversionError:
            raise
        except Exception as exc:
            raise ConversionError(f"PDF dönüştürülemedi ({src.name}): {exc}") from exc


def _check_pdf_cancelled(cancel_event: threading.Event | None) -> None:
    if cancel_event is not None and cancel_event.is_set():
        raise ConversionError("PDF dönüşümü iptal edildi.")


def publish_pdf_page_images(pages: list[Path], dst: Path) -> Path:
    """Publish rendered pages, backing up any destinations before replacing them."""
    if not pages:
        raise ConversionError(f"Çıktı dosyası üretilemedi: {dst.name}")

    targets = [dst.with_name(f"{dst.stem}_s{i}{dst.suffix}") for i in range(1, len(pages) + 1)]
    backups: dict[Path, Path] = {}
    for i, target in enumerate(targets, start=1):
        if target.exists():
            backup = pages[0].parent / f"backup_{i}"
            shutil.copy2(target, backup)
            backups[target] = backup

    published: list[Path] = []
    try:
        for page, target in zip(pages, targets, strict=True):
            page.replace(target)
            published.append(target)
    except OSError:
        for target in reversed(published):
            previous = backups.get(target)
            if previous is None:
                target.unlink(missing_ok=True)
            else:
                previous.replace(target)
        raise
    return targets[0]


def _fallback_pdf_to_docx(
    src: Path,
    dst: Path,
    cancel_event: threading.Event | None = None,
    progress_callback: Callable[[int], None] | None = None,
) -> None:
    """Resilient fallback DOCX builder using PyMuPDF page text + rendered images."""
    import pymupdf
    from docx import Document
    from docx.shared import Inches

    doc_pdf = pymupdf.open(src)
    docx_file = Document()
    try:
        total = len(doc_pdf)
        if total == 0:
            raise ConversionError("PDF boş, sayfa bulunamadı.")
        for idx in range(total):
            if cancel_event is not None and cancel_event.is_set():
                raise ConversionError("PDF -> Word dönüşümü iptal edildi.")
            page = doc_pdf[idx]
            text = page.get_text("text").strip()
            if text:
                for line in text.splitlines():
                    cleaned = _XML_ILLEGAL_RE.sub("", line).strip()
                    if cleaned:
                        docx_file.add_paragraph(cleaned)
            else:
                pix = page.get_pixmap(dpi=150)
                img_stream = io.BytesIO(pix.tobytes("png"))
                docx_file.add_picture(img_stream, width=Inches(6.2))
            if idx < total - 1:
                docx_file.add_page_break()
            if progress_callback is not None:
                progress_callback(91 + int(((idx + 1) / total) * 8))
        docx_file.save(str(dst))
    finally:
        doc_pdf.close()


def pdf_to_docx(
    src: Path,
    dst: Path,
    cancel_event: threading.Event | None = None,
    progress_callback: Callable[[int], None] | None = None,
) -> None:
    """Convert a PDF file to an editable Word (.docx) document using pdf2docx."""
    try:
        with warnings.catch_warnings():
            warnings.filterwarnings("ignore", category=FutureWarning, module="fitz")
            from docx import Document
            from pdf2docx import Converter
    except ImportError as exc:
        raise ConversionError("PDF -> Word dönüşümü için pdf2docx kütüphanesi gereklidir.") from exc

    cv = None
    try:
        cv = Converter(str(src))
        settings = dict(cv.default_settings)
        # Keep clipped vector/image rasterization snappy and memory-safe.
        clip_ratio = float(settings.get("clip_image_res_ratio", 2.0))
        settings["clip_image_res_ratio"] = min(clip_ratio, 2.0)
        settings["ignore_page_error"] = True
        cv.load_pages()
        pages = [page for page in cv._pages if not page.skip_parsing]
        if not pages:
            raise ConversionError("PDF boş, sayfa bulunamadı.")

        cv.parse_document(**settings)
        num_pages = len(pages)
        for i, page in enumerate(pages, start=1):
            if cancel_event is not None and cancel_event.is_set():
                raise ConversionError("PDF -> Word dönüşümü iptal edildi.")
            try:
                page.parse(**settings)
            except Exception as exc:
                if not settings.get("debug") and settings.get("ignore_page_error"):
                    continue
                raise ConversionError(f"Sayfa {page.id + 1} ayrıştırılamadı: {exc}") from exc
            if progress_callback is not None:
                progress_callback(max(1, min(90, int((i / num_pages) * 90))))

        if cancel_event is not None and cancel_event.is_set():
            raise ConversionError("PDF -> Word dönüşümü iptal edildi.")

        parsed_pages = [page for page in cv._pages if getattr(page, "finalized", False)]
        built_pages = 0
        if parsed_pages:
            docx_file = Document()
            total_out = len(parsed_pages)
            for idx_out, page in enumerate(parsed_pages, start=1):
                if cancel_event is not None and cancel_event.is_set():
                    raise ConversionError("PDF -> Word dönüşümü iptal edildi.")
                try:
                    page.make_docx(docx_file)
                    built_pages += 1
                except Exception:
                    if not settings.get("ignore_page_error", True):
                        raise
                if progress_callback is not None:
                    progress_callback(90 + int((idx_out / total_out) * 8))

            if built_pages >= max(1, (num_pages + 1) // 2):
                if cancel_event is not None and cancel_event.is_set():
                    raise ConversionError("PDF -> Word dönüşümü iptal edildi.")
                docx_file.save(str(dst))
                if progress_callback is not None:
                    progress_callback(100)
                return

        _fallback_pdf_to_docx(
            src,
            dst,
            cancel_event=cancel_event,
            progress_callback=progress_callback,
        )
        if progress_callback is not None:
            progress_callback(100)
    except ConversionError:
        dst.unlink(missing_ok=True)
        raise
    except Exception as exc:
        dst.unlink(missing_ok=True)
        msg = str(exc)
        if "password" in msg.lower():
            raise ConversionError("Şifreli PDF dosyaları Word'e dönüştürülemiyor.") from exc
        raise ConversionError(f"PDF -> Word dönüştürülemedi ({src.name}): {exc}") from exc
    finally:
        if cv is not None:
            try:
                cv.close()
            except Exception:
                pass


def epub_to_pdf(
    src: Path,
    dst: Path,
    cancel_event: threading.Event | None = None,
    progress_callback: Callable[[int], None] | None = None,
) -> None:
    """Convert a reflowable EPUB e-book to an A4 PDF preserving chapters and metadata."""
    try:
        import pymupdf
    except ImportError as exc:
        raise ConversionError("EPUB -> PDF için PyMuPDF kütüphanesi yüklü değil.") from exc

    if cancel_event is not None and cancel_event.is_set():
        raise ConversionError("EPUB -> PDF dönüşümü iptal edildi.")

    try:
        doc = pymupdf.open(src)
        try:
            if getattr(doc, "needs_pass", False):
                raise ConversionError("Şifreli veya DRM korumalı EPUB dosyaları dönüştürülemiyor.")
            if getattr(doc, "is_reflowable", False):
                doc.layout(rect=pymupdf.paper_rect("a4"), fontsize=11)
            page_count = len(doc)
            if page_count == 0:
                raise ConversionError("EPUB boş, sayfa bulunamadı.")
            if progress_callback is not None:
                progress_callback(20)
            if cancel_event is not None and cancel_event.is_set():
                raise ConversionError("EPUB -> PDF dönüşümü iptal edildi.")

            toc = doc.get_toc(simple=True)
            src_meta = doc.metadata or {}
            pdf_bytes = doc.convert_to_pdf()
        finally:
            doc.close()

        if cancel_event is not None and cancel_event.is_set():
            raise ConversionError("EPUB -> PDF dönüşümü iptal edildi.")
        if progress_callback is not None:
            progress_callback(75)

        pdf_doc = pymupdf.open("pdf", pdf_bytes)
        try:
            out_pages = len(pdf_doc)
            if out_pages == 0:
                raise ConversionError("EPUB -> PDF dönüşümü boş çıktı üretti.")

            if toc:
                clean_toc: list[list[object]] = []
                prev_lvl = 0
                for lvl, title, page in toc:
                    t_clean = str(title).strip()
                    if not t_clean:
                        continue
                    norm_lvl = max(1, int(lvl))
                    if prev_lvl == 0:
                        norm_lvl = 1
                    elif norm_lvl > prev_lvl + 1:
                        norm_lvl = prev_lvl + 1
                    prev_lvl = norm_lvl
                    clean_toc.append([norm_lvl, t_clean, max(1, min(out_pages, int(page)))])
                if clean_toc:
                    try:
                        pdf_doc.set_toc(clean_toc)
                    except Exception:
                        pass

            meta_updates = {
                key: str(val).strip()
                for key in ("title", "author", "subject", "keywords", "creator")
                if (val := src_meta.get(key)) and str(val).strip()
            }
            if meta_updates:
                try:
                    pdf_doc.set_metadata(meta_updates)
                except Exception:
                    pass

            if cancel_event is not None and cancel_event.is_set():
                raise ConversionError("EPUB -> PDF dönüşümü iptal edildi.")
            pdf_doc.save(str(dst), deflate=True)
        finally:
            pdf_doc.close()

        if progress_callback is not None:
            progress_callback(100)
    except ConversionError:
        dst.unlink(missing_ok=True)
        raise
    except Exception as exc:
        dst.unlink(missing_ok=True)
        msg = str(exc).lower()
        if "drm" in msg or "encrypt" in msg or "password" in msg:
            raise ConversionError(
                "Şifreli veya DRM korumalı EPUB dosyaları dönüştürülemiyor."
            ) from exc
        raise ConversionError(f"EPUB -> PDF dönüştürülemedi ({src.name}): {exc}") from exc


def compress_pdf(src: Path, dst: Path, dpi: int = 150) -> None:
    """Compact PDF object streams and optionally downsample large embedded images to target DPI."""
    try:
        import pymupdf
    except ImportError as exc:
        raise ConversionError("PyMuPDF kütüphanesi yüklü değil.") from exc

    target_dpi = max(72, min(300, int(dpi or 150)))
    try:
        doc = pymupdf.open(src)
        try:
            if getattr(doc, "needs_pass", False):
                raise ConversionError(f"Şifreli PDF dosyası sıkıştırılamıyor: {src.name}")
            if hasattr(doc, "scrub"):
                try:
                    doc.scrub(
                        attached_files=False,
                        clean_pages=False,
                        embedded_files=False,
                        hidden_text=False,
                        javascript=False,
                        metadata=False,
                        redactions=False,
                        remove_links=False,
                        reset_fields=False,
                        reset_responses=False,
                        thumbnails=True,
                        xml_metadata=False,
                    )
                except Exception:
                    pass
            # Downsample oversized raster images when target_dpi <= 220
            if target_dpi <= 220 and hasattr(doc, "xref_set_key"):
                try:
                    import io

                    from PIL import Image

                    seen_xrefs: set[int] = set()
                    jpeg_q = 65 if target_dpi <= 96 else (78 if target_dpi <= 150 else 86)
                    max_side = int(target_dpi * 11.7)  # A4 long edge in pixels at target DPI
                    for page_idx in range(len(doc)):
                        page = doc[page_idx]
                        for img_info in page.get_images(full=True):
                            xref = int(img_info[0])
                            smask = int(img_info[1]) if len(img_info) > 1 else 0
                            if xref in seen_xrefs or xref <= 0 or smask > 0:
                                continue
                            seen_xrefs.add(xref)
                            try:
                                base_img = doc.extract_image(xref)
                                if not base_img or not base_img.get("image"):
                                    continue
                                w = int(base_img.get("width", 0))
                                h = int(base_img.get("height", 0))
                                if max(w, h) <= max_side:
                                    continue
                                with Image.open(io.BytesIO(base_img["image"])) as raw_im:
                                    has_alpha = (
                                        raw_im.mode in ("RGBA", "LA")
                                        or "transparency" in raw_im.info
                                    )
                                    if has_alpha:
                                        bg = Image.new("RGB", raw_im.size, (255, 255, 255))
                                        rgba = raw_im.convert("RGBA")
                                        bg.paste(rgba, mask=rgba.split()[-1])
                                        pil_im: Image.Image = bg
                                    elif raw_im.mode in ("RGB", "L"):
                                        pil_im = raw_im.copy()
                                    else:
                                        pil_im = raw_im.convert("RGB")
                                    pil_im.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
                                    buf = io.BytesIO()
                                    pil_im.save(buf, format="JPEG", quality=jpeg_q, optimize=True)
                                    new_bytes = buf.getvalue()
                                if len(new_bytes) < len(base_img["image"]):
                                    page.replace_image(xref, stream=new_bytes)
                            except Exception:
                                continue
                except Exception:
                    pass
            doc.save(str(dst), garbage=4, deflate=True, clean=True)
        finally:
            doc.close()
    except ConversionError:
        dst.unlink(missing_ok=True)
        raise
    except Exception as exc:
        dst.unlink(missing_ok=True)
        raise ConversionError(f"PDF sıkıştırılamadı ({src.name}): {exc}") from exc
