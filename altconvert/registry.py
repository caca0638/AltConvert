"""Central conversion rule table and multi-file radial slice builder."""

from __future__ import annotations

from pathlib import Path

from altconvert.engines import EngineRegistry
from altconvert.engines.ffmpeg_engine import AUDIO_FORMATS, VIDEO_FORMATS, FFmpegEngine
from altconvert.engines.libreoffice import LibreOfficeEngine
from altconvert.engines.markdown_engine import MarkdownEngine
from altconvert.engines.ocr_engine import OcrEngine
from altconvert.engines.office_com import OfficeComEngine
from altconvert.engines.pandas_engine import PandasEngine
from altconvert.engines.pillow_engine import IMAGE_INPUTS, PillowEngine
from altconvert.engines.pymupdf_engine import PyMuPDFEngine
from altconvert.engines.web_audio_engine import WebAudioEngine
from altconvert.engines.web_pdf_engine import WebPdfEngine
from altconvert.engines.wps_com import WpsComEngine
from altconvert.i18n import t
from altconvert.ui.radial_menu import RadialSlice

DOC_ENGINES = ("office_com", "wps_com", "libreoffice")
MERGEABLE_TO_PDF = {
    "pdf",
    "png",
    "jpg",
    "jpeg",
    "jfif",
    "webp",
    "bmp",
    "tiff",
    "heic",
    "heif",
    "avif",
}
COMPRESSIBLE_IMAGES = {"png", "jpg", "jpeg", "webp", "bmp", "tiff"}


def _build_conversion_rules() -> dict[str, dict[str, tuple[str, ...]]]:
    rules: dict[str, dict[str, tuple[str, ...]]] = {}

    # Images (Pillow + pillow-heif + QtSvg + OCR)
    img_targets = ("png", "jpg", "webp", "pdf", "ico", "bmp", "tiff", "txt")
    for src in IMAGE_INPUTS:
        dst_dict: dict[str, tuple[str, ...]] = {}
        for dst in img_targets:
            if dst == src or (src == "jpeg" and dst == "jpg"):
                continue
            if dst == "txt":
                if src in OcrEngine.IMAGE_INPUTS:
                    dst_dict[dst] = ("ocr",)
            elif dst == "pdf":
                if src in OcrEngine.IMAGE_INPUTS:
                    dst_dict[dst] = ("pillow", "ocr")
                else:
                    dst_dict[dst] = ("pillow",)
            else:
                dst_dict[dst] = ("pillow",)
        rules[src] = dst_dict

    # PDF
    rules["pdf"] = {
        "docx": ("pymupdf",),
        "png": ("pymupdf",),
        "jpg": ("pymupdf",),
        "txt": ("pymupdf", "ocr"),
        "pdf": ("ocr",),
    }

    # Markdown
    rules["md"] = {
        "html": ("markdown",),
        "pdf": ("markdown",),
        "txt": ("markdown",),
    }

    # E-Book
    rules["epub"] = {
        "pdf": ("pymupdf",),
    }

    # Word / Text Documents
    doc_inputs = ("docx", "doc", "odt", "rtf")
    doc_targets = ("pdf", "docx", "odt", "txt", "html", "rtf")
    for src in doc_inputs:
        rules[src] = {dst: DOC_ENGINES for dst in doc_targets if dst != src}

    rules["txt"] = {"pdf": DOC_ENGINES, "docx": DOC_ENGINES, "odt": DOC_ENGINES}
    rules["html"] = {
        "pdf": ("web_pdf", *DOC_ENGINES),
        "docx": DOC_ENGINES,
        "txt": DOC_ENGINES,
    }
    rules["htm"] = {
        "pdf": ("web_pdf", *DOC_ENGINES),
        "docx": DOC_ENGINES,
        "txt": DOC_ENGINES,
    }
    rules["url"] = {"pdf": ("web_pdf",), "mp3": ("web_audio",)}

    # Spreadsheets
    rules["xlsx"] = {
        "pdf": DOC_ENGINES,
        "csv": ("pandas",),
        "json": ("pandas",),
        "ods": DOC_ENGINES,
    }
    for src in ("xls", "ods"):
        rules[src] = {
            dst: DOC_ENGINES
            for dst in ("pdf", "xlsx", "csv", "ods")
            if dst != src
        }

    # Presentations
    for src in ("pptx", "ppt", "odp"):
        rules[src] = {
            dst: DOC_ENGINES
            for dst in ("pdf", "pptx", "odp")
            if dst != src
        }

    # Data
    rules["csv"] = {"xlsx": ("pandas",), "json": ("pandas",)}
    rules["json"] = {"csv": ("pandas",), "xlsx": ("pandas",)}

    # Video -> Video, GIF, Audio
    video_targets = tuple(dict.fromkeys(VIDEO_FORMATS + AUDIO_FORMATS + ("gif",)))
    for src in VIDEO_FORMATS:
        rules[src] = {dst: ("ffmpeg",) for dst in video_targets if dst != src}

    # Audio -> Audio
    for src in AUDIO_FORMATS:
        rules[src] = {dst: ("ffmpeg",) for dst in AUDIO_FORMATS if dst != src}

    return rules


CONVERSION_RULES: dict[str, dict[str, tuple[str, ...]]] = _build_conversion_rules()


def create_default_registry(ocr_kwargs: dict[str, object] | None = None) -> EngineRegistry:
    """Create and populate the default EngineRegistry with all engines."""
    ocr_engine = OcrEngine(**ocr_kwargs) if ocr_kwargs else OcrEngine()  # type: ignore[arg-type]
    return EngineRegistry(
        engines=[
            PillowEngine(),
            PyMuPDFEngine(),
            MarkdownEngine(),
            PandasEngine(),
            OfficeComEngine(),
            WpsComEngine(),
            LibreOfficeEngine(),
            FFmpegEngine(),
            ocr_engine,
            WebPdfEngine(),
            WebAudioEngine(),
        ]
    )


def get_preset_slices(
    files: list[Path],
    registry: EngineRegistry,
) -> list[RadialSlice]:
    """Return compression/optimization preset slices applicable to all files."""
    if not files:
        return []
    exts = [f.suffix.lower().lstrip(".") for f in files]
    presets: list[RadialSlice] = []

    # Preset compression & OCR slices
    if all(ext == "pdf" for ext in exts):
        ready = registry.is_available("pymupdf")
        presets.append(
            RadialSlice(
                ext="pdf",
                enabled=ready,
                engine_name="PyMuPDF",
                tooltip=t("preset.tip.compress_pdf"),
                action="compress_pdf",
                label="PDF↓",
            )
        )
    elif all(ext in COMPRESSIBLE_IMAGES for ext in exts):
        ready = registry.is_available("pillow")
        presets.append(
            RadialSlice(
                ext="opt",
                enabled=ready,
                engine_name="Pillow",
                tooltip=t("preset.tip.compress_image"),
                action="compress_image",
                label=t("slice.compress_image"),
            )
        )
    elif all(ext in VIDEO_FORMATS for ext in exts):
        ready = registry.is_available("ffmpeg")
        presets.append(
            RadialSlice(
                ext="mp4",
                enabled=ready,
                engine_name="FFmpeg" if ready else "",
                missing_engine="" if ready else "ffmpeg",
                tooltip=(
                    t("preset.tip.compress_video")
                    if ready
                    else t("preset.tip.compress_video_missing")
                ),
                action="compress_video",
                label="MP4↓",
            )
        )
        presets.append(
            RadialSlice(
                ext="mp3",
                enabled=ready,
                engine_name="FFmpeg" if ready else "",
                missing_engine="" if ready else "ffmpeg",
                tooltip=(
                    t("preset.tip.extract_audio_mp3")
                    if ready
                    else t("preset.tip.extract_audio_mp3_missing")
                ),
                action="extract_audio_mp3",
                label=t("slice.extract_audio"),
            )
        )

    if all(ext in OcrEngine.IMAGE_INPUTS for ext in exts):
        ocr_ready = registry.is_available("ocr")
        presets.append(
            RadialSlice(
                ext="txt",
                enabled=ocr_ready,
                engine_name="OCR" if ocr_ready else "",
                missing_engine="" if ocr_ready else "ocr",
                tooltip=(
                    t("preset.tip.extract_text_clipboard")
                    if ocr_ready
                    else t("preset.tip.extract_text_clipboard_missing")
                ),
                action="extract_text_clipboard",
                label=t("slice.extract_text"),
            )
        )
        presets.append(
            RadialSlice(
                ext="pdf",
                enabled=ocr_ready,
                engine_name="OCR" if ocr_ready else "",
                missing_engine="" if ocr_ready else "ocr",
                tooltip=(
                    t("preset.tip.searchable_pdf")
                    if ocr_ready
                    else t("preset.tip.searchable_pdf_missing")
                ),
                action="searchable_pdf",
                label="OCR PDF",
            )
        )

    return presets


def get_target_slices(
    files: list[Path],
    registry: EngineRegistry,
    preferred_doc_engine: str = "auto",
    pinned_targets: list[str] | None = None,
    max_slices: int = 8,
) -> list[RadialSlice]:
    """Compute common target slices for one or more selected files."""
    if not files:
        return []

    exts = [f.suffix.lower().lstrip(".") for f in files]
    if any(ext not in CONVERSION_RULES for ext in exts):
        return []

    # Intersection of target extensions preserving order from first file
    first_targets = list(CONVERSION_RULES[exts[0]].keys())
    common_targets = [
        dst
        for dst in first_targets
        if all(dst in CONVERSION_RULES[src] for src in exts[1:])
    ]

    # Put pinned targets first (at 12 o'clock clockwise) in user-specified order
    if pinned_targets:
        pinned_lower = [t.lower().lstrip(".") for t in pinned_targets]
        pinned_ordered = [t for t in pinned_lower if t in common_targets]
        rest = [t for t in common_targets if t not in pinned_ordered]
        common_targets = pinned_ordered + rest

    presets = get_preset_slices(files, registry)
    can_merge_pdf = len(files) >= 2 and all(ext in MERGEABLE_TO_PDF for ext in exts)
    extra_slots = (1 if can_merge_pdf else 0) + len(presets)
    limit = max(1, max_slices - extra_slots)

    slices: list[RadialSlice] = []
    for dst in common_targets[:limit]:
        resolved_names: list[str] = []
        missing_eng: str | None = None
        all_ready = True

        for src in exts:
            candidates = CONVERSION_RULES[src][dst]
            eng = registry.resolve_engine(
                src,
                dst,
                candidate_ids=candidates,
                preferred_doc_engine=preferred_doc_engine,
            )
            if eng is None:
                all_ready = False
                missing_eng = registry.missing_installable_engine(candidates) or candidates[0]
                break
            resolved_names.append(t(f"engines.name.{eng.id}", default=eng.display_name))

        if all_ready:
            engine_label = (
                resolved_names[0] if len(set(resolved_names)) == 1 else t("slice.multi_engine")
            )
            slices.append(
                RadialSlice(
                    ext=dst,
                    enabled=True,
                    engine_name=engine_label,
                    tooltip=f"{dst.upper()} ({engine_label})",
                )
            )
        else:
            slices.append(
                RadialSlice(
                    ext=dst,
                    enabled=False,
                    missing_engine=missing_eng or "",
                    tooltip=t("slice.engine_required", ext=dst.upper(), engine=missing_eng or ""),
                )
            )

    if can_merge_pdf:
        merge_ready = registry.is_available("pymupdf") and registry.is_available("pillow")
        slices.append(
            RadialSlice(
                ext="pdf",
                enabled=merge_ready,
                engine_name=t("slice.merge_engine"),
                tooltip=t("preset.tip.merge_pdf"),
                action="merge_pdf",
                label="PDF+",
            )
        )

    for preset in presets:
        if len(slices) >= max_slices:
            break
        slices.append(preset)

    return slices
