"""Unit and integration tests for FFmpeg audio transcoding, extraction, and presets."""

from __future__ import annotations

import subprocess
import threading
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from altconvert.engines import ConversionError
from altconvert.engines.ffmpeg_engine import (
    _DURATION_RE,
    _OUT_TIME_HMS_RE,
    _OUT_TIME_US_RE,
    AUDIO_FORMATS,
    VIDEO_FORMATS,
    FFmpegEngine,
    _hms_to_seconds,
    get_audio_codec_args,
)
from altconvert.registry import (
    create_default_registry,
    get_preset_slices,
    get_target_slices,
)
from altconvert.ui.downloader import (
    EngineInstallWorker,
    is_tesseract_installed,
)
from altconvert.worker import BatchResult, ConversionWorker


def test_audio_and_video_formats_constants():
    assert AUDIO_FORMATS == ("mp3", "wav", "flac", "aac", "ogg", "m4a", "opus", "wma")
    assert VIDEO_FORMATS == ("mp4", "mkv", "avi", "mov", "webm", "wmv", "flv")


def test_ffmpeg_supported_conversions():
    eng = FFmpegEngine()
    pairs = eng.supported_conversions()

    # 7 video formats * (7 video + 8 audio + 1 gif - 1 self) = 7 * 15 = 105
    # 8 audio formats * (8 audio - 1 self) = 8 * 7 = 56
    # Total = 105 + 56 = 161
    assert len(pairs) == 161

    # Audio -> Audio pairs
    assert ("mp3", "wav") in pairs
    assert ("wav", "flac") in pairs
    assert ("flac", "aac") in pairs
    assert ("aac", "ogg") in pairs
    assert ("ogg", "m4a") in pairs
    assert ("m4a", "opus") in pairs
    assert ("opus", "wma") in pairs
    assert ("wma", "mp3") in pairs

    # Video -> Audio extraction pairs
    assert ("mp4", "mp3") in pairs
    assert ("mkv", "wav") in pairs
    assert ("avi", "flac") in pairs
    assert ("mov", "aac") in pairs
    assert ("webm", "ogg") in pairs
    assert ("wmv", "m4a") in pairs
    assert ("flv", "opus") in pairs

    # Video -> Video and GIF
    assert ("mp4", "mkv") in pairs
    assert ("mp4", "gif") in pairs

    # Audio -> Video is NOT valid
    assert ("mp3", "mp4") not in pairs
    assert ("wav", "mkv") not in pairs


def test_get_audio_codec_args():
    assert get_audio_codec_args("mp3") == ["-c:a", "libmp3lame", "-b:a", "256k"]
    assert get_audio_codec_args("aac") == ["-c:a", "aac", "-b:a", "192k"]
    assert get_audio_codec_args("m4a") == ["-c:a", "aac", "-b:a", "192k"]
    assert get_audio_codec_args("flac") == ["-c:a", "flac"]
    assert get_audio_codec_args("wav") == ["-c:a", "pcm_s16le"]
    assert get_audio_codec_args("ogg") == ["-c:a", "libvorbis", "-q:a", "5"]
    assert get_audio_codec_args("opus") == ["-c:a", "libopus", "-b:a", "128k"]
    assert get_audio_codec_args("wma") == ["-c:a", "wmav2", "-b:a", "192k"]
    assert get_audio_codec_args("unknown") == []


def test_build_command_audio_transcode_includes_vn_and_codec(tmp_path: Path):
    eng = FFmpegEngine()
    eng._exe = Path("C:/Tools/ffmpeg.exe")

    src = tmp_path / "song.wav"
    dst = tmp_path / "song.mp3"
    cmd = eng.build_command(src, dst)

    assert "-vn" in cmd
    idx_c = cmd.index("-c:a")
    assert cmd[idx_c + 1] == "libmp3lame"
    idx_b = cmd.index("-b:a")
    assert cmd[idx_b + 1] == "256k"
    assert cmd[-1] == str(dst)


def test_build_command_video_to_audio_extraction_includes_vn(tmp_path: Path):
    eng = FFmpegEngine()
    eng._exe = Path("C:/Tools/ffmpeg.exe")

    src = tmp_path / "movie.mp4"
    dst = tmp_path / "soundtrack.flac"
    cmd = eng.build_command(src, dst)

    assert "-vn" in cmd
    assert "-c:a" in cmd and "flac" in cmd


def test_build_command_video_to_video_does_not_include_vn(tmp_path: Path):
    eng = FFmpegEngine()
    eng._exe = Path("C:/Tools/ffmpeg.exe")

    src = tmp_path / "clip.mp4"
    dst = tmp_path / "clip.mkv"
    cmd = eng.build_command(src, dst)
    assert "-vn" not in cmd

    dst_gif = tmp_path / "clip.gif"
    cmd_gif = eng.build_command(src, dst_gif)
    assert "-vn" not in cmd_gif
    assert "-vf" in cmd_gif


def test_build_command_compress_video(tmp_path: Path):
    eng = FFmpegEngine()
    eng._exe = Path("C:/Tools/ffmpeg.exe")

    src = tmp_path / "input.mp4"
    dst = tmp_path / "output_compressed.mp4"
    extra = [
        "-c:v",
        "libx264",
        "-crf",
        "28",
        "-preset",
        "veryfast",
        "-c:a",
        "aac",
        "-b:a",
        "128k",
        "-movflags",
        "+faststart",
    ]
    cmd = eng.build_command(src, dst, extra_args=extra)
    assert "-crf" in cmd and "28" in cmd
    assert "-preset" in cmd and "veryfast" in cmd


def test_progress_parsing_calculations():
    # Test Duration parsing
    line_dur = "  Duration: 00:02:30.00, start: 0.000000, bitrate: 128 kb/s"
    m_dur = _DURATION_RE.search(line_dur)
    assert m_dur is not None
    dur_sec = _hms_to_seconds(m_dur.group(1), m_dur.group(2), m_dur.group(3))
    assert dur_sec == 150.0
    dur_us = dur_sec * 1_000_000

    # Test out_time_us parsing (halfway = 50%)
    line_us = "out_time_us=75000000"
    m_us = _OUT_TIME_US_RE.search(line_us)
    assert m_us is not None
    us_val = int(m_us.group(1))
    pct = max(0, min(99, int((us_val / dur_us) * 100)))
    assert pct == 50

    # Test fallback out_time=HH:MM:SS parsing
    line_hms = "out_time=00:01:15.000000"
    m_hms = _OUT_TIME_HMS_RE.search(line_hms)
    assert m_hms is not None
    cur_sec = _hms_to_seconds(m_hms.group(1), m_hms.group(2), m_hms.group(3))
    assert cur_sec == 75.0
    pct_hms = max(0, min(99, int(((cur_sec * 1_000_000) / dur_us) * 100)))
    assert pct_hms == 50


def test_tesseract_detection_methods(monkeypatch, tmp_path: Path):
    fake_tess = tmp_path / "tesseract.exe"
    fake_tess.write_bytes(b"dummy_exe")

    monkeypatch.setattr(
        "altconvert.ui.downloader.find_tesseract_executable", lambda: fake_tess
    )
    assert is_tesseract_installed() is True

    monkeypatch.setattr(
        "altconvert.ui.downloader.find_tesseract_executable", lambda: None
    )
    assert is_tesseract_installed() is False


def test_downloader_engine_install_worker_tesseract(monkeypatch):
    worker = EngineInstallWorker("ocr")
    called_commands: list[list[str]] = []

    def _mock_run(cmd, **kwargs):
        called_commands.append(list(cmd))
        mock_res = MagicMock()
        mock_res.returncode = 0
        mock_res.stdout = "Successfully installed"
        mock_res.stderr = ""
        return mock_res

    monkeypatch.setattr(subprocess, "run", _mock_run)
    monkeypatch.setattr("shutil.which", lambda prog: "C:/Windows/System32/winget.exe")

    results: list[tuple[bool, str]] = []
    worker.finished_install.connect(lambda ok, msg: results.append((ok, msg)))
    worker.run()

    assert len(results) == 1
    assert results[0][0] is True
    assert "başarıyla" in results[0][1]

    assert len(called_commands) == 1
    cmd = called_commands[0]
    assert "UB-Mannheim.TesseractOCR" in cmd
    assert "--silent" in cmd


def test_video_preset_slices_include_extract_audio(tmp_path: Path):
    reg = create_default_registry()
    video_file = tmp_path / "presentation.mp4"

    presets = get_preset_slices([video_file], reg)
    actions = [p.action for p in presets]
    assert "compress_video" in actions
    assert "extract_audio_mp3" in actions

    extract_slice = next(p for p in presets if p.action == "extract_audio_mp3")
    assert extract_slice.ext == "mp3"
    assert extract_slice.display_label in ("SES AYIKLA", "MP3♫")


def test_target_slices_leaves_room_for_video_presets(tmp_path: Path):
    reg = create_default_registry()
    video_file = tmp_path / "presentation.mp4"

    slices = get_target_slices([video_file], reg, max_slices=8)
    actions = [s.action for s in slices]
    # Check that presets are not dropped by slice limit
    assert "compress_video" in actions
    assert "extract_audio_mp3" in actions
    assert len(slices) <= 8


def test_worker_handles_extract_audio_mp3_preset(qapp, tmp_path: Path, monkeypatch):
    src = tmp_path / "clip.mp4"
    src.write_bytes(b"fake_video_stream")

    reg = create_default_registry()
    ff_eng = reg.get_engine("ffmpeg")
    assert ff_eng is not None

    def _mock_convert(src_p, dst_p, cancel_event=None, progress_callback=None):
        dst_p.write_bytes(b"ID3_FAKE_MP3_STREAM")
        if progress_callback:
            progress_callback(100)

    monkeypatch.setattr(ff_eng, "is_available", lambda: True)
    monkeypatch.setattr(ff_eng, "convert_cancellable", _mock_convert)

    worker = ConversionWorker(
        files=[src],
        target_ext="mp3",
        action="extract_audio_mp3",
        registry=reg,
    )
    results: list[BatchResult] = []
    worker.finished_batch.connect(results.append)
    worker.run()

    assert len(results) == 1
    res = results[0]
    assert len(res.succeeded) == 1
    out_mp3 = res.succeeded[0]
    assert out_mp3.suffix == ".mp3"
    assert out_mp3.is_file()


def test_ffmpeg_cancellation_and_cleanup(tmp_path: Path, monkeypatch):
    eng = FFmpegEngine()
    monkeypatch.setattr(eng, "is_available", lambda: True)
    eng._exe = Path("C:/fake/ffmpeg.exe")

    src = tmp_path / "long_video.mp4"
    src.write_bytes(b"content")
    dst = tmp_path / "cancelled_audio.mp3"
    dst.write_bytes(b"partial_data")

    cancel_ev = threading.Event()
    cancel_ev.set()

    with pytest.raises(ConversionError, match="iptal"):
        eng.convert_cancellable(src, dst, cancel_event=cancel_ev)

    assert not dst.exists()
