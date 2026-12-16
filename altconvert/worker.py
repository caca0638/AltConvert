"""Background conversion worker, progress reporting, and non-destructive output naming."""

from __future__ import annotations

import glob
import inspect
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

from PySide6.QtCore import QThread, Signal

from altconvert.engines import ConversionError, EngineRegistry
from altconvert.engines.ffmpeg_engine import FFmpegEngine
from altconvert.engines.ocr_engine import OcrEngine
from altconvert.engines.ocr_providers import DEFAULT_OLLAMA_URL, DEFAULT_OLLAMA_VISION_MODEL
from altconvert.engines.pillow_engine import PillowEngine
from altconvert.engines.pymupdf_engine import PyMuPDFEngine, compress_pdf, merge_files_to_pdf
from altconvert.engines.web_audio_engine import WebAudioEngine
from altconvert.engines.web_pdf_engine import (
    WebPdfEngine,
    normalize_web_url,
    suggest_filename_for_url,
)
from altconvert.logging_setup import get_logger
from altconvert.registry import CONVERSION_RULES

_log = get_logger("altconvert.worker")
_OUTPUT_PATH_LOCK = threading.Lock()
_RESERVED_PATHS: set[Path] = set()


def _path_collides(candidate: Path) -> bool:
    """Check single-file output, active reservations, and multi-page (_sN) PDF outputs."""
    resolved = candidate.resolve()
    if resolved in _RESERVED_PATHS or candidate.exists():
        return True
    first_page = candidate.with_name(f"{candidate.stem}_s1{candidate.suffix}")
    if first_page.exists():
        return True
    if candidate.parent.exists():
        prefix = f"{candidate.stem}_s"
        suffix = candidate.suffix
        for existing in candidate.parent.glob(f"{glob.escape(prefix)}*{glob.escape(suffix)}"):
            tail = existing.name[len(prefix) : len(existing.name) - len(suffix)]
            if tail.isdigit():
                return True
    return False


def unique_output_path(
    src: Path,
    target_ext: str,
    output_dir: Path | None = None,
    suffix_tag: str = "",
) -> Path:
    """Return a non-colliding output path in output_dir (or src.parent): name (1).ext."""
    clean_ext = target_ext.lower().lstrip(".")
    base_dir = output_dir if output_dir is not None else src.parent
    if output_dir is not None:
        base_dir.mkdir(parents=True, exist_ok=True)

    stem = f"{src.stem}{suffix_tag}" if suffix_tag else src.stem
    with _OUTPUT_PATH_LOCK:
        # Prune stale reservations that are already materialized on disk.
        if len(_RESERVED_PATHS) > 512:
            stale = {p for p in _RESERVED_PATHS if p.exists()}
            _RESERVED_PATHS.difference_update(stale)
        candidate = base_dir / f"{stem}.{clean_ext}"
        if not _path_collides(candidate):
            _RESERVED_PATHS.add(candidate.resolve())
            return candidate

        counter = 1
        while counter < 10_000:
            numbered = base_dir / f"{stem} ({counter}).{clean_ext}"
            if not _path_collides(numbered):
                _RESERVED_PATHS.add(numbered.resolve())
                return numbered
            counter += 1
    raise ConversionError(f"Uygun çıktı dosya adı bulunamadı: {src.name}")


def _release_reserved_path(dst: Path) -> None:
    with _OUTPUT_PATH_LOCK:
        _RESERVED_PATHS.discard(dst.resolve())


def _output_verified(dst: Path) -> bool:
    if dst.is_file() and dst.stat().st_size > 0:
        if dst.suffix.lower() == ".txt":
            return bool(dst.read_text(encoding="utf-8", errors="replace").strip())
        return True
    first_page = dst.with_name(f"{dst.stem}_s1{dst.suffix}")
    return first_page.is_file() and first_page.stat().st_size > 0


def _move_to_trash(src: Path) -> None:
    try:
        from send2trash import send2trash

        send2trash(str(src))
        _log.info("Moved original to recycle bin: %s", src)
    except Exception as exc:
        _log.warning("Failed to move %s to recycle bin: %s", src, exc)


@dataclass(frozen=True)
class BatchResult:
    succeeded: list[Path]
    failed: list[tuple[Path, str]]
    pairs: list[tuple[Path, Path]] = field(default_factory=list)
    extracted_text: str = ""
    action: str = "convert"
    source_sizes: dict[str, int] = field(default_factory=dict)


def _call_ffmpeg_convert(
    ff_eng: FFmpegEngine,
    src: Path,
    dst: Path,
    *,
    cancel_event: threading.Event,
    progress_callback,
    audio_bitrate: str,
    video_quality_preset: str | None = None,
) -> None:
    """Invoke FFmpeg convert_cancellable, passing optional audio/video kwargs when supported."""
    fn = ff_eng.convert_cancellable
    try:
        sig = inspect.signature(fn)
        has_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values())
        extra_kw: dict[str, object] = {}
        if has_kw or "audio_bitrate" in sig.parameters:
            extra_kw["audio_bitrate"] = audio_bitrate
        if video_quality_preset is not None and (
            has_kw or "video_quality_preset" in sig.parameters
        ):
            extra_kw["video_quality_preset"] = video_quality_preset
    except (TypeError, ValueError):
        extra_kw = {}
    fn(
        src,
        dst,
        cancel_event=cancel_event,
        progress_callback=progress_callback,
        **extra_kw,  # type: ignore[arg-type]
    )


def _call_ffmpeg_compress(
    ff_eng: FFmpegEngine,
    src: Path,
    dst: Path,
    *,
    cancel_event: threading.Event,
    progress_callback,
    quality_preset: str,
    audio_bitrate: str,
) -> None:
    """Invoke FFmpeg compress_video, passing quality_preset/audio_bitrate when supported."""
    fn = ff_eng.compress_video
    try:
        sig = inspect.signature(fn)
        has_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values())
        extra_kw: dict[str, object] = {}
        if has_kw or "quality_preset" in sig.parameters:
            extra_kw["quality_preset"] = quality_preset
        if has_kw or "audio_bitrate" in sig.parameters:
            extra_kw["audio_bitrate"] = audio_bitrate
    except (TypeError, ValueError):
        extra_kw = {}
    fn(
        src,
        dst,
        cancel_event=cancel_event,
        progress_callback=progress_callback,
        **extra_kw,  # type: ignore[arg-type]
    )


class ConversionWorker(QThread):
    """Runs file conversions off the UI thread with pause, resume, and cancel."""

    progress_changed = Signal(int, int, str, int)  # done, total, current_name, sub_pct
    item_status_changed = Signal(str, str, int)  # file_id, status_name, progress_pct
    paused_state_changed = Signal(bool)
    text_extracted = Signal(str, object)  # extracted_text, source_path | None
    finished_batch = Signal(object)

    def __init__(
        self,
        files: list[Path],
        target_ext: str,
        registry: EngineRegistry,
        preferred_doc_engine: str = "auto",
        image_quality: int = 92,
        audio_bitrate: str = "192k",
        video_quality_preset: str = "balanced",
        pdf_compress_dpi: int = 150,
        output_to_subfolder: bool = False,
        subfolder_name: str = "AltConvert_Cikti",
        output_mode: str = "same",
        custom_output_dir: str = "",
        trash_original: bool = False,
        action: str = "convert",
        target_overrides: dict[str, str] | None = None,
        ocr_language: str = "auto",
        ocr_enhance_contrast: bool = False,
        ocr_provider: str = "auto",
        ocr_preprocess_mode: str = "auto",
        ollama_base_url: str = DEFAULT_OLLAMA_URL,
        ollama_vision_model: str = DEFAULT_OLLAMA_VISION_MODEL,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.files = list(files)
        self.target_ext = target_ext.lower().lstrip(".")
        self.registry = registry
        self.preferred_doc_engine = preferred_doc_engine
        self.image_quality = image_quality
        self.audio_bitrate = audio_bitrate or "192k"
        self.video_quality_preset = video_quality_preset or "balanced"
        self.pdf_compress_dpi = int(pdf_compress_dpi or 150)
        self.output_mode = (
            "subfolder" if output_to_subfolder and output_mode == "same" else output_mode
        )
        self.subfolder_name = subfolder_name
        self.custom_output_dir = custom_output_dir.strip()
        self.trash_original = trash_original
        self.action = action
        self.target_overrides = dict(target_overrides or {})
        self.ocr_language = ocr_language or "auto"
        self.ocr_enhance_contrast = bool(ocr_enhance_contrast)
        self.ocr_provider = ocr_provider or "auto"
        self.ocr_preprocess_mode = ocr_preprocess_mode or "auto"
        self.ollama_base_url = ollama_base_url or DEFAULT_OLLAMA_URL
        self.ollama_vision_model = ollama_vision_model or DEFAULT_OLLAMA_VISION_MODEL
        self._cancel_event = threading.Event()
        self._pause_event = threading.Event()
        self._pause_event.set()

    def pause(self) -> None:
        """Pause processing between items until resume() or cancel."""
        self._pause_event.clear()
        self.paused_state_changed.emit(True)

    def resume(self) -> None:
        """Resume paused conversion batch."""
        self._pause_event.set()
        self.paused_state_changed.emit(False)

    def is_paused(self) -> bool:
        return not self._pause_event.is_set()

    def request_cancel(self) -> None:
        self._cancel_event.set()
        self._pause_event.set()

    def _resolve_output_dir(self, src: Path) -> Path | None:
        if self.output_mode == "subfolder":
            return src.parent / self.subfolder_name
        if self.output_mode == "custom" and self.custom_output_dir:
            return Path(self.custom_output_dir)
        return None

    def _get_configured_ocr_engine(self, engine: OcrEngine | None = None) -> OcrEngine:
        """Return an isolated configured OcrEngine copy without mutating the registry singleton."""
        if engine is not None:
            base = engine
        else:
            existing = self.registry.get_engine("ocr")
            base = existing if isinstance(existing, OcrEngine) else OcrEngine()
        return base.with_config(
            language=self.ocr_language,
            enhance_contrast=self.ocr_enhance_contrast,
            provider=self.ocr_provider,
            preprocess_mode=self.ocr_preprocess_mode,
            ollama_base_url=self.ollama_base_url,
            ollama_vision_model=self.ollama_vision_model,
        )

    def _wait_if_paused(self, src: Path) -> None:
        if self._pause_event.is_set() or self._cancel_event.is_set():
            return
        self.item_status_changed.emit(str(src), "Duraklatıldı", 0)
        while not self._pause_event.is_set() and not self._cancel_event.is_set():
            time.sleep(0.05)

    def run(self) -> None:
        succeeded: list[Path] = []
        failed: list[tuple[Path, str]] = []
        pairs: list[tuple[Path, Path]] = []
        source_sizes: dict[str, int] = {}
        for f in self.files:
            try:
                if f.is_file():
                    source_sizes[str(f)] = f.stat().st_size
            except OSError:
                pass
        total = max(1, len(self.files))

        if self.action == "merge_pdf":
            if self.files:
                self._wait_if_paused(self.files[0])
                if self._cancel_event.is_set():
                    for f in self.files:
                        self.item_status_changed.emit(str(f), "İptal Edildi", 0)
                    failed.append((self.files[0], "İşlem iptal edildi."))
                    self.finished_batch.emit(
                        BatchResult(
                            succeeded=succeeded,
                            failed=failed,
                            pairs=pairs,
                            source_sizes=source_sizes,
                        )
                    )
                    return
                for f in self.files:
                    self.item_status_changed.emit(str(f), "Dönüştürülüyor", 10)
                self.progress_changed.emit(0, 1, self.files[0].name, 0)
                out_dir = self._resolve_output_dir(self.files[0])
                anchor = self.files[0].with_name("birlestirilmis.pdf")
                dst: Path | None = None
                try:
                    dst = unique_output_path(anchor, "pdf", output_dir=out_dir)
                    merge_files_to_pdf(self.files, dst)
                    _log.info("Merged %d files -> %s", len(self.files), dst)
                    succeeded.append(dst)
                    pairs.append((self.files[0], dst))
                    for f in self.files:
                        self.item_status_changed.emit(str(f), "Tamamlandı", 100)
                    if self.trash_original and _output_verified(dst):
                        for src in self.files:
                            _move_to_trash(src)
                except ConversionError as exc:
                    _log.error("Merge failed: %s", exc)
                    for f in self.files:
                        self.item_status_changed.emit(str(f), "Başarısız", 0)
                    failed.append((self.files[0], str(exc)))
                except Exception as exc:
                    _log.exception("Unexpected error merging files")
                    for f in self.files:
                        self.item_status_changed.emit(str(f), "Başarısız", 0)
                    failed.append((self.files[0], f"Beklenmeyen hata: {exc}"))
                finally:
                    if dst is not None:
                        _release_reserved_path(dst)
                self.progress_changed.emit(1, 1, self.files[0].name, 100)
            self.finished_batch.emit(
                BatchResult(
                    succeeded=succeeded,
                    failed=failed,
                    pairs=pairs,
                    source_sizes=source_sizes,
                )
            )
            return

        if self.action == "extract_text_clipboard":
            extracted_chunks: list[str] = []
            ocr_eng = self._get_configured_ocr_engine()
            for idx, src in enumerate(self.files):
                self._wait_if_paused(src)
                if self._cancel_event.is_set():
                    self.item_status_changed.emit(str(src), "İptal Edildi", 0)
                    failed.append((src, "İşlem iptal edildi."))
                    continue
                self.progress_changed.emit(idx, total, src.name, 10)
                self.item_status_changed.emit(str(src), "Dönüştürülüyor", 10)
                try:
                    txt = ocr_eng.extract_text(src, cancel_event=self._cancel_event)
                    extracted_chunks.append(txt)
                    self.item_status_changed.emit(str(src), "Tamamlandı", 100)
                except ConversionError as exc:
                    self.item_status_changed.emit(str(src), "Başarısız", 0)
                    failed.append((src, str(exc)))
                except Exception as exc:
                    self.item_status_changed.emit(str(src), "Başarısız", 0)
                    failed.append((src, f"OCR hatası: {exc}"))
                self.progress_changed.emit(idx + 1, total, src.name, 100)

            combined = "\n\n---\n\n".join(c for c in extracted_chunks if c.strip())
            if combined or (self.files and not failed):
                first_src = self.files[0] if self.files else None
                self.text_extracted.emit(combined, first_src)
            self.finished_batch.emit(
                BatchResult(
                    succeeded=succeeded,
                    failed=failed,
                    pairs=pairs,
                    extracted_text=combined,
                    action=self.action,
                    source_sizes=source_sizes,
                )
            )
            return

        for idx, src in enumerate(self.files):
            self._wait_if_paused(src)

            if self._cancel_event.is_set():
                self.item_status_changed.emit(str(src), "İptal Edildi", 0)
                failed.append((src, "İşlem iptal edildi."))
                continue

            self.progress_changed.emit(idx, total, src.name, 0)
            self.item_status_changed.emit(str(src), "Dönüştürülüyor", 10)
            try:
                out_dir = self._resolve_output_dir(src)
                dst = self._run_single(src, out_dir, idx, total)
                succeeded.append(dst)
                pairs.append((src, dst))
                self.item_status_changed.emit(str(src), "Tamamlandı", 100)
                if self.trash_original and _output_verified(dst):
                    _move_to_trash(src)
            except ConversionError as exc:
                _log.error("ConversionError for %s: %s", src, exc)
                self.item_status_changed.emit(str(src), "Başarısız", 0)
                failed.append((src, str(exc)))
            except Exception as exc:
                _log.exception("Unexpected error converting %s", src)
                self.item_status_changed.emit(str(src), "Başarısız", 0)
                failed.append((src, f"Beklenmeyen hata: {exc}"))

            self.progress_changed.emit(idx + 1, total, src.name, 100)

        self.finished_batch.emit(
            BatchResult(
                succeeded=succeeded,
                failed=failed,
                pairs=pairs,
                source_sizes=source_sizes,
            )
        )

    def _emit_item_progress(self, idx: int, total: int, src: Path, pct: int) -> None:
        self.progress_changed.emit(idx, total, src.name, pct)
        if 0 < pct < 100:
            self.item_status_changed.emit(str(src), "Dönüştürülüyor", pct)

    def _run_configured_ocr(
        self,
        ocr_eng: OcrEngine,
        src: Path,
        dst: Path,
        idx: int,
        total: int,
    ) -> None:
        """Execute OcrEngine conversion with an isolated per-request config copy."""
        configured_eng = self._get_configured_ocr_engine(ocr_eng)
        configured_eng.convert_cancellable(
            src,
            dst,
            cancel_event=self._cancel_event,
            progress_callback=lambda pct: self._emit_item_progress(idx, total, src, pct),
        )

    def _run_single(self, src: Path, out_dir: Path | None, idx: int, total: int) -> Path:
        if self.action == "compress_pdf":
            dst = unique_output_path(src, "pdf", output_dir=out_dir, suffix_tag="_kucuk")
            try:
                compress_pdf(src, dst, dpi=self.pdf_compress_dpi)
            finally:
                _release_reserved_path(dst)
            _log.info("Compressed PDF %s -> %s", src, dst)
            return dst

        if self.action == "compress_image":
            ext = src.suffix.lower().lstrip(".")
            dst = unique_output_path(src, ext, output_dir=out_dir, suffix_tag="_kucuk")
            pillow_eng = self.registry.get_engine("pillow")
            if not isinstance(pillow_eng, PillowEngine):
                pillow_eng = PillowEngine()
            try:
                pillow_eng.compress_image(src, dst, quality=min(75, self.image_quality))
            finally:
                _release_reserved_path(dst)
            _log.info("Compressed image %s -> %s", src, dst)
            return dst

        if self.action == "compress_video":
            ff_eng = self.registry.get_engine("ffmpeg")
            if not isinstance(ff_eng, FFmpegEngine) or not ff_eng.is_available():
                raise ConversionError("Video sıkıştırma için FFmpeg bulunamadı.")
            dst = unique_output_path(src, "mp4", output_dir=out_dir, suffix_tag="_kucuk")
            try:
                _call_ffmpeg_compress(
                    ff_eng,
                    src,
                    dst,
                    cancel_event=self._cancel_event,
                    progress_callback=lambda pct: self.progress_changed.emit(
                        idx, total, src.name, pct
                    ),
                    quality_preset=self.video_quality_preset,
                    audio_bitrate=self.audio_bitrate,
                )
            finally:
                _release_reserved_path(dst)
            _log.info("Compressed video %s -> %s", src, dst)
            return dst

        if self.action == "extract_audio_mp3":
            ff_eng = self.registry.get_engine("ffmpeg")
            if not isinstance(ff_eng, FFmpegEngine) or not ff_eng.is_available():
                raise ConversionError("Ses ayıklama için FFmpeg bulunamadı.")
            dst = unique_output_path(src, "mp3", output_dir=out_dir)
            try:
                _call_ffmpeg_convert(
                    ff_eng,
                    src,
                    dst,
                    cancel_event=self._cancel_event,
                    progress_callback=lambda pct: self.progress_changed.emit(
                        idx, total, src.name, pct
                    ),
                    audio_bitrate=self.audio_bitrate,
                )
            finally:
                _release_reserved_path(dst)
            _log.info("Extracted audio %s -> %s via FFmpeg", src, dst)
            return dst

        if self.action == "searchable_pdf":
            dst = unique_output_path(src, "pdf", output_dir=out_dir, suffix_tag="_ocr")
            ocr_eng = self._get_configured_ocr_engine()
            try:
                ocr_eng.make_searchable_pdf(
                    src,
                    dst,
                    cancel_event=self._cancel_event,
                    progress_callback=lambda pct: self._emit_item_progress(idx, total, src, pct),
                )
            finally:
                _release_reserved_path(dst)
            _log.info("Created searchable PDF %s -> %s via OCR", src, dst)
            return dst

        src_ext = src.suffix.lower().lstrip(".")
        eff_target = self.target_overrides.get(str(src), self.target_ext).lower().lstrip(".")
        candidates = CONVERSION_RULES.get(src_ext, {}).get(eff_target, ())
        engine = self.registry.resolve_engine(
            src_ext,
            eff_target,
            candidate_ids=candidates,
            preferred_doc_engine=self.preferred_doc_engine,
        )
        if engine is None:
            _log.warning("No engine for %s -> %s", src, eff_target)
            raise ConversionError(f"Uygun motor bulunamadı ({src_ext} -> {eff_target}).")

        dst = unique_output_path(src, eff_target, output_dir=out_dir)
        try:
            if isinstance(engine, PillowEngine):
                engine.convert(src, dst, quality=self.image_quality)
            elif isinstance(engine, OcrEngine):
                self._run_configured_ocr(engine, src, dst, idx, total)
            elif isinstance(engine, FFmpegEngine):
                _call_ffmpeg_convert(
                    engine,
                    src,
                    dst,
                    cancel_event=self._cancel_event,
                    progress_callback=lambda pct: self._emit_item_progress(idx, total, src, pct),
                    audio_bitrate=self.audio_bitrate,
                    video_quality_preset=self.video_quality_preset,
                )
            elif isinstance(engine, WebAudioEngine):
                engine.convert_cancellable(
                    src,
                    dst,
                    cancel_event=self._cancel_event,
                    audio_bitrate=self.audio_bitrate,
                )
            elif isinstance(engine, PyMuPDFEngine):
                engine.convert_cancellable(
                    src,
                    dst,
                    cancel_event=self._cancel_event,
                    progress_callback=lambda pct: self._emit_item_progress(idx, total, src, pct),
                )
                # Scanned PDFs have no embedded text layer -> fall back automatically to OCR
                if (
                    src_ext == "pdf"
                    and eff_target == "txt"
                    and isinstance(engine, PyMuPDFEngine)
                    and dst.is_file()
                    and not dst.read_text(encoding="utf-8", errors="ignore").strip()
                ):
                    ocr_fallback = self.registry.get_engine("ocr")
                    fb_ready = False
                    if isinstance(ocr_fallback, OcrEngine):
                        configured_fb = self._get_configured_ocr_engine(ocr_fallback)
                        fb_ready = configured_fb.is_available()
                        if fb_ready:
                            configured_fb.convert_cancellable(
                                src,
                                dst,
                                cancel_event=self._cancel_event,
                                progress_callback=lambda pct: self._emit_item_progress(
                                    idx, total, src, pct
                                ),
                            )
                    if not fb_ready:
                        dst.unlink(missing_ok=True)
                        raise ConversionError(
                            "PDF taranmış (metin katmanı yok) ve OCR motoru kurulu değil."
                        )
            else:
                engine.convert_cancellable(src, dst, cancel_event=self._cancel_event)
        except BaseException:
            if dst.resolve() != src.resolve():
                dst.unlink(missing_ok=True)
            raise
        finally:
            _release_reserved_path(dst)
        actual_dst = dst
        if not actual_dst.is_file():
            first_page = dst.with_name(f"{dst.stem}_s1{dst.suffix}")
            if first_page.is_file():
                actual_dst = first_page
        _log.info("Converted %s -> %s via %s", src, actual_dst, engine.id)
        return actual_dst


class UrlConvertWorker(QThread):
    """Converts one or more live web URLs into PDF or MP3 files off the UI thread."""

    progress_changed = Signal(int, int, str, int)  # done, total, current_url, sub_pct
    finished_urls = Signal(object, object, object)  # pairs, failed, first_out

    def __init__(
        self,
        *,
        urls: list[str],
        target_path: Path,
        is_file_target: bool,
        registry: EngineRegistry,
        target_ext: str = "pdf",
        no_header_footer: bool = True,
        audio_bitrate: str = "192k",
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.urls = list(urls)
        self.target_path = target_path
        self.is_file_target = is_file_target
        self.registry = registry
        self.target_ext = target_ext.lower().lstrip(".") or "pdf"
        self.no_header_footer = no_header_footer
        self.audio_bitrate = audio_bitrate or "192k"
        self._cancel_event = threading.Event()

    def request_cancel(self) -> None:
        self._cancel_event.set()

    def run(self) -> None:
        pairs: list[tuple[str, Path]] = []
        failed: list[tuple[str, str]] = []
        first_out: Path | None = None
        total = max(1, len(self.urls))

        web_pdf_eng: WebPdfEngine | None = None
        web_audio_eng: WebAudioEngine | None = None
        if self.target_ext == "mp3":
            existing_audio = self.registry.get_engine("web_audio")
            web_audio_eng = (
                existing_audio if isinstance(existing_audio, WebAudioEngine) else WebAudioEngine()
            )
        else:
            existing_pdf = self.registry.get_engine("web_pdf")
            web_pdf_eng = (
                existing_pdf if isinstance(existing_pdf, WebPdfEngine) else WebPdfEngine()
            )

        for idx, raw_url in enumerate(self.urls):
            if self._cancel_event.is_set():
                failed.append((raw_url, "İşlem iptal edildi."))
                continue
            self.progress_changed.emit(idx, total, raw_url, 15)
            reserved_dst: Path | None = None
            try:
                norm_url = normalize_web_url(raw_url)
                if self.is_file_target and len(self.urls) == 1:
                    dst = self.target_path
                else:
                    anchor = self.target_path / suggest_filename_for_url(
                        norm_url, ext=self.target_ext
                    )
                    dst = unique_output_path(
                        anchor, self.target_ext, output_dir=self.target_path
                    )
                    reserved_dst = dst

                if web_audio_eng is not None:
                    web_audio_eng.convert_url_to_mp3(
                        norm_url,
                        dst,
                        cancel_event=self._cancel_event,
                        audio_bitrate=self.audio_bitrate,
                    )
                elif web_pdf_eng is not None:
                    web_pdf_eng.convert_url_to_pdf(
                        norm_url,
                        dst,
                        cancel_event=self._cancel_event,
                        no_header_footer=self.no_header_footer,
                    )
                pairs.append((norm_url, dst))
                if first_out is None:
                    first_out = dst
                _log.info("Converted URL %s -> %s", norm_url, dst)
            except ConversionError as exc:
                _log.error("URL %s error for %s: %s", self.target_ext.upper(), raw_url, exc)
                failed.append((raw_url, str(exc)))
            except Exception as exc:
                _log.exception("Unexpected URL %s error for %s", self.target_ext.upper(), raw_url)
                failed.append((raw_url, f"Beklenmeyen hata: {exc}"))
            finally:
                if reserved_dst is not None:
                    _release_reserved_path(reserved_dst)
            self.progress_changed.emit(idx + 1, total, raw_url, 100)

        self.finished_urls.emit(pairs, failed, first_out)


UrlToPdfWorker = UrlConvertWorker
