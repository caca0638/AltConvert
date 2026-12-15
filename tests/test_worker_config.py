"""Tests for ConversionWorker batch execution, AppConfig resilience, and FFmpeg installer."""

import io
import os
import urllib.request
import zipfile

import pytest
from PIL import Image
from PySide6.QtWidgets import QApplication

from altconvert import config as config_mod
from altconvert.config import AppConfig
from altconvert.registry import create_default_registry
from altconvert.ui import downloader
from altconvert.ui.downloader import EngineInstallWorker
from altconvert.worker import BatchResult, ConversionWorker


@pytest.fixture(scope="session")
def qapp():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    return QApplication.instance() or QApplication([])


def test_app_config_resilient_to_corrupt_and_out_of_range_values(tmp_path, monkeypatch):
    cfg_path = tmp_path / "settings.json"
    monkeypatch.setattr(config_mod, "get_settings_path", lambda: cfg_path)

    cfg_path.write_text("{corrupt json", encoding="utf-8")
    loaded = AppConfig.load()
    assert loaded.alt_hold_ms == 300
    assert loaded.preferred_doc_engine == "auto"

    cfg_path.write_text(
        '{"alt_hold_ms": 99999, "preferred_doc_engine": "unknown_engine", "extra_key": 1}',
        encoding="utf-8",
    )
    clamped = AppConfig.load()
    assert clamped.alt_hold_ms == 1500
    assert clamped.preferred_doc_engine == "auto"


def test_conversion_worker_continues_on_partial_failure(qapp, tmp_path):
    good = tmp_path / "ok.png"
    Image.new("RGB", (16, 16), "blue").save(good)
    bad = tmp_path / "broken.png"
    bad.write_bytes(b"not a valid image")

    reg = create_default_registry()
    worker = ConversionWorker(
        files=[bad, good],
        target_ext="webp",
        registry=reg,
    )
    results: list[BatchResult] = []
    worker.finished_batch.connect(results.append)
    worker.run()  # Run synchronously on test thread so signal emits immediately

    assert len(results) == 1
    res = results[0]
    assert len(res.succeeded) == 1
    assert res.succeeded[0].suffix == ".webp"
    assert len(res.failed) == 1
    assert res.failed[0][0] == bad


def test_ffmpeg_install_worker_extracts_from_mock_zip(qapp, tmp_path, monkeypatch):
    monkeypatch.setattr(downloader, "get_tools_dir", lambda: tmp_path)

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("ffmpeg-7.0/bin/ffmpeg.exe", b"MZ-FAKE-FFMPEG")
    zip_bytes = buf.getvalue()

    class _FakeResp:
        def __init__(self) -> None:
            self.headers = {"Content-Length": str(len(zip_bytes))}
            self._stream = io.BytesIO(zip_bytes)

        def read(self, n: int = -1) -> bytes:
            return self._stream.read(n)

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    monkeypatch.setattr(urllib.request, "urlopen", lambda req, timeout=30: _FakeResp())

    worker = EngineInstallWorker("ffmpeg")
    outcomes: list[tuple[bool, str]] = []
    worker.finished_install.connect(lambda ok, msg: outcomes.append((ok, msg)))
    worker.run()

    assert outcomes and outcomes[0][0] is True
    extracted = tmp_path / "ffmpeg" / "ffmpeg.exe"
    assert extracted.is_file()
    assert extracted.read_bytes() == b"MZ-FAKE-FFMPEG"
