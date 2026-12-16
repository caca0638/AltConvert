"""Crash reporting, anonymized diagnostics, and optional GitHub update checks."""

from __future__ import annotations

import json
import os
import platform
import re
import sys
import threading
import traceback
import urllib.error
import urllib.request
from typing import TYPE_CHECKING, Any

from altconvert import __app_name__, __releases_api_url__, __repo_url__, __version__
from altconvert.logging_setup import get_log_path, get_logger

if TYPE_CHECKING:
    from altconvert.config import AppConfig
    from altconvert.engines import EngineRegistry

_log = get_logger("altconvert.crash")

_USER_PATH_RE = re.compile(r"([A-Za-z]:\\Users\\)([^\\/\"'\r\n]+)", re.IGNORECASE)
_POSIX_HOME_RE = re.compile(r"(/(?:home|Users)/)([^/\"'\r\n]+)")


def anonymize_text(text: str) -> str:
    """Mask local Windows/POSIX usernames in paths before sharing diagnostics."""
    if not text:
        return ""
    out = _USER_PATH_RE.sub(r"\1<USER>", text)
    out = _POSIX_HOME_RE.sub(r"\1<USER>", out)
    username = (os.environ.get("USERNAME") or os.environ.get("USER") or "").strip()
    if username:
        user_pat = re.compile(
            r"([\\/])" + re.escape(username) + r"(?=[\\/]|$)",
            re.IGNORECASE,
        )
        out = user_pat.sub(r"\1<USER>", out)
    return out


def format_crash_report(
    exc_type: type[BaseException],
    exc_value: BaseException,
    exc_tb: Any,
) -> str:
    """Format an anonymized multi-line crash report suitable for bug reports."""
    tb_text = "".join(traceback.format_exception(exc_type, exc_value, exc_tb))
    mode_tag = "frozen" if getattr(sys, "frozen", False) else "source"
    header = (
        f"{__app_name__} v{__version__}\n"
        f"OS: {platform.platform()}\n"
        f"Python: {platform.python_version()} ({mode_tag})\n"
        f"---\n"
    )
    return anonymize_text(header + tb_text)


def collect_diagnostics(
    config: AppConfig | None = None,
    registry: EngineRegistry | None = None,
) -> dict[str, Any]:
    """Collect anonymized system, engine, and non-sensitive config diagnostics."""
    engines_info: dict[str, dict[str, Any]] = {}
    if registry is not None:
        for eng in registry.all_engines():
            engines_info[eng.id] = {
                "display_name": eng.display_name,
                "available": bool(registry.is_available(eng.id)),
            }

    cfg_summary: dict[str, Any] = {}
    if config is not None:
        cfg_summary = {
            "theme": config.theme,
            "ui_language": getattr(config, "ui_language", "auto"),
            "output_mode": config.output_mode,
            "image_quality": config.image_quality,
            "audio_bitrate": getattr(config, "audio_bitrate", "192k"),
            "video_quality_preset": getattr(config, "video_quality_preset", "balanced"),
            "pdf_compress_dpi": getattr(config, "pdf_compress_dpi", 150),
            "preferred_doc_engine": config.preferred_doc_engine,
            "ocr_provider": config.ocr_provider,
            "ocr_language": config.ocr_language,
            "alt_hold_ms": config.alt_hold_ms,
            "radial_slices_count": config.radial_slices_count,
        }

    return {
        "app": __app_name__,
        "version": __version__,
        "os": platform.platform(),
        "machine": platform.machine(),
        "python": platform.python_version(),
        "frozen": bool(getattr(sys, "frozen", False)),
        "log_file": anonymize_text(str(get_log_path())),
        "engines": engines_info,
        "config": cfg_summary,
    }


def format_diagnostics_text(
    config: AppConfig | None = None,
    registry: EngineRegistry | None = None,
) -> str:
    """Render diagnostics as human-readable anonymized text."""
    data = collect_diagnostics(config, registry)
    lines = [
        f"{data['app']} v{data['version']}",
        f"OS: {data['os']} ({data['machine']})",
        f"Python: {data['python']} ({'frozen' if data['frozen'] else 'source'})",
        f"Log: {data['log_file']}",
    ]
    if data["engines"]:
        lines.append("\nEngines:")
        for eng_id, info in data["engines"].items():
            status = "OK" if info["available"] else "MISSING"
            lines.append(f"  - {eng_id:12s} ({info['display_name']}): {status}")
    if data["config"]:
        lines.append("\nSettings:")
        for key, val in data["config"].items():
            lines.append(f"  - {key}: {val}")
    return anonymize_text("\n".join(lines))


def parse_semver(version_str: str) -> tuple[int, ...]:
    """Parse version strings like 'v1.5.0' or '1.5.2-rc1' into comparable integer tuples."""
    cleaned = (version_str or "").strip().lstrip("vV")
    cleaned = cleaned.split("-", 1)[0].split("+", 1)[0]
    parts: list[int] = []
    for tok in cleaned.split("."):
        digits = "".join(ch for ch in tok if ch.isdigit())
        parts.append(int(digits) if digits else 0)
    while len(parts) < 3:
        parts.append(0)
    return tuple(parts[:4])


def check_for_updates(
    timeout: float = 8.0,
    api_url: str = __releases_api_url__,
) -> dict[str, Any]:
    """Query GitHub Releases API for the latest version (explicit user action only)."""
    if not api_url.startswith("https://api.github.com/"):
        return {
            "ok": False,
            "error": "Invalid update endpoint",
            "current": __version__,
        }
    req = urllib.request.Request(
        api_url,
        headers={
            "User-Agent": f"{__app_name__}/{__version__}",
            "Accept": "application/vnd.github+json",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            payload = json.loads(resp.read(262_144).decode("utf-8", errors="replace"))
        latest_tag = str(payload.get("tag_name") or "").strip()
        html_url = str(payload.get("html_url") or __repo_url__).strip()
        if not latest_tag:
            return {
                "ok": False,
                "error": "No release tag published yet.",
                "current": __version__,
                "url": __repo_url__,
            }
        has_update = parse_semver(latest_tag) > parse_semver(__version__)
        return {
            "ok": True,
            "current": __version__,
            "latest": latest_tag.lstrip("vV"),
            "has_update": has_update,
            "url": html_url,
        }
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return {
                "ok": True,
                "current": __version__,
                "latest": __version__,
                "has_update": False,
                "url": __repo_url__,
                "note": "no_releases",
            }
        return {"ok": False, "error": f"HTTP {exc.code}", "current": __version__}
    except Exception as exc:
        return {"ok": False, "error": str(exc), "current": __version__}


def _show_crash_dialog(report: str) -> None:
    """Display a non-fatal crash report dialog if a Qt GUI app is running."""
    if os.environ.get("PYTEST_CURRENT_TEST") or os.environ.get("QT_QPA_PLATFORM") == "offscreen":
        return
    try:
        from PySide6.QtWidgets import QApplication, QMessageBox

        app = QApplication.instance()
        if not isinstance(app, QApplication):
            return
        box = QMessageBox()
        box.setIcon(QMessageBox.Icon.Critical)
        box.setWindowTitle(f"{__app_name__} — Unexpected Error")
        box.setText(
            f"{__app_name__} encountered an unexpected error. "
            "Details have been saved to the local log file."
        )
        box.setDetailedText(report)
        copy_btn = box.addButton("Copy Report", QMessageBox.ButtonRole.ActionRole)
        box.addButton(QMessageBox.StandardButton.Close)
        box.exec()
        if box.clickedButton() is copy_btn:
            cb = QApplication.clipboard()
            if cb is not None:
                cb.setText(report)
    except Exception:
        pass


def install_crash_hooks() -> None:
    """Install global sys.excepthook and threading.excepthook handlers."""

    def _sys_hook(exc_type, exc_value, exc_tb) -> None:
        if issubclass(exc_type, KeyboardInterrupt):
            sys.__excepthook__(exc_type, exc_value, exc_tb)
            return
        _log.critical("Unhandled exception", exc_info=(exc_type, exc_value, exc_tb))
        report = format_crash_report(exc_type, exc_value, exc_tb)
        _show_crash_dialog(report)
        sys.__excepthook__(exc_type, exc_value, exc_tb)

    def _thread_hook(args: threading.ExceptHookArgs) -> None:
        if args.exc_type is not None and issubclass(args.exc_type, SystemExit):
            return
        exc_info_arg = (
            (args.exc_type, args.exc_value, args.exc_traceback)
            if args.exc_type is not None and args.exc_value is not None
            else None
        )
        _log.critical(
            "Unhandled thread exception in %s",
            getattr(args.thread, "name", "thread"),
            exc_info=exc_info_arg,
        )

    sys.excepthook = _sys_hook
    threading.excepthook = _thread_hook
