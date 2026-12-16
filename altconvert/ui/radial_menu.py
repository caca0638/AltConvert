"""Frameless, transparent, cursor-centered radial menu widget."""

from __future__ import annotations

import math
from dataclasses import dataclass

from PySide6.QtCore import (
    Property,
    QEasingCurve,
    QPoint,
    QPointF,
    QPropertyAnimation,
    QRectF,
    Qt,
    QTimer,
    Signal,
)
from PySide6.QtGui import (
    QColor,
    QCursor,
    QFont,
    QFontMetrics,
    QGuiApplication,
    QPainter,
    QPainterPath,
    QPen,
)
from PySide6.QtWidgets import QWidget

from altconvert.i18n import t
from altconvert.ui.theme import get_format_accent


@dataclass(frozen=True)
class RadialSlice:
    """Represents a single target format slice in the radial menu."""

    ext: str
    enabled: bool = True
    engine_name: str = ""
    missing_engine: str = ""
    tooltip: str = ""
    action: str = "convert"  # "convert" | "merge_pdf"
    label: str = ""

    @property
    def display_label(self) -> str:
        return self.label or self.ext.upper()


class RadialMenu(QWidget):
    """Transparent always-on-top circular radial menu centered on cursor."""

    slice_selected = Signal(object)
    cancelled = Signal()

    OUTER_RADIUS = 152
    INNER_RADIUS = 48
    HOVER_POP = 8
    PADDING = 28
    GAP_DEGREES = 3.0

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setMouseTracking(True)

        size = (self.OUTER_RADIUS + self.HOVER_POP + self.PADDING) * 2
        self.setFixedSize(size, size)

        self._slices: list[RadialSlice] = []
        self._center_label: str = ""
        self._theme: str = "dark"
        self._hovered_index: int | None = None
        self._anim_progress: float = 0.0

        self._anim = QPropertyAnimation(self, b"animProgress", self)
        self._anim.setDuration(130)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)

        # Poll global cursor while visible so hover works smoothly without stealing focus.
        self._cursor_timer = QTimer(self)
        self._cursor_timer.setInterval(16)
        self._cursor_timer.timeout.connect(self._poll_cursor)

    def _get_anim_progress(self) -> float:
        return self._anim_progress

    def _set_anim_progress(self, value: float) -> None:
        self._anim_progress = value
        self.update()

    animProgress = Property(float, _get_anim_progress, _set_anim_progress)

    @property
    def hovered_index(self) -> int | None:
        return self._hovered_index

    def set_theme(self, theme: str) -> None:
        self._theme = "light" if str(theme).lower() == "light" else "dark"
        self.update()

    def clamp_to_screen(self, target_top_left: QPoint, anchor_pos: QPoint) -> QPoint:
        """Clamp widget top-left into the available geometry of anchor_pos's screen."""
        screen = QGuiApplication.screenAt(anchor_pos) or QGuiApplication.primaryScreen()
        if screen is None:
            return target_top_left
        avail = screen.availableGeometry()
        x = max(avail.left(), min(target_top_left.x(), avail.right() - self.width() + 1))
        y = max(avail.top(), min(target_top_left.y(), avail.bottom() - self.height() + 1))
        return QPoint(x, y)

    def show_at(
        self,
        global_pos: QPoint,
        slices: list[RadialSlice],
        center_label: str = "",
    ) -> None:
        """Show the radial menu centered near global_pos, clamped to screen bounds."""
        self._slices = list(slices)
        self._center_label = center_label
        self._hovered_index = None

        half_w = self.width() // 2
        half_h = self.height() // 2
        desired = QPoint(global_pos.x() - half_w, global_pos.y() - half_h)
        self.move(self.clamp_to_screen(desired, global_pos))

        self._anim.stop()
        self._anim.setStartValue(0.0)
        self._anim.setEndValue(1.0)
        self.show()
        self.raise_()
        self._anim.start()
        self._cursor_timer.start()

    def hide_menu(self) -> None:
        """Hide the radial menu and stop cursor polling."""
        self._cursor_timer.stop()
        self._anim.stop()
        self._hovered_index = None
        self.hide()

    def hideEvent(self, event) -> None:
        self._cursor_timer.stop()
        super().hideEvent(event)

    def select_current(self) -> RadialSlice | None:
        """Return and emit the currently hovered slice if any, else None."""
        self._poll_cursor()
        idx = self._hovered_index
        self.hide_menu()
        if idx is not None and 0 <= idx < len(self._slices):
            chosen = self._slices[idx]
            self.slice_selected.emit(chosen)
            return chosen
        self.cancelled.emit()
        return None

    def slice_index_at_local(self, local_pos: QPointF) -> int | None:
        """Return the slice index under local_pos, or None if in dead-zone/outside."""
        if not self._slices:
            return None

        cx = self.width() / 2.0
        cy = self.height() / 2.0
        dx = local_pos.x() - cx
        dy = local_pos.y() - cy
        dist = math.hypot(dx, dy)

        if dist < self.INNER_RADIUS or dist > (self.OUTER_RADIUS + self.HOVER_POP + 24):
            return None

        # Angle in degrees clockwise starting from top (-90 deg in standard math).
        angle = (math.degrees(math.atan2(dy, dx)) + 90.0) % 360.0
        step = 360.0 / len(self._slices)
        idx = int(angle // step) % len(self._slices)
        return idx

    def _poll_cursor(self) -> None:
        if not self.isVisible():
            return
        local = self.mapFromGlobal(QCursor.pos())
        new_idx = self.slice_index_at_local(QPointF(local))
        if new_idx != self._hovered_index:
            self._hovered_index = new_idx
            self.update()

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            idx = self.slice_index_at_local(event.position())
            if idx is not None:
                self._hovered_index = idx
                self.select_current()
            else:
                self.hide_menu()
                self.cancelled.emit()
        elif event.button() == Qt.MouseButton.RightButton:
            self.hide_menu()
            self.cancelled.emit()

    def _build_donut_slice_path(
        self,
        center: QPointF,
        inner_r: float,
        outer_r: float,
        start_deg_cw_top: float,
        span_deg: float,
    ) -> QPainterPath:
        """Build an annular sector path. Angles are clockwise from 12 o'clock."""
        # Qt drawArc / arcTo uses 0 deg = 3 o'clock, counter-clockwise positive.
        qt_start = 90.0 - start_deg_cw_top
        qt_span = -span_deg

        outer_rect = QRectF(
            center.x() - outer_r,
            center.y() - outer_r,
            outer_r * 2.0,
            outer_r * 2.0,
        )
        inner_rect = QRectF(
            center.x() - inner_r,
            center.y() - inner_r,
            inner_r * 2.0,
            inner_r * 2.0,
        )

        path = QPainterPath()
        start_rad = math.radians(start_deg_cw_top - 90.0)
        path.moveTo(
            center.x() + inner_r * math.cos(start_rad),
            center.y() + inner_r * math.sin(start_rad),
        )
        path.arcTo(outer_rect, qt_start, qt_span)
        path.arcTo(inner_rect, qt_start + qt_span, -qt_span)
        path.closeSubpath()
        return path

    def paintEvent(self, event) -> None:
        if not self._slices:
            return

        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)

        scale = 0.72 + 0.28 * self._anim_progress
        painter.setOpacity(max(0.05, min(1.0, self._anim_progress)))

        center = QPointF(self.width() / 2.0, self.height() / 2.0)
        painter.translate(center)
        painter.scale(scale, scale)
        painter.translate(-center)

        n = len(self._slices)
        step = 360.0 / n
        gap = self.GAP_DEGREES if n > 1 else 0.0

        for i, sl in enumerate(self._slices):
            is_hovered = i == self._hovered_index
            start_deg = i * step + gap / 2.0
            span_deg = step - gap
            mid_deg = start_deg + span_deg / 2.0
            mid_rad = math.radians(mid_deg - 90.0)

            pop = self.HOVER_POP if is_hovered else 0.0
            slice_center = QPointF(
                center.x() + pop * math.cos(mid_rad),
                center.y() + pop * math.sin(mid_rad),
            )

            path = self._build_donut_slice_path(
                slice_center,
                self.INNER_RADIUS + 4,
                self.OUTER_RADIUS,
                start_deg,
                span_deg,
            )

            is_light = self._theme == "light"
            accent_color = QColor(get_format_accent(sl.ext, sl.action))
            if not sl.enabled:
                if is_light:
                    fill = (
                        QColor(226, 232, 240, 225)
                        if not is_hovered
                        else QColor(203, 213, 225, 240)
                    )
                    border = QColor(148, 163, 184, 180)
                    text_color = QColor(100, 116, 139)
                else:
                    fill = QColor(45, 48, 56, 200) if not is_hovered else QColor(68, 72, 84, 225)
                    border = QColor(110, 118, 130, 140)
                    text_color = QColor(156, 163, 175)
            elif is_hovered:
                fill = QColor(accent_color.red(), accent_color.green(), accent_color.blue(), 238)
                border = QColor(255, 255, 255, 235)
                lum = (
                    0.299 * accent_color.red()
                    + 0.587 * accent_color.green()
                    + 0.114 * accent_color.blue()
                )
                text_color = QColor(15, 23, 42) if lum > 165 else QColor(255, 255, 255)
            else:
                if is_light:
                    fill = QColor(255, 255, 255, 242)
                    border = QColor(148, 163, 184, 220)
                    text_color = QColor(15, 23, 42)
                else:
                    fill = QColor(24, 28, 36, 228)
                    border = QColor(71, 85, 105, 190)
                    text_color = QColor(241, 245, 249)

            if is_hovered and sl.enabled:
                glow = QColor(accent_color.red(), accent_color.green(), accent_color.blue(), 75)
                painter.setPen(QPen(glow, 6.0))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawPath(path)

            painter.setPen(QPen(border, 1.5))
            painter.setBrush(fill)
            painter.drawPath(path)

            if sl.enabled and not is_hovered:
                rim_path = self._build_donut_slice_path(
                    slice_center,
                    self.OUTER_RADIUS - 4.0,
                    self.OUTER_RADIUS,
                    start_deg,
                    span_deg,
                )
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(
                    QColor(accent_color.red(), accent_color.green(), accent_color.blue(), 215)
                )
                painter.drawPath(rim_path)

            # Label inside the slice
            label_r = (self.INNER_RADIUS + 4 + self.OUTER_RADIUS) / 2.0
            lx = slice_center.x() + label_r * math.cos(mid_rad)
            ly = slice_center.y() + label_r * math.sin(mid_rad)

            label_text = sl.display_label if sl.enabled else f"{sl.display_label} ↓"
            if len(label_text) >= 8 or n >= 10:
                font_pt = 8
            elif len(sl.display_label) <= 4:
                font_pt = 10
            else:
                font_pt = 9
            font = QFont("Segoe UI", font_pt, QFont.Weight.Bold)
            painter.setFont(font)
            painter.setPen(text_color)

            fm = QFontMetrics(font)
            tw = max(72.0, min(116.0, float(fm.horizontalAdvance(label_text)) + 10.0))
            text_rect = QRectF(lx - tw / 2.0, ly - 14, tw, 28)
            painter.drawText(text_rect, Qt.AlignmentFlag.AlignCenter, label_text)

        # Center hub
        hub_rect = QRectF(
            center.x() - self.INNER_RADIUS,
            center.y() - self.INNER_RADIUS,
            self.INNER_RADIUS * 2.0,
            self.INNER_RADIUS * 2.0,
        )
        is_light = self._theme == "light"
        painter.setPen(
            QPen(
                QColor(148, 163, 184, 220) if is_light else QColor(71, 85, 105, 210),
                1.5,
            )
        )
        painter.setBrush(
            QColor(248, 250, 252, 248) if is_light else QColor(15, 23, 42, 240)
        )
        painter.drawEllipse(hub_rect)

        hovered_slice = (
            self._slices[self._hovered_index]
            if self._hovered_index is not None
            else None
        )
        if hovered_slice is None:
            raw_title = self._center_label or t("nav.convert")
            hub_sub = t("radial.cancel_hint")
            title_color = QColor(15, 23, 42) if is_light else QColor(226, 232, 240)
            sub_color = QColor(100, 116, 139) if is_light else QColor(148, 163, 184)
        elif not hovered_slice.enabled:
            raw_title = hovered_slice.display_label
            hub_sub = hovered_slice.tooltip or t("engines.install")
            title_color = QColor(217, 119, 6) if is_light else QColor(251, 191, 36)
            sub_color = QColor(180, 83, 9) if is_light else QColor(253, 224, 71)
        else:
            src_ext = ""
            if self._center_label and "." in self._center_label and " " not in self._center_label:
                cand_ext = self._center_label.rsplit(".", 1)[-1].upper()
                if 1 <= len(cand_ext) <= 5 and cand_ext.isalnum():
                    src_ext = cand_ext
            raw_title = (
                f"{src_ext} → {hovered_slice.display_label}"
                if src_ext
                else f"→ {hovered_slice.display_label}"
            )
            hub_sub = (
                hovered_slice.engine_name
                or hovered_slice.tooltip
                or t("convert.status_ready")
            )
            hov_accent = QColor(get_format_accent(hovered_slice.ext, hovered_slice.action))
            title_color = hov_accent.darker(115) if is_light else hov_accent.lighter(120)
            sub_color = QColor(51, 65, 85) if is_light else QColor(203, 213, 225)

        title_font = QFont("Segoe UI", 9, QFont.Weight.Bold)
        elided_title = QFontMetrics(title_font).elidedText(
            raw_title, Qt.TextElideMode.ElideMiddle, 82
        )
        painter.setFont(title_font)
        painter.setPen(title_color)
        painter.drawText(
            QRectF(center.x() - 42, center.y() - 20, 84, 22),
            Qt.AlignmentFlag.AlignCenter,
            elided_title,
        )
        sub_font = QFont("Segoe UI", 6)
        elided_sub = QFontMetrics(sub_font).elidedText(
            hub_sub, Qt.TextElideMode.ElideRight, 84
        )
        painter.setFont(sub_font)
        painter.setPen(sub_color)
        painter.drawText(
            QRectF(center.x() - 44, center.y() + 2, 88, 18),
            Qt.AlignmentFlag.AlignCenter,
            elided_sub,
        )
