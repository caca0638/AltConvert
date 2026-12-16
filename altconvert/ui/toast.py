"""In-app floating toast notification overlay for MainWindow."""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QEasingCurve, QPropertyAnimation, Qt, QTimer
from PySide6.QtWidgets import (
    QFrame,
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QWidget,
)

from altconvert.ui.theme import get_palette


class InAppToast(QFrame):
    """Non-blocking toast card anchored to the bottom-right corner of its parent."""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("InAppToast")
        self._theme = "dark"
        self._action_cb: Callable[[], None] | None = None

        lay = QHBoxLayout(self)
        lay.setContentsMargins(14, 10, 10, 10)
        lay.setSpacing(10)

        self._msg_lbl = QLabel("", self)
        self._msg_lbl.setWordWrap(True)
        self._msg_lbl.setMaximumWidth(320)
        lay.addWidget(self._msg_lbl, stretch=1)

        self._action_btn = QPushButton("", self)
        self._action_btn.setProperty("primary", "true")
        self._action_btn.setVisible(False)
        self._action_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._action_btn.clicked.connect(self._trigger_action)
        lay.addWidget(self._action_btn)

        self._close_btn = QPushButton("×", self)
        self._close_btn.setFixedSize(24, 24)
        self._close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._close_btn.setStyleSheet(
            "background: transparent; padding: 0; border: none; font-size: 15px;"
        )
        self._close_btn.clicked.connect(self.dismiss)
        lay.addWidget(self._close_btn)

        self._opacity = QGraphicsOpacityEffect(self)
        self._opacity.setOpacity(1.0)
        self.setGraphicsEffect(self._opacity)

        self._fade_anim = QPropertyAnimation(self._opacity, b"opacity", self)
        self._fade_anim.setDuration(180)
        self._fade_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._fade_anim.finished.connect(self._on_anim_finished)
        self._hiding = False

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.dismiss)

        self.setVisible(False)
        self._apply_kind_style("info")

    def set_theme(self, theme: str) -> None:
        self._theme = theme
        self._apply_kind_style(getattr(self, "_kind", "info"))

    def _apply_kind_style(self, kind: str) -> None:
        self._kind = kind
        pal = get_palette(self._theme)
        accent_map = {
            "success": pal.success,
            "error": pal.danger,
            "warning": pal.warning,
            "info": pal.accent,
        }
        accent = accent_map.get(kind, pal.accent)
        self.setStyleSheet(
            f"QFrame#InAppToast {{"
            f"  background-color: {pal.card_bg};"
            f"  border: 1px solid {pal.border};"
            f"  border-left: 4px solid {accent};"
            f"  border-radius: 10px;"
            f"}}"
        )

    def show_toast(
        self,
        message: str,
        *,
        kind: str = "info",
        action_text: str = "",
        action_callback: Callable[[], None] | None = None,
        duration_ms: int = 3800,
    ) -> None:
        self._timer.stop()
        self._fade_anim.stop()
        self._hiding = False
        self._apply_kind_style(kind)
        self._msg_lbl.setText(message)
        self._action_cb = action_callback
        if action_text and action_callback is not None:
            self._action_btn.setText(action_text)
            self._action_btn.setVisible(True)
        else:
            self._action_btn.setVisible(False)

        self.adjustSize()
        self.reposition()
        self.raise_()
        self._opacity.setOpacity(0.0)
        self.setVisible(True)
        self._fade_anim.setStartValue(0.0)
        self._fade_anim.setEndValue(1.0)
        self._fade_anim.start()
        if duration_ms > 0:
            self._timer.start(duration_ms)

    def reposition(self) -> None:
        parent = self.parentWidget()
        if parent is None:
            return
        self.adjustSize()
        w = min(max(240, self.sizeHint().width()), max(240, parent.width() - 36))
        h = self.sizeHint().height()
        self.resize(w, h)
        self.move(max(16, parent.width() - w - 20), max(16, parent.height() - h - 20))

    def dismiss(self) -> None:
        self._timer.stop()
        if not self.isVisible() or self._hiding:
            return
        self._hiding = True
        self._fade_anim.stop()
        self._fade_anim.setStartValue(self._opacity.opacity())
        self._fade_anim.setEndValue(0.0)
        self._fade_anim.start()

    def _on_anim_finished(self) -> None:
        if self._hiding:
            self._hiding = False
            self.setVisible(False)

    def _trigger_action(self) -> None:
        cb = self._action_cb
        self.dismiss()
        if cb is not None:
            cb()
