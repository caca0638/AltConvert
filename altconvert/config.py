"""Application configuration and persistent settings."""

from __future__ import annotations

import json
import os
import re
import tempfile
import threading
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from altconvert.engines.ocr_providers import (
    DEFAULT_OLLAMA_TEXT_MODEL,
    DEFAULT_OLLAMA_URL,
    DEFAULT_OLLAMA_VISION_MODEL,
    VALID_OCR_PROVIDERS,
    normalize_ollama_url,
)

VALID_PREPROCESS_MODES: set[str] = {
    "auto",
    "screenshot",
    "document",
    "handwriting_classic",
    "handwriting_vlm",
    "none",
}

APP_NAME = "AltConvert"


def parse_bool(val: object, default: bool = False) -> bool:
    """Safely parse JSON/config booleans without turning string 'false'/'0' into True."""
    if isinstance(val, bool):
        return val
    if val is None:
        return default
    if isinstance(val, (int, float)):
        return val != 0
    if isinstance(val, str):
        low = val.strip().lower()
        if low in {"true", "1", "yes", "on", "evet"}:
            return True
        if low in {"false", "0", "no", "off", "hayir", "hayır", ""}:
            return False
        return default
    return default
VALID_THEMES = {"dark", "light"}
VALID_OUTPUT_MODES = {"same", "subfolder", "custom"}
VALID_RADIAL_PACKS = {"default", "photo", "office", "media"}
VALID_SCREEN_OCR_HOTKEYS = {"Alt+Shift+T", "Ctrl+Shift+T", "Ctrl+Alt+O", "none"}
MAX_HISTORY_ENTRIES = 50
_SAFE_OCR_LANG_RE = re.compile(r"^[A-Za-z0-9_+-]{1,32}$")
_HISTORY_LOCK = threading.RLock()


def get_app_data_dir() -> Path:
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    path = Path(base) / APP_NAME
    path.mkdir(parents=True, exist_ok=True)
    return path


def get_tools_dir() -> Path:
    path = get_app_data_dir() / "tools"
    path.mkdir(parents=True, exist_ok=True)
    return path


def get_settings_path() -> Path:
    return get_app_data_dir() / "settings.json"


def get_history_path() -> Path:
    return get_app_data_dir() / "history.json"


VALID_DOC_ENGINES = {"auto", "office_com", "wps_com", "libreoffice"}


DEFAULT_PINNED_TARGETS = ["pdf", "webp", "png", "mp3"]
RADIAL_PRESET_PACKS: dict[str, list[str]] = {
    "default": ["pdf", "webp", "png", "mp3"],
    "photo": ["webp", "png", "jpg", "ico", "pdf"],
    "office": ["pdf", "docx", "xlsx", "txt"],
    "media": ["mp3", "mp4", "gif", "wav"],
}
DEFAULT_SUBFOLDER_NAME = "AltConvert_Cikti"


_WIN_FORBIDDEN_SUBFOLDER_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def _sanitize_subfolder_name(raw: object) -> str:
    text = _WIN_FORBIDDEN_SUBFOLDER_RE.sub("", str(raw or "")).strip().strip(".")
    return text or DEFAULT_SUBFOLDER_NAME


def _atomic_write_text(path: Path, text: str) -> None:
    """Write UTF-8 text via sibling temp file + atomic os.replace."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
            fh.flush()
        os.replace(tmp_path, path)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise


def _parse_pinned_targets(raw: object) -> list[str]:
    if isinstance(raw, str):
        items = [x.strip().lower().lstrip(".") for x in raw.split(",")]
    elif isinstance(raw, list):
        items = [str(x).strip().lower().lstrip(".") for x in raw]
    else:
        return list(DEFAULT_PINNED_TARGETS)
    cleaned: list[str] = []
    for item in items:
        if item and item not in cleaned:
            cleaned.append(item)
    return cleaned


VALID_AUDIO_BITRATES = {"128k", "192k", "256k", "320k"}
VALID_VIDEO_PRESETS = {"small", "balanced", "high"}
VALID_PDF_COMPRESS_DPIS = {96, 150, 220}
VALID_UI_LANGUAGES = {"auto", "tr", "en", "es"}


@dataclass
class AppConfig:
    alt_hold_ms: int = 300
    preferred_doc_engine: str = "auto"  # "auto" | "office_com" | "wps_com" | "libreoffice"
    start_with_windows: bool = False
    include_right_alt: bool = False
    pinned_targets: list[str] = field(default_factory=lambda: list(DEFAULT_PINNED_TARGETS))
    image_quality: int = 92
    audio_bitrate: str = "192k"  # "128k" | "192k" | "256k" | "320k"
    video_quality_preset: str = "balanced"  # "small" | "balanced" | "high"
    pdf_compress_dpi: int = 150  # 96 | 150 | 220
    output_to_subfolder: bool = False
    subfolder_name: str = DEFAULT_SUBFOLDER_NAME
    output_mode: str = "same"  # "same" | "subfolder" | "custom"
    custom_output_dir: str = ""
    trash_original_after_convert: bool = False
    theme: str = "dark"  # "dark" | "light"
    ui_language: str = "auto"  # "auto" | "tr" | "en" | "es"
    first_run_completed: bool = False
    minimize_to_tray_on_close: bool = True
    context_menu_enabled: bool = False
    radial_slices_count: int = 8
    radial_preset_pack: str = "default"
    ocr_language: str = "auto"
    ocr_enhance_contrast: bool = False
    ocr_provider: str = "auto"  # "auto" | "ollama_vision" | "winrt"
    ocr_preprocess_mode: str = "auto"
    ollama_base_url: str = DEFAULT_OLLAMA_URL
    ollama_vision_model: str = DEFAULT_OLLAMA_VISION_MODEL
    ollama_text_model: str = DEFAULT_OLLAMA_TEXT_MODEL
    screen_ocr_hotkey: str = "Alt+Shift+T"
    pipelines: list[dict[str, Any]] = field(default_factory=list)
    watch_folders: list[dict[str, Any]] = field(default_factory=list)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> AppConfig:
        """Build a validated AppConfig from a JSON dictionary."""
        if not isinstance(data, dict):
            return cls()
        try:
            hold_ms = int(data.get("alt_hold_ms", 300))
        except (TypeError, ValueError):
            hold_ms = 300
        hold_ms = max(150, min(1500, hold_ms))

        try:
            quality = int(data.get("image_quality", 92))
        except (TypeError, ValueError):
            quality = 92
        quality = max(60, min(100, quality))

        raw_bitrate = str(data.get("audio_bitrate", "192k") or "192k").strip().lower()
        if raw_bitrate not in VALID_AUDIO_BITRATES:
            raw_bitrate = "192k"

        raw_vpreset = str(
            data.get("video_quality_preset", "balanced") or "balanced"
        ).strip().lower()
        if raw_vpreset not in VALID_VIDEO_PRESETS:
            raw_vpreset = "balanced"

        try:
            raw_pdf_dpi = int(data.get("pdf_compress_dpi", 150))
        except (TypeError, ValueError):
            raw_pdf_dpi = 150
        if raw_pdf_dpi not in VALID_PDF_COMPRESS_DPIS:
            raw_pdf_dpi = 150

        pref = str(data.get("preferred_doc_engine", "auto"))
        if pref not in VALID_DOC_ENGINES:
            pref = "auto"

        theme = str(data.get("theme", "dark")).lower()
        if theme not in VALID_THEMES:
            theme = "dark"

        ui_lang = str(data.get("ui_language", "auto") or "auto").strip().lower()
        if ui_lang not in VALID_UI_LANGUAGES:
            ui_lang = "auto"

        raw_output_to_sub = parse_bool(data.get("output_to_subfolder"), False)
        raw_mode = str(data.get("output_mode", "")).lower()
        if raw_mode in VALID_OUTPUT_MODES:
            output_mode = raw_mode
        elif raw_output_to_sub:
            output_mode = "subfolder"
        else:
            output_mode = "same"

        pinned = (
            _parse_pinned_targets(data["pinned_targets"])
            if "pinned_targets" in data
            else list(DEFAULT_PINNED_TARGETS)
        )

        try:
            slices_count = int(data.get("radial_slices_count", 8))
        except (TypeError, ValueError):
            slices_count = 8
        slices_count = max(4, min(12, slices_count))

        pack = str(data.get("radial_preset_pack", "default")).lower()
        if pack not in VALID_RADIAL_PACKS:
            pack = "default"

        raw_ocr_lang = str(data.get("ocr_language", "auto") or "auto").strip()
        ocr_lang = (
            raw_ocr_lang
            if raw_ocr_lang and _SAFE_OCR_LANG_RE.fullmatch(raw_ocr_lang)
            else "auto"
        )
        raw_ocr_provider = str(data.get("ocr_provider", "auto") or "auto").strip().lower()
        if raw_ocr_provider not in VALID_OCR_PROVIDERS:
            raw_ocr_provider = "auto"
        raw_ocr_pre = str(
            data.get("ocr_preprocess_mode", "auto") or "auto"
        ).strip().lower()
        if raw_ocr_pre not in VALID_PREPROCESS_MODES:
            raw_ocr_pre = "auto"
        raw_ollama_url = normalize_ollama_url(
            str(data.get("ollama_base_url", DEFAULT_OLLAMA_URL))
        )
        raw_vision_model = (
            str(data.get("ollama_vision_model", DEFAULT_OLLAMA_VISION_MODEL) or "").strip()
            or DEFAULT_OLLAMA_VISION_MODEL
        )
        raw_text_model = (
            str(data.get("ollama_text_model", DEFAULT_OLLAMA_TEXT_MODEL) or "").strip()
            or DEFAULT_OLLAMA_TEXT_MODEL
        )
        raw_ocr_hotkey = str(data.get("screen_ocr_hotkey", "Alt+Shift+T") or "Alt+Shift+T")
        if raw_ocr_hotkey not in VALID_SCREEN_OCR_HOTKEYS:
            raw_ocr_hotkey = "Alt+Shift+T"

        raw_pipelines = data.get("pipelines", [])
        clean_pipelines = (
            [dict(p) for p in raw_pipelines if isinstance(p, dict)]
            if isinstance(raw_pipelines, list)
            else []
        )
        raw_watches = data.get("watch_folders", [])
        clean_watches = (
            [dict(w) for w in raw_watches if isinstance(w, dict)]
            if isinstance(raw_watches, list)
            else []
        )

        return cls(
            alt_hold_ms=hold_ms,
            preferred_doc_engine=pref,
            start_with_windows=parse_bool(data.get("start_with_windows"), False),
            include_right_alt=parse_bool(data.get("include_right_alt"), False),
            pinned_targets=pinned,
            image_quality=quality,
            audio_bitrate=raw_bitrate,
            video_quality_preset=raw_vpreset,
            pdf_compress_dpi=raw_pdf_dpi,
            output_to_subfolder=output_mode == "subfolder",
            subfolder_name=_sanitize_subfolder_name(
                data.get("subfolder_name", DEFAULT_SUBFOLDER_NAME)
            ),
            output_mode=output_mode,
            custom_output_dir=str(data.get("custom_output_dir", "") or "").strip(),
            trash_original_after_convert=parse_bool(
                data.get("trash_original_after_convert"), False
            ),
            theme=theme,
            ui_language=ui_lang,
            first_run_completed=parse_bool(data.get("first_run_completed"), False),
            minimize_to_tray_on_close=parse_bool(data.get("minimize_to_tray_on_close"), True),
            context_menu_enabled=parse_bool(data.get("context_menu_enabled"), False),
            radial_slices_count=slices_count,
            radial_preset_pack=pack,
            ocr_language=ocr_lang,
            ocr_enhance_contrast=parse_bool(data.get("ocr_enhance_contrast"), False),
            ocr_provider=raw_ocr_provider,
            ocr_preprocess_mode=raw_ocr_pre,
            ollama_base_url=raw_ollama_url,
            ollama_vision_model=raw_vision_model,
            ollama_text_model=raw_text_model,
            screen_ocr_hotkey=raw_ocr_hotkey,
            pipelines=clean_pipelines,
            watch_folders=clean_watches,
        )

    @classmethod
    def load(cls) -> AppConfig:
        path = get_settings_path()
        if not path.exists():
            return cls()
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return cls.from_dict(data)
        except (OSError, json.JSONDecodeError, TypeError, ValueError):
            return cls()

    def save(self) -> None:
        self.output_to_subfolder = self.output_mode == "subfolder"
        path = get_settings_path()
        _atomic_write_text(
            path,
            json.dumps(asdict(self), indent=2, ensure_ascii=False),
        )

    def export_to(self, target_path: Path) -> None:
        """Export current settings atomically to an external JSON file."""
        self.output_to_subfolder = self.output_mode == "subfolder"
        _atomic_write_text(
            Path(target_path),
            json.dumps(asdict(self), indent=2, ensure_ascii=False),
        )

    @classmethod
    def import_from(cls, source_path: Path) -> AppConfig:
        """Load and validate settings from an external JSON backup file."""
        raw = json.loads(Path(source_path).read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise ValueError("Invalid settings JSON structure")
        return cls.from_dict(raw)


@dataclass(frozen=True)
class HistoryEntry:
    """Single conversion history record."""

    timestamp: str
    src: str
    dst: str
    ok: bool
    message: str = ""
    src_size: int = 0
    dst_size: int = 0


class HistoryStore:
    """Persistent store for recent conversion records (thread-safe)."""

    @classmethod
    def load(cls, path: Path | None = None) -> list[HistoryEntry]:
        with _HISTORY_LOCK:
            target = path or get_history_path()
            if not target.exists():
                return []
            try:
                raw = json.loads(target.read_text(encoding="utf-8"))
                if not isinstance(raw, list):
                    return []
                entries: list[HistoryEntry] = []
                for item in raw[:MAX_HISTORY_ENTRIES]:
                    if not isinstance(item, dict):
                        continue
                    entries.append(
                        HistoryEntry(
                            timestamp=str(item.get("timestamp", "")),
                            src=str(item.get("src", "")),
                            dst=str(item.get("dst", "")),
                            ok=bool(item.get("ok", False)),
                            message=str(item.get("message", "")),
                            src_size=int(item.get("src_size", 0) or 0),
                            dst_size=int(item.get("dst_size", 0) or 0),
                        )
                    )
                return entries
            except (OSError, json.JSONDecodeError, TypeError, ValueError):
                return []

    @classmethod
    def append(
        cls,
        src: Path | str,
        dst: Path | None,
        ok: bool,
        message: str = "",
        path: Path | None = None,
        src_size: int | None = None,
    ) -> HistoryEntry:
        with _HISTORY_LOCK:
            resolved_src_size = (
                max(0, int(src_size))
                if src_size is not None
                else (src.stat().st_size if isinstance(src, Path) and src.is_file() else 0)
            )
            dst_size = dst.stat().st_size if dst is not None and dst.is_file() else 0
            entry = HistoryEntry(
                timestamp=datetime.now().strftime("%H:%M:%S"),
                src=str(src),
                dst=str(dst) if dst is not None else "",
                ok=ok,
                message=message,
                src_size=resolved_src_size,
                dst_size=dst_size,
            )
            entries = cls.load(path=path)
            entries.insert(0, entry)
            cls.save_all(entries[:MAX_HISTORY_ENTRIES], path=path)
            return entry

    @classmethod
    def append_many(
        cls,
        records: list[tuple[Path | str, Path | None, bool, str, int | None]],
        path: Path | None = None,
    ) -> list[HistoryEntry]:
        """Append multiple history records in one atomic read-modify-write."""
        if not records:
            return []
        with _HISTORY_LOCK:
            now = datetime.now().strftime("%H:%M:%S")
            created: list[HistoryEntry] = []
            for src, dst, ok, message, src_size in records:
                resolved_src_size = (
                    max(0, int(src_size))
                    if src_size is not None
                    else (src.stat().st_size if isinstance(src, Path) and src.is_file() else 0)
                )
                dst_size = dst.stat().st_size if dst is not None and dst.is_file() else 0
                created.append(
                    HistoryEntry(
                        timestamp=now,
                        src=str(src),
                        dst=str(dst) if dst is not None else "",
                        ok=ok,
                        message=message,
                        src_size=resolved_src_size,
                        dst_size=dst_size,
                    )
                )
            entries = list(reversed(created)) + cls.load(path=path)
            cls.save_all(entries[:MAX_HISTORY_ENTRIES], path=path)
            return created

    @classmethod
    def clear(cls, path: Path | None = None) -> None:
        with _HISTORY_LOCK:
            cls.save_all([], path=path)

    @classmethod
    def save_all(cls, entries: list[HistoryEntry], path: Path | None = None) -> None:
        with _HISTORY_LOCK:
            target = path or get_history_path()
            payload = [asdict(e) for e in entries[:MAX_HISTORY_ENTRIES]]
            _atomic_write_text(target, json.dumps(payload, indent=2, ensure_ascii=False))
