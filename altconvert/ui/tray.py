"""System tray icon and Windows startup integration."""

from __future__ import annotations

import sys
import winreg
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QAction, QColor, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import QMenu, QSystemTrayIcon

from altconvert.config import APP_NAME, AppConfig
from altconvert.engines import EngineRegistry
from altconvert.i18n import t
from altconvert.ui.theme import create_app_icon

RUN_REG_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"


def set_windows_startup(enabled: bool) -> None:
    """Register or remove AltConvert in HKCU Run registry key."""
    if getattr(sys, "frozen", False):
        cmd = f'"{sys.executable}" --minimized'
    else:
        main_py = Path(__file__).resolve().parents[2] / "main.py"
        cmd = f'"{sys.executable}" "{main_py}" --minimized'

    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER, RUN_REG_PATH, 0, winreg.KEY_SET_VALUE
        ) as key:
            if enabled:
                winreg.SetValueEx(key, APP_NAME, 0, winreg.REG_SZ, cmd)
            else:
                try:
                    winreg.DeleteValue(key, APP_NAME)
                except FileNotFoundError:
                    pass
    except OSError:
        pass


def create_tray_icon() -> QIcon:
    """Generate a clean vector-like tray icon without external asset files."""
    pm = QPixmap(64, 64)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setBrush(QColor(14, 165, 233))
    p.setPen(Qt.PenStyle.NoPen)
    p.drawEllipse(4, 4, 56, 56)
    p.setBrush(QColor(15, 23, 42))
    p.drawEllipse(20, 20, 24, 24)
    p.end()
    return QIcon(pm)


class AltConvertTray(QSystemTrayIcon):
    """System tray controller with Main Window, Screen OCR, Settings, and Quit."""

    main_window_requested = Signal()
    screen_ocr_requested = Signal()
    settings_requested = Signal()
    settings_changed = Signal()
    refresh_requested = Signal()
    quit_requested = Signal()

    def __init__(
        self,
        config: AppConfig,
        registry: EngineRegistry,
        parent=None,
    ) -> None:
        super().__init__(create_app_icon(), parent)
        self._config = config
        self._registry = registry

        self._menu = QMenu()
        self._show_act = QAction(t("tray.open"), self._menu)
        self._show_act.triggered.connect(self.main_window_requested.emit)
        self._menu.addAction(self._show_act)

        self._ocr_act = QAction(self._screen_ocr_action_label(), self._menu)
        self._ocr_act.triggered.connect(self.screen_ocr_requested.emit)
        self._menu.addAction(self._ocr_act)

        self._settings_act = QAction(t("tray.settings"), self._menu)
        self._settings_act.triggered.connect(self.settings_requested.emit)
        self._menu.addAction(self._settings_act)

        self._refresh_act = QAction(t("tray.refresh"), self._menu)
        self._refresh_act.triggered.connect(self.refresh_requested.emit)
        self._menu.addAction(self._refresh_act)

        self._menu.addSeparator()
        self._quit_act = QAction(t("tray.quit"), self._menu)
        self._quit_act.triggered.connect(self.quit_requested.emit)
        self._menu.addAction(self._quit_act)

        self.setContextMenu(self._menu)
        self.apply_language()
        self.activated.connect(self._on_activated)

    def _on_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason in (
            QSystemTrayIcon.ActivationReason.DoubleClick,
            QSystemTrayIcon.ActivationReason.Trigger,
        ):
            self.main_window_requested.emit()

    def open_settings(self) -> None:
        self.settings_requested.emit()

    def _screen_ocr_action_label(self) -> str:
        hk = self._config.screen_ocr_hotkey
        base = t("tray.screen_ocr")
        if hk and hk != "none":
            return f"{base} ({hk})..."
        return f"{base}..."

    def apply_language(self) -> None:
        self.setToolTip(t("tray.tooltip", app=APP_NAME))
        self._show_act.setText(t("tray.open"))
        self._ocr_act.setText(self._screen_ocr_action_label())
        self._settings_act.setText(t("tray.settings"))
        self._refresh_act.setText(t("tray.refresh"))
        self._quit_act.setText(t("tray.quit"))

    def refresh_shortcuts(self) -> None:
        self._ocr_act.setText(self._screen_ocr_action_label())

    def notify(self, title: str, message: str, error: bool = False) -> None:
        icon = (
            QSystemTrayIcon.MessageIcon.Critical
            if error
            else QSystemTrayIcon.MessageIcon.Information
        )
        self.showMessage(title, message, icon, 3500)
