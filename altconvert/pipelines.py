"""User-defined and built-in multi-step conversion pipelines (chains)."""

from __future__ import annotations

import errno
import os
import re
import shutil
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from altconvert.engines import ConversionError, EngineRegistry
from altconvert.engines.ffmpeg_engine import FFmpegEngine
from altconvert.engines.image_tools import SUPPORTED_IMAGE_TOOL_EXTS, process_image
from altconvert.engines.pdf_tools import watermark_pdf
from altconvert.engines.pillow_engine import PillowEngine
from altconvert.engines.pymupdf_engine import compress_pdf
from altconvert.logging_setup import get_logger
from altconvert.registry import CONVERSION_RULES
from altconvert.worker import unique_output_path

_log = get_logger("altconvert.pipelines")

_SLUG_RE = re.compile(r"[^a-z0-9_-]+")


@dataclass
class PipelineProfile:
    """Serializable multi-step conversion profile."""

    id: str
    name: str
    target_ext: str = ""  # empty = keep source extension
    strip_metadata: bool = False
    max_width: int = 0
    max_height: int = 0
    scale_percent: int = 100
    quality: int = 85
    compress_pdf: bool = False
    pdf_dpi: int = 150
    watermark_text: str = ""
    audio_bitrate: str = "192k"
    video_quality_preset: str = "balanced"
    trash_original: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> PipelineProfile:
        raw_name = str(data.get("name") or "Custom Profile").strip() or "Custom Profile"
        raw_id = str(data.get("id") or "").strip().lower()
        if not raw_id:
            raw_id = _SLUG_RE.sub("_", raw_name.lower()).strip("_") or "profile"
        target_ext = str(data.get("target_ext") or "").strip().lower().lstrip(".")

        def _int(key: str, default: int, lo: int, hi: int) -> int:
            try:
                val = int(data.get(key, default))
            except (TypeError, ValueError):
                val = default
            return max(lo, min(hi, val))

        br = str(data.get("audio_bitrate") or "192k").strip().lower()
        if br not in {"128k", "192k", "256k", "320k"}:
            br = "192k"
        vp = str(data.get("video_quality_preset") or "balanced").strip().lower()
        if vp not in {"small", "balanced", "high"}:
            vp = "balanced"

        return cls(
            id=raw_id,
            name=raw_name,
            target_ext=target_ext,
            strip_metadata=bool(data.get("strip_metadata", False)),
            max_width=_int("max_width", 0, 0, 16000),
            max_height=_int("max_height", 0, 0, 16000),
            scale_percent=_int("scale_percent", 100, 5, 400),
            quality=_int("quality", 85, 40, 100),
            compress_pdf=bool(data.get("compress_pdf", False)),
            pdf_dpi=_int("pdf_dpi", 150, 72, 300),
            watermark_text=str(data.get("watermark_text") or "").strip(),
            audio_bitrate=br,
            video_quality_preset=vp,
            trash_original=bool(data.get("trash_original", False)),
        )

    def summary(self) -> str:
        steps: list[str] = []
        if self.strip_metadata:
            steps.append("EXIF-")
        if self.scale_percent != 100:
            steps.append(f"{self.scale_percent}%")
        if self.max_width > 0 or self.max_height > 0:
            steps.append(f"max {self.max_width or '∞'}x{self.max_height or '∞'}")
        if self.target_ext:
            steps.append(f"→ {self.target_ext.upper()}")
        if self.compress_pdf:
            steps.append(f"PDF↓({self.pdf_dpi}dpi)")
        if self.watermark_text:
            steps.append("WM")
        return " • ".join(steps) if steps else "Convert"


def default_pipelines() -> list[PipelineProfile]:
    """Built-in starter pipelines shipped on first install."""
    return [
        PipelineProfile(
            id="web_webp",
            name="WebP 1920px (EXIF-)",
            target_ext="webp",
            strip_metadata=True,
            max_width=1920,
            max_height=1920,
            quality=82,
        ),
        PipelineProfile(
            id="privacy_jpg",
            name="JPG Clean (EXIF-)",
            target_ext="jpg",
            strip_metadata=True,
            quality=85,
        ),
        PipelineProfile(
            id="compact_pdf",
            name="PDF Compact (150 DPI)",
            target_ext="pdf",
            compress_pdf=True,
            pdf_dpi=150,
        ),
        PipelineProfile(
            id="audio_mp3",
            name="MP3 Audio (192k)",
            target_ext="mp3",
            audio_bitrate="192k",
        ),
    ]


def run_pipeline_on_file(
    src: Path,
    profile: PipelineProfile,
    registry: EngineRegistry,
    *,
    output_dir: Path | None = None,
    preferred_doc_engine: str = "auto",
) -> Path:
    """Execute a multi-step PipelineProfile on a single source file and return output path."""
    if not src.is_file():
        raise ConversionError(f"Dosya bulunamadı: {src}")

    src_ext = src.suffix.lower().lstrip(".")
    dst_ext = profile.target_ext.lower().lstrip(".") or src_ext
    dst_dir = output_dir if output_dir is not None else src.parent
    dst_dir.mkdir(parents=True, exist_ok=True)
    suffix_tag = f"_{profile.id}" if dst_ext == src_ext else ""
    dst = unique_output_path(src, dst_ext, output_dir=dst_dir, suffix_tag=suffix_tag)

    # Path A: Image -> Image (single-pass EXIF strip + resize + quality + format conversion)
    if src_ext in SUPPORTED_IMAGE_TOOL_EXTS and dst_ext in SUPPORTED_IMAGE_TOOL_EXTS:
        process_image(
            src,
            dst,
            strip_metadata=profile.strip_metadata,
            max_width=profile.max_width,
            max_height=profile.max_height,
            scale_percent=profile.scale_percent,
            quality=profile.quality,
        )
        _maybe_trash(src, profile.trash_original)
        return dst

    # Path B: Multi-step conversion (stage in destination directory for same-drive atomic replace)
    with tempfile.TemporaryDirectory(prefix=".altpipe_", dir=str(dst_dir)) as tmp:
        tmp_dir = Path(tmp)
        work_src = src

        # If converting an image to PDF and metadata strip/resize is requested, pre-process first.
        if (
            src_ext in SUPPORTED_IMAGE_TOOL_EXTS
            and dst_ext == "pdf"
            and (
                profile.strip_metadata
                or profile.max_width > 0
                or profile.max_height > 0
                or profile.scale_percent != 100
            )
        ):
            pre_img = tmp_dir / f"{src.stem}_clean.png"
            process_image(
                src,
                pre_img,
                strip_metadata=profile.strip_metadata,
                max_width=profile.max_width,
                max_height=profile.max_height,
                scale_percent=profile.scale_percent,
                quality=profile.quality,
            )
            work_src = pre_img
            src_ext = "png"

        # Convert to target format (or copy via post-processing if already same ext, e.g. PDF->PDF)
        stage_out = tmp_dir / f"stage.{dst_ext}"
        if src_ext == dst_ext and dst_ext == "pdf":
            if profile.compress_pdf:
                compress_pdf(work_src, stage_out, dpi=profile.pdf_dpi)
            else:
                stage_out.write_bytes(work_src.read_bytes())
        else:
            candidates = CONVERSION_RULES.get(src_ext, {}).get(dst_ext, ())
            engine = registry.resolve_engine(
                src_ext,
                dst_ext,
                candidate_ids=candidates,
                preferred_doc_engine=preferred_doc_engine,
            )
            if engine is None:
                raise ConversionError(
                    f"Profil '{profile.name}' için uygun motor bulunamadı ({src_ext} -> {dst_ext})."
                )
            if isinstance(engine, PillowEngine):
                engine.convert(work_src, stage_out, quality=profile.quality)
            elif isinstance(engine, FFmpegEngine):
                engine.convert_cancellable(
                    work_src,
                    stage_out,
                    audio_bitrate=profile.audio_bitrate,
                    video_quality_preset=profile.video_quality_preset,
                )
            else:
                engine.convert(work_src, stage_out)

            if dst_ext == "pdf" and profile.compress_pdf:
                comp_out = tmp_dir / "compressed.pdf"
                compress_pdf(stage_out, comp_out, dpi=profile.pdf_dpi)
                stage_out = comp_out

        # Optional PDF watermark stage
        if dst_ext == "pdf" and profile.watermark_text:
            wm_out = tmp_dir / "watermarked.pdf"
            watermark_pdf(stage_out, wm_out, text=profile.watermark_text)
            stage_out = wm_out

        _atomic_move_file(stage_out, dst)

    _maybe_trash(src, profile.trash_original)
    _log.info("Pipeline '%s' processed %s -> %s", profile.id, src.name, dst.name)
    return dst


def _atomic_move_file(src: Path, dst: Path) -> None:
    """Move src to dst atomically on same filesystem, with cross-device copy fallback."""
    try:
        os.replace(src, dst)
    except OSError as exc:
        if exc.errno != errno.EXDEV and getattr(exc, "winerror", None) != 17:
            raise
        part = dst.with_name(f".{dst.name}.part")
        try:
            shutil.copy2(src, part)
            os.replace(part, dst)
        except Exception:
            part.unlink(missing_ok=True)
            raise
        src.unlink(missing_ok=True)


def _maybe_trash(src: Path, enabled: bool) -> None:
    if not enabled:
        return
    try:
        from send2trash import send2trash

        send2trash(str(src))
    except Exception as exc:
        _log.warning("Could not move %s to Recycle Bin: %s", src, exc)
