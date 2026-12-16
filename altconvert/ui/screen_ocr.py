"""Fullscreen region capture overlay and QImage->PIL converter for Screen OCR."""

from __future__ import annotations

from PIL import Image
from PySide6.QtCore import QPoint, QRect, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QCursor,
    QGuiApplication,
    QImage,
    QKeyEvent,
    QMouseEvent,
    QPainter,
    QPaintEvent,
    QPen,
    QPixmap,
)
from PySide6.QtWidgets import QWidget

from altconvert.i18n import t


def qimage_to_pil(qimg: QImage) -> Image.Image:
    """Convert any QImage into an RGB PIL Image safely without buffer aliasing."""
    rgba = qimg.convertToFormat(QImage.Format.Format_RGBA8888)
    ptr = rgba.constBits()
    raw = bytes(ptr)[: rgba.sizeInBytes()]
    return Image.frombytes(
        "RGBA",
        (rgba.width(), rgba.height()),
        raw,
        "raw",
        "RGBA",
        rgba.bytesPerLine(),
    ).convert("RGB")


def grab_virtual_desktop_pixmap() -> tuple[QPixmap, QRect]:
    """Capture the entire virtual desktop across monitors into a single QPixmap."""
    screens = QGuiApplication.screens()
    if not screens:
        return QPixmap(), QRect(0, 0, 800, 600)

    virtual_rect = screens[0].geometry()
    for scr in screens[1:]:
        virtual_rect = virtual_rect.united(scr.geometry())

    max_dpr = max((scr.devicePixelRatio() for scr in screens), default=1.0)
    canvas = QPixmap(
        max(1, round(virtual_rect.width() * max_dpr)),
        max(1, round(virtual_rect.height() * max_dpr)),
    )
    canvas.setDevicePixelRatio(max_dpr)
    canvas.fill(Qt.GlobalColor.black)

    painter = QPainter(canvas)
    try:
        for scr in screens:
            geom = scr.geometry()
            grab = scr.grabWindow(0)
            if not grab.isNull():
                target = geom.translated(-virtual_rect.topLeft())
                painter.drawPixmap(target, grab)
    finally:
        painter.end()

    return canvas, virtual_rect


class ScreenCaptureOverlay(QWidget):
    """Frameless top-most overlay allowing rectangular drag selection for OCR."""

    region_captured = Signal(object)  # PIL.Image.Image
    capture_cancelled = Signal()

    def __init__(
        self,
        backdrop: QPixmap | None = None,
        virtual_rect: QRect | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        self.setCursor(Qt.CursorShape.CrossCursor)

        if backdrop is None or virtual_rect is None:
            backdrop, virtual_rect = grab_virtual_desktop_pixmap()
        self._backdrop = backdrop
        self._virtual_rect = virtual_rect
        self._origin: QPoint | None = None
        self._current: QPoint | None = None
        self._dragging = False
        self._finished = False

        self.setGeometry(self._virtual_rect)

    def start_capture(self) -> None:
        """Display the frozen desktop overlay fullscreen and focus it."""
        self.show()
        self.raise_()
        self.activateWindow()
        self.setFocus()

    def _selection_rect(self) -> QRect:
        if self._origin is None or self._current is None:
            return QRect()
        return QRect(self._origin, self._current).normalized()

    def paintEvent(self, _event: QPaintEvent) -> None:
        painter = QPainter(self)
        if not self._backdrop.isNull():
            painter.drawPixmap(self.rect(), self._backdrop)

        # Dimmed mask across the captured backdrop
        dim = QColor(10, 15, 28, 130)
        sel = self._selection_rect()
        if sel.isValid() and sel.width() >= 2 and sel.height() >= 2:
            # Draw dimmed areas around the bright selected window
            painter.fillRect(0, 0, self.width(), sel.top(), dim)
            painter.fillRect(
                0, sel.bottom() + 1, self.width(), self.height() - sel.bottom() - 1, dim
            )
            painter.fillRect(0, sel.top(), sel.left(), sel.height(), dim)
            painter.fillRect(
                sel.right() + 1, sel.top(), self.width() - sel.right() - 1, sel.height(), dim
            )

            pen = QPen(QColor(14, 165, 233), 2)
            painter.setPen(pen)
            painter.drawRect(sel)

            badge = f"{sel.width()} × {sel.height()} px"
            badge_w = 132
            badge_x = max(4, min(sel.left(), self.width() - badge_w - 4))
            badge_y = max(4, sel.top() - 26)
            badge_rect = QRect(badge_x, badge_y, badge_w, 22)
            painter.fillRect(badge_rect, QColor(15, 23, 42, 220))
            painter.setPen(QColor(248, 250, 252))
            painter.drawText(badge_rect, Qt.AlignmentFlag.AlignCenter, badge)
        else:
            painter.fillRect(self.rect(), dim)
            scr = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
            if scr is not None:
                local_scr = scr.geometry().translated(-self._virtual_rect.topLeft())
                hint_rect = QRect(local_scr.left(), local_scr.top() + 24, local_scr.width(), 32)
            else:
                hint_rect = QRect(0, 24, self.width(), 32)
            painter.setPen(QColor(248, 250, 252))
            painter.drawText(
                hint_rect,
                Qt.AlignmentFlag.AlignCenter,
                t("screen_ocr.hint"),
            )
        painter.end()

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.RightButton:
            self._cancel()
            return
        if event.button() == Qt.MouseButton.LeftButton:
            pt = event.position().toPoint()
            self._origin = pt
            self._current = pt
            self._dragging = True
            self.update()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._dragging:
            self._current = event.position().toPoint()
            self.update()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() != Qt.MouseButton.LeftButton or not self._dragging:
            return
        self._dragging = False
        self._current = event.position().toPoint()
        sel = self._selection_rect()
        if sel.width() < 8 or sel.height() < 8:
            self._cancel()
            return

        pil_img = self._crop_region_to_pil(sel)
        self._finished = True
        self.close()
        if pil_img is not None:
            self.region_captured.emit(pil_img)
        else:
            self.capture_cancelled.emit()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self._cancel()
            return
        super().keyPressEvent(event)

    def closeEvent(self, event) -> None:
        if not self._finished:
            self._finished = True
            self._dragging = False
            self.capture_cancelled.emit()
        super().closeEvent(event)

    def _cancel(self) -> None:
        self._dragging = False
        if not self._finished:
            self._finished = True
            self.capture_cancelled.emit()
        self.close()

    def _crop_region_to_pil(self, sel: QRect) -> Image.Image | None:
        if self._backdrop.isNull():
            return None
        scale_x = self._backdrop.width() / max(1, self.width())
        scale_y = self._backdrop.height() / max(1, self.height())
        phys = QRect(
            max(0, round(sel.x() * scale_x)),
            max(0, round(sel.y() * scale_y)),
            max(1, round(sel.width() * scale_x)),
            max(1, round(sel.height() * scale_y)),
        ).intersected(self._backdrop.rect())
        if phys.width() < 4 or phys.height() < 4:
            return None
        cropped = self._backdrop.copy(phys)
        return qimage_to_pil(cropped.toImage())
