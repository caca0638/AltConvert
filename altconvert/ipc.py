"""Single-instance IPC via QLocalServer / QLocalSocket."""

from __future__ import annotations

import hashlib
import json
import os
import time
from pathlib import Path

from PySide6.QtCore import QCoreApplication, QTimer, Signal
from PySide6.QtNetwork import QLocalServer, QLocalSocket


def _scoped_default_server_name() -> str:
    user = (os.environ.get("USERNAME") or os.environ.get("USER") or "default").strip().lower()
    uid = hashlib.sha256(user.encode("utf-8", errors="ignore")).hexdigest()[:10]
    return f"AltConvert_SingleInstance_IPC_{uid}"


DEFAULT_SERVER_NAME = _scoped_default_server_name()


class SingleInstanceServer(QLocalServer):
    """Receives file lists and commands from secondary launches / context menu."""

    files_received = Signal(list)
    action_received = Signal(str, list)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._pending_buffers: dict[QLocalSocket, tuple[bytearray, float]] = {}
        self._reap_timer = QTimer(self)
        self._reap_timer.setInterval(200)
        self._reap_timer.timeout.connect(self._reap_expired_sockets)
        self.newConnection.connect(self._on_new_connection)

    def start(self, server_name: str = DEFAULT_SERVER_NAME) -> bool:
        QLocalServer.removeServer(server_name)
        return self.listen(server_name)

    def close(self) -> None:
        self._reap_timer.stop()
        for sock in list(self._pending_buffers):
            self._finalize_socket(sock, emit_events=False)
        super().close()

    def handle_pending(self) -> None:
        if not self.hasPendingConnections():
            self.waitForNewConnection(50)
        self._on_new_connection()
        for sock in list(self._pending_buffers):
            if sock.bytesAvailable() == 0:
                sock.waitForReadyRead(40)
            self._drain_socket(sock)
            if sock in self._pending_buffers:
                self._finalize_socket(sock)

    def _on_new_connection(self) -> None:
        while self.hasPendingConnections():
            socket = self.nextPendingConnection()
            if socket is None:
                continue
            self._pending_buffers[socket] = (bytearray(), time.monotonic() + 1.5)
            socket.readyRead.connect(self._on_socket_ready_read)
            socket.disconnected.connect(self._on_socket_disconnected)
            self._drain_socket(socket)
            if self._pending_buffers and not self._reap_timer.isActive():
                self._reap_timer.start()

    def _on_socket_ready_read(self) -> None:
        socket = self.sender()
        if isinstance(socket, QLocalSocket):
            self._drain_socket(socket)

    def _on_socket_disconnected(self) -> None:
        socket = self.sender()
        if isinstance(socket, QLocalSocket):
            self._finalize_socket(socket)

    def _reap_expired_sockets(self) -> None:
        now = time.monotonic()
        for sock, (_buf, deadline) in list(self._pending_buffers.items()):
            if now >= deadline:
                self._finalize_socket(sock)
        if not self._pending_buffers:
            self._reap_timer.stop()

    def _drain_socket(self, socket: QLocalSocket) -> None:
        entry = self._pending_buffers.get(socket)
        if entry is None:
            return
        buf, _deadline = entry
        if socket.bytesAvailable() > 0:
            buf.extend(bytes(socket.readAll().data()))
        if b"\n" in buf or len(buf) >= 262_144:
            self._finalize_socket(socket)

    def _finalize_socket(self, socket: QLocalSocket, *, emit_events: bool = True) -> None:
        entry = self._pending_buffers.pop(socket, None)
        if not self._pending_buffers and self._reap_timer.isActive():
            self._reap_timer.stop()
        if entry is None:
            return
        buf, _deadline = entry
        try:
            socket.readyRead.disconnect(self._on_socket_ready_read)
        except (RuntimeError, TypeError):
            pass
        try:
            socket.disconnected.disconnect(self._on_socket_disconnected)
        except (RuntimeError, TypeError):
            pass
        if socket.bytesAvailable() > 0:
            buf.extend(bytes(socket.readAll().data()))
        raw_msg = bytes(buf).strip()
        ok = False
        if emit_events and raw_msg:
            try:
                payload = json.loads(raw_msg.decode("utf-8"))
                if isinstance(payload, dict):
                    action = str(payload.get("action", "open"))
                    files = [Path(p) for p in payload.get("files", []) if p]
                    if files or action != "activate":
                        self.files_received.emit(files)
                    self.action_received.emit(action, files)
                    ok = True
            except (UnicodeDecodeError, json.JSONDecodeError, TypeError):
                ok = False
        if socket.state() == QLocalSocket.LocalSocketState.ConnectedState:
            socket.write(b"ACK" if ok else b"ERR")
            socket.flush()
            socket.waitForBytesWritten(50)
        socket.close()


def send_files_to_running_instance(
    files: list[Path],
    action: str = "open",
    server_name: str = DEFAULT_SERVER_NAME,
    server_ref: SingleInstanceServer | None = None,
    retries: int = 1,
    retry_delay_ms: int = 120,
) -> bool:
    """Send file list to an existing AltConvert IPC server; return True on ACK."""
    attempts = max(1, int(retries))
    payload = (
        json.dumps(
            {"action": action, "files": [str(f) for f in files]},
            ensure_ascii=False,
        ).encode("utf-8")
        + b"\n"
    )
    for attempt in range(attempts):
        socket = QLocalSocket()
        socket.connectToServer(server_name)
        if not socket.waitForConnected(500):
            socket.close()
            if attempt + 1 < attempts:
                time.sleep(retry_delay_ms / 1000.0)
                continue
            return False

        socket.write(payload)
        socket.flush()
        socket.waitForBytesWritten(500)
        if server_ref is not None:
            server_ref.handle_pending()
        app = QCoreApplication.instance()
        deadline = time.monotonic() + 0.5
        while socket.bytesAvailable() < 3 and time.monotonic() < deadline:
            if app is not None:
                app.processEvents()
            if socket.bytesAvailable() >= 3:
                break
            socket.waitForReadyRead(15)
        ack = bytes(socket.readAll().data())
        socket.close()
        if ack.startswith(b"ACK"):
            return True
        if attempt + 1 < attempts:
            time.sleep(retry_delay_ms / 1000.0)
    return False
