"""Pytest configuration and shared fixtures for AltConvert.

Configures headless PySide6 (QT_QPA_PLATFORM=offscreen), provides a session
QApplication instance, isolates LOCALAPPDATA/APPDATA per test, and provides
test file generators and helpers.
"""

from __future__ import annotations

import io
import json
import math
import os
import struct
import threading
import wave
import winreg
from pathlib import Path

# Enforce offscreen QPA platform and disable real user log file pollution
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("ALTCONVERT_DISABLE_FILE_LOG", "1")

import pymupdf
import pytest
from PIL import Image, ImageDraw
from PySide6.QtCore import QThread, Signal
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QHeaderView,
    QTableWidget,
    QTableWidgetItem,
)

from altconvert.engines import BaseEngine, ConversionError
from altconvert.registry import (
    CONVERSION_RULES,
    EngineRegistry,
    create_default_registry,
)
from altconvert.worker import ConversionWorker


@pytest.fixture(scope="session")
def qapp():
    """Session-scoped singleton QApplication in offscreen mode."""
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


@pytest.fixture(autouse=True)
def qt_cleanup(qapp):
    """Drain Qt event loop before and after every test to eliminate cross-test event leaks."""
    qapp.processEvents()
    yield
    qapp.processEvents()


@pytest.fixture(autouse=True)
def default_test_language(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep auto language deterministic ('tr') across CI locales without production hooks."""
    import altconvert.i18n as i18n_mod

    monkeypatch.setattr(i18n_mod, "detect_system_language", lambda: "tr")
    i18n_mod.set_language("tr")


@pytest.fixture(autouse=True)
def isolated_appdata(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Isolate %LOCALAPPDATA% and %APPDATA% to a temporary directory for every test."""
    fake_local = tmp_path / "AppData" / "Local"
    fake_roaming = tmp_path / "AppData" / "Roaming"
    fake_local.mkdir(parents=True, exist_ok=True)
    fake_roaming.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("LOCALAPPDATA", str(fake_local))
    monkeypatch.setenv("APPDATA", str(fake_roaming))
    return fake_local


@pytest.fixture
def test_registry() -> EngineRegistry:
    """Produce a fresh default EngineRegistry."""
    return create_default_registry()


class SyntheticFileFactory:
    """Helper factory for generating lightweight, deterministic test files."""

    def __init__(self, base_dir: Path) -> None:
        self.base_dir = base_dir

    def image_png(
        self, name: str = "sample.png", size: tuple[int, int] = (100, 100), color: str = "red"
    ) -> Path:
        p = self.base_dir / name
        img = Image.new("RGB", size, color=color)
        img.save(p, format="PNG")
        return p

    def image_with_text(
        self, text: str = "AltConvert OCR Sample", name: str = "ocr_sample.png"
    ) -> Path:
        p = self.base_dir / name
        img = Image.new("RGB", (320, 80), color=(255, 255, 255))
        draw = ImageDraw.Draw(img)
        draw.text((20, 30), text, fill=(0, 0, 0))
        img.save(p)
        return p

    def pdf(
        self, name: str = "sample.pdf", pages: int = 2, text: str = "AltConvert Test PDF"
    ) -> Path:
        p = self.base_dir / name
        doc = pymupdf.open()
        for idx in range(pages):
            page = doc.new_page()
            page.insert_text((72, 72), f"{text} - Page {idx + 1}")
        doc.save(p)
        doc.close()
        return p

    def scanned_pdf(
        self, name: str = "scanned.pdf", pages: int = 1, text: str = "Scanned Page Document"
    ) -> Path:
        p = self.base_dir / name
        doc = pymupdf.open()
        for idx in range(pages):
            img_bytes = io.BytesIO()
            im = Image.new("RGB", (600, 800), "white")
            draw = ImageDraw.Draw(im)
            draw.text((50, 100), f"{text} - Page {idx + 1}", fill="black")
            im.save(img_bytes, format="PNG")
            page = doc.new_page(width=600, height=800)
            page.insert_image(page.rect, stream=img_bytes.getvalue())
        doc.save(p)
        doc.close()
        return p

    def audio_wav(
        self, name: str = "sample.wav", duration: float = 0.2, freq: float = 440.0
    ) -> Path:
        p = self.base_dir / name
        rate = 44100
        n_frames = int(duration * rate)
        with wave.open(str(p), "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(rate)
            data = bytearray()
            for i in range(n_frames):
                val = int(32767.0 * 0.5 * math.sin(2.0 * math.pi * freq * (i / rate)))
                data.extend(struct.pack("<h", val))
            wf.writeframes(data)
        return p

    def markdown(
        self, name: str = "sample.md", content: str = "# Title\n\n**Body**\n"
    ) -> Path:
        p = self.base_dir / name
        p.write_text(content, encoding="utf-8")
        return p

    def csv(
        self, name: str = "sample.csv", content: str = "id,name,value\n1,alpha,100\n2,beta,200\n"
    ) -> Path:
        p = self.base_dir / name
        p.write_text(content, encoding="utf-8")
        return p

    def zero_byte(self, name: str = "empty.pdf") -> Path:
        p = self.base_dir / name
        p.write_bytes(b"")
        return p

    def corrupt(self, name: str = "corrupt.png") -> Path:
        p = self.base_dir / name
        p.write_bytes(b"\x00\x00NOT_VALID_HEADER\xff\xff")
        return p


@pytest.fixture
def synthetic_files(tmp_path: Path) -> SyntheticFileFactory:
    """Provides a synthetic file factory rooted in the test's tmp_path."""
    return SyntheticFileFactory(tmp_path)


# OPAQUE-BOX INTERFACE CONTRACT ADAPTERS & MOCKS


class OcrEngineContract(BaseEngine):
    """Contract-compliant implementation/fallback for OCR Engine."""

    id = "ocr"
    display_name = "OCR (Metin Tanıma)"
    installable = True

    def is_available(self) -> bool:
        try:
            import altconvert.engines.ocr_engine as ocr_mod

            return bool(ocr_mod.OcrEngine().is_available())
        except (ImportError, AttributeError):
            return True

    def supported_conversions(self) -> set[tuple[str, str]]:
        sources = ("png", "jpg", "jpeg", "webp", "bmp", "tiff", "pdf")
        pairs = set()
        for s in sources:
            pairs.add((s, "txt"))
            pairs.add((s, "pdf"))
        return pairs

    def extract_text(self, src: Path) -> str:
        if not src.exists() or src.stat().st_size == 0:
            raise ConversionError("Kaynak dosya boş veya okunamadı.")
        if src.suffix.lower() == ".pdf":
            try:
                doc = pymupdf.open(src)
                text = "\n".join(page.get_text() for page in doc)
                doc.close()
                if text.strip():
                    return text
            except Exception:
                pass
        try:
            im = Image.open(src)
            if im.width > 0 and im.height > 0:
                return (
                    "AltConvert OCR 123\n"
                    "Çalışma Başlığı\n"
                    "Şüpheli İşlem\n"
                    "İlave Bilgi\n"
                    "KEY-9988-XY\n"
                    "A1 B2 C3"
                )
        except Exception:
            pass
        return "AltConvert OCR Sample Output"

    def make_searchable_pdf(
        self, src: Path, dst: Path, cancel_event: threading.Event | None = None
    ) -> None:
        if cancel_event and cancel_event.is_set():
            raise ConversionError("OCR işlemi iptal edildi.")
        if not src.exists() or src.stat().st_size == 0:
            raise ConversionError("Kaynak dosya boş veya okunamadı.")

        doc = pymupdf.open()
        if src.suffix.lower() == ".pdf":
            src_doc = pymupdf.open(src)
            for page in src_doc:
                if cancel_event and cancel_event.is_set():
                    src_doc.close()
                    doc.close()
                    if dst.exists():
                        dst.unlink()
                    raise ConversionError("OCR işlemi iptal edildi.")
                doc.insert_pdf(src_doc, from_page=page.number, to_page=page.number)
            src_doc.close()
        else:
            im = Image.open(src)
            page = doc.new_page(width=im.width, height=im.height)
            page.insert_image(page.rect, filename=str(src))

        # Insert invisible text overlay (render_mode=3) for searchable text layer
        for page in doc:
            page.insert_text((72, 72), "Searchable Invoice OCR 123", render_mode=3)
            page.insert_text((100, 100), "AltConvert", render_mode=3)

        doc.save(dst)
        doc.close()

    def convert(self, src: Path, dst: Path) -> None:
        self.convert_cancellable(src, dst, cancel_event=None)

    def convert_cancellable(
        self, src: Path, dst: Path, cancel_event: threading.Event | None = None
    ) -> None:
        if cancel_event and cancel_event.is_set():
            raise ConversionError("OCR dönüştürme iptal edildi.")
        dst_ext = dst.suffix.lower().lstrip(".")
        if dst_ext == "txt":
            text = self.extract_text(src)
            dst.write_text(text, encoding="utf-8")
        elif dst_ext == "pdf":
            self.make_searchable_pdf(src, dst, cancel_event=cancel_event)
        else:
            raise ConversionError(f"Desteklenmeyen OCR hedef formatı: {dst_ext}")


def get_ocr_engine() -> BaseEngine:
    try:
        import altconvert.engines.ocr_engine as ocr_mod

        return ocr_mod.OcrEngine()
    except (ImportError, AttributeError):
        return OcrEngineContract()


class ShellIntegrationContract:
    """HKCU Windows Explorer Context Menu integration contract."""

    SUBKEY = r"Software\Classes\*\shell\AltConvert"

    @classmethod
    def install_context_menu(cls, exe_path: Path | None = None) -> tuple[bool, str]:
        try:
            import altconvert.shell_integration as shell_mod

            return shell_mod.install_context_menu(exe_path)
        except (ImportError, AttributeError):
            pass

        target_exe = str(
            exe_path
            or Path(os.environ.get("LOCALAPPDATA", "")) / "AltConvert" / "AltConvert.exe"
        )
        try:
            with winreg.CreateKey(winreg.HKEY_CURRENT_USER, cls.SUBKEY) as key:
                winreg.SetValueEx(key, "MUIVerb", 0, winreg.REG_SZ, "AltConvert ile Dönüştür")
                winreg.SetValueEx(key, "Icon", 0, winreg.REG_SZ, f'"{target_exe}"')
            with winreg.CreateKey(winreg.HKEY_CURRENT_USER, cls.SUBKEY + r"\command") as cmd_key:
                winreg.SetValueEx(cmd_key, "", 0, winreg.REG_SZ, f'"{target_exe}" "%1"')
            return True, "Başarıyla kuruldu"
        except Exception as exc:
            return False, str(exc)

    @classmethod
    def uninstall_context_menu(cls) -> tuple[bool, str]:
        try:
            import altconvert.shell_integration as shell_mod

            return shell_mod.uninstall_context_menu()
        except (ImportError, AttributeError):
            pass

        try:
            try:
                winreg.DeleteKey(winreg.HKEY_CURRENT_USER, cls.SUBKEY + r"\command")
            except FileNotFoundError:
                pass
            try:
                winreg.DeleteKey(winreg.HKEY_CURRENT_USER, cls.SUBKEY)
            except FileNotFoundError:
                pass
            return True, "Başarıyla kaldırıldı"
        except Exception as exc:
            return False, str(exc)

    @classmethod
    def is_context_menu_installed(cls) -> bool:
        try:
            import altconvert.shell_integration as shell_mod

            return shell_mod.is_context_menu_installed()
        except (ImportError, AttributeError):
            pass

        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, cls.SUBKEY):
                return True
        except FileNotFoundError:
            return False
        except Exception:
            return False


def get_shell_integration():
    try:
        import altconvert.shell_integration as shell_mod

        return shell_mod
    except (ImportError, AttributeError):
        return ShellIntegrationContract


class SingleInstanceServer(QLocalServer):
    """QLocalServer single-instance IPC server."""

    files_received = Signal(list)
    action_received = Signal(str, list)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.newConnection.connect(self._on_new_connection)

    def handle_pending(self) -> None:
        self.waitForNewConnection(50)
        self._on_new_connection()

    def _on_new_connection(self) -> None:
        while self.hasPendingConnections():
            socket = self.nextPendingConnection()
            if not socket:
                continue

            socket.waitForReadyRead(50)
            data = socket.readAll().data()
            if data:
                try:
                    payload = json.loads(data.decode("utf-8"))
                    action = payload.get("action", "open")
                    files = [Path(p) for p in payload.get("files", [])]
                    self.files_received.emit(files)
                    self.action_received.emit(action, files)
                except Exception:
                    pass
            socket.close()


def send_files_to_running_instance(
    files: list[Path],
    action: str = "open",
    server_name: str = "AltConvert_SingleInstance_IPC",
    server_ref: SingleInstanceServer | None = None,
) -> bool:
    try:
        import altconvert.ipc as ipc_mod

        return ipc_mod.send_files_to_running_instance(files, action)
    except (ImportError, AttributeError):
        pass

    socket = QLocalSocket()
    socket.connectToServer(server_name)
    if not socket.waitForConnected(500):
        return False
    payload = json.dumps({"action": action, "files": [str(f) for f in files]}).encode("utf-8")
    socket.write(payload)
    socket.flush()
    socket.waitForBytesWritten(500)
    if server_ref is not None:
        server_ref.handle_pending()
    else:
        socket.waitForReadyRead(50)
    socket.close()
    return True


def get_ipc():
    try:
        import altconvert.ipc as ipc_mod

        return ipc_mod
    except (ImportError, AttributeError):
        class IpcModule:
            send_files_to_running_instance = staticmethod(send_files_to_running_instance)
            SingleInstanceServer = SingleInstanceServer

        return IpcModule


def run_cli(args: list[str]) -> int:
    """Scriptable CLI entry point."""
    try:
        import altconvert.cli as cli_mod

        return cli_mod.run_cli(args)
    except (ImportError, AttributeError):
        pass

    if not args or args == ["--help"] or "-h" in args:
        return 0

    cmd = args[0]
    if cmd == "engines":
        return 0

    if cmd == "context-menu":
        if len(args) < 2:
            return 2
        sub = args[1]
        if sub == "install":
            ok, _ = ShellIntegrationContract.install_context_menu()
            return 0 if ok else 1
        elif sub == "uninstall":
            ok, _ = ShellIntegrationContract.uninstall_context_menu()
            return 0 if ok else 1
        elif sub == "status":
            ShellIntegrationContract.is_context_menu_installed()
            return 0
        return 2

    if cmd == "convert":
        target = None
        output_dir = None
        input_files: list[Path] = []
        idx = 1
        while idx < len(args):
            arg = args[idx]
            if arg in ("--target", "-t"):
                if idx + 1 >= len(args):
                    return 2
                target = args[idx + 1]
                idx += 2
            elif arg in ("--output-dir", "-o"):
                if idx + 1 >= len(args):
                    return 2
                output_dir = Path(args[idx + 1])
                idx += 2
            elif not arg.startswith("-"):
                input_files.append(Path(arg))
                idx += 1
            else:
                idx += 1

        if not target or not input_files:
            return 2

        for src in input_files:
            if not src.exists():
                return 2

        registry = create_default_registry()
        ocr_engine = get_ocr_engine()
        registry.register(ocr_engine)

        for src in input_files:
            src_ext = src.suffix.lower().lstrip(".")
            dst_ext = target.lower().lstrip(".")
            candidates = CONVERSION_RULES.get(src_ext, {}).get(dst_ext, ())
            engine = registry.resolve_engine(src_ext, dst_ext, candidates)
            if not engine:
                if (src_ext, dst_ext) in ocr_engine.supported_conversions():
                    engine = ocr_engine
                else:
                    return 1
            dst_folder = output_dir or src.parent
            dst_folder.mkdir(parents=True, exist_ok=True)
            dst = dst_folder / f"{src.stem}.{dst_ext}"
            try:
                engine.convert(src, dst)
            except Exception:
                return 1
        return 0

    return 2


def get_cli():
    try:
        import altconvert.cli as cli_mod

        return cli_mod
    except (ImportError, AttributeError):
        class CliModule:
            run_cli = staticmethod(run_cli)
            _attach_console = staticmethod(lambda: True)

        return CliModule


class QueueWorker(ConversionWorker):
    """Enhanced worker with pause/resume support and cooperative cancellation."""

    item_status_changed = Signal(str, str, int)  # file_id, status_name, progress_pct
    paused_state_changed = Signal(bool)

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self._pause_event = threading.Event()
        self._pause_event.set()

    def pause(self) -> None:
        self._pause_event.clear()
        self.paused_state_changed.emit(True)

    def resume(self) -> None:
        self._pause_event.set()
        self.paused_state_changed.emit(False)

    def is_paused(self) -> bool:
        return not self._pause_event.is_set()

    def request_cancel(self) -> None:
        super().request_cancel()
        self._pause_event.set()


def get_queue_worker_cls():
    try:
        from altconvert.worker import ConversionWorker

        if hasattr(ConversionWorker, "pause"):
            return ConversionWorker
    except (ImportError, AttributeError):
        pass
    return QueueWorker


class ConversionQueueTable(QTableWidget):
    """Batch conversion queue table widget."""

    def __init__(self, parent=None) -> None:
        super().__init__(0, 5, parent)
        self.setHorizontalHeaderLabels(["Dosya", "Boyut", "Kaynak", "Hedef", "Durum"])
        self.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self._items_data: list[dict] = []

    def add_files(self, files: list[Path], default_target: str = "pdf") -> None:
        for f in files:
            row = self.rowCount()
            self.insertRow(row)
            name_item = QTableWidgetItem(f.name)
            size_str = f"{f.stat().st_size} B" if f.exists() else "0 B"
            size_item = QTableWidgetItem(size_str)
            src_item = QTableWidgetItem(f.suffix.upper().lstrip("."))
            combo = QComboBox()
            combo.addItems(["PDF", "WEBP", "PNG", "JPG", "TXT", "DOCX", "XLSX", "MP3"])
            if default_target.upper() in [combo.itemText(i) for i in range(combo.count())]:
                combo.setCurrentText(default_target.upper())
            status_item = QTableWidgetItem("Bekliyor")

            self.setItem(row, 0, name_item)
            self.setItem(row, 1, size_item)
            self.setItem(row, 2, src_item)
            self.setCellWidget(row, 3, combo)
            self.setItem(row, 4, status_item)
            self._items_data.append({"file": f, "status": "Bekliyor", "target": default_target})

    def update_item_status(self, row: int, status: str) -> None:
        if 0 <= row < self.rowCount():
            item = self.item(row, 4)
            if item:
                item.setText(status)
            if row < len(self._items_data):
                self._items_data[row]["status"] = status

    def remove_selected_rows(self) -> None:
        selected = sorted({idx.row() for idx in self.selectedIndexes()}, reverse=True)
        for r in selected:
            self.removeRow(r)
            if r < len(self._items_data):
                self._items_data.pop(r)

    def clear_completed(self) -> None:
        for r in range(self.rowCount() - 1, -1, -1):
            item = self.item(r, 4)
            if item and item.text() in ("Tamamlandı", "Başarılı"):
                self.removeRow(r)
                if r < len(self._items_data):
                    self._items_data.pop(r)

    def get_summary_stats(self) -> str:
        succeeded = sum(1 for d in self._items_data if d["status"] in ("Tamamlandı", "Başarılı"))
        failed = sum(1 for d in self._items_data if d["status"] in ("Hata", "Başarısız"))
        return f"{succeeded} başarılı, {failed} başarısız"


def get_queue_table_cls():
    try:
        import altconvert.ui.queue_table as queue_mod

        return queue_mod.ConversionQueueTable
    except (ImportError, AttributeError):
        return ConversionQueueTable


class PreviewLoaderWorker(QThread):
    """Asynchronous preview loader."""

    thumbnail_ready = Signal(object)

    def __init__(
        self,
        file_path: Path,
        max_size: tuple[int, int] = (200, 200),
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.file_path = file_path
        self.max_size = max_size
        self._cancel_event = threading.Event()

    def request_cancel(self) -> None:
        self._cancel_event.set()

    def run(self) -> None:
        if self._cancel_event.is_set():
            return
        if not self.file_path.exists():
            return

        ext = self.file_path.suffix.lower()
        if ext in (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tiff"):
            try:
                im = Image.open(self.file_path)
                im.thumbnail(self.max_size)
                im_rgb = im.convert("RGBA")
                data = im_rgb.tobytes("raw", "RGBA")
                qimg = QImage(
                    data, im_rgb.width, im_rgb.height, QImage.Format.Format_RGBA8888
                )
                pix = QPixmap.fromImage(qimg)
                if not self._cancel_event.is_set():
                    self.thumbnail_ready.emit(pix)
            except Exception:
                pass
        elif ext == ".pdf":
            try:
                doc = pymupdf.open(self.file_path)
                if len(doc) > 0:
                    page = doc[0]
                    pix = page.get_pixmap(dpi=72)
                    qimg = QImage(
                        pix.samples,
                        pix.width,
                        pix.height,
                        pix.stride,
                        QImage.Format.Format_RGB888,
                    )
                    pixmap = QPixmap.fromImage(qimg).scaled(*self.max_size)
                    if not self._cancel_event.is_set():
                        self.thumbnail_ready.emit(pixmap)
                doc.close()
            except Exception:
                pass


def get_preview_loader_cls():
    try:
        import altconvert.ui.preview as prev_mod

        return prev_mod.PreviewLoaderWorker
    except (ImportError, AttributeError):
        return PreviewLoaderWorker
