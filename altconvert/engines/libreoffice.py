"""LibreOffice headless conversion engine + local Portable detection."""

from __future__ import annotations

import os
import shutil
import threading
from pathlib import Path

from altconvert.config import get_tools_dir
from altconvert.engines import BaseEngine, ConversionError
from altconvert.engines._proc import run_cancellable_process, safe_temp_dir

LO_DOC_INPUTS = ("docx", "doc", "odt", "rtf", "txt", "html", "htm")
LO_DOC_OUTPUTS = ("pdf", "docx", "odt", "rtf", "txt", "html")
LO_CALC_INPUTS = ("xlsx", "xls", "ods")
LO_CALC_OUTPUTS = ("pdf", "xlsx", "ods", "csv")
LO_IMPRESS_INPUTS = ("pptx", "ppt", "odp")
LO_IMPRESS_OUTPUTS = ("pdf", "pptx", "odp")


def find_soffice_executable() -> Path | None:
    """Locate soffice.exe in local tools dir, PATH, or standard Program Files."""
    tools_lo = get_tools_dir() / "libreoffice"
    if tools_lo.exists():
        for candidate in tools_lo.rglob("soffice.exe"):
            return candidate

    on_path = shutil.which("soffice") or shutil.which("soffice.exe")
    if on_path:
        return Path(on_path)

    for pf in (
        os.environ.get("ProgramFiles", r"C:\Program Files"),
        os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"),
    ):
        candidate = Path(pf) / "LibreOffice" / "program" / "soffice.exe"
        if candidate.is_file():
            return candidate
    return None


class LibreOfficeEngine(BaseEngine):
    id = "libreoffice"
    display_name = "LibreOffice"
    installable = True

    def __init__(self) -> None:
        self._exe: Path | None = None

    def is_available(self) -> bool:
        self._exe = find_soffice_executable()
        return self._exe is not None and self._exe.is_file()

    def supported_conversions(self) -> set[tuple[str, str]]:
        pairs: set[tuple[str, str]] = set()
        for s in LO_DOC_INPUTS:
            for d in LO_DOC_OUTPUTS:
                if s != d:
                    pairs.add((s, d))
        for s in LO_CALC_INPUTS:
            for d in LO_CALC_OUTPUTS:
                if s != d:
                    pairs.add((s, d))
        for s in LO_IMPRESS_INPUTS:
            for d in LO_IMPRESS_OUTPUTS:
                if s != d:
                    pairs.add((s, d))
        return pairs

    def convert(self, src: Path, dst: Path) -> None:
        self.convert_cancellable(src, dst, cancel_event=None)

    def convert_cancellable(
        self,
        src: Path,
        dst: Path,
        cancel_event: threading.Event | None = None,
    ) -> None:
        if not self.is_available() or self._exe is None:
            raise ConversionError("LibreOffice bulunamadı.")

        dst_ext = dst.suffix.lower().lstrip(".")
        with safe_temp_dir(prefix="altconvert_lo_") as tmp_path:
            profile_dir = tmp_path / "profile"
            profile_uri = profile_dir.as_uri()
            cmd = [
                str(self._exe),
                "--headless",
                "--norestore",
                "--nolockcheck",
                f"-env:UserInstallation={profile_uri}",
                "--convert-to",
                dst_ext,
                "--outdir",
                str(tmp_path),
                str(src),
            ]
            try:
                res = run_cancellable_process(
                    cmd,
                    timeout=120.0,
                    cancel_event=cancel_event,
                )
            except OSError as exc:
                raise ConversionError(f"LibreOffice başlatılamadı: {exc}") from exc

            if res.cancelled:
                raise ConversionError("LibreOffice dönüşümü iptal edildi.")
            if res.timed_out:
                raise ConversionError("LibreOffice dönüşümü zaman aşımına uğradı (120 sn).")
            if res.returncode != 0:
                err = (res.stderr or res.stdout or "").strip()
                raise ConversionError(f"LibreOffice hatası: {err or res.returncode}")

            produced = tmp_path / f"{src.stem}.{dst_ext}"
            if not produced.is_file():
                matches = list(tmp_path.glob(f"*.{dst_ext}"))
                if not matches:
                    raise ConversionError("LibreOffice çıktı dosyasını oluşturamadı.")
                produced = matches[0]
            shutil.move(str(produced), str(dst))
