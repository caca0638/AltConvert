"""Tests for Windows Explorer / Desktop file detector (Step 3)."""

from pathlib import Path

from altconvert import detector


def test_filter_existing_files_ignores_dirs_lnk_cloud_and_duplicates(tmp_path, monkeypatch):
    f1 = tmp_path / "doc.docx"
    f1.write_text("hello", encoding="utf-8")
    f2 = tmp_path / "img.png"
    f2.write_bytes(b"png")
    lnk = tmp_path / "shortcut.lnk"
    lnk.write_bytes(b"lnk")
    cloud = tmp_path / "cloud.pdf"
    cloud.write_bytes(b"pdf")
    sub = tmp_path / "folder"
    sub.mkdir()

    monkeypatch.setattr(
        detector,
        "is_cloud_only_file",
        lambda p: Path(p) == cloud,
    )

    raw = [
        str(f1),
        str(sub),
        str(f1),
        str(lnk),
        str(cloud),
        str(tmp_path / "missing.txt"),
        "",
        str(f2),
    ]
    result = detector.filter_existing_files(raw)
    assert result == [Path(f1), Path(f2)]


def test_is_explorer_or_desktop_foreground(monkeypatch):
    monkeypatch.setattr(detector, "get_foreground_context", lambda: (100, "CabinetWClass"))
    assert detector.is_explorer_or_desktop_foreground() is True

    monkeypatch.setattr(detector, "get_foreground_context", lambda: (101, "Progman"))
    assert detector.is_explorer_or_desktop_foreground() is True

    monkeypatch.setattr(detector, "get_foreground_context", lambda: (102, "Chrome_WidgetWin_1"))
    assert detector.is_explorer_or_desktop_foreground() is False
