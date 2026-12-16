"""Background Watch Folder automation service with file-stability gating."""

from __future__ import annotations

import threading
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject, QThread, QTimer, Signal

from altconvert.config import AppConfig, HistoryStore
from altconvert.engines import ConversionError, EngineRegistry
from altconvert.engines.ffmpeg_engine import FFmpegEngine
from altconvert.engines.ocr_engine import OcrEngine
from altconvert.engines.pillow_engine import PillowEngine
from altconvert.engines.web_audio_engine import WebAudioEngine
from altconvert.i18n import t
from altconvert.logging_setup import get_logger
from altconvert.pipelines import PipelineProfile, default_pipelines, run_pipeline_on_file
from altconvert.registry import CONVERSION_RULES
from altconvert.worker import _output_verified, _release_reserved_path, unique_output_path

_log = get_logger("altconvert.watch_folder")


@dataclass
class WatchFolderRule:
    """Persistent rule describing a watched folder and its automatic conversion action."""

    id: str = field(default_factory=lambda: uuid.uuid4().hex[:8])
    name: str = ""
    source_dir: str = ""
    output_dir: str = ""  # empty -> <source_dir>/AltConvert_Out
    extensions: list[str] = field(default_factory=lambda: ["heic", "png", "jpg"])
    target_ext: str = "webp"
    pipeline_id: str = ""  # optional PipelineProfile.id; overrides target_ext when set
    trash_original: bool = False
    recursive: bool = False
    enabled: bool = True

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> WatchFolderRule:
        raw_exts = data.get("extensions", [])
        exts: list[str] = []
        if isinstance(raw_exts, str):
            raw_items = [x.strip() for x in raw_exts.replace(";", ",").split(",")]
        elif isinstance(raw_exts, list):
            raw_items = [str(x).strip() for x in raw_exts]
        else:
            raw_items = []
        for item in raw_items:
            clean = item.lower().lstrip(".")
            if clean and clean not in exts:
                exts.append(clean)
        if not exts:
            exts = ["*"]

        src_dir = str(data.get("source_dir") or "").strip()
        out_dir = str(data.get("output_dir") or "").strip()
        name = str(data.get("name") or "").strip() or (Path(src_dir).name if src_dir else "Watch")
        return cls(
            id=str(data.get("id") or uuid.uuid4().hex[:8]).strip(),
            name=name,
            source_dir=src_dir,
            output_dir=out_dir,
            extensions=exts,
            target_ext=str(data.get("target_ext") or "pdf").strip().lower().lstrip(".") or "pdf",
            pipeline_id=str(data.get("pipeline_id") or "").strip(),
            trash_original=bool(data.get("trash_original", False)),
            recursive=bool(data.get("recursive", False)),
            enabled=bool(data.get("enabled", True)),
        )

    def resolved_output_dir(self) -> Path:
        if self.output_dir.strip():
            return Path(self.output_dir.strip())
        return Path(self.source_dir) / "AltConvert_Out"

    def has_overlapping_output_dir(self) -> bool:
        """Return True when output_dir equals source_dir or is an ancestor of source_dir."""
        if not self.source_dir.strip() or not self.output_dir.strip():
            return False
        try:
            src_root = Path(self.source_dir.strip()).resolve()
            out_root = Path(self.output_dir.strip()).resolve()
        except OSError:
            return False
        return out_root == src_root or out_root in src_root.parents

    def matches_file(self, path: Path) -> bool:
        if not path.is_file() or path.name.startswith("."):
            return False
        ext = path.suffix.lower().lstrip(".")
        if not ext or ext in {"part", "tmp", "crdownload", "download"}:
            return False
        if "*" in self.extensions:
            return ext in CONVERSION_RULES
        return ext in self.extensions


def execute_watch_rule_on_file(
    src: Path,
    rule: WatchFolderRule,
    registry: EngineRegistry,
    config: AppConfig,
    *,
    cancel_event: threading.Event | None = None,
) -> Path:
    """Convert one file according to a WatchFolderRule and return output path."""
    if rule.has_overlapping_output_dir():
        raise ConversionError(
            "İzlenen klasör ile çıktı klasörü çakışıyor; sonsuz döngü önlendi."
        )
    out_dir = rule.resolved_output_dir()
    out_dir.mkdir(parents=True, exist_ok=True)

    # Check if linked to a custom or built-in PipelineProfile
    if rule.pipeline_id:
        candidates_profiles = [
            PipelineProfile.from_dict(raw_p) for raw_p in getattr(config, "pipelines", [])
        ]
        matched = next((p for p in candidates_profiles if p.id == rule.pipeline_id), None)
        if matched is None:
            matched = next((p for p in default_pipelines() if p.id == rule.pipeline_id), None)
        if matched is None:
            raise ConversionError(f"Bağlı özel profil bulunamadı: {rule.pipeline_id}")
        if rule.trash_original:
            matched.trash_original = True
        return run_pipeline_on_file(
            src,
            matched,
            registry,
            output_dir=out_dir,
            preferred_doc_engine=config.preferred_doc_engine,
            cancel_event=cancel_event,
        )

    src_ext = src.suffix.lower().lstrip(".")
    target_ext = rule.target_ext.lower().lstrip(".")
    candidates = CONVERSION_RULES.get(src_ext, {}).get(target_ext, ())
    engine = registry.resolve_engine(
        src_ext,
        target_ext,
        candidate_ids=candidates,
        preferred_doc_engine=config.preferred_doc_engine,
    )
    if engine is None:
        raise ConversionError(f"Uygun motor bulunamadı ({src_ext} -> {target_ext}).")

    dst = unique_output_path(src, target_ext, output_dir=out_dir)
    try:
        if isinstance(engine, PillowEngine):
            engine.convert(src, dst, quality=config.image_quality)
        elif isinstance(engine, OcrEngine):
            configured_ocr = engine.with_config(
                language=config.ocr_language,
                enhance_contrast=config.ocr_enhance_contrast,
                provider=config.ocr_provider,
                preprocess_mode=config.ocr_preprocess_mode,
                ollama_base_url=config.ollama_base_url,
                ollama_vision_model=config.ollama_vision_model,
            )
            configured_ocr.convert_cancellable(src, dst, cancel_event=cancel_event)
        elif isinstance(engine, FFmpegEngine):
            engine.convert_cancellable(
                src,
                dst,
                cancel_event=cancel_event,
                audio_bitrate=config.audio_bitrate,
                video_quality_preset=config.video_quality_preset,
            )
        elif isinstance(engine, WebAudioEngine):
            engine.convert_cancellable(
                src,
                dst,
                cancel_event=cancel_event,
                audio_bitrate=config.audio_bitrate,
            )
        else:
            engine.convert_cancellable(src, dst, cancel_event=cancel_event)
    finally:
        _release_reserved_path(dst)

    actual_dst = dst
    if not actual_dst.is_file():
        first_page = dst.with_name(f"{dst.stem}_s1{dst.suffix}")
        if first_page.is_file():
            actual_dst = first_page

    if rule.trash_original and _output_verified(actual_dst):
        try:
            from send2trash import send2trash

            send2trash(str(src))
        except Exception as exc:
            _log.warning("WatchFolder could not trash %s: %s", src, exc)
    return actual_dst


class _WatchJobWorker(QThread):
    """Processes queued watch-folder items off the GUI thread."""

    item_succeeded = Signal(str, str, str)  # src_path, dst_path, rule_name
    item_failed = Signal(str, str, str)  # src_path, err_msg, rule_name
    batch_done = Signal()

    def __init__(
        self,
        jobs: list[tuple[Path, WatchFolderRule]],
        registry: EngineRegistry,
        config: AppConfig,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._jobs = list(jobs)
        self._registry = registry
        self._config = config
        self._cancel = threading.Event()

    def request_cancel(self) -> None:
        self._cancel.set()

    def run(self) -> None:
        for src, rule in self._jobs:
            if self._cancel.is_set():
                break
            src_size = src.stat().st_size if src.is_file() else 0
            try:
                dst = execute_watch_rule_on_file(
                    src, rule, self._registry, self._config, cancel_event=self._cancel
                )
                HistoryStore.append(src, dst, True, f"[Watch: {rule.name}]", src_size=src_size)
                self.item_succeeded.emit(str(src), str(dst), rule.name)
            except Exception as exc:
                _log.error("WatchFolder error (%s -> %s): %s", rule.name, src.name, exc)
                HistoryStore.append(src, None, False, str(exc), src_size=src_size)
                self.item_failed.emit(str(src), str(exc), rule.name)
        self.batch_done.emit()


class WatchFolderService(QObject):
    """Polls enabled watch folders, waits for file write stability, and converts automatically."""

    file_converted = Signal(str, str, str)  # src, dst, rule_name
    file_failed = Signal(str, str, str)  # src, error, rule_name
    status_changed = Signal(str)

    def __init__(
        self,
        config: AppConfig,
        registry: EngineRegistry,
        *,
        poll_interval_ms: int = 2500,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._config = config
        self._registry = registry
        self._timer = QTimer(self)
        self._timer.setInterval(max(500, poll_interval_ms))
        self._timer.timeout.connect(self._on_tick)
        # Signature map: (rule_id, resolved_src) -> (size, mtime_ns)
        self._pending_stability: dict[tuple[str, str], tuple[int, int]] = {}
        self._processed: dict[tuple[str, str], tuple[int, int]] = {}
        self._worker: _WatchJobWorker | None = None
        self._retired_workers: list[_WatchJobWorker] = []
        self._running = False

    def rules(self) -> list[WatchFolderRule]:
        return [WatchFolderRule.from_dict(r) for r in getattr(self._config, "watch_folders", [])]

    def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._seed_existing_files()
        self._timer.start()

    def stop(self) -> None:
        self._running = False
        self._timer.stop()
        workers: list[_WatchJobWorker] = list(self._retired_workers)
        if self._worker is not None and self._worker not in workers:
            workers.append(self._worker)
        for w in workers:
            if w.isRunning():
                w.request_cancel()
                w.wait(5000)
        self._worker = None
        self._retired_workers.clear()

    def reload_rules(self) -> None:
        """Refresh tracking when watch-folder rules change in Settings/Tools."""
        if self._running:
            self._seed_existing_files()

    def _iter_rule_files(self, rule: WatchFolderRule) -> list[Path]:
        src_root = Path(rule.source_dir)
        if (
            not rule.enabled
            or not rule.source_dir
            or not src_root.is_dir()
            or rule.has_overlapping_output_dir()
        ):
            return []
        src_resolved = src_root.resolve()
        out_root = rule.resolved_output_dir().resolve()
        exclude_out_tree = out_root != src_resolved and out_root not in src_resolved.parents
        found: list[Path] = []
        iterator = src_root.rglob("*") if rule.recursive else src_root.iterdir()
        try:
            for item in iterator:
                if not item.is_file():
                    continue
                try:
                    resolved = item.resolve()
                except OSError:
                    continue
                # Never re-process files inside the rule's own dedicated output directory
                if exclude_out_tree and (
                    out_root == resolved.parent or out_root in resolved.parents
                ):
                    continue
                if rule.matches_file(item):
                    found.append(item)
        except OSError:
            pass
        return sorted(found)

    def _seed_existing_files(self) -> None:
        """Snapshot already-present files so enabling a watch folder only converts new arrivals."""
        for rule in self.rules():
            for fpath in self._iter_rule_files(rule):
                try:
                    st = fpath.stat()
                    key = (rule.id, str(fpath.resolve()))
                    if key not in self._processed:
                        self._processed[key] = (st.st_size, st.st_mtime_ns)
                except OSError:
                    continue

    def collect_ready_jobs(
        self, *, require_stability: bool = True
    ) -> list[tuple[Path, WatchFolderRule]]:
        """Discover newly arrived stable files ready for conversion."""
        ready: list[tuple[Path, WatchFolderRule]] = []
        active_keys: set[tuple[str, str]] = set()

        for rule in self.rules():
            if not rule.enabled:
                continue
            for fpath in self._iter_rule_files(rule):
                try:
                    st = fpath.stat()
                    sig = (st.st_size, st.st_mtime_ns)
                    key = (rule.id, str(fpath.resolve()))
                except OSError:
                    continue
                if st.st_size <= 0:
                    continue
                active_keys.add(key)
                if self._processed.get(key) == sig:
                    continue
                if require_stability:
                    prev = self._pending_stability.get(key)
                    if prev != sig:
                        self._pending_stability[key] = sig
                        continue
                self._pending_stability.pop(key, None)
                self._processed[key] = sig
                ready.append((fpath, rule))

        for stale in list(self._pending_stability.keys()):
            if stale not in active_keys:
                self._pending_stability.pop(stale, None)
        return ready

    def _on_tick(self) -> None:
        if self._worker is not None and self._worker.isRunning():
            return
        jobs = self.collect_ready_jobs(require_stability=True)
        if not jobs:
            return
        self._launch_jobs(jobs)

    def scan_now(self, *, require_stability: bool = False) -> int:
        """Manually trigger an immediate scan; returns number of queued files."""
        if self._worker is not None and self._worker.isRunning():
            return 0
        jobs = self.collect_ready_jobs(require_stability=require_stability)
        if jobs:
            self._launch_jobs(jobs)
        return len(jobs)

    def _launch_jobs(self, jobs: list[tuple[Path, WatchFolderRule]]) -> None:
        worker = _WatchJobWorker(jobs, self._registry, self._config, self)
        worker.item_succeeded.connect(self.file_converted.emit)
        worker.item_failed.connect(self.file_failed.emit)
        worker.finished.connect(lambda w=worker: self._on_worker_finished(w))
        self._worker = worker
        self._retired_workers.append(worker)
        self.status_changed.emit(t("tools.watch_processing", count=len(jobs)))
        worker.start()

    def _on_worker_finished(self, worker: _WatchJobWorker) -> None:
        if self._worker is worker:
            self._worker = None
        if worker in self._retired_workers:
            self._retired_workers.remove(worker)
        worker.deleteLater()
        self.status_changed.emit(t("tools.watch_watching"))
