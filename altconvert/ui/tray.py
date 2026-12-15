"""System tray icon, settings dialog, and Windows startup integration."""

from __future__ import annotations

import sys
import winreg
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QAction, QColor, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QSpinBox,
    QSystemTrayIcon,
    QVBoxLayout,
)

from altconvert.config import APP_NAME, AppConfig, _parse_pinned_targets, _sanitize_subfolder_name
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


class SettingsDialog(QDialog):
    """Settings dialog for Alt hold threshold, preferred document engine, and startup."""

    def __init__(
        self,
        config: AppConfig,
        registry: EngineRegistry,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"{APP_NAME} Ayarları")
        self.setMinimumWidth(360)
        self._config = config

        layout = QVBoxLayout(self)
        form = QFormLayout()

        self.hold_spin = QSpinBox(self)
        self.hold_spin.setRange(150, 1500)
        self.hold_spin.setSingleStep(50)
        self.hold_spin.setSuffix(" ms")
        self.hold_spin.setValue(config.alt_hold_ms)
        form.addRow("Alt basılı tutma süresi:", self.hold_spin)

        self.doc_combo = QComboBox(self)
        self.doc_combo.addItem("Otomatik (Office → WPS → LibreOffice)", "auto")
        self.doc_combo.addItem("Microsoft Office", "office_com")
        self.doc_combo.addItem("WPS Office", "wps_com")
        self.doc_combo.addItem("LibreOffice", "libreoffice")
        idx = self.doc_combo.findData(config.preferred_doc_engine)
        if idx >= 0:
            self.doc_combo.setCurrentIndex(idx)
        form.addRow("Tercih edilen belge motoru:", self.doc_combo)

        self.startup_check = QCheckBox("Windows başlangıcında otomatik başlat", self)
        self.startup_check.setChecked(config.start_with_windows)
        form.addRow(self.startup_check)

        self.right_alt_check = QCheckBox("Sağ Alt (AltGr) tuşunu da dinle", self)
        self.right_alt_check.setChecked(config.include_right_alt)
        form.addRow(self.right_alt_check)

        self.quality_spin = QSpinBox(self)
        self.quality_spin.setRange(60, 100)
        self.quality_spin.setSuffix(" %")
        self.quality_spin.setValue(config.image_quality)
        form.addRow("JPG / WEBP kalitesi:", self.quality_spin)

        self.pinned_edit = QLineEdit(self)
        self.pinned_edit.setText(", ".join(config.pinned_targets))
        self.pinned_edit.setPlaceholderText("pdf, webp, png, mp3")
        form.addRow("Sabitlenen hedefler (sıra):", self.pinned_edit)

        self.subfolder_check = QCheckBox("Çıktıları alt klasöre kaydet", self)
        self.subfolder_check.setChecked(config.output_to_subfolder)
        form.addRow(self.subfolder_check)

        self.subfolder_edit = QLineEdit(self)
        self.subfolder_edit.setText(config.subfolder_name)
        form.addRow("Alt klasör adı:", self.subfolder_edit)

        self.trash_check = QCheckBox(
            "Başarılı dönüşüm sonrası orijinali Çöp Kutusuna taşı", self
        )
        self.trash_check.setChecked(config.trash_original_after_convert)
        form.addRow(self.trash_check)

        layout.addLayout(form)

        # Engine status summary
        lines = []
        for eng in registry.all_engines():
            status = "Hazır" if registry.is_available(eng.id) else "Kurulu değil"
            lines.append(f"• {eng.display_name}: {status}")
        status_label = QLabel("<b>Algılanan Motorlar:</b><br>" + "<br>".join(lines), self)
        status_label.setTextFormat(Qt.TextFormat.RichText)
        layout.addWidget(status_label)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel,
            parent=self,
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def apply_to_config(self) -> AppConfig:
        self._config.alt_hold_ms = self.hold_spin.value()
        self._config.preferred_doc_engine = str(self.doc_combo.currentData())
        self._config.start_with_windows = self.startup_check.isChecked()
        self._config.include_right_alt = self.right_alt_check.isChecked()
        self._config.image_quality = self.quality_spin.value()
        self._config.pinned_targets = _parse_pinned_targets(self.pinned_edit.text())
        use_sub = self.subfolder_check.isChecked()
        self._config.output_to_subfolder = use_sub
        if use_sub:
            self._config.output_mode = "subfolder"
        elif self._config.output_mode == "subfolder":
            self._config.output_mode = "same"
        self._config.subfolder_name = _sanitize_subfolder_name(self.subfolder_edit.text())
        self._config.trash_original_after_convert = self.trash_check.isChecked()
        self._config.save()
        set_windows_startup(self._config.start_with_windows)
        return self._config


class AltConvertTray(QSystemTrayIcon):
    """System tray controller with Main Window, Screen OCR, Settings, and Quit."""

    main_window_requested = Signal()
    drop_window_requested = Signal()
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

        menu = QMenu()
        self._show_act = QAction(t("tray.open"), menu)
        self._show_act.triggered.connect(self.main_window_requested.emit)
        menu.addAction(self._show_act)

        self._ocr_act = QAction(self._screen_ocr_action_label(), menu)
        self._ocr_act.triggered.connect(self.screen_ocr_requested.emit)
        menu.addAction(self._ocr_act)

        self._settings_act = QAction(t("tray.settings"), menu)
        self._settings_act.triggered.connect(self.settings_requested.emit)
        menu.addAction(self._settings_act)

        self._refresh_act = QAction(t("tray.refresh"), menu)
        self._refresh_act.triggered.connect(self.refresh_requested.emit)
        menu.addAction(self._refresh_act)

        menu.addSeparator()
        self._quit_act = QAction(t("tray.quit"), menu)
        self._quit_act.triggered.connect(self.quit_requested.emit)
        menu.addAction(self._quit_act)

        self.setContextMenu(menu)
        self.apply_language()
        self.activated.connect(self._on_activated)

    def _on_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason in (
            QSystemTrayIcon.ActivationReason.DoubleClick,
            QSystemTrayIcon.ActivationReason.Trigger,
        ):
            self.main_window_requested.emit()

    def open_settings(self) -> None:
        dlg = SettingsDialog(self._config, self._registry)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            dlg.apply_to_config()
            self.settings_changed.emit()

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
