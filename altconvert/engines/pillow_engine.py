"""Pillow-based image conversion engine (including HEIC/AVIF via pillow-heif and SVG via QtSvg)."""

from __future__ import annotations

import importlib.util
from pathlib import Path

from altconvert.engines import BaseEngine, ConversionError

IMAGE_INPUTS = (
    "png",
    "jpg",
    "jpeg",
    "jfif",
    "webp",
    "bmp",
    "tiff",
    "ico",
    "gif",
    "heic",
    "heif",
    "avif",
    "svg",
)
IMAGE_OUTPUTS = ("png", "jpg", "webp", "bmp", "tiff", "ico", "pdf")

PILLOW_FORMATS = {
    "png": "PNG",
    "jpg": "JPEG",
    "jpeg": "JPEG",
    "webp": "WEBP",
    "bmp": "BMP",
    "tiff": "TIFF",
    "ico": "ICO",
    "pdf": "PDF",
}

_HEIF_REGISTERED = False
_QT_SVG_APP: object | None = None


def _ensure_heif_registered() -> None:
    global _HEIF_REGISTERED
    if _HEIF_REGISTERED:
        return
    try:
        from pillow_heif import register_heif_opener

        register_heif_opener()
        _HEIF_REGISTERED = True
    except ImportError:
        pass


def _render_svg_to_pil(src: Path):
    """Rasterize an SVG file to a Pillow RGBA Image using PySide6.QtSvg."""
    import os

    from PIL import Image
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QGuiApplication, QImage, QPainter
    from PySide6.QtSvg import QSvgRenderer

    global _QT_SVG_APP
    if QGuiApplication.instance() is None:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        _QT_SVG_APP = QGuiApplication([])

    renderer = QSvgRenderer(str(src))
    if not renderer.isValid():
        raise ConversionError(f"Geçersiz SVG dosyası: {src.name}")

    default_sz = renderer.defaultSize()
    w = max(64, default_sz.width() if default_sz.width() > 0 else 512)
    h = max(64, default_sz.height() if default_sz.height() > 0 else 512)
    # Render crisp 2x resolution up to 2048px
    scale = min(2.0, 2048.0 / max(w, h)) if max(w, h) < 1024 else 1.0
    rw = max(1, round(w * scale))
    rh = max(1, round(h * scale))

    qimg = QImage(rw, rh, QImage.Format.Format_RGBA8888)
    qimg.fill(Qt.GlobalColor.transparent)
    painter = QPainter(qimg)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    renderer.render(painter)
    painter.end()

    ptr = qimg.constBits()
    raw_bytes = bytes(ptr[: qimg.sizeInBytes()])
    return Image.frombytes("RGBA", (rw, rh), raw_bytes)


def _normalize_high_bit_depth(img):
    """Downscale 16-bit/32-bit/float single-channel images cleanly to 8-bit grayscale."""
    if img.mode in ("I;16", "I;16B", "I;16L", "I;16N"):
        return img.point(lambda p: p * (1.0 / 256.0)).convert("L")
    if img.mode in ("I", "F"):
        lo, hi = img.getextrema()
        if isinstance(lo, (int, float)) and isinstance(hi, (int, float)) and hi > lo:
            scale = 255.0 / (hi - lo)
            return img.point(lambda p: (p - lo) * scale).convert("L")
        return img.convert("L")
    return img


def _prepare_output_image(img, dst_ext: str):
    from PIL import Image

    img = _normalize_high_bit_depth(img)

    if dst_ext in ("jpg", "jpeg", "bmp", "pdf"):
        if img.mode in ("RGBA", "LA", "P"):
            bg = Image.new("RGB", img.size, (255, 255, 255))
            rgba = img.convert("RGBA")
            bg.paste(rgba, mask=rgba.split()[3])
            return bg
        if img.mode != "RGB":
            return img.convert("RGB")
        return img

    if dst_ext == "ico":
        out_img = img.convert("RGBA")
        if out_img.width > 256 or out_img.height > 256:
            out_img.thumbnail((256, 256), Image.Resampling.LANCZOS)
        return out_img

    return img


class PillowEngine(BaseEngine):
    id = "pillow"
    display_name = "Pillow"
    installable = False

    def is_available(self) -> bool:
        try:
            import PIL.Image  # noqa: F401

            return True
        except ImportError:
            return False

    def supported_conversions(self) -> set[tuple[str, str]]:
        has_heif = importlib.util.find_spec("pillow_heif") is not None
        has_svg = importlib.util.find_spec("PySide6.QtSvg") is not None
        pairs: set[tuple[str, str]] = set()
        for src in IMAGE_INPUTS:
            if src in ("heic", "heif", "avif") and not has_heif:
                continue
            if src == "svg" and not has_svg:
                continue
            for dst in IMAGE_OUTPUTS:
                if src == dst or (src == "jpeg" and dst == "jpg"):
                    continue
                pairs.add((src, dst))
        return pairs

    def convert(self, src: Path, dst: Path, quality: int = 92) -> None:
        try:
            from PIL import Image, ImageOps
        except ImportError as exc:
            raise ConversionError("Pillow kütüphanesi yüklü değil.") from exc

        src_ext = src.suffix.lower().lstrip(".")
        dst_ext = dst.suffix.lower().lstrip(".")
        fmt = PILLOW_FORMATS.get(dst_ext)
        if not fmt:
            raise ConversionError(f"Desteklenmeyen hedef format: {dst_ext}")

        _ensure_heif_registered()
        clamped_quality = max(60, min(100, int(quality)))
        try:
            if src_ext == "svg":
                img = _render_svg_to_pil(src)
                out_img = _prepare_output_image(img, dst_ext)
                self._save_image(out_img, dst, dst_ext, fmt, clamped_quality)
            else:
                with Image.open(src) as opened:
                    img = ImageOps.exif_transpose(opened)
                    out_img = _prepare_output_image(img, dst_ext)
                    self._save_image(out_img, dst, dst_ext, fmt, clamped_quality)
        except ConversionError:
            dst.unlink(missing_ok=True)
            raise
        except Exception as exc:
            dst.unlink(missing_ok=True)
            raise ConversionError(f"Görsel dönüştürülemedi ({src.name}): {exc}") from exc

    def compress_image(self, src: Path, dst: Path, quality: int = 75) -> None:
        """Re-encode an image in-place extension with compression/optimization."""
        try:
            from PIL import Image, ImageOps
        except ImportError as exc:
            raise ConversionError("Pillow kütüphanesi yüklü değil.") from exc

        dst_ext = dst.suffix.lower().lstrip(".")
        fmt = PILLOW_FORMATS.get(dst_ext)
        if not fmt:
            raise ConversionError(f"Sıkıştırma için desteklenmeyen format: {dst_ext}")

        _ensure_heif_registered()
        clamped_quality = max(40, min(95, int(quality)))
        try:
            with Image.open(src) as opened:
                img = ImageOps.exif_transpose(opened)
                out_img = _prepare_output_image(img, dst_ext)
                save_kwargs: dict[str, object] = {"optimize": True}
                if dst_ext in ("jpg", "jpeg", "webp"):
                    save_kwargs["quality"] = clamped_quality
                elif dst_ext == "tiff":
                    save_kwargs["compression"] = "tiff_deflate"
                out_img.save(dst, format=fmt, **save_kwargs)
        except Exception as exc:
            dst.unlink(missing_ok=True)
            raise ConversionError(f"Görsel sıkıştırılamadı ({src.name}): {exc}") from exc

    @staticmethod
    def _save_image(out_img, dst: Path, dst_ext: str, fmt: str, quality: int) -> None:
        save_kwargs: dict[str, int] = {}
        if dst_ext in ("jpg", "jpeg", "webp"):
            save_kwargs["quality"] = quality
        out_img.save(dst, format=fmt, **save_kwargs)
