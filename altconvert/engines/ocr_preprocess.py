"""OpenCV-based image & handwriting preprocessing pipeline for OCR.

Provides lighting/shadow normalization, safe deskewing, notebook ruling-line
suppression, and VLM-friendly RGB contrast enhancement completely offline using
OpenCV and Pillow.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Final

import cv2
import numpy as np
from PIL import Image, ImageOps

MAX_OCR_DIM: Final[int] = 9999
VLM_DEFAULT_MAX_DIM: Final[int] = 1920

VALID_PREPROCESS_MODES: Final[set[str]] = {
    "auto",
    "screenshot",
    "document",
    "handwriting_classic",
    "handwriting_vlm",
    "none",
}

PREPROCESS_MODE_LABELS: Final[list[tuple[str, str]]] = [
    ("auto", "Otomatik"),
    ("handwriting_vlm", "El Yazısı / Defter"),
    ("document", "Belge / Sayfa Tarama"),
    ("screenshot", "Ekran Görüntüsü"),
    ("handwriting_classic", "El Yazısı (Yüksek Kontrast S/B)"),
    ("none", "Kapalı (Ham Görsel)"),
]


@dataclass(frozen=True)
class PreprocessOutput:
    """Result metadata and optional preview from OCR preprocessing."""

    output_path: Path
    orig_width: int
    orig_height: int
    scale_factor: float
    resolved_mode: str
    preview_image: Image.Image | None = None
    pad_x: int = 0
    pad_y: int = 0


def load_rgb_with_exif(src: Path) -> Image.Image:
    """Open an image file with EXIF rotation applied and composite transparency on white."""
    from altconvert.engines.pillow_engine import _ensure_heif_registered

    _ensure_heif_registered()
    with Image.open(src) as opened:
        return normalize_pil_rgb(opened)


def normalize_pil_rgb(opened: Image.Image) -> Image.Image:
    """Convert any PIL image mode cleanly to upright RGB on white background."""
    img = ImageOps.exif_transpose(opened)
    if img.mode in ("RGBA", "LA", "P"):
        bg = Image.new("RGB", img.size, (255, 255, 255))
        rgba = img.convert("RGBA")
        bg.paste(rgba, mask=rgba.split()[3])
        return bg
    if img.mode != "RGB":
        return img.convert("RGB")
    return img.copy()


def resolve_preprocess_mode(
    requested_mode: str,
    *,
    provider: str,
    orig_w: int,
    orig_h: int,
    enhance_contrast: bool,
    region_crop: bool = False,
) -> str:
    """Select the concrete preprocessing profile from UI/config intent."""
    mode = (requested_mode or "auto").strip().lower()
    if mode not in VALID_PREPROCESS_MODES:
        mode = "auto"

    if mode != "auto":
        if provider == "ollama_vision" and mode == "handwriting_classic" and not enhance_contrast:
            return "handwriting_vlm"
        return mode

    if provider == "ollama_vision":
        if region_crop or max(orig_w, orig_h) >= 900 or enhance_contrast:
            return "handwriting_vlm"
        return "screenshot"

    if enhance_contrast:
        return "handwriting_classic" if max(orig_w, orig_h) >= 800 else "document"

    if orig_w >= 1100 and orig_h >= 850:
        return "document"

    return "screenshot"


def _compute_scale_factor(
    orig_w: int,
    orig_h: int,
    *,
    upscale_small: bool,
    max_dim: int,
) -> float:
    scale_factor = 1.0
    if orig_w <= 0 or orig_h <= 0:
        return 1.0

    longest = max(orig_w, orig_h)
    shortest = min(orig_w, orig_h)

    if longest > max_dim:
        return max_dim / float(longest)

    if upscale_small and (shortest < 700 or orig_w < 1000):
        scale_factor = max(2.0, 240.0 / max(1, shortest))
        scale_factor = min(scale_factor, 4.0)

    if orig_w * scale_factor < 40 or orig_h * scale_factor < 40:
        scale_factor = max(scale_factor, max(40.0 / orig_w, 40.0 / orig_h))

    if longest * scale_factor > max_dim:
        scale_factor = max_dim / float(longest)
    return scale_factor


def _resize_pil_if_needed(
    rgb: Image.Image, max_dim: int, upscale_small: bool
) -> tuple[Image.Image, float]:
    orig_w, orig_h = rgb.size
    scale_factor = _compute_scale_factor(
        orig_w, orig_h, upscale_small=upscale_small, max_dim=max_dim
    )
    if abs(scale_factor - 1.0) < 1e-4:
        return rgb, 1.0

    new_w = max(1, min(max_dim, round(orig_w * scale_factor)))
    new_h = max(1, min(max_dim, round(orig_h * scale_factor)))
    actual_scale = new_w / orig_w if orig_w > 0 else scale_factor
    return rgb.resize((new_w, new_h), Image.Resampling.LANCZOS), actual_scale


def _normalize_illumination_gray(gray: np.ndarray) -> np.ndarray:
    """Remove uneven shadows/lighting using morphological background estimation + division."""
    h, w = gray.shape[:2]
    k = max(25, min(65, (min(h, w) // 18) | 1))
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k))
    bg = cv2.morphologyEx(gray, cv2.MORPH_CLOSE, kernel)
    bg_safe = np.maximum(bg, 1).astype(np.float32)
    norm = np.clip((gray.astype(np.float32) / bg_safe) * 255.0, 0, 255).astype(np.uint8)
    clahe = cv2.createCLAHE(clipLimit=2.2, tileGridSize=(8, 8))
    return clahe.apply(norm)


def _estimate_skew_angle(gray: np.ndarray) -> float:
    """Estimate mild document/handwriting tilt angle in [-12, 12] degrees."""
    h, w = gray.shape[:2]
    if min(h, w) < 60:
        return 0.0

    blurred = cv2.GaussianBlur(gray, (5, 5), 0)
    _, binary = cv2.threshold(blurred, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
    fg_points = cv2.findNonZero(binary)
    if fg_points is None or len(fg_points) < 200:
        return 0.0

    rect = cv2.minAreaRect(fg_points)
    angle = float(rect[-1])
    if angle < -45.0:
        angle = 90.0 + angle
    elif angle > 45.0:
        angle = angle - 90.0

    if abs(angle) < 0.6 or abs(angle) > 12.0:
        return 0.0
    return angle


def _rotate_image_bgr(bgr: np.ndarray, angle_deg: float) -> np.ndarray:
    if abs(angle_deg) < 0.6:
        return bgr
    h, w = bgr.shape[:2]
    center = (w / 2.0, h / 2.0)
    mat = cv2.getRotationMatrix2D(center, angle_deg, 1.0)
    return cv2.warpAffine(
        bgr,
        mat,
        (w, h),
        flags=cv2.INTER_CUBIC,
        borderMode=cv2.BORDER_CONSTANT,
        borderValue=(255, 255, 255),
    )


def _suppress_notebook_lines(gray_norm: np.ndarray) -> np.ndarray:
    """Attenuate long horizontal notebook ruling lines without erasing curved pen strokes."""
    h, w = gray_norm.shape[:2]
    if w < 120 or h < 120:
        return gray_norm

    inv = 255 - gray_norm
    line_len = max(45, w // 10)
    horiz_kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (line_len, 1))
    detected_lines = cv2.morphologyEx(inv, cv2.MORPH_OPEN, horiz_kernel)

    # Keep only faint/medium ruling lines; subtract softly from inverted foreground
    inv_clean = cv2.subtract(inv, (detected_lines.astype(np.float32) * 0.75).astype(np.uint8))
    return 255 - inv_clean


def _enhance_handwriting_classic(bgr: np.ndarray, *, suppress_lines: bool) -> Image.Image:
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    norm = _normalize_illumination_gray(gray)
    if suppress_lines:
        norm = _suppress_notebook_lines(norm)

    denoised = cv2.fastNlMeansDenoising(norm, h=6, templateWindowSize=7, searchWindowSize=15)
    # Soft local enhancement keeping diacritics intact instead of harsh hard-threshold
    binary_soft = cv2.adaptiveThreshold(
        denoised,
        255,
        cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
        cv2.THRESH_BINARY,
        31,
        11,
    )
    blended = cv2.addWeighted(denoised, 0.45, binary_soft, 0.55, 0)
    return Image.fromarray(blended).convert("RGB")


def _enhance_document_rgb(bgr: np.ndarray) -> Image.Image:
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    norm = _normalize_illumination_gray(gray)
    denoised = cv2.bilateralFilter(norm, 5, 35, 35)
    kernel_sharp = np.array([[0, -0.5, 0], [-0.5, 3.0, -0.5], [0, -0.5, 0]], dtype=np.float32)
    sharpened = cv2.filter2D(denoised, -1, kernel_sharp)
    return Image.fromarray(sharpened).convert("RGB")


def _enhance_vlm_photo(bgr: np.ndarray, *, strong_contrast: bool = True) -> Image.Image:
    """Flatten uneven shadows and sharpen thin handwritten strokes cleanly for VLM OCR."""
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    k = max(31, (min(gray.shape[:2]) // 10) | 1)
    bg = cv2.GaussianBlur(gray, (k, k), 0)
    norm = np.clip((gray.astype(np.float32) / np.maximum(bg, 1)) * 246.0, 0, 255).astype(
        np.uint8
    )
    weight = 1.50 if strong_contrast else 1.40
    sharp = cv2.addWeighted(
        norm, weight, cv2.GaussianBlur(norm, (0, 0), 1.4), -(weight - 1.0), 0
    )
    return Image.fromarray(sharp).convert("RGB")


def upscale_vlm_block_pil(pil_img: Image.Image, target_max_dim: int = 1750) -> Image.Image:
    """Upscale cropped page blocks via Lanczos up to target_max_dim (max 2x) for crisp OCR."""
    rgb = normalize_pil_rgb(pil_img)
    w, h = rgb.size
    longest = max(w, h)
    if longest <= 0 or longest >= target_max_dim:
        return rgb
    scale = min(2.0, target_max_dim / float(longest))
    if scale <= 1.05:
        return rgb
    return rgb.resize((round(w * scale), round(h * scale)), Image.Resampling.LANCZOS)


def split_two_column_page_pil(pil_img: Image.Image) -> list[Image.Image]:
    """Split dense two-column pages along ink-projection valleys; else return [rgb]."""
    rgb = normalize_pil_rgb(pil_img)
    w, h = rgb.size
    if w < 550 or h < 750:
        return [rgb]

    gray = cv2.cvtColor(np.array(rgb), cv2.COLOR_RGB2GRAY)
    k = max(31, (min(h, w) // 12) | 1)
    bg = cv2.GaussianBlur(gray, (k, k), 0)
    norm = np.clip((gray.astype(np.float32) / np.maximum(bg, 1)) * 255.0, 0, 255).astype(
        np.uint8
    )
    ink = (norm < 210).astype(np.uint8)

    row_sum = np.convolve(ink.sum(axis=1), np.ones(9) / 9.0, mode="same")
    y_lo, y_hi = int(h * 0.24), int(h * 0.52)
    split_y = y_lo + int(np.argmin(row_sum[y_lo:y_hi]))

    y_end = min(h, int(h * 0.97))
    body = ink[split_y:y_end, :]
    body_h = body.shape[0]
    if body_h < 220:
        return [rgb]

    col_sum = np.convolve(body.sum(axis=0), np.ones(15) / 15.0, mode="same")
    x_lo, x_hi = int(w * 0.33), int(w * 0.67)
    if x_hi <= x_lo:
        return [rgb]
    gutter_x = x_lo + int(np.argmin(col_sum[x_lo:x_hi]))

    margin_x = max(8, int(w * 0.04))
    left_slice = col_sum[margin_x:gutter_x]
    right_slice = col_sum[gutter_x : w - margin_x]
    if len(left_slice) < 30 or len(right_slice) < 30:
        return [rgb]

    left_p75 = float(np.percentile(left_slice, 75))
    right_p75 = float(np.percentile(right_slice, 75))
    min_side = min(left_p75, right_p75)
    min_val = float(col_sum[gutter_x])
    if min_side < 18.0 or min_val > 0.58 * min_side:
        return [rgb]

    left_active = int((body[:, margin_x:gutter_x].sum(axis=1) > 4).sum())
    right_active = int((body[:, gutter_x : w - margin_x].sum(axis=1) > 4).sum())
    if left_active < int(body_h * 0.08) or right_active < int(body_h * 0.08):
        return [rgb]

    blocks: list[Image.Image] = []
    top_ink_rows = int((row_sum[:split_y] > max(6.0, w * 0.02)).sum())
    if top_ink_rows >= 10 and split_y >= 120:
        blocks.append(rgb.crop((0, 0, w, min(h, split_y + 12))))

    y_body_top = max(0, split_y - 10)
    blocks.append(rgb.crop((0, y_body_top, min(w, gutter_x + 10), y_end)))
    blocks.append(rgb.crop((max(0, gutter_x - 10), y_body_top, w, y_end)))
    return blocks


def _region_crop_pad(w: int, h: int) -> int:
    if w <= 0 or h <= 0:
        return 0
    return max(24, min(64, int(min(w, h) * 0.14)))


def prepare_region_crop_pil(pil_img: Image.Image) -> Image.Image:
    """Add border-replicated padding around cropped regions so edge letters stay intact."""
    rgb = normalize_pil_rgb(pil_img)
    w, h = rgb.size
    pad = _region_crop_pad(w, h)
    if pad <= 0:
        return rgb
    bgr = cv2.cvtColor(np.array(rgb), cv2.COLOR_RGB2BGR)
    padded = cv2.copyMakeBorder(bgr, pad, pad, pad, pad, cv2.BORDER_REPLICATE)
    return Image.fromarray(cv2.cvtColor(padded, cv2.COLOR_BGR2RGB))


def apply_preprocessing_pil(
    pil_img: Image.Image,
    *,
    mode: str = "auto",
    provider: str = "winrt",
    enhance_contrast: bool = False,
    max_dim: int | None = None,
    region_crop: bool = False,
    allow_deskew: bool = True,
) -> tuple[Image.Image, int, int, float, str]:
    """Run deterministic OpenCV/Pillow preprocessing on an in-memory PIL image."""
    raw_rgb = normalize_pil_rgb(pil_img)
    raw_w, raw_h = raw_rgb.size
    rgb = prepare_region_crop_pil(raw_rgb) if region_crop else raw_rgb
    orig_w, orig_h = rgb.size
    resolved = resolve_preprocess_mode(
        mode,
        provider=provider,
        orig_w=orig_w,
        orig_h=orig_h,
        enhance_contrast=enhance_contrast,
        region_crop=region_crop,
    )

    if max_dim is None:
        effective_max = VLM_DEFAULT_MAX_DIM if resolved == "handwriting_vlm" else MAX_OCR_DIM
    else:
        effective_max = min(MAX_OCR_DIM, max(120, max_dim))

    if resolved == "none":
        resized, scale_factor = _resize_pil_if_needed(
            rgb, max_dim=effective_max, upscale_small=False
        )
        return resized, orig_w, orig_h, scale_factor, resolved

    if provider == "ollama_vision":
        upscale_small = max(raw_w, raw_h) < 220 or (
            min(raw_w, raw_h) >= 180 and max(orig_w, orig_h) < 1100
        )
        if max_dim is None and resolved == "handwriting_vlm" and upscale_small:
            effective_max = min(VLM_DEFAULT_MAX_DIM, 1650)
    else:
        upscale_small = resolved != "handwriting_vlm" or min(orig_w, orig_h) < 420
    resized, scale_factor = _resize_pil_if_needed(
        rgb, max_dim=effective_max, upscale_small=upscale_small
    )

    if resolved == "screenshot" and not enhance_contrast:
        return resized, orig_w, orig_h, scale_factor, resolved

    bgr = cv2.cvtColor(np.array(resized), cv2.COLOR_RGB2BGR)
    skip_deskew = (not allow_deskew) or (
        region_crop and (min(raw_w, raw_h) < 180 or (raw_w / max(1, raw_h)) > 3.5)
    )
    if not skip_deskew:
        gray_for_angle = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
        skew_angle = _estimate_skew_angle(gray_for_angle)
        if skew_angle != 0.0:
            bgr = _rotate_image_bgr(bgr, skew_angle)

    if resolved == "handwriting_vlm":
        processed = _enhance_vlm_photo(bgr, strong_contrast=enhance_contrast)
    elif resolved == "handwriting_classic":
        processed = _enhance_handwriting_classic(bgr, suppress_lines=True)
    elif resolved == "document":
        processed = _enhance_document_rgb(bgr)
    else:
        # Screenshot with enhance_contrast checked -> clean grayscale contrast
        processed = _enhance_document_rgb(bgr)

    return processed, orig_w, orig_h, scale_factor, resolved


def preprocess_image_file(
    src: Path,
    out_path: Path,
    *,
    mode: str = "auto",
    provider: str = "winrt",
    enhance_contrast: bool = False,
    max_dim: int | None = None,
    keep_preview: bool = False,
    region_crop: bool = False,
    allow_deskew: bool = True,
) -> PreprocessOutput:
    """Load an image file, preprocess it according to profile, and save PNG to out_path."""
    rgb = load_rgb_with_exif(src)
    raw_w, raw_h = rgb.size
    pad = _region_crop_pad(raw_w, raw_h) if region_crop else 0
    processed, _orig_w, _orig_h, scale_factor, resolved = apply_preprocessing_pil(
        rgb,
        mode=mode,
        provider=provider,
        enhance_contrast=enhance_contrast,
        max_dim=max_dim,
        region_crop=region_crop,
        allow_deskew=allow_deskew,
    )
    processed.save(out_path, format="PNG")
    return PreprocessOutput(
        output_path=out_path,
        orig_width=raw_w,
        orig_height=raw_h,
        scale_factor=scale_factor,
        resolved_mode=resolved,
        preview_image=processed if keep_preview else None,
        pad_x=pad,
        pad_y=pad,
    )
