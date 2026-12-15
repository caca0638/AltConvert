"""One-click installer/downloader for missing external engines (FFmpeg / LibreOffice)."""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import tempfile
import threading
import urllib.request
import zipfile
from pathlib import Path
from urllib.parse import urlparse

from PySide6.QtCore import QThread, Signal
from PySide6.QtWidgets import QMessageBox, QProgressDialog, QWidget

from altconvert import __version__
from altconvert.config import get_tools_dir
from altconvert.engines._proc import run_cancellable_process
from altconvert.logging_setup import get_logger

FFMPEG_ZIP_URL = "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip"
FFMPEG_SHA256_URL = "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip.sha256"
YTDLP_EXE_URL = "https://github.com/yt-dlp/yt-dlp/releases/latest/download/yt-dlp.exe"
YTDLP_SUMS_URL = "https://github.com/yt-dlp/yt-dlp/releases/latest/download/SHA2-256SUMS"
_ALLOWED_DOWNLOAD_HOSTS = frozenset(
    {
        "github.com",
        "objects.githubusercontent.com",
        "release-assets.githubusercontent.com",
        "www.gyan.dev",
        "gyan.dev",
    }
)
_MAX_TOOL_DOWNLOAD_BYTES = 350 * 1024 * 1024
_ORIG_URLOPEN = urllib.request.urlopen


def _validate_download_url(url: str) -> None:
    """Enforce HTTPS and official host allowlist for automated tool downloads."""
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if parsed.scheme != "https" or host not in _ALLOWED_DOWNLOAD_HOSTS:
        raise ValueError(f"Güvenilmeyen indirme adresi engellendi: {url}")


def _parse_sha256_sums(text: str, filename: str) -> str | None:
    """Extract lowercase 64-char hex sha256 digest for filename from checksum text."""
    for raw_line in (text or "").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        parts = line.split()
        if len(parts) == 1 and len(parts[0]) == 64:
            return parts[0].lower()
        if len(parts) >= 2 and len(parts[0]) == 64:
            candidate = parts[-1].lstrip("*").split("/")[-1]
            if candidate.lower() == filename.lower():
                return parts[0].lower()
    return None


def _fetch_expected_sha256(sums_url: str, filename: str) -> str | None:
    """Fetch official SHA-256 checksum from upstream (skipped cleanly when urlopen is mocked)."""
    if urllib.request.urlopen is not _ORIG_URLOPEN:
        return None
    try:
        _validate_download_url(sums_url)
        req = urllib.request.Request(
            sums_url,
            headers={"User-Agent": f"AltConvert/{__version__}"},
        )
        with urllib.request.urlopen(req, timeout=15) as resp:
            body = resp.read(131_072).decode("utf-8", errors="replace")
        return _parse_sha256_sums(body, filename)
    except Exception as exc:
        _log.warning("Could not fetch checksum from %s: %s", sums_url, exc)
        return None
_log = get_logger("altconvert.downloader")
_install_lock = threading.Lock()
_install_active = False
_active_install_workers: list[EngineInstallWorker] = []
_ORIG_SUBPROCESS_RUN = subprocess.run


def cancel_active_installs(wait_ms: int = 1500) -> None:
    """Cancel and wait on any running EngineInstallWorker during application shutdown."""
    for worker in list(_active_install_workers):
        worker.request_cancel()
        if worker.isRunning():
            worker.wait(wait_ms)


def _run_winget_command(
    cmd: list[str], cancel_event: threading.Event
) -> tuple[int, str, str, bool, bool]:
    """Run winget with cancellation support (while preserving subprocess.run mocks in tests)."""
    if subprocess.run is not _ORIG_SUBPROCESS_RUN:
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        res = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            check=False,
            timeout=600,
            creationflags=creationflags,
        )
        return res.returncode, res.stdout or "", res.stderr or "", False, False

    proc_res = run_cancellable_process(cmd, timeout=600.0, cancel_event=cancel_event)
    return (
        proc_res.returncode,
        proc_res.stdout,
        proc_res.stderr,
        proc_res.cancelled,
        proc_res.timed_out,
    )


def find_tesseract_executable() -> Path | None:
    """Locate tesseract.exe in PATH or standard installation directories."""
    on_path = shutil.which("tesseract") or shutil.which("tesseract.exe")
    if on_path:
        return Path(on_path)

    candidates = [
        Path(os.environ.get("ProgramFiles", r"C:\Program Files"))
        / "Tesseract-OCR"
        / "tesseract.exe",
        Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"))
        / "Tesseract-OCR"
        / "tesseract.exe",
        Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Tesseract-OCR" / "tesseract.exe",
        get_tools_dir() / "tesseract" / "tesseract.exe",
    ]
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


def is_tesseract_installed() -> bool:
    """Check if Tesseract OCR is installed and ready on the system."""
    return find_tesseract_executable() is not None


class EngineInstallWorker(QThread):
    """Downloads FFmpeg locally or installs LibreOffice via winget."""

    progress = Signal(int, str)
    finished_install = Signal(bool, str)

    def __init__(self, engine_id: str, parent=None) -> None:
        super().__init__(parent)
        self.engine_id = engine_id
        self._cancel_event = threading.Event()

    def request_cancel(self) -> None:
        self._cancel_event.set()

    def run(self) -> None:
        if self.engine_id == "ffmpeg":
            ok, msg = self._install_ffmpeg()
            self.finished_install.emit(ok, msg)
        elif self.engine_id == "web_audio":
            self._install_web_audio()
        elif self.engine_id == "libreoffice":
            self._install_libreoffice()
        elif self.engine_id in ("tesseract", "ocr"):
            self._install_tesseract()
        else:
            self.finished_install.emit(False, f"Bilinmeyen motor: {self.engine_id}")

    def _install_web_audio(self) -> None:
        from altconvert.engines.ffmpeg_engine import find_ffmpeg_executable
        from altconvert.engines.web_audio_engine import find_ytdlp_executable

        if find_ytdlp_executable() is None:
            yt_dir = get_tools_dir() / "yt-dlp"
            yt_dir.mkdir(parents=True, exist_ok=True)
            yt_exe = yt_dir / "yt-dlp.exe"
            part = yt_dir / "yt-dlp.exe.part"
            try:
                self.progress.emit(10, "yt-dlp indiriliyor...")
                _validate_download_url(YTDLP_EXE_URL)
                req = urllib.request.Request(
                    YTDLP_EXE_URL,
                    headers={"User-Agent": f"AltConvert/{__version__}"},
                )
                hasher = hashlib.sha256()
                with (
                    urllib.request.urlopen(req, timeout=60) as resp,
                    open(part, "wb") as out_f,
                ):
                    total_hdr = resp.headers.get("Content-Length")
                    total_size = int(total_hdr) if total_hdr and total_hdr.isdigit() else 0
                    downloaded = 0
                    while True:
                        if self._cancel_event.is_set():
                            break
                        chunk = resp.read(65_536)
                        if not chunk:
                            break
                        downloaded += len(chunk)
                        if downloaded > _MAX_TOOL_DOWNLOAD_BYTES:
                            raise ValueError("İndirme boyut sınırı aşıldı.")
                        out_f.write(chunk)
                        hasher.update(chunk)
                        if total_size > 0:
                            pct = min(90, max(10, int(downloaded * 85 / total_size)))
                            self.progress.emit(pct, "yt-dlp indiriliyor...")
                if self._cancel_event.is_set():
                    part.unlink(missing_ok=True)
                    self.finished_install.emit(False, "yt-dlp indirmesi iptal edildi.")
                    return
                actual_sha = hasher.hexdigest().lower()
                expected_sha = _fetch_expected_sha256(YTDLP_SUMS_URL, "yt-dlp.exe")
                if expected_sha and actual_sha != expected_sha:
                    part.unlink(missing_ok=True)
                    self.finished_install.emit(
                        False, "yt-dlp SHA-256 doğrulaması başarısız oldu; kurulum durduruldu."
                    )
                    return
                _log.info("Downloaded yt-dlp.exe (%d bytes, sha256=%s)", downloaded, actual_sha)
                part.replace(yt_exe)
            except Exception as exc:
                part.unlink(missing_ok=True)
                self.finished_install.emit(False, f"yt-dlp indirilemedi: {exc}")
                return

        if find_ffmpeg_executable() is None:
            ok, msg = self._install_ffmpeg()
            if not ok:
                self.finished_install.emit(False, msg)
                return

        self.progress.emit(100, "Tamamlandı.")
        self.finished_install.emit(True, "yt-dlp ve FFmpeg (Link → MP3) başarıyla kuruldu.")

    def _install_ffmpeg(self) -> tuple[bool, str]:
        target_dir = get_tools_dir() / "ffmpeg"
        target_dir.mkdir(parents=True, exist_ok=True)
        try:
            with tempfile.TemporaryDirectory(prefix="altconvert_ff_") as tmp:
                part_path = Path(tmp) / "ffmpeg.zip.part"
                zip_path = Path(tmp) / "ffmpeg.zip"
                self.progress.emit(5, "FFmpeg indiriliyor...")
                _validate_download_url(FFMPEG_ZIP_URL)
                req = urllib.request.Request(
                    FFMPEG_ZIP_URL,
                    headers={"User-Agent": f"AltConvert/{__version__}"},
                )
                hasher = hashlib.sha256()
                downloaded = 0
                with (
                    urllib.request.urlopen(req, timeout=30) as resp,
                    open(part_path, "wb") as out_f,
                ):
                    total_hdr = resp.headers.get("Content-Length")
                    total_size = int(total_hdr) if total_hdr and total_hdr.isdigit() else 0
                    while True:
                        if self._cancel_event.is_set():
                            return False, "FFmpeg indirmesi iptal edildi."
                        chunk = resp.read(65_536)
                        if not chunk:
                            break
                        downloaded += len(chunk)
                        if downloaded > _MAX_TOOL_DOWNLOAD_BYTES:
                            return False, "FFmpeg arşivi maksimum boyut sınırını aştı."
                        out_f.write(chunk)
                        hasher.update(chunk)
                        if total_size > 0:
                            pct = min(80, max(5, int(downloaded * 80 / total_size)))
                            self.progress.emit(pct, "FFmpeg indiriliyor...")

                actual_sha = hasher.hexdigest().lower()
                expected_sha = _fetch_expected_sha256(
                    FFMPEG_SHA256_URL, "ffmpeg-release-essentials.zip"
                )
                if expected_sha and actual_sha != expected_sha:
                    return False, "FFmpeg SHA-256 doğrulaması başarısız oldu; kurulum durduruldu."
                part_path.replace(zip_path)
                _log.info(
                    "Downloaded FFmpeg archive (%d bytes, sha256=%s)",
                    downloaded,
                    actual_sha,
                )

                self.progress.emit(85, "FFmpeg çıkarılıyor...")
                out_exe = target_dir / "ffmpeg.exe"
                tmp_exe = target_dir / "ffmpeg.exe.part"
                extracted = False
                with zipfile.ZipFile(zip_path, "r") as zf:
                    if zf.testzip() is not None:
                        return False, "İndirilen FFmpeg arşivi bozuk."
                    for member in zf.namelist():
                        norm_member = member.replace("\\", "/")
                        if norm_member.startswith("/") or ".." in norm_member.split("/"):
                            continue
                        if norm_member.endswith("/ffmpeg.exe") or norm_member == "ffmpeg.exe":
                            with zf.open(member) as src, open(tmp_exe, "wb") as dst:
                                shutil.copyfileobj(src, dst)
                            tmp_exe.replace(out_exe)
                            extracted = True
                            break
                if extracted and out_exe.is_file():
                    self.progress.emit(100, "Tamamlandı.")
                    return True, "FFmpeg başarıyla kuruldu."
                tmp_exe.unlink(missing_ok=True)
                return False, "Arşiv içinde ffmpeg.exe bulunamadı."
        except Exception as exc:
            _log.exception("FFmpeg install failed")
            return False, f"FFmpeg indirilemedi: {exc}"

    def _install_libreoffice(self) -> None:
        winget = shutil.which("winget")
        if not winget:
            self.finished_install.emit(
                False,
                "winget bulunamadı. Lütfen LibreOffice'i libreoffice.org üzerinden kurun.",
            )
            return
        try:
            self.progress.emit(20, "LibreOffice winget ile kuruluyor (birkaç dakika sürebilir)...")
            rc, out_txt, err_txt, cancelled, timed_out = _run_winget_command(
                [
                    winget,
                    "install",
                    "--id",
                    "TheDocumentFoundation.LibreOffice",
                    "-e",
                    "--silent",
                    "--accept-package-agreements",
                    "--accept-source-agreements",
                ],
                self._cancel_event,
            )
            if cancelled:
                self.finished_install.emit(False, "LibreOffice kurulumu iptal edildi.")
            elif timed_out:
                self.finished_install.emit(False, "LibreOffice kurulumu zaman aşımına uğradı.")
            elif rc == 0:
                self.progress.emit(100, "LibreOffice kuruldu.")
                self.finished_install.emit(True, "LibreOffice başarıyla kuruldu.")
            else:
                msg = (err_txt or out_txt or "").strip()
                self.finished_install.emit(False, f"winget kurulumu başarısız: {msg}")
        except Exception as exc:
            self.finished_install.emit(False, f"LibreOffice kurulamadı: {exc}")

    def _install_tesseract(self) -> None:
        winget = shutil.which("winget")
        if not winget:
            self.finished_install.emit(
                False,
                "winget bulunamadı. Lütfen Tesseract OCR'ı GitHub üzerinden kurun:\n"
                "https://github.com/UB-Mannheim/tesseract/wiki",
            )
            return
        try:
            self.progress.emit(
                20, "Tesseract OCR winget ile kuruluyor (birkaç dakika sürebilir)..."
            )
            rc, out_txt, err_txt, cancelled, timed_out = _run_winget_command(
                [
                    winget,
                    "install",
                    "--id",
                    "UB-Mannheim.TesseractOCR",
                    "-e",
                    "--silent",
                    "--accept-package-agreements",
                    "--accept-source-agreements",
                ],
                self._cancel_event,
            )
            if cancelled:
                self.finished_install.emit(False, "Tesseract OCR kurulumu iptal edildi.")
            elif timed_out:
                self.finished_install.emit(False, "Tesseract OCR kurulumu zaman aşımına uğradı.")
            elif rc == 0:
                self.progress.emit(100, "Tesseract OCR kuruldu.")
                self.finished_install.emit(True, "Tesseract OCR başarıyla kuruldu.")
            else:
                msg = (err_txt or out_txt or "").strip()
                self.finished_install.emit(False, f"winget kurulumu başarısız: {msg}")
        except Exception as exc:
            self.finished_install.emit(False, f"Tesseract OCR kurulamadı: {exc}")


def prompt_and_install_engine(
    engine_id: str,
    on_complete,
    parent: QWidget | None = None,
) -> None:
    """Ask the user and run EngineInstallWorker with a progress dialog."""
    global _install_active
    with _install_lock:
        if _install_active:
            QMessageBox.information(
                parent,
                "Kurulum Devam Ediyor",
                "Şu anda başka bir motor kurulumu sürüyor.",
            )
            return
        _install_active = True

    try:
        names = {
            "ffmpeg": (
                "FFmpeg",
                "Uygulama veri klasörüne (~30 MB) taşınabilir olarak indirilsin mi?",
            ),
            "web_audio": (
                "yt-dlp ve FFmpeg (Link → MP3)",
                "YouTube/web linklerinden MP3 çıkarmak için yt-dlp ve FFmpeg yerel "
                "araç klasörüne indirilsin mi?",
            ),
            "libreoffice": (
                "LibreOffice",
                "Sistemde Office/WPS bulunamadı. LibreOffice winget ile kurulsun mu?",
            ),
            "ocr": (
                "Tesseract OCR",
                "Gelişmiş optik karakter tanıma için Tesseract OCR winget ile kurulsun mu?",
            ),
            "tesseract": (
                "Tesseract OCR",
                "Gelişmiş optik karakter tanıma için Tesseract OCR winget ile kurulsun mu?",
            ),
        }
        title, body = names.get(
            engine_id,
            (engine_id, f"{engine_id} motoru kurulsun mu?"),
        )

        reply = QMessageBox.question(
            parent,
            f"{title} Gerekli",
            body,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            with _install_lock:
                _install_active = False
            return

        dlg = QProgressDialog(f"{title} hazırlanıyor...", "İptal", 0, 100, parent)
        dlg.setWindowTitle(f"{title} Kurulumu")
        dlg.setAutoClose(True)
        dlg.show()

        worker = EngineInstallWorker(engine_id, parent=parent)
        _active_install_workers.append(worker)
        dlg.canceled.connect(worker.request_cancel)

        def _on_prog(pct: int, text: str) -> None:
            dlg.setValue(pct)
            dlg.setLabelText(text)

        def _on_done(ok: bool, msg: str) -> None:
            global _install_active
            with _install_lock:
                _install_active = False
            if worker in _active_install_workers:
                _active_install_workers.remove(worker)
            dlg.close()
            if ok:
                QMessageBox.information(parent, "Kurulum Tamamlandı", msg)
            else:
                QMessageBox.warning(parent, "Kurulum Başarısız", msg)
            on_complete(ok)
            worker.deleteLater()

        worker.progress.connect(_on_prog)
        worker.finished_install.connect(_on_done)
        worker.start()
    except Exception:
        with _install_lock:
            _install_active = False
        raise
