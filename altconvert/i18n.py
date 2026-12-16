"""Lightweight zero-dependency i18n loader supporting Turkish, English, and Spanish."""

from __future__ import annotations

import ctypes
import json
import locale
import logging
import os
import sys
from pathlib import Path
from typing import Any

_log = logging.getLogger("altconvert.i18n")

SUPPORTED_LANGUAGES: tuple[str, ...] = ("tr", "en", "es")
VALID_LANGUAGE_SETTINGS: tuple[str, ...] = ("auto", "tr", "en", "es")

_CATALOGS: dict[str, dict[str, str]] = {}
_CURRENT_LANG: str = "tr"


def _locales_dir() -> Path:
    base = getattr(sys, "_MEIPASS", None)
    if base:
        candidate = Path(base) / "altconvert" / "locales"
        if candidate.is_dir():
            return candidate
    return Path(__file__).resolve().parent / "locales"


def load_catalog(lang: str) -> dict[str, str]:
    """Load and cache JSON translation catalog for a supported language code."""
    code = lang if lang in SUPPORTED_LANGUAGES else "en"
    if code in _CATALOGS:
        return _CATALOGS[code]
    path = _locales_dir() / f"{code}.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        catalog = {str(k): str(v) for k, v in data.items()} if isinstance(data, dict) else {}
    except Exception:
        catalog = {}
    _CATALOGS[code] = catalog
    return catalog


def detect_system_language() -> str:
    """Detect Windows/OS UI language and map it to 'tr', 'es', or 'en'."""
    try:
        kernel32 = getattr(ctypes, "windll", None)
        if kernel32 is not None:
            lcid = int(kernel32.kernel32.GetUserDefaultUILanguage())
            primary = lcid & 0x3FF
            if primary == 0x1F:  # LANG_TURKISH
                return "tr"
            if primary == 0x0A:  # LANG_SPANISH
                return "es"
            if primary == 0x09:  # LANG_ENGLISH
                return "en"
    except Exception:
        pass

    loc = (locale.getlocale()[0] or os.environ.get("LANG") or "").lower()
    if loc.startswith("tr"):
        return "tr"
    if loc.startswith("es"):
        return "es"
    return "en"


def resolve_language(setting: str | None) -> str:
    """Resolve 'auto'/'tr'/'en'/'es' setting into an active language code."""
    code = (setting or "auto").strip().lower()
    if code in SUPPORTED_LANGUAGES:
        return code
    return detect_system_language()


def set_language(setting: str | None) -> str:
    """Set the active application UI language and return the resolved code."""
    global _CURRENT_LANG
    _CURRENT_LANG = resolve_language(setting)
    load_catalog(_CURRENT_LANG)
    return _CURRENT_LANG


def get_language() -> str:
    """Return currently active UI language code ('tr', 'en', or 'es')."""
    return _CURRENT_LANG


def t(key: str, /, default: str | None = None, **kwargs: Any) -> str:
    """Translate a key using the active catalog with English fallback."""
    cat = load_catalog(_CURRENT_LANG)
    text = cat.get(key)
    if text is None:
        text = load_catalog("en").get(key)
    if text is None:
        text = default if default is not None else key
    if kwargs:
        try:
            return text.format(**kwargs)
        except Exception as exc:
            _log.debug("Format error for i18n key %r: %s", key, exc)
            return text
    return text
