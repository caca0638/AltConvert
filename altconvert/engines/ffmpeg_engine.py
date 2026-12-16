"""FFmpeg video/audio conversion engine + local tools detection + progress."""

from __future__ import annotations

import re
import shutil
import subprocess
import threading
import time
from collections.abc import Callable
from pathlib import Path

from altconvert.config import get_tools_dir
from altconvert.engines import BaseEngine, ConversionError
from altconvert.engines._proc import terminate_process_tree

VIDEO_FORMATS = ("mp4", "mkv", "avi", "mov", "webm", "wmv", "flv")
AUDIO_FORMATS = ("mp3", "wav", "flac", "aac", "ogg", "m4a", "opus", "wma")

AUDIO_CODEC_MAP: dict[str, list[str]] = {
    "mp3": ["-c:a", "libmp3lame", "-b:a", "256k"],
    "aac": ["-c:a", "aac", "-b:a", "192k"],
    "m4a": ["-c:a", "aac", "-b:a", "192k"],
    "flac": ["-c:a", "flac"],
    "wav": ["-c:a", "pcm_s16le"],
    "ogg": ["-c:a", "libvorbis", "-q:a", "5"],
    "opus": ["-c:a", "libopus", "-b:a", "128k"],
    "wma": ["-c:a", "wmav2", "-b:a", "192k"],
}

_DURATION_RE = re.compile(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)")
_OUT_TIME_US_RE = re.compile(r"out_time_us=(-?\d+)")
_OUT_TIME_HMS_RE = re.compile(r"out_time=(\d+):(\d+):(\d+(?:\.\d+)?)")


VIDEO_QUALITY_CRF: dict[str, str] = {
    "small": "30",
    "balanced": "26",
    "high": "21",
}


def get_audio_codec_args(dst_ext: str, bitrate: str | None = None) -> list[str]:
    """Return FFmpeg audio codec and bitrate arguments for target format."""
    norm = dst_ext.lower().lstrip(".")
    args = list(AUDIO_CODEC_MAP.get(norm, []))
    if bitrate and "-b:a" in args:
        idx = args.index("-b:a")
        if idx + 1 < len(args):
            args[idx + 1] = bitrate
    return args


def _hms_to_seconds(h: str, m: str, s: str) -> float:
    return int(h) * 3600 + int(m) * 60 + float(s)


def find_ffmpeg_executable() -> Path | None:
    """Locate ffmpeg.exe in local tools dir or PATH."""
    tools_ff = get_tools_dir() / "ffmpeg"
    if tools_ff.exists():
        for candidate in tools_ff.rglob("ffmpeg.exe"):
            return candidate

    on_path = shutil.which("ffmpeg") or shutil.which("ffmpeg.exe")
    if on_path:
        return Path(on_path)
    return None


class FFmpegEngine(BaseEngine):
    id = "ffmpeg"
    display_name = "FFmpeg"
    installable = True

    def __init__(self) -> None:
        self._exe: Path | None = None

    def is_available(self) -> bool:
        self._exe = find_ffmpeg_executable()
        return self._exe is not None and self._exe.is_file()

    def supported_conversions(self) -> set[tuple[str, str]]:
        pairs: set[tuple[str, str]] = set()
        for v in VIDEO_FORMATS:
            for d in VIDEO_FORMATS + AUDIO_FORMATS + ("gif",):
                if v != d:
                    pairs.add((v, d))
        for a in AUDIO_FORMATS:
            for d in AUDIO_FORMATS:
                if a != d:
                    pairs.add((a, d))
        return pairs

    def convert(self, src: Path, dst: Path) -> None:
        self.convert_cancellable(src, dst, cancel_event=None)

    def build_command(
        self,
        src: Path,
        dst: Path,
        extra_args: list[str] | None = None,
        audio_bitrate: str | None = None,
        video_quality_preset: str | None = None,
    ) -> list[str]:
        """Construct full FFmpeg argument list with format-specific codecs."""
        exe = str(self._exe) if self._exe else "ffmpeg"
        if extra_args is not None:
            extra = list(extra_args)
        else:
            dst_ext = dst.suffix.lower().lstrip(".")
            if dst_ext == "gif":
                extra = [
                    "-vf",
                    (
                        "fps=12,scale=640:-1:flags=lanczos,split[s0][s1];"
                        "[s0]palettegen[p];[s1][p]paletteuse"
                    ),
                ]
            elif dst_ext in AUDIO_FORMATS:
                extra = ["-vn", *get_audio_codec_args(dst_ext, bitrate=audio_bitrate)]
            elif video_quality_preset and dst_ext in VIDEO_FORMATS:
                crf = VIDEO_QUALITY_CRF.get(video_quality_preset.lower(), "26")
                if dst_ext == "webm":
                    extra = ["-c:v", "libvpx-vp9", "-b:v", "0", "-crf", crf]
                elif dst_ext in {"mp4", "mkv", "mov"}:
                    extra = [
                        "-vf",
                        "scale=trunc(iw/2)*2:trunc(ih/2)*2",
                        "-pix_fmt",
                        "yuv420p",
                        "-c:v",
                        "libx264",
                        "-crf",
                        crf,
                        "-preset",
                        "veryfast",
                        "-c:a",
                        "aac",
                        "-b:a",
                        audio_bitrate or "192k",
                    ]
                else:
                    extra = []
            else:
                extra = []

        return [
            exe,
            "-y",
            "-i",
            str(src),
            *extra,
            "-progress",
            "pipe:1",
            "-nostats",
            str(dst),
        ]

    def compress_video(
        self,
        src: Path,
        dst: Path,
        cancel_event: threading.Event | None = None,
        progress_callback: Callable[[int], None] | None = None,
        quality_preset: str = "balanced",
        audio_bitrate: str = "128k",
    ) -> None:
        """Transcode video to compact share-ready H.264 MP4 using quality preset CRF."""
        crf = VIDEO_QUALITY_CRF.get((quality_preset or "balanced").lower(), "26")
        extra = [
            "-vf",
            "scale=trunc(iw/2)*2:trunc(ih/2)*2",
            "-pix_fmt",
            "yuv420p",
            "-c:v",
            "libx264",
            "-crf",
            crf,
            "-preset",
            "veryfast",
            "-c:a",
            "aac",
            "-b:a",
            audio_bitrate or "128k",
            "-movflags",
            "+faststart",
        ]
        self._run_ffmpeg(src, dst, extra, cancel_event, progress_callback)

    def convert_cancellable(
        self,
        src: Path,
        dst: Path,
        cancel_event: threading.Event | None = None,
        progress_callback: Callable[[int], None] | None = None,
        audio_bitrate: str | None = None,
        video_quality_preset: str | None = None,
    ) -> None:
        self._run_ffmpeg(
            src,
            dst,
            extra_args=None,
            cancel_event=cancel_event,
            progress_callback=progress_callback,
            audio_bitrate=audio_bitrate,
            video_quality_preset=video_quality_preset,
        )

    def extract_audio(
        self,
        src: Path,
        dst: Path,
        cancel_event: threading.Event | None = None,
        progress_callback: Callable[[int], None] | None = None,
        audio_bitrate: str | None = None,
    ) -> None:
        """Convenience method to extract audio track from video file."""
        self.convert_cancellable(
            src,
            dst,
            cancel_event=cancel_event,
            progress_callback=progress_callback,
            audio_bitrate=audio_bitrate,
        )

    def _run_ffmpeg(
        self,
        src: Path,
        dst: Path,
        extra_args: list[str] | None,
        cancel_event: threading.Event | None,
        progress_callback: Callable[[int], None] | None,
        audio_bitrate: str | None = None,
        video_quality_preset: str | None = None,
    ) -> None:
        if not self.is_available() or self._exe is None:
            raise ConversionError("FFmpeg bulunamadı.")

        if cancel_event is not None and cancel_event.is_set():
            dst.unlink(missing_ok=True)
            raise ConversionError("FFmpeg dönüşümü iptal edildi.")

        cmd = self.build_command(
            src,
            dst,
            extra_args=extra_args,
            audio_bitrate=audio_bitrate,
            video_quality_preset=video_quality_preset,
        )

        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=creationflags,
        )

        duration_us: list[float] = [0.0]
        stderr_lines: list[str] = []

        def _read_stderr() -> None:
            assert proc.stderr is not None
            for line in proc.stderr:
                stderr_lines.append(line.rstrip())
                if len(stderr_lines) > 40:
                    stderr_lines.pop(0)
                if duration_us[0] <= 0:
                    m = _DURATION_RE.search(line)
                    if m:
                        duration_us[0] = (
                            _hms_to_seconds(m.group(1), m.group(2), m.group(3)) * 1_000_000
                        )

        def _read_stdout() -> None:
            assert proc.stdout is not None
            last_pct = -1
            for line in proc.stdout:
                if duration_us[0] <= 0 or progress_callback is None:
                    continue
                current_us: float | None = None
                m_us = _OUT_TIME_US_RE.search(line)
                if m_us:
                    val = int(m_us.group(1))
                    if val >= 0:
                        current_us = float(val)
                else:
                    m_hms = _OUT_TIME_HMS_RE.search(line)
                    if m_hms:
                        current_us = (
                            _hms_to_seconds(m_hms.group(1), m_hms.group(2), m_hms.group(3))
                            * 1_000_000
                        )

                if current_us is not None:
                    pct = max(0, min(99, int((current_us / duration_us[0]) * 100)))
                    if pct != last_pct:
                        last_pct = pct
                        try:
                            progress_callback(pct)
                        except Exception:
                            pass

        err_thread = threading.Thread(target=_read_stderr, daemon=True)
        out_thread = threading.Thread(target=_read_stdout, daemon=True)
        err_thread.start()
        out_thread.start()

        deadline = time.monotonic() + 1800.0
        try:
            while proc.poll() is None:
                if cancel_event is not None and cancel_event.is_set():
                    terminate_process_tree(proc)
                    err_thread.join(timeout=2.0)
                    out_thread.join(timeout=2.0)
                    try:
                        dst.unlink(missing_ok=True)
                    except OSError:
                        pass
                    raise ConversionError("FFmpeg dönüşümü iptal edildi.")
                if time.monotonic() > deadline:
                    terminate_process_tree(proc)
                    err_thread.join(timeout=2.0)
                    out_thread.join(timeout=2.0)
                    try:
                        dst.unlink(missing_ok=True)
                    except OSError:
                        pass
                    raise ConversionError("FFmpeg dönüşümü zaman aşımına uğradı (1800 sn).")
                time.sleep(0.1)

            err_thread.join(timeout=2.0)
            out_thread.join(timeout=2.0)
            if progress_callback is not None and proc.returncode == 0:
                try:
                    progress_callback(100)
                except Exception:
                    pass

            if proc.returncode != 0 or not dst.is_file():
                try:
                    dst.unlink(missing_ok=True)
                except OSError:
                    pass
                err = stderr_lines[-3:]
                raise ConversionError(f"FFmpeg hatası: {' '.join(err).strip()}")
        except ConversionError:
            raise
        except Exception as exc:
            terminate_process_tree(proc)
            err_thread.join(timeout=2.0)
            out_thread.join(timeout=2.0)
            try:
                dst.unlink(missing_ok=True)
            except OSError:
                pass
            raise ConversionError(f"FFmpeg hatası ({src.name}): {exc}") from exc
        finally:
            for stream in (proc.stdout, proc.stderr):
                if stream is not None:
                    try:
                        stream.close()
                    except Exception:
                        pass
