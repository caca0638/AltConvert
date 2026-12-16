"""Engine base interface and automatic engine registry."""

from __future__ import annotations

import threading
from abc import ABC, abstractmethod
from pathlib import Path


class ConversionError(RuntimeError):
    """Raised when a file conversion fails."""


class BaseEngine(ABC):
    """Common interface for all file conversion engines."""

    id: str = ""
    display_name: str = ""
    installable: bool = False

    @abstractmethod
    def is_available(self) -> bool:
        """Return True if this engine is ready to run on the current system."""

    @abstractmethod
    def supported_conversions(self) -> set[tuple[str, str]]:
        """Return set of (src_ext, dst_ext) pairs (lowercase, no leading dot)."""

    @abstractmethod
    def convert(self, src: Path, dst: Path) -> None:
        """Convert src file to dst path. Raise ConversionError on failure."""

    def convert_cancellable(
        self,
        src: Path,
        dst: Path,
        cancel_event: threading.Event | None = None,
    ) -> None:
        """Optional cancellable hook; defaults to blocking convert()."""
        self.convert(src, dst)


class EngineRegistry:
    """Discovers available engines and resolves the best engine per conversion."""

    DOC_ENGINE_ORDER = ("office_com", "wps_com", "libreoffice")

    def __init__(self, engines: list[BaseEngine] | None = None) -> None:
        self._engines: dict[str, BaseEngine] = {}
        self._availability: dict[str, bool] = {}
        if engines:
            for eng in engines:
                self.register(eng)

    def register(self, engine: BaseEngine) -> None:
        self._engines[engine.id] = engine
        try:
            self._availability[engine.id] = bool(engine.is_available())
        except Exception:
            self._availability[engine.id] = False

    def refresh_engine(self, engine_id: str) -> bool:
        """Re-check availability of a single registered engine without probing others."""
        eng = self._engines.get(engine_id)
        if eng is None:
            return False
        try:
            reset_fn = getattr(eng, "reset_availability_cache", None)
            if callable(reset_fn):
                reset_fn()
            avail = bool(eng.is_available())
        except Exception:
            avail = False
        self._availability[engine_id] = avail
        return avail

    def refresh(self) -> None:
        """Re-check availability of all registered engines."""
        for eng_id in list(self._engines.keys()):
            self.refresh_engine(eng_id)

    def is_available(self, engine_id: str) -> bool:
        return self._availability.get(engine_id, False)

    def get_engine(self, engine_id: str) -> BaseEngine | None:
        return self._engines.get(engine_id)

    def all_engines(self) -> list[BaseEngine]:
        return list(self._engines.values())

    def resolve_engine(
        self,
        src_ext: str,
        dst_ext: str,
        candidate_ids: tuple[str, ...],
        preferred_doc_engine: str = "auto",
    ) -> BaseEngine | None:
        """Pick the highest-priority available engine from candidate_ids."""
        pair = (src_ext.lower().lstrip("."), dst_ext.lower().lstrip("."))
        ordered = list(candidate_ids)

        if preferred_doc_engine != "auto" and preferred_doc_engine in ordered:
            ordered.remove(preferred_doc_engine)
            ordered.insert(0, preferred_doc_engine)

        for eng_id in ordered:
            if not self._availability.get(eng_id, False):
                continue
            eng = self._engines.get(eng_id)
            if eng is not None and pair in eng.supported_conversions():
                return eng
        return None

    def missing_installable_engine(self, candidate_ids: tuple[str, ...]) -> str | None:
        """Return the first installable engine ID among candidates if none are available."""
        for eng_id in candidate_ids:
            eng = self._engines.get(eng_id)
            if eng is not None and eng.installable:
                return eng_id
        return None
