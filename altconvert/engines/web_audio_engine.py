"""Web URL and .url Internet Shortcut to MP3 audio extraction engine (yt-dlp + FFmpeg)."""

from __future__ import annotations

import shutil
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlparse

from altconvert import __version__
from altconvert.config import get_tools_dir
from altconvert.engines import BaseEngine, ConversionError
from altconvert.engines._proc import run_cancellable_process, safe_temp_dir
from altconvert.engines.ffmpeg_engine import find_ffmpeg_executable
from altconvert.engines.web_pdf_engine import (
    extract_url_from_shortcut,
    normalize_web_url,
    suggest_filename_for_url,
)


def find_ytdlp_executable() -> Path | None:
    """Locate yt-dlp.exe in AltConvert local tools dir or system PATH."""
    tools_yt = get_tools_dir() / "yt-dlp"
    if tools_yt.exists():
        for candidate in tools_yt.rglob("yt-dlp.exe"):
            return candidate

    on_path = shutil.which("yt-dlp") or shutil.which("yt-dlp.exe")
    if on_path:
        return Path(on_path)
    return None


def suggest_mp3_filename_for_url(url: str) -> str:
    """Build a safe readable .mp3 filename from a web URL."""
    return suggest_filename_for_url(url, ext="mp3")


def _is_direct_mp3_url(url: str) -> bool:
    """Return True if URL path directly points to an .mp3 audio file."""
    return urlparse(url).path.lower().endswith(".mp3")


class WebAudioEngine(BaseEngine):
    """Converts web video/audio URLs and .url shortcuts into MP3 via yt-dlp + FFmpeg."""

    id = "web_audio"
    display_name = "Web / URL (yt-dlp MP3)"
    installable = True

    def is_available(self) -> bool:
        return find_ytdlp_executable() is not None and find_ffmpeg_executable() is not None

    def supported_conversions(self) -> set[tuple[str, str]]:
        return {("url", "mp3")}

    def convert(self, src: Path, dst: Path) -> None:
        self.convert_cancellable(src, dst, cancel_event=None)

    def convert_cancellable(
        self,
        src: Path,
        dst: Path,
        cancel_event: threading.Event | None = None,
        audio_bitrate: str = "192k",
    ) -> None:
        if not src.is_file():
            raise ConversionError(f"Kaynak dosya bulunamadı: {src}")
        ext = src.suffix.lower().lstrip(".")
        if ext != "url":
            raise ConversionError(f"Desteklenmeyen web ses kaynağı: {src.name}")
        target_url = extract_url_from_shortcut(src)
        self.convert_url_to_mp3(
            target_url, dst, cancel_event=cancel_event, audio_bitrate=audio_bitrate
        )

    def convert_url_to_mp3(
        self,
        url: str,
        dst: Path,
        *,
        cancel_event: threading.Event | None = None,
        timeout: float = 300.0,
        audio_bitrate: str = "192k",
    ) -> None:
        """Download and transcode audio from a web URL into an MP3 file."""
        if cancel_event is not None and cancel_event.is_set():
            raise ConversionError("Web MP3 işlemi iptal edildi.")

        clean_url = normalize_web_url(url)
        ytdlp = find_ytdlp_executable()
        ffmpeg = find_ffmpeg_executable()

        if ytdlp is None or ffmpeg is None:
            if _is_direct_mp3_url(clean_url):
                self._download_direct_mp3(
                    clean_url, dst, cancel_event=cancel_event, timeout=timeout
                )
                return
            missing = []
            if ytdlp is None:
                missing.append("yt-dlp")
            if ffmpeg is None:
                missing.append("FFmpeg")
            raise ConversionError(
                f"Linkten MP3 çekmek için {' ve '.join(missing)} gereklidir. "
                "Motorlar sekmesinden tek tıkla kurabilirsiniz."
            )

        dst.parent.mkdir(parents=True, exist_ok=True)

        with safe_temp_dir(prefix="altconvert_webmp3_") as work_dir:
            out_tmpl = str(work_dir / "audio.%(ext)s")
            cmd = [
                str(ytdlp),
                "--no-playlist",
                "--no-warnings",
                "--no-progress",
                "--extract-audio",
                "--audio-format",
                "mp3",
                "--audio-quality",
                (audio_bitrate or "192k").upper(),
                "--ffmpeg-location",
                str(ffmpeg.parent),
                "-o",
                out_tmpl,
                clean_url,
            ]

            try:
                res = run_cancellable_process(
                    cmd,
                    timeout=max(10.0, timeout),
                    cancel_event=cancel_event,
                )
            except OSError as exc:
                raise ConversionError(f"yt-dlp başlatılamadı: {exc}") from exc

            if res.cancelled:
                dst.unlink(missing_ok=True)
                raise ConversionError("Web MP3 işlemi iptal edildi.")
            if res.timed_out:
                dst.unlink(missing_ok=True)
                raise ConversionError(
                    f"İndirme zaman aşımına uğradı ({int(timeout)} sn): {clean_url}"
                )
            if res.returncode != 0:
                dst.unlink(missing_ok=True)
                err_txt = res.stderr.strip()
                last_line = err_txt.splitlines()[-1] if err_txt else clean_url
                raise ConversionError(
                    f"Linkten MP3 çıkarılamadı (kod {res.returncode}): {last_line}"
                )

            produced = sorted(work_dir.glob("*.mp3"))
            if not produced or produced[0].stat().st_size < 128:
                dst.unlink(missing_ok=True)
                raise ConversionError(f"Geçerli bir MP3 dosyası üretilemedi: {clean_url}")

            tmp_dst = dst.with_suffix(".mp3.part")
            try:
                shutil.copyfile(produced[0], tmp_dst)
                tmp_dst.replace(dst)
            except Exception as exc:
                tmp_dst.unlink(missing_ok=True)
                raise ConversionError(f"MP3 çıktısı kaydedilemedi: {exc}") from exc

    _MAX_DIRECT_MP3_BYTES = 500 * 1024 * 1024

    def _download_direct_mp3(
        self,
        url: str,
        dst: Path,
        *,
        cancel_event: threading.Event | None = None,
        timeout: float = 60.0,
    ) -> None:
        dst.parent.mkdir(parents=True, exist_ok=True)
        part = dst.with_suffix(".mp3.part")
        req = urllib.request.Request(url, headers={"User-Agent": f"AltConvert/{__version__}"})
        deadline = time.monotonic() + max(5.0, float(timeout))
        try:
            with (
                urllib.request.urlopen(req, timeout=min(30.0, timeout)) as resp,
                open(part, "wb") as out_f,
            ):
                final_url = str(getattr(resp, "geturl", lambda: url)() or url)
                if urlparse(final_url).scheme not in {"http", "https"}:
                    raise ConversionError(f"Desteklenmeyen yönlendirme protokolü: {final_url}")
                ctype = str(resp.headers.get("Content-Type", "")).lower()
                if "text/html" in ctype or "application/xhtml" in ctype:
                    raise ConversionError(f"Bağlantı ses dosyası değil (HTML döndü): {url}")
                first_chunk = True
                downloaded = 0
                while True:
                    if cancel_event is not None and cancel_event.is_set():
                        raise ConversionError("Web MP3 işlemi iptal edildi.")
                    if time.monotonic() > deadline:
                        raise ConversionError(
                            f"Direkt MP3 indirmesi zaman aşımına uğradı ({int(timeout)} sn): {url}"
                        )
                    chunk = resp.read(65_536)
                    if not chunk:
                        break
                    downloaded += len(chunk)
                    if downloaded > self._MAX_DIRECT_MP3_BYTES:
                        raise ConversionError(
                            f"Direkt MP3 boyutu güvenlik sınırını (500 MB) aştı: {url}"
                        )
                    if first_chunk:
                        first_chunk = False
                        head = chunk[:64].lstrip().lower()
                        if head.startswith((b"<!doctype", b"<html", b"<head", b"<?xml")):
                            raise ConversionError(
                                f"Bağlantı geçerli bir MP3 dosyası döndürmedi: {url}"
                            )
                    out_f.write(chunk)
            if not part.is_file() or part.stat().st_size < 128:
                raise ConversionError(f"İndirilen MP3 dosyası geçersiz veya boş: {url}")
            part.replace(dst)
        except ConversionError:
            part.unlink(missing_ok=True)
            raise
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            part.unlink(missing_ok=True)
            raise ConversionError(f"Direkt MP3 indirilemedi ({url}): {exc}") from exc
