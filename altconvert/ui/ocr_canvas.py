"""Interactive Adobe-style zoomable/pannable OCR photo & PDF-page selection canvas."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from PIL import Image
from PySide6.QtCore import QPoint, QPointF, QRect, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (
    QBrush,
    QColor,
    QDragEnterEvent,
    QDragMoveEvent,
    QDropEvent,
    QFont,
    QImage,
    QKeyEvent,
    QMouseEvent,
    QPainter,
    QPen,
    QPixmap,
    QResizeEvent,
    QTransform,
    QWheelEvent,
)
from PySide6.QtWidgets import (
    QCheckBox,
    QFrame,
    QGraphicsItem,
    QGraphicsPixmapItem,
    QGraphicsRectItem,
    QGraphicsScene,
    QGraphicsSimpleTextItem,
    QGraphicsView,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from altconvert.i18n import get_language, t


def _format_pct(pct: int) -> str:
    return f"%{pct}" if get_language() == "tr" else f"{pct}%"


def pil_to_qpixmap(img: Image.Image) -> QPixmap:
    """Convert any PIL Image cleanly into a Qt QPixmap."""
    rgba = img.convert("RGBA")
    data = rgba.tobytes("raw", "RGBA")
    qimg = QImage(data, rgba.width, rgba.height, QImage.Format.Format_RGBA8888)
    return QPixmap.fromImage(qimg.copy())


class _CanvasGraphicsView(QGraphicsView):
    """QGraphicsView with wheel zoom, Space/Middle/Right pan, and Left-drag region selection."""

    file_dropped = Signal(object)  # Path
    region_drawn = Signal(object)  # QRect in source image pixels
    queued_regions_changed = Signal(int)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._scene = QGraphicsScene(self)
        self.setScene(self._scene)

        self.setRenderHints(
            QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform
        )
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setResizeAnchor(QGraphicsView.ViewportAnchor.AnchorViewCenter)
        self.setDragMode(QGraphicsView.DragMode.NoDrag)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAcceptDrops(True)
        if self.viewport() is not None:
            self.viewport().setAcceptDrops(False)
            self.viewport().setMouseTracking(True)

        self.apply_theme("dark")

        self._pixmap_item = QGraphicsPixmapItem()
        self._pixmap_item.setZValue(0)
        self._scene.addItem(self._pixmap_item)

        self._img_w = 0
        self._img_h = 0
        self._fit_active = True
        self._multi_select = False
        self._space_held = False

        # Drag states
        self._selecting = False
        self._select_origin_scene = QPointF()
        self._select_origin_view = QPoint()
        self._rubber_item: QGraphicsRectItem | None = None
        self._rubber_badge_bg: QGraphicsRectItem | None = None
        self._rubber_badge: QGraphicsSimpleTextItem | None = None

        self._panning = False
        self._pan_start_view = QPoint()
        self._pan_press_button: Qt.MouseButton | None = None
        self._pan_moved = False

        # Region lists in source image pixel coordinates
        self._queued_rects: list[QRect] = []
        self._completed_rects: list[QRect] = []
        self._processing_rect: QRect | None = None
        self._overlay_items: list[QGraphicsItem] = []

        self._placeholder_lbl = QLabel(t("ocr.canvas_placeholder"), self)
        self._placeholder_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._placeholder_lbl.setWordWrap(True)
        self._placeholder_lbl.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self._placeholder_lbl.setStyleSheet("color: #94a3b8; font-size: 13px; padding: 16px;")

        self.zoom_changed_callback: Callable[[float], None] | None = None

    def apply_theme(self, theme: str) -> None:
        if str(theme).lower() == "light":
            self.setStyleSheet(
                "QGraphicsView { background: #f8fafc; border: 1px solid #cbd5e1;"
                " border-radius: 8px; }"
            )
            if hasattr(self, "_placeholder_lbl"):
                self._placeholder_lbl.setStyleSheet(
                    "color: #475569; font-size: 13px; padding: 16px;"
                )
        else:
            self.setStyleSheet(
                "QGraphicsView { background: #0d1322; border: 1px solid #263147;"
                " border-radius: 8px; }"
            )
            if hasattr(self, "_placeholder_lbl"):
                self._placeholder_lbl.setStyleSheet(
                    "color: #94a3b8; font-size: 13px; padding: 16px;"
                )

    # --- Public helpers ---

    def has_image(self) -> bool:
        return self._img_w > 0 and self._img_h > 0

    def source_size(self) -> tuple[int, int]:
        return (self._img_w, self._img_h)

    def current_zoom(self) -> float:
        return float(self.transform().m11())

    def set_multi_select(self, enabled: bool) -> None:
        self._multi_select = bool(enabled)

    def queued_regions(self) -> list[QRect]:
        return list(self._queued_rects)

    def set_image_pixmap(
        self,
        pixmap: QPixmap | None,
        *,
        source_size: tuple[int, int] | None = None,
        reset_fit: bool = True,
        clear_marks: bool = True,
    ) -> None:
        self._clear_rubber_band()
        if clear_marks:
            self._queued_rects.clear()
            self._completed_rects.clear()
            self._processing_rect = None
            self.queued_regions_changed.emit(0)

        if pixmap is None or pixmap.isNull():
            self._pixmap_item.setPixmap(QPixmap())
            self._pixmap_item.setTransform(QTransform())
            self._img_w = 0
            self._img_h = 0
            self._scene.setSceneRect(0, 0, 1, 1)
            self._redraw_overlays()
            self._placeholder_lbl.show()
            self._reposition_placeholder()
            self._notify_zoom()
            return

        w, h = source_size if source_size is not None else (pixmap.width(), pixmap.height())
        self._img_w = max(1, int(w))
        self._img_h = max(1, int(h))

        self._pixmap_item.setPixmap(pixmap)
        if pixmap.width() != self._img_w or pixmap.height() != self._img_h:
            sx = self._img_w / max(1, pixmap.width())
            sy = self._img_h / max(1, pixmap.height())
            self._pixmap_item.setTransform(QTransform.fromScale(sx, sy))
        else:
            self._pixmap_item.setTransform(QTransform())

        self._scene.setSceneRect(0, 0, self._img_w, self._img_h)
        self._placeholder_lbl.hide()
        self._redraw_overlays()

        if self.viewport() is not None:
            self.viewport().setCursor(Qt.CursorShape.CrossCursor)

        if reset_fit:
            self._fit_active = True
            self.fit_to_view()
            QTimer.singleShot(0, self._fit_if_still_auto)

    def _fit_if_still_auto(self) -> None:
        if self._fit_active and self.has_image():
            self.fit_to_view()

    def fit_to_view(self) -> None:
        if not self.has_image():
            return
        self._fit_active = True
        vp = self.viewport()
        if vp is not None and (vp.width() < 20 or vp.height() < 20):
            return
        self.resetTransform()
        self.fitInView(
            QRectF(0, 0, self._img_w, self._img_h), Qt.AspectRatioMode.KeepAspectRatio
        )
        self._notify_zoom()

    def set_zoom(self, zoom: float) -> None:
        if not self.has_image():
            return
        clamped = max(0.08, min(8.0, float(zoom)))
        self._fit_active = False
        self.resetTransform()
        self.scale(clamped, clamped)
        self._notify_zoom()

    def step_zoom(self, factor: float) -> None:
        if not self.has_image():
            return
        cur = self.current_zoom()
        target = max(0.08, min(8.0, cur * factor))
        ratio = target / max(1e-4, cur)
        self._fit_active = False
        self.scale(ratio, ratio)
        self._notify_zoom()

    def set_processing_region(self, rect: QRect | None) -> None:
        self._processing_rect = rect
        self._redraw_overlays()

    def mark_region_completed(self, rect: QRect) -> None:
        if self._processing_rect == rect:
            self._processing_rect = None
        self._completed_rects.append(rect)
        self._redraw_overlays()

    def clear_queued_regions(self) -> None:
        self._queued_rects.clear()
        self._redraw_overlays()
        self.queued_regions_changed.emit(0)

    def clear_all_marks(self) -> None:
        self._queued_rects.clear()
        self._completed_rects.clear()
        self._processing_rect = None
        self._redraw_overlays()
        self.queued_regions_changed.emit(0)

    # --- Internals ---

    def _notify_zoom(self) -> None:
        if self.zoom_changed_callback is not None:
            self.zoom_changed_callback(self.current_zoom() if self.has_image() else 1.0)

    def _reposition_placeholder(self) -> None:
        vp = self.viewport()
        w = vp.width() if vp is not None else self.width()
        h = vp.height() if vp is not None else self.height()
        self._placeholder_lbl.setGeometry(12, 12, max(80, w - 24), max(80, h - 24))

    def _clamp_scene_point(self, pt: QPointF) -> QPointF:
        x = max(0.0, min(float(self._img_w), pt.x()))
        y = max(0.0, min(float(self._img_h), pt.y()))
        return QPointF(x, y)

    def _clear_rubber_band(self) -> None:
        if self._rubber_item is not None:
            self._scene.removeItem(self._rubber_item)
            self._rubber_item = None
        if self._rubber_badge_bg is not None:
            self._scene.removeItem(self._rubber_badge_bg)
            self._rubber_badge_bg = None
            self._rubber_badge = None
        elif self._rubber_badge is not None:
            self._scene.removeItem(self._rubber_badge)
            self._rubber_badge = None

    def _update_rubber_band(self, rect: QRectF) -> None:
        if self._rubber_item is None:
            pen = QPen(QColor("#38bdf8"), 2.0, Qt.PenStyle.SolidLine)
            pen.setCosmetic(True)
            self._rubber_item = QGraphicsRectItem()
            self._rubber_item.setPen(pen)
            self._rubber_item.setBrush(QBrush(QColor(56, 189, 248, 40)))
            self._rubber_item.setZValue(30)
            self._scene.addItem(self._rubber_item)

            bg = QGraphicsRectItem()
            bg.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIgnoresTransformations, True)
            bg.setPen(QPen(QColor("#38bdf8"), 1.0))
            bg.setBrush(QBrush(QColor(15, 23, 42, 220)))
            bg.setZValue(31)
            self._scene.addItem(bg)
            self._rubber_badge_bg = bg

            badge = QGraphicsSimpleTextItem(bg)
            badge.setBrush(QBrush(QColor("#f8fafc")))
            badge.setFont(QFont("Segoe UI", 9, QFont.Weight.Bold))
            badge.setPos(5, 2)
            self._rubber_badge = badge

        self._rubber_item.setRect(rect)
        if self._rubber_badge is not None and self._rubber_badge_bg is not None:
            self._rubber_badge.setText(f"{round(rect.width())}×{round(rect.height())} px")
            br = self._rubber_badge.boundingRect()
            self._rubber_badge_bg.setRect(0, 0, br.width() + 10, br.height() + 4)
            self._rubber_badge_bg.setPos(rect.left(), max(0.0, rect.top()))

    def _add_overlay_rect(
        self,
        rect: QRect,
        label: str,
        *,
        border: QColor,
        fill: QColor,
        dashed: bool = False,
        badge_bg: QColor | None = None,
    ) -> None:
        pen = QPen(border, 2.0, Qt.PenStyle.DashLine if dashed else Qt.PenStyle.SolidLine)
        pen.setCosmetic(True)
        box = QGraphicsRectItem(QRectF(rect))
        box.setPen(pen)
        box.setBrush(QBrush(fill))
        box.setZValue(15 if not dashed else 25)
        self._scene.addItem(box)
        self._overlay_items.append(box)

        bg_item = QGraphicsRectItem()
        bg_item.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIgnoresTransformations, True)
        bg_item.setPen(QPen(Qt.PenStyle.NoPen))
        bg_item.setBrush(QBrush(badge_bg or border))
        bg_item.setZValue(26)

        txt = QGraphicsSimpleTextItem(label, bg_item)
        txt.setBrush(QBrush(QColor("#0f172a")))
        txt.setFont(QFont("Segoe UI", 8, QFont.Weight.Bold))
        txt.setPos(5, 2)

        br = txt.boundingRect()
        bg_item.setRect(0, 0, br.width() + 10, br.height() + 4)
        bg_item.setPos(float(rect.left()), float(rect.top()))

        self._scene.addItem(bg_item)
        self._overlay_items.append(bg_item)

    def _redraw_overlays(self) -> None:
        for item in self._overlay_items:
            if item.scene() is self._scene:
                self._scene.removeItem(item)
        self._overlay_items.clear()

        if not self.has_image():
            return

        for idx, r in enumerate(self._completed_rects, start=1):
            self._add_overlay_rect(
                r,
                f"✓ {idx}",
                border=QColor(34, 197, 94, 200),
                fill=QColor(34, 197, 94, 26),
                badge_bg=QColor("#4ade80"),
            )

        for idx, r in enumerate(self._queued_rects, start=1):
            self._add_overlay_rect(
                r,
                f" {idx} ",
                border=QColor("#fbbf24"),
                fill=QColor(251, 191, 36, 38),
                badge_bg=QColor("#fbbf24"),
            )

        if self._processing_rect is not None:
            reading_lbl = t("ocr.reading_region")
            if reading_lbl == "ocr.reading_region":
                reading_lbl = "Okunuyor..."
            self._add_overlay_rect(
                self._processing_rect,
                reading_lbl,
                border=QColor("#38bdf8"),
                fill=QColor(56, 189, 248, 45),
                dashed=True,
                badge_bg=QColor("#38bdf8"),
            )

    def _remove_queued_at_scene_pos(self, pos: QPointF) -> bool:
        pt = QPoint(int(pos.x()), int(pos.y()))
        for idx in range(len(self._queued_rects) - 1, -1, -1):
            if self._queued_rects[idx].contains(pt):
                self._queued_rects.pop(idx)
                self._redraw_overlays()
                self.queued_regions_changed.emit(len(self._queued_rects))
                return True
        return False

    # --- Qt events ---

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._reposition_placeholder()
        if self._fit_active and self.has_image():
            self.fit_to_view()

    def wheelEvent(self, event: QWheelEvent) -> None:
        if not self.has_image():
            super().wheelEvent(event)
            return
        delta = event.angleDelta().y()
        if delta == 0:
            super().wheelEvent(event)
            return
        factor = 1.15 if delta > 0 else (1.0 / 1.15)
        self.step_zoom(factor)
        event.accept()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() == Qt.Key.Key_Space and not event.isAutoRepeat():
            self._space_held = True
            if self.viewport() is not None and self.has_image():
                self.viewport().setCursor(Qt.CursorShape.OpenHandCursor)
            event.accept()
            return
        if event.key() in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace) and self._queued_rects:
            self._queued_rects.pop()
            self._redraw_overlays()
            self.queued_regions_changed.emit(len(self._queued_rects))
            event.accept()
            return
        if event.key() == Qt.Key.Key_Escape and self._selecting:
            self._selecting = False
            self._clear_rubber_band()
            event.accept()
            return
        super().keyPressEvent(event)

    def keyReleaseEvent(self, event: QKeyEvent) -> None:
        if event.key() == Qt.Key.Key_Space and not event.isAutoRepeat():
            self._space_held = False
            if self.viewport() is not None and self.has_image() and not self._panning:
                self.viewport().setCursor(Qt.CursorShape.CrossCursor)
            event.accept()
            return
        super().keyReleaseEvent(event)

    def focusOutEvent(self, event) -> None:
        if self._space_held:
            self._space_held = False
            if self.viewport() is not None and self.has_image() and not self._panning:
                self.viewport().setCursor(Qt.CursorShape.CrossCursor)
        super().focusOutEvent(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if not self.has_image():
            super().mousePressEvent(event)
            return

        pos_view = event.position().toPoint()
        btn = event.button()
        if btn in (Qt.MouseButton.MiddleButton, Qt.MouseButton.RightButton) or (
            btn == Qt.MouseButton.LeftButton and self._space_held
        ):
            self._panning = True
            self._pan_start_view = pos_view
            self._pan_press_button = btn
            self._pan_moved = False
            if self.viewport() is not None:
                self.viewport().setCursor(Qt.CursorShape.ClosedHandCursor)
            event.accept()
            return

        if btn == Qt.MouseButton.LeftButton:
            self.setFocus()
            scene_pt = self._clamp_scene_point(self.mapToScene(pos_view))
            self._selecting = True
            self._select_origin_scene = scene_pt
            self._select_origin_view = pos_view
            self._update_rubber_band(QRectF(scene_pt, scene_pt))
            event.accept()
            return

        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        pos_view = event.position().toPoint()
        if self._panning:
            delta = pos_view - self._pan_start_view
            if abs(delta.x()) >= 3 or abs(delta.y()) >= 3:
                self._pan_moved = True
            self._pan_start_view = pos_view
            hbar = self.horizontalScrollBar()
            vbar = self.verticalScrollBar()
            if hbar is not None:
                hbar.setValue(hbar.value() - delta.x())
            if vbar is not None:
                vbar.setValue(vbar.value() - delta.y())
            event.accept()
            return

        if self._selecting:
            cur_scene = self._clamp_scene_point(self.mapToScene(pos_view))
            rect = QRectF(self._select_origin_scene, cur_scene).normalized()
            self._update_rubber_band(rect)
            event.accept()
            return

        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        pos_view = event.position().toPoint()
        if self._panning and event.button() == self._pan_press_button:
            was_right_click = (
                self._pan_press_button == Qt.MouseButton.RightButton and not self._pan_moved
            )
            self._panning = False
            self._pan_press_button = None
            if self.viewport() is not None and self.has_image():
                cursor = (
                    Qt.CursorShape.OpenHandCursor
                    if self._space_held
                    else Qt.CursorShape.CrossCursor
                )
                self.viewport().setCursor(cursor)
            if was_right_click:
                self._remove_queued_at_scene_pos(self.mapToScene(pos_view))
            event.accept()
            return

        if self._selecting and event.button() == Qt.MouseButton.LeftButton:
            self._selecting = False
            end_scene = self._clamp_scene_point(self.mapToScene(pos_view))
            raw_rect = QRectF(self._select_origin_scene, end_scene).normalized()
            self._clear_rubber_band()

            view_dx = abs(pos_view.x() - self._select_origin_view.x())
            view_dy = abs(pos_view.y() - self._select_origin_view.y())
            if (view_dx < 6 and view_dy < 6) or raw_rect.width() < 8 or raw_rect.height() < 6:
                event.accept()
                return

            left = max(0, int(raw_rect.left()))
            top = max(0, int(raw_rect.top()))
            right = min(self._img_w - 1, int(raw_rect.right()))
            bottom = min(self._img_h - 1, int(raw_rect.bottom()))
            if right > left and bottom > top:
                pixel_rect = QRect(left, top, right - left + 1, bottom - top + 1)
                if self._multi_select:
                    self._queued_rects.append(pixel_rect)
                    self._redraw_overlays()
                    self.queued_regions_changed.emit(len(self._queued_rects))
                else:
                    self.region_drawn.emit(pixel_rect)
            event.accept()
            return

        super().mouseReleaseEvent(event)

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragMoveEvent(self, event: QDragMoveEvent) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            event.ignore()

    def dropEvent(self, event: QDropEvent) -> None:
        for url in event.mimeData().urls():
            if url.isLocalFile():
                p = Path(url.toLocalFile())
                if p.is_file():
                    self.file_dropped.emit(p)
                    break
        event.acceptProposedAction()


class OcrImageCanvas(QFrame):
    """Complete interactive photo/PDF inspection canvas with toolbar and page navigation."""

    file_dropped = Signal(object)  # Path
    region_drawn = Signal(object)  # QRect in rotated source coordinates
    queued_regions_changed = Signal(int)
    rotate_requested = Signal(int)  # delta_deg (+90 or -90)
    page_change_requested = Signal(int)  # delta (-1 or +1)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setProperty("card", True)
        self.setMinimumWidth(280)
        self.setAcceptDrops(True)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.setSpacing(6)

        self.view = _CanvasGraphicsView(self)
        self.view.zoom_changed_callback = self._on_zoom_changed
        self.view.file_dropped.connect(self.file_dropped.emit)
        self.view.region_drawn.connect(self.region_drawn.emit)
        self.view.queued_regions_changed.connect(self.queued_regions_changed.emit)

        # Canvas navigation toolbar (two slim rows so compact splitter widths never clip buttons)
        _compact_btn_css = "QPushButton { padding: 4px 6px; }"
        _icon_btn_css = "QPushButton { padding: 4px 0px; font-weight: 700; }"

        bar = QHBoxLayout()
        bar.setSpacing(3)

        self._zoom_out_btn = QPushButton("−", self)
        self._zoom_out_btn.setFixedWidth(24)
        self._zoom_out_btn.setStyleSheet(_icon_btn_css)
        self._zoom_out_btn.setToolTip(t("ocr.tip_zoom_out"))
        self._zoom_out_btn.clicked.connect(lambda: self.view.step_zoom(1.0 / 1.25))
        bar.addWidget(self._zoom_out_btn)

        self._zoom_lbl = QLabel(_format_pct(100), self)
        self._zoom_lbl.setMinimumWidth(38)
        self._zoom_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._zoom_lbl.setProperty("muted", "true")
        bar.addWidget(self._zoom_lbl)

        self._zoom_in_btn = QPushButton("+", self)
        self._zoom_in_btn.setFixedWidth(24)
        self._zoom_in_btn.setStyleSheet(_icon_btn_css)
        self._zoom_in_btn.setToolTip(t("ocr.tip_zoom_in"))
        self._zoom_in_btn.clicked.connect(lambda: self.view.step_zoom(1.25))
        bar.addWidget(self._zoom_in_btn)

        self._fit_btn = QPushButton(t("ocr.fit"), self)
        self._fit_btn.setStyleSheet(_compact_btn_css)
        self._fit_btn.clicked.connect(lambda: self.view.fit_to_view())
        bar.addWidget(self._fit_btn)

        self._actual_btn = QPushButton(_format_pct(100), self)
        self._actual_btn.setStyleSheet(_compact_btn_css)
        self._actual_btn.clicked.connect(lambda: self.view.set_zoom(1.0))
        bar.addWidget(self._actual_btn)

        self._rot_left_btn = QPushButton("↺ 90°", self)
        self._rot_left_btn.setStyleSheet(_compact_btn_css)
        self._rot_left_btn.setToolTip(t("ocr.tip_rot_left"))
        self._rot_left_btn.clicked.connect(lambda: self.rotate_requested.emit(-90))
        bar.addWidget(self._rot_left_btn)

        self._rot_right_btn = QPushButton("↻ 90°", self)
        self._rot_right_btn.setStyleSheet(_compact_btn_css)
        self._rot_right_btn.setToolTip(t("ocr.tip_rot_right"))
        self._rot_right_btn.clicked.connect(lambda: self.rotate_requested.emit(90))
        bar.addWidget(self._rot_right_btn)
        bar.addStretch(1)
        lay.addLayout(bar)

        bar_sub = QHBoxLayout()
        bar_sub.setSpacing(6)
        self.show_preprocessed_check = QCheckBox(t("ocr.show_pre"), self)
        bar_sub.addWidget(self.show_preprocessed_check)

        bar_sub.addStretch(1)

        self._clear_marks_btn = QPushButton(t("ocr.clear_marks"), self)
        self._clear_marks_btn.setStyleSheet(_compact_btn_css)
        self._clear_marks_btn.setToolTip(t("ocr.tip_clear_marks"))
        self._clear_marks_btn.clicked.connect(self.clear_all_marks)
        bar_sub.addWidget(self._clear_marks_btn)
        lay.addLayout(bar_sub)
        lay.addWidget(self.view, stretch=1)

        # PDF multi-page switcher bar
        self._pdf_bar = QWidget(self)
        pdf_lay = QHBoxLayout(self._pdf_bar)
        pdf_lay.setContentsMargins(0, 2, 0, 0)
        pdf_lay.setSpacing(6)
        self._pdf_page_cur = 0
        self._pdf_page_total = 0
        self._prev_page_btn = QPushButton(t("ocr.prev_page"), self._pdf_bar)
        self._prev_page_btn.clicked.connect(lambda: self.page_change_requested.emit(-1))
        pdf_lay.addWidget(self._prev_page_btn)
        self._page_lbl = QLabel(t("ocr.page_of", current=1, total=1), self._pdf_bar)
        self._page_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        pdf_lay.addWidget(self._page_lbl, stretch=1)
        self._next_page_btn = QPushButton(t("ocr.next_page"), self._pdf_bar)
        self._next_page_btn.clicked.connect(lambda: self.page_change_requested.emit(1))
        pdf_lay.addWidget(self._next_page_btn)
        self._pdf_bar.setVisible(False)
        lay.addWidget(self._pdf_bar)

        self._src_lbl = QLabel("", self)
        self._src_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._src_lbl.setWordWrap(True)
        self._src_lbl.setProperty("muted", "true")
        self._src_lbl.setStyleSheet("font-size: 11px;")
        lay.addWidget(self._src_lbl)
        self.set_controls_enabled(False)

    def set_controls_enabled(self, has_image: bool) -> None:
        for btn in (
            self._zoom_out_btn,
            self._zoom_in_btn,
            self._fit_btn,
            self._actual_btn,
            self._rot_left_btn,
            self._rot_right_btn,
            self._clear_marks_btn,
        ):
            btn.setEnabled(has_image)
        self.show_preprocessed_check.setEnabled(has_image)

    def _on_zoom_changed(self, zoom: float) -> None:
        self._zoom_lbl.setText(_format_pct(max(1, round(zoom * 100))))

    def set_preview(
        self,
        pixmap: QPixmap | None,
        caption: str = "",
        *,
        source_size: tuple[int, int] | None = None,
        reset_fit: bool = True,
        clear_marks: bool = True,
    ) -> None:
        self.view.set_image_pixmap(
            pixmap,
            source_size=source_size,
            reset_fit=reset_fit,
            clear_marks=clear_marks,
        )
        self._src_lbl.setText(caption)
        self.set_controls_enabled(self.view.has_image())

    def set_pdf_page_info(self, page_index: int, total_pages: int) -> None:
        if total_pages <= 0:
            self._pdf_bar.setVisible(False)
            return
        self._pdf_page_cur = page_index
        self._pdf_page_total = total_pages
        self._pdf_bar.setVisible(True)
        self._page_lbl.setText(t("ocr.page_of", current=page_index + 1, total=total_pages))
        self._prev_page_btn.setEnabled(page_index > 0)
        self._next_page_btn.setEnabled(page_index + 1 < total_pages)

    def set_multi_select(self, enabled: bool) -> None:
        self.view.set_multi_select(enabled)

    def queued_regions(self) -> list[QRect]:
        return self.view.queued_regions()

    def set_processing_region(self, rect: QRect | None) -> None:
        self.view.set_processing_region(rect)

    def mark_region_completed(self, rect: QRect) -> None:
        self.view.mark_region_completed(rect)

    def clear_queued_regions(self) -> None:
        self.view.clear_queued_regions()

    def apply_theme(self, theme: str) -> None:
        self.view.apply_theme(theme)

    def apply_language(self) -> None:
        self.view._placeholder_lbl.setText(t("ocr.canvas_placeholder"))
        self._zoom_out_btn.setToolTip(t("ocr.tip_zoom_out"))
        self._zoom_in_btn.setToolTip(t("ocr.tip_zoom_in"))
        self._rot_left_btn.setToolTip(t("ocr.tip_rot_left"))
        self._rot_right_btn.setToolTip(t("ocr.tip_rot_right"))
        self._fit_btn.setText(t("ocr.fit"))
        self._actual_btn.setText(_format_pct(100))
        self._on_zoom_changed(self.view.current_zoom() if self.view.has_image() else 1.0)
        self.show_preprocessed_check.setText(t("ocr.show_pre"))
        self._clear_marks_btn.setText(t("ocr.clear_marks"))
        self._clear_marks_btn.setToolTip(t("ocr.tip_clear_marks"))
        self._prev_page_btn.setText(t("ocr.prev_page"))
        self._next_page_btn.setText(t("ocr.next_page"))
        total = max(1, self._pdf_page_total)
        cur = min(total, self._pdf_page_cur + 1)
        self._page_lbl.setText(t("ocr.page_of", current=cur, total=total))

    def clear_all_marks(self) -> None:
        self.view.clear_all_marks()

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        self.view.dragEnterEvent(event)

    def dragMoveEvent(self, event: QDragMoveEvent) -> None:
        self.view.dragMoveEvent(event)

    def dropEvent(self, event: QDropEvent) -> None:
        self.view.dropEvent(event)
