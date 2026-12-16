"""Unit and integration tests for M2 (Shell, IPC, CLI) and M3 (Queue, Preview, Pause, UI)."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

from PIL import Image
from PySide6.QtCore import QEventLoop, QMimeData, Qt, QTimer, QUrl
from PySide6.QtGui import QDragEnterEvent, QDropEvent

from altconvert.cli import run_cli
from altconvert.config import RADIAL_PRESET_PACKS, AppConfig
from altconvert.ipc import SingleInstanceServer, send_files_to_running_instance
from altconvert.registry import create_default_registry
from altconvert.shell_integration import (
    install_context_menu,
    is_context_menu_installed,
    uninstall_context_menu,
)
from altconvert.ui.main_window import MainWindow
from altconvert.ui.preview import PreviewPanel
from altconvert.ui.queue_table import ConversionQueueTable
from altconvert.worker import ConversionWorker


def test_cli_help_engines_and_convert(tmp_path: Path, capsys) -> None:
    assert run_cli(["--help"]) == 0
    out_help = capsys.readouterr().out
    assert "AltConvert" in out_help or "convert" in out_help

    assert run_cli(["engines"]) == 0
    out_engines = capsys.readouterr().out
    assert "Pillow" in out_engines or "PyMuPDF" in out_engines

    src = tmp_path / "cli_sample.png"
    out_dir = tmp_path / "out"
    Image.new("RGB", (40, 30), color=(30, 120, 210)).save(src)
    rc = run_cli(["convert", str(src), "--target", "webp", "--output-dir", str(out_dir)])
    assert rc == 0
    assert (out_dir / "cli_sample.webp").is_file()


def test_shell_integration_install_status_uninstall_mocked(tmp_path: Path) -> None:
    fake_exe = tmp_path / "AltConvert.exe"
    fake_exe.write_bytes(b"MZ")
    reg_store: dict[str, dict[str, object]] = {}

    class _FakeKey:
        def __init__(self, path: str) -> None:
            self.path = path

        def __enter__(self) -> _FakeKey:
            reg_store.setdefault(self.path, {})
            return self

        def __exit__(self, *_args) -> None:
            return None

    def _create_key(_root, subkey: str) -> _FakeKey:
        reg_store.setdefault(subkey, {})
        return _FakeKey(subkey)

    def _open_key(_root, subkey: str, *_args) -> _FakeKey:
        if subkey not in reg_store:
            raise FileNotFoundError(subkey)
        return _FakeKey(subkey)

    def _set_value(key: _FakeKey, name: str, _reserved: int, _typ: int, val: object) -> None:
        reg_store[key.path][name] = val

    def _query_value(key: _FakeKey, name: str) -> tuple[object, int]:
        return reg_store[key.path].get(name, ""), 1

    def _delete_key(_root, subkey: str) -> None:
        if subkey not in reg_store:
            raise FileNotFoundError(subkey)
        del reg_store[subkey]

    with patch("altconvert.shell_integration.winreg") as mock_winreg:
        mock_winreg.HKEY_CURRENT_USER = 1
        mock_winreg.KEY_READ = 2
        mock_winreg.KEY_WRITE = 4
        mock_winreg.REG_SZ = 1
        mock_winreg.CreateKey.side_effect = _create_key
        mock_winreg.OpenKey.side_effect = _open_key
        mock_winreg.SetValueEx.side_effect = _set_value
        mock_winreg.QueryValueEx.side_effect = _query_value
        mock_winreg.DeleteKey.side_effect = _delete_key

        assert not is_context_menu_installed()
        ok, _msg = install_context_menu(fake_exe)
        assert ok
        assert is_context_menu_installed()
        ok_un, _msg_un = uninstall_context_menu()
        assert ok_un
        assert not is_context_menu_installed()


def test_ipc_single_instance_file_forwarding(qapp, tmp_path: Path) -> None:
    f1 = tmp_path / "ipc_one.png"
    f1.write_bytes(b"png")
    server = SingleInstanceServer()
    srv_name = f"AltConvert_Test_{tmp_path.name}"
    assert server.start(server_name=srv_name)

    received: list[list[Path]] = []
    loop = QEventLoop()

    def _on_files(paths: list[Path]) -> None:
        received.append(paths)
        loop.quit()

    server.files_received.connect(_on_files)
    sent = send_files_to_running_instance([f1], server_name=srv_name)
    assert sent

    QTimer.singleShot(2000, loop.quit)
    if not received:
        loop.exec()
    server.close()
    assert received and f1 in received[0]


def test_worker_target_overrides_and_pause_resume(qapp, tmp_path: Path) -> None:
    f1 = tmp_path / "one.png"
    f2 = tmp_path / "two.png"
    Image.new("RGB", (32, 32), color=(200, 30, 30)).save(f1)
    Image.new("RGB", (32, 32), color=(30, 200, 30)).save(f2)

    reg = create_default_registry()
    worker = ConversionWorker(
        files=[f1, f2],
        target_ext="webp",
        registry=reg,
        target_overrides={str(f1): "jpg", str(f2): "webp"},
    )
    assert not worker.is_paused()
    worker.pause()
    assert worker.is_paused()
    worker.resume()
    assert not worker.is_paused()

    statuses: list[tuple[str, str, int]] = []
    done_results = []
    loop = QEventLoop()
    worker.item_status_changed.connect(lambda p, s, pct: statuses.append((p, s, pct)))
    worker.finished_batch.connect(lambda res: (done_results.append(res), loop.quit()))

    worker.start()
    QTimer.singleShot(5000, loop.quit)
    loop.exec()
    worker.wait(2000)

    assert len(done_results) == 1
    res = done_results[0]
    assert len(res.succeeded) == 2
    assert (tmp_path / "one.jpg").is_file()
    assert (tmp_path / "two.webp").is_file()
    assert any(s[1] == "Tamamlandı" for s in statuses)


def test_queue_table_preview_and_main_window_m3(qapp, tmp_path: Path) -> None:
    img1 = tmp_path / "sample.png"
    img2 = tmp_path / "extra.jpg"
    Image.new("RGB", (60, 40), color=(90, 140, 200)).save(img1)
    Image.new("RGB", (60, 40), color=(200, 140, 90)).save(img2)

    table = ConversionQueueTable()
    table.add_files([img1, img2], default_target="webp")
    assert len(table.get_files()) == 2
    overrides = table.get_target_overrides()
    assert overrides[str(img1)] == "webp"

    table.update_status_by_path(str(img1), "Tamamlandı")
    stats = table.get_summary_stats()
    assert "1 başarılı" in stats
    table.clear_completed()
    assert table.get_files() == [img2]

    preview = PreviewPanel()
    preview.show_source(img2)
    preview.show_pair(img1, img2)
    preview.show_source(None)

    cfg = AppConfig()
    reg = create_default_registry()
    win = MainWindow(cfg, reg)
    try:
        win.add_to_queue([img1, img2])
        assert len(win._queue_table.get_files()) == 2

        # Radial customization controls
        win.switch_tab(MainWindow.TAB_SETTINGS)
        win._radial_count_spin.setValue(6)
        win._radial_pack_combo.setCurrentIndex(win._radial_pack_combo.findData("photo"))
        assert win._pinned_edit.text() == ", ".join(RADIAL_PRESET_PACKS["photo"])
        with patch("altconvert.ui.main_window.is_context_menu_installed", return_value=False):
            win._save_settings()
        assert cfg.radial_slices_count == 6
        assert cfg.radial_preset_pack == "photo"

        # Window-wide drop event adds files without raising
        img3 = tmp_path / "dropped.png"
        Image.new("RGB", (32, 32), color=(40, 220, 120)).save(img3)
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(img3))])
        enter_ev = QDragEnterEvent(
            win.rect().center(),
            Qt.DropAction.CopyAction,
            mime,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )
        win.dragEnterEvent(enter_ev)
        assert enter_ev.isAccepted()
        drop_ev = QDropEvent(
            win.rect().center(),
            Qt.DropAction.CopyAction,
            mime,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )
        win.dropEvent(drop_ev)
        assert img3 in win._queue_table.get_files()
    finally:
        win.prepare_force_quit()
        win.close()
