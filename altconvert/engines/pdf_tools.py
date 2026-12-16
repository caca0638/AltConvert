"""Offline PDF Toolkit powered by PyMuPDF: split, reorder/delete, encrypt/decrypt, watermark."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

from altconvert.engines import ConversionError


def parse_page_spec(spec: str, total_pages: int) -> list[int]:
    """Parse 1-based page specification like '1-3, 5, 7-9' into 0-based page indices.

    Preserves caller order (supporting page reordering such as '3, 1, 2') and
    validates every index against [1, total_pages].
    """
    if total_pages <= 0:
        raise ConversionError("PDF belgesi boş (0 sayfa).")
    raw = (spec or "").strip()
    if not raw:
        raise ConversionError("Sayfa aralığı belirtilmedi (örn. 1-3, 5).")

    indices: list[int] = []
    for token in raw.replace(";", ",").split(","):
        part = token.strip()
        if not part:
            continue
        if "-" in part:
            bounds = part.split("-", 1)
            try:
                start = int(bounds[0].strip())
                end = int(bounds[1].strip())
            except ValueError as exc:
                raise ConversionError(f"Geçersiz sayfa aralığı: '{part}'") from exc
            if start < 1 or end < 1 or start > total_pages or end > total_pages:
                raise ConversionError(
                    f"Sayfa aralığı belge sınırları dışında (1-{total_pages}): '{part}'"
                )
            step = 1 if start <= end else -1
            for page_no in range(start, end + step, step):
                indices.append(page_no - 1)
        else:
            try:
                page_no = int(part)
            except ValueError as exc:
                raise ConversionError(f"Geçersiz sayfa numarası: '{part}'") from exc
            if page_no < 1 or page_no > total_pages:
                raise ConversionError(
                    f"Sayfa numarası belge sınırları dışında (1-{total_pages}): {page_no}"
                )
            indices.append(page_no - 1)

    if not indices:
        raise ConversionError("Geçerli sayfa seçilmedi.")
    return indices


def _open_pdf(src: Path, password: str | None = None):
    try:
        import pymupdf
    except ImportError as exc:
        raise ConversionError("PyMuPDF kütüphanesi yüklü değil.") from exc

    if not src.is_file():
        raise ConversionError(f"PDF dosyası bulunamadı: {src}")
    try:
        doc = pymupdf.open(src)
    except Exception as exc:
        raise ConversionError(f"PDF açılamadı ({src.name}): {exc}") from exc

    if getattr(doc, "needs_pass", False):
        if not password or not doc.authenticate(password):
            doc.close()
            raise ConversionError(
                f"Şifreli PDF açılamadı (parola gerekli veya hatalı): {src.name}"
            )
    return doc


def _atomic_save_pdf(doc, dst: Path, **save_kwargs) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".altpdf_", suffix=".pdf", dir=str(dst.parent))
    os.close(fd)
    tmp_path = Path(tmp_name)
    tmp_path.unlink(missing_ok=True)
    try:
        doc.save(str(tmp_path), **save_kwargs)
        os.replace(tmp_path, dst)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise


def _non_colliding_pdf_path(output_dir: Path, base_name: str) -> Path:
    """Avoid silently overwriting existing split outputs in output_dir."""
    cand = output_dir / f"{base_name}.pdf"
    if not cand.exists():
        return cand
    for idx in range(1, 10_000):
        numbered = output_dir / f"{base_name} ({idx}).pdf"
        if not numbered.exists():
            return numbered
    return cand


def split_pdf(
    src: Path,
    output_dir: Path,
    *,
    mode: str = "each",
    page_spec: str = "",
    chunk_size: int = 1,
    password: str | None = None,
) -> list[Path]:
    """Split a PDF into individual pages, fixed-size chunks, or an extracted page range.

    Modes:
    - 'each': one PDF per page
    - 'chunks': N pages per output PDF (chunk_size >= 1)
    - 'range': single PDF containing pages listed in page_spec (e.g. '1-3, 5')
    """
    import pymupdf

    output_dir.mkdir(parents=True, exist_ok=True)
    doc = _open_pdf(src, password=password)
    outputs: list[Path] = []
    try:
        total = len(doc)
        if total == 0:
            raise ConversionError(f"PDF belgesi boş: {src.name}")

        norm_mode = (mode or "each").strip().lower()
        if norm_mode == "range":
            indices = parse_page_spec(page_spec, total)
            out_doc = pymupdf.open()
            try:
                for idx in indices:
                    out_doc.insert_pdf(doc, from_page=idx, to_page=idx)
                dst = _non_colliding_pdf_path(output_dir, f"{src.stem}_pages")
                _atomic_save_pdf(out_doc, dst, garbage=3, deflate=True)
                outputs.append(dst)
            finally:
                out_doc.close()
            return outputs

        step = 1 if norm_mode == "each" else max(1, int(chunk_size or 1))
        part_num = 1
        for start in range(0, total, step):
            end = min(total - 1, start + step - 1)
            out_doc = pymupdf.open()
            try:
                out_doc.insert_pdf(doc, from_page=start, to_page=end)
                suffix = (
                    f"_p{start + 1:03d}"
                    if start == end
                    else f"_part{part_num:02d}_p{start + 1}-{end + 1}"
                )
                dst = _non_colliding_pdf_path(output_dir, f"{src.stem}{suffix}")
                _atomic_save_pdf(out_doc, dst, garbage=3, deflate=True)
                outputs.append(dst)
            finally:
                out_doc.close()
            part_num += 1
        return outputs
    finally:
        doc.close()


def reorder_or_delete_pages(
    src: Path,
    dst: Path,
    *,
    keep_spec: str = "",
    delete_spec: str = "",
    password: str | None = None,
) -> int:
    """Reorder pages using keep_spec (e.g. '3, 1, 2') or delete pages using delete_spec.

    Returns the resulting page count.
    """
    import pymupdf

    doc = _open_pdf(src, password=password)
    try:
        total = len(doc)
        if keep_spec.strip():
            target_indices = parse_page_spec(keep_spec, total)
        elif delete_spec.strip():
            to_delete = set(parse_page_spec(delete_spec, total))
            target_indices = [i for i in range(total) if i not in to_delete]
            if not target_indices:
                raise ConversionError("Belgedeki tüm sayfalar silinemez.")
        else:
            raise ConversionError("Sıralama (korunacak) veya silinecek sayfa belirtilmedi.")

        out_doc = pymupdf.open()
        try:
            for idx in target_indices:
                out_doc.insert_pdf(doc, from_page=idx, to_page=idx)
            _atomic_save_pdf(out_doc, dst, garbage=4, deflate=True)
            return len(out_doc)
        finally:
            out_doc.close()
    finally:
        doc.close()


def encrypt_pdf(
    src: Path,
    dst: Path,
    *,
    user_password: str,
    owner_password: str | None = None,
    allow_print: bool = True,
    allow_copy: bool = False,
) -> None:
    """Encrypt a PDF using AES-256 with the requested user/owner passwords."""
    import pymupdf

    if not user_password:
        raise ConversionError("PDF şifrelemek için boş olmayan bir parola gereklidir.")

    doc = _open_pdf(src)
    try:
        perms = int(pymupdf.PDF_PERM_ACCESSIBILITY)
        if allow_print:
            perms |= int(pymupdf.PDF_PERM_PRINT)
        if allow_copy:
            perms |= int(pymupdf.PDF_PERM_COPY)
        _atomic_save_pdf(
            doc,
            dst,
            encryption=int(pymupdf.PDF_ENCRYPT_AES_256),
            user_pw=user_password,
            owner_pw=owner_password or user_password,
            permissions=perms,
            garbage=3,
            deflate=True,
        )
    finally:
        doc.close()


def decrypt_pdf(src: Path, dst: Path, *, password: str) -> None:
    """Decrypt a password-protected PDF and save an unlocked copy."""
    import pymupdf

    if not password:
        raise ConversionError("Şifre kaldırmak için mevcut PDF parolasını girin.")
    doc = _open_pdf(src, password=password)
    try:
        _atomic_save_pdf(
            doc,
            dst,
            encryption=int(pymupdf.PDF_ENCRYPT_NONE),
            garbage=3,
            deflate=True,
        )
    finally:
        doc.close()


def _resolve_unicode_watermark_font() -> str | None:
    """Locate a Unicode-capable TrueType font (for Turkish/Spanish/etc. glyphs)."""
    windir = Path(os.environ.get("WINDIR", r"C:\Windows"))
    candidates = (
        windir / "Fonts" / "arial.ttf",
        windir / "Fonts" / "segoeui.ttf",
        windir / "Fonts" / "calibri.ttf",
        Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
        Path("/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf"),
    )
    for cand in candidates:
        if cand.is_file():
            return str(cand)
    return None


def watermark_pdf(
    src: Path,
    dst: Path,
    *,
    text: str,
    opacity: float = 0.22,
    font_size: int = 44,
    angle: int = 45,
    color_rgb: tuple[float, float, float] = (0.45, 0.45, 0.45),
    password: str | None = None,
) -> int:
    """Stamp a centered diagonal text watermark onto every page of a PDF."""
    import pymupdf

    wm_text = (text or "").strip()
    if not wm_text:
        raise ConversionError("Filigran metni boş olamaz.")

    eff_opacity = max(0.05, min(1.0, float(opacity)))
    eff_size = max(10, min(160, int(font_size)))
    # PyMuPDF insert_text supports 0, 90, 180, 270; arbitrary angles use morph matrix.
    rot_deg = float(angle)
    font_file = _resolve_unicode_watermark_font()
    font_name = "altwm" if font_file else "helv"

    doc = _open_pdf(src, password=password)
    try:
        page_count = len(doc)
        text_width_cache: float | None = None
        if font_file:
            try:
                text_width_cache = pymupdf.Font(fontfile=font_file).text_length(
                    wm_text, fontsize=eff_size
                )
            except Exception:
                text_width_cache = None

        for idx in range(page_count):
            page = doc[idx]
            if font_file:
                page.insert_font(fontname=font_name, fontfile=font_file)
            rect = page.rect
            center = pymupdf.Point(rect.width / 2.0, rect.height / 2.0)
            est_w = (
                text_width_cache
                if text_width_cache is not None and text_width_cache > 0
                else max(40.0, len(wm_text) * eff_size * 0.52)
            )
            origin = pymupdf.Point(center.x - est_w / 2.0, center.y + eff_size * 0.3)
            morph = (center, pymupdf.Matrix(rot_deg)) if rot_deg % 360 != 0 else None

            shape = page.new_shape()
            shape.insert_text(
                origin,
                wm_text,
                fontsize=eff_size,
                fontname=font_name,
                color=color_rgb,
                morph=morph,
            )
            shape.finish(fill_opacity=eff_opacity, stroke_opacity=eff_opacity)
            shape.commit(overlay=True)

        _atomic_save_pdf(doc, dst, garbage=3, deflate=True)
        return page_count
    finally:
        doc.close()
