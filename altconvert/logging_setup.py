"""Rotating file logging configuration for AltConvert."""

from __future__ import annotations

import logging
import os
import threading
from logging.handlers import RotatingFileHandler
from pathlib import Path

from altconvert.config import get_app_data_dir

_CONFIGURED = False
_LOG_LOCK = threading.Lock()


class _SafeRotatingFileHandler(RotatingFileHandler):
    """RotatingFileHandler that ignores Windows cross-process rollover lock errors."""

    def doRollover(self) -> None:
        try:
            super().doRollover()
        except (PermissionError, OSError):
            pass


def get_log_path() -> Path:
    """Return the path to the rotating AltConvert log file."""
    return get_app_data_dir() / "altconvert.log"


def get_logger(name: str = "altconvert") -> logging.Logger:
    """Return a configured AltConvert logger with a 1 MB rotating file handler."""
    global _CONFIGURED
    root_logger = logging.getLogger("altconvert")
    if not _CONFIGURED:
        with _LOG_LOCK:
            if not _CONFIGURED:
                root_logger.setLevel(logging.INFO)
                if (
                    os.environ.get("ALTCONVERT_DISABLE_FILE_LOG") != "1"
                    and "PYTEST_CURRENT_TEST" not in os.environ
                ):
                    try:
                        log_path = get_log_path()
                        handler = _SafeRotatingFileHandler(
                            log_path,
                            maxBytes=1_048_576,
                            backupCount=3,
                            encoding="utf-8",
                            delay=True,
                        )
                        formatter = logging.Formatter(
                            "%(asctime)s [%(levelname)s] %(name)s: %(message)s"
                        )
                        handler.setFormatter(formatter)
                        root_logger.addHandler(handler)
                    except Exception:
                        pass
                _CONFIGURED = True
    return logging.getLogger(name)
