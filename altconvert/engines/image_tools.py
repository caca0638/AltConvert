"""Offline Privacy & Image Tools: EXIF/GPS/metadata stripping and batch resizing."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

from PIL import Image, ImageOps

from altconvert.engines import ConversionError
from altconvert.engines.pillow_engine import _ensure_heif_registered

SUPPORTED_IMAGE_TOOL_EXTS: frozenset[str] = frozenset(
    {"png", "jpg", "jpeg", "jfif", "webp", "bmp", "tiff", "tif", "heic", "heif", "avif"}
)

_FORMAT_MAP: dict[str, str] = {
    "jpg": "JPEG",
    "jpeg": "JPEG",
    "jfif": "JPEG",
    "png": "PNG",
    "webp": "WEBP",
    "bmp": "BMP",
    "tiff": "TIFF",
    "tif": "TIFF",
    "avif": "AVIF",
    "heic": "HEIF",
    "heif": "HEIF",
}


_TECHNICAL_INFO_KEYS: frozenset[str] = frozenset(
    {
        "jfif",
        "jfif_version",
        "jfif_unit",
        "jfif_density",
        "dpi",
        "resolution",
        "lossless",
        "background",
        "loop",
        "duration",
        "compression",
        "progressive",
        "gamma",
        "chromaticity",
        "srgb",
        "transparency",
    }
)


# Structural TIFF/EXIF IFD tags required to decode pixel geometry (not privacy metadata).
_STRUCTURAL_EXIF_IDS: frozenset[int] = frozenset(
    {
        254,  # NewSubfileType
        256,  # ImageWidth
        257,  # ImageLength
        258,  # BitsPerSample
        259,  # Compression
        262,  # PhotometricInterpretation
        273,  # StripOffsets
        274,  # Orientation
        277,  # SamplesPerPixel
        278,  # RowsPerStrip
        279,  # StripByteCounts
        282,  # XResolution
        283,  # YResolution
        284,  # PlanarConfiguration
        296,  # ResolutionUnit
        338,  # ExtraSamples
        339,  # SampleFormat
    }
)


def inspect_image_metadata_count(src: Path) -> int:
    """Count EXIF tags and embedded metadata keys (GPS, XMP, text chunks) in an image."""
    _ensure_heif_registered()
    if not src.is_file():
        return 0
    try:
        with Image.open(src) as img:
            exif_tags = img.getexif()
            exif_count = sum(1 for tag_id in exif_tags if int(tag_id) not in _STRUCTURAL_EXIF_IDS)
            info_keys = {
                str(k) for k in img.info if str(k).lower() not in _TECHNICAL_INFO_KEYS
            }
            return exif_count + len(info_keys)
    except Exception:
        return 0


def _atomic_save_image(
    img: Image.Image,
    dst: Path,
    *,
    quality: int = 92,
    strip_metadata: bool = True,
    orig_exif: bytes | None = None,
) -> None:
    ext = dst.suffix.lower().lstrip(".")
    fmt = _FORMAT_MAP.get(ext)
    if fmt is None:
        raise ConversionError(f"Desteklenmeyen hedef görsel formatı: {ext}")

    save_img = img
    # Normalize 16-bit / float grayscale images to 8-bit so JPEG/PNG/WebP/BMP do not turn white.
    if save_img.mode in {"I;16", "I;16L", "I;16B", "I", "F"}:
        extrema = save_img.getextrema()
        if (
            isinstance(extrema, tuple)
            and len(extrema) == 2
            and isinstance(extrema[0], (int, float))
            and isinstance(extrema[1], (int, float))
        ):
            lo, hi = float(extrema[0]), float(extrema[1])
        else:
            lo, hi = 0.0, 255.0
        scale = 255.0 / (hi - lo) if hi > lo else 1.0
        save_img = save_img.point(lambda p: max(0, min(255, int((p - lo) * scale)))).convert("L")

    if fmt in {"JPEG", "BMP"} and save_img.mode not in {"RGB", "L"}:
        if save_img.mode in {"RGBA", "LA"} or "transparency" in save_img.info:
            bg = Image.new("RGB", save_img.size, (255, 255, 255))
            rgba = save_img.convert("RGBA")
            bg.paste(rgba, mask=rgba.split()[-1])
            save_img = bg
        else:
            save_img = save_img.convert("RGB")

    # Rebuild a brand-new pixel image when stripping metadata so zero EXIF/XMP/PNG info survives.
    # Uses C-level tobytes()/frombytes() instead of list(getdata()) to avoid GB-scale RAM spikes.
    if strip_metadata:
        if save_img.mode == "P":
            if "transparency" in save_img.info:
                src_clean = save_img.convert("RGBA")
                save_img = Image.frombytes(src_clean.mode, src_clean.size, src_clean.tobytes())
            else:
                pal = save_img.getpalette()
                clean = Image.frombytes("P", save_img.size, save_img.tobytes())
                if pal:
                    clean.putpalette(pal)
                save_img = clean
        else:
            save_img = Image.frombytes(save_img.mode, save_img.size, save_img.tobytes())

    save_kwargs: dict[str, object] = {}
    q = max(40, min(100, int(quality)))
    if fmt == "JPEG":
        save_kwargs["quality"] = q
        save_kwargs["optimize"] = True
        if not strip_metadata and orig_exif:
            save_kwargs["exif"] = orig_exif
    elif fmt == "WEBP":
        save_kwargs["quality"] = q
        save_kwargs["method"] = 4
        if not strip_metadata and orig_exif:
            save_kwargs["exif"] = orig_exif
    elif fmt == "PNG":
        save_kwargs["optimize"] = True
    elif fmt == "TIFF":
        save_kwargs["compression"] = "tiff_deflate"
    elif fmt in {"AVIF", "HEIF"}:
        save_kwargs["quality"] = q

    dst.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".altimg_", suffix=f".{ext}", dir=str(dst.parent))
    os.close(fd)
    tmp_path = Path(tmp_name)
    tmp_path.unlink(missing_ok=True)
    try:
        save_img.save(tmp_path, format=fmt, **save_kwargs)
        os.replace(tmp_path, dst)
    except Exception as exc:
        tmp_path.unlink(missing_ok=True)
        raise ConversionError(f"Görsel kaydedilemedi ({dst.name}): {exc}") from exc


def process_image(
    src: Path,
    dst: Path,
    *,
    strip_metadata: bool = False,
    max_width: int = 0,
    max_height: int = 0,
    scale_percent: int = 100,
    quality: int = 92,
) -> tuple[int, int]:
    """Apply optional EXIF/GPS metadata stripping, resizing, and format conversion.

    Returns the final (width, height) dimensions.
    """
    _ensure_heif_registered()
    if not src.is_file():
        raise ConversionError(f"Görsel dosyası bulunamadı: {src}")

    try:
        with Image.open(src) as raw_img:
            # Bake EXIF orientation into pixels so photos stay upright, and reset Orientation=1
            # on preserved EXIF bytes to prevent viewers from double-rotating the saved image.
            img: Image.Image = ImageOps.exif_transpose(raw_img)
            img.load()
            preserved_exif: bytes | None = None
            if not strip_metadata:
                try:
                    exif_obj = img.getexif()
                    if exif_obj:
                        exif_obj[274] = 1
                        preserved_exif = exif_obj.tobytes()
                except Exception:
                    raw_exif = img.info.get("exif")
                    preserved_exif = raw_exif if isinstance(raw_exif, bytes) else None

            w, h = img.size
            pct = max(5, min(400, int(scale_percent or 100)))
            if pct != 100:
                new_w = max(1, round(w * pct / 100.0))
                new_h = max(1, round(h * pct / 100.0))
                img = img.resize((new_w, new_h), Image.Resampling.LANCZOS)
                w, h = img.size

            mw = max(0, int(max_width or 0))
            mh = max(0, int(max_height or 0))
            if mw > 0 or mh > 0:
                bound_w = mw if mw > 0 else w
                bound_h = mh if mh > 0 else h
                if w > bound_w or h > bound_h:
                    img.thumbnail((bound_w, bound_h), Image.Resampling.LANCZOS)
                    w, h = img.size

            _atomic_save_image(
                img,
                dst,
                quality=quality,
                strip_metadata=strip_metadata,
                orig_exif=preserved_exif,
            )
            return w, h
    except ConversionError:
        raise
    except Exception as exc:
        raise ConversionError(f"Görsel işlenemedi ({src.name}): {exc}") from exc


def strip_image_metadata(src: Path, dst: Path, *, quality: int = 92) -> tuple[int, int]:
    """Remove all EXIF, GPS, XMP, and embedded metadata while preserving visual orientation."""
    return process_image(src, dst, strip_metadata=True, quality=quality)


def resize_image(
    src: Path,
    dst: Path,
    *,
    max_width: int = 0,
    max_height: int = 0,
    scale_percent: int = 100,
    strip_metadata: bool = False,
    quality: int = 92,
) -> tuple[int, int]:
    """Resize an image by percentage and/or maximum bounding box while keeping aspect ratio."""
    return process_image(
        src,
        dst,
        strip_metadata=strip_metadata,
        max_width=max_width,
        max_height=max_height,
        scale_percent=scale_percent,
        quality=quality,
    )
