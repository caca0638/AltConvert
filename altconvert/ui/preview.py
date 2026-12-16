"""Asynchronous pre- and post-conversion file preview worker and panel."""

from __future__ import annotations

import threading
from pathlib import Path

from PIL import Image, ImageOps
from PySide6.QtCore import QCoreApplication, Qt, QThread, Signal
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QLabel,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from altconvert.engines.pillow_engine import _ensure_heif_registered, _render_svg_to_pil
from altconvert.i18n import t
from altconvert.ui.theme import (
    apply_windows_titlebar_theme,
    build_app_palette,
    build_app_stylesheet,
    get_palette,
)

IMAGE_EXTS = {
    ".png",
    ".jpg",
    ".jpeg",
    ".webp",
    ".bmp",
    ".tiff",
    ".ico",
    ".gif",
    ".heic",
    ".heif",
    ".avif",
    ".svg",
}
TEXT_EXTS = {".txt", ".md", ".csv", ".json", ".html", ".log"}


def _human_size(size: int) -> str:
    if size < 1024:
        return f"{size} B"
    if size < 1024 * 1024:
        return f"{size / 1024:.1f} KB"
    return f"{size / (1024 * 1024):.1f} MB"


class PreviewLoaderWorker(QThread):
    """Generates image/PDF/EPUB thumbnails or text excerpts off the UI thread."""

    image_ready = Signal(object)  # QImage (thread-safe across worker -> GUI thread)
    thumbnail_ready = Signal(object)  # QPixmap (emitted only when invoked on GUI thread)
    text_ready = Signal(str)

    def __init__(
        self,
        file_path: Path,
        max_size: tuple[int, int] = (200, 150),
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.file_path = file_path
        self.max_size = max_size
        self._cancel_event = threading.Event()

    def request_cancel(self) -> None:
        self._cancel_event.set()

    def _emit_image(self, qimg: QImage) -> None:
        if self._cancel_event.is_set() or qimg.isNull():
            return
        scaled = qimg.scaled(
            self.max_size[0],
            self.max_size[1],
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        self.image_ready.emit(scaled)
        app = QCoreApplication.instance()
        if app is not None and QThread.currentThread() == app.thread():
            self.thumbnail_ready.emit(QPixmap.fromImage(scaled))

    def run(self) -> None:
        if self._cancel_event.is_set() or not self.file_path.is_file():
            return

        ext = self.file_path.suffix.lower()
        if ext in IMAGE_EXTS:
            try:
                _ensure_heif_registered()
                if ext == ".svg":
                    app = QCoreApplication.instance()
                    if app is not None and QThread.currentThread() != app.thread():
                        sz = _human_size(self.file_path.stat().st_size)
                        if not self._cancel_event.is_set():
                            self.text_ready.emit(
                                t(
                                    "preview.type_size",
                                    name=self.file_path.name,
                                    kind="SVG",
                                    size=sz,
                                )
                            )
                        return
                    im = _render_svg_to_pil(self.file_path)
                else:
                    with Image.open(self.file_path) as opened:
                        im = ImageOps.exif_transpose(opened).copy()
                im.thumbnail(self.max_size)
                im_rgba = im.convert("RGBA")
                raw = im_rgba.tobytes("raw", "RGBA")
                qimg = QImage(
                    raw, im_rgba.width, im_rgba.height, QImage.Format.Format_RGBA8888
                ).copy()
                self._emit_image(qimg)
            except Exception as exc:
                if not self._cancel_event.is_set():
                    self.text_ready.emit(t("preview.err_image", err=exc))
            return

        if ext in (".pdf", ".epub"):
            label = "EPUB" if ext == ".epub" else "PDF"
            try:
                import pymupdf

                doc = pymupdf.open(self.file_path)
                try:
                    if ext == ".epub" and getattr(doc, "is_reflowable", False):
                        doc.layout(rect=pymupdf.paper_rect("a4"), fontsize=11)
                    if len(doc) == 0:
                        self.text_ready.emit(t("preview.empty_doc", label=label))
                        return
                    page_pix = doc[0].get_pixmap(dpi=72)
                    qimg = QImage(
                        page_pix.samples,
                        page_pix.width,
                        page_pix.height,
                        page_pix.stride,
                        QImage.Format.Format_RGB888,
                    ).copy()
                    self._emit_image(qimg)
                finally:
                    doc.close()
            except Exception as exc:
                if not self._cancel_event.is_set():
                    self.text_ready.emit(t("preview.err_doc", label=label, err=exc))
            return

        if ext in TEXT_EXTS:
            try:
                raw_text = self.file_path.read_text(encoding="utf-8", errors="replace")
                snippet = raw_text[:600].strip() or t("preview.empty_text")
                if len(raw_text) > 600:
                    snippet += "\n..."
                if not self._cancel_event.is_set():
                    self.text_ready.emit(snippet)
            except OSError as exc:
                if not self._cancel_event.is_set():
                    self.text_ready.emit(t("preview.err_read", err=exc))
            return

        sz = _human_size(self.file_path.stat().st_size)
        if not self._cancel_event.is_set():
            self.text_ready.emit(
                t("preview.type_size", name=self.file_path.name, kind=ext.upper(), size=sz)
            )


class _ClickablePreviewLabel(QLabel):
    """QLabel that emits clicked when displaying a previewable file."""

    clicked = Signal()

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
        super().mouseReleaseEvent(event)


def _open_preview_lightbox(
    file_path: Path, parent: QWidget | None = None, theme: str = "dark"
) -> None:
    """Open a clean full-size modal lightbox for images, PDFs, or EPUB covers."""
    if not file_path.is_file():
        return
    ext = file_path.suffix.lower()
    qimg: QImage | None = None
    try:
        if ext in IMAGE_EXTS:
            _ensure_heif_registered()
            if ext == ".svg":
                im = _render_svg_to_pil(file_path)
            else:
                with Image.open(file_path) as opened:
                    im = ImageOps.exif_transpose(opened).copy()
            im.thumbnail((1280, 860))
            im_rgba = im.convert("RGBA")
            raw = im_rgba.tobytes("raw", "RGBA")
            qimg = QImage(
                raw, im_rgba.width, im_rgba.height, QImage.Format.Format_RGBA8888
            ).copy()
        elif ext in (".pdf", ".epub"):
            import pymupdf

            doc = pymupdf.open(file_path)
            try:
                if ext == ".epub" and getattr(doc, "is_reflowable", False):
                    doc.layout(rect=pymupdf.paper_rect("a4"), fontsize=11)
                if len(doc) > 0:
                    page_pix = doc[0].get_pixmap(dpi=144)
                    qimg = QImage(
                        page_pix.samples,
                        page_pix.width,
                        page_pix.height,
                        page_pix.stride,
                        QImage.Format.Format_RGB888,
                    ).copy()
            finally:
                doc.close()
    except Exception:
        return

    if qimg is None or qimg.isNull():
        return

    dlg = QDialog(parent)
    dlg.setWindowTitle(t("preview.lightbox_title", name=file_path.name))
    dlg.setPalette(build_app_palette(theme))
    dlg.setStyleSheet(build_app_stylesheet(theme))
    apply_windows_titlebar_theme(int(dlg.winId()), theme)
    dlg.resize(min(960, max(420, qimg.width() + 48)), min(760, max(320, qimg.height() + 48)))
    lay = QVBoxLayout(dlg)
    lay.setContentsMargins(12, 12, 12, 12)
    scroll = QScrollArea(dlg)
    scroll.setWidgetResizable(True)
    img_lbl = QLabel(scroll)
    img_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
    img_lbl.setPixmap(QPixmap.fromImage(qimg))
    scroll.setWidget(img_lbl)
    lay.addWidget(scroll)
    dlg.exec()


class _SinglePreviewBox(QFrame):
    """Displays either a thumbnail or text snippet for a single file."""

    def __init__(self, heading: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setProperty("card", True)
        self._worker: PreviewLoaderWorker | None = None
        self._current_path: Path | None = None
        self._has_image = False

        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 8, 10, 8)
        lay.setSpacing(6)

        self._heading = QLabel(heading, self)
        self._heading.setStyleSheet("font-weight: 700; font-size: 12px;")
        lay.addWidget(self._heading)

        self._content = _ClickablePreviewLabel(t("preview.no_file"), self)
        self._content.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._content.setWordWrap(True)
        self._content.setMinimumSize(140, 48)
        self._content.setProperty("muted", "true")
        self._content.clicked.connect(self._on_content_clicked)
        lay.addWidget(self._content, stretch=1)

        self._meta = QLabel("", self)
        self._meta.setProperty("muted", "true")
        self._meta.setStyleSheet("font-size: 11px;")
        lay.addWidget(self._meta)
        self._theme = "dark"

    def set_theme(self, theme: str) -> None:
        self._theme = theme or "dark"

    def _on_content_clicked(self) -> None:
        if self._has_image and self._current_path is not None and self._current_path.is_file():
            _open_preview_lightbox(self._current_path, parent=self.window(), theme=self._theme)

    def clear_preview(self, placeholder: str | None = None) -> None:
        self._stop_worker()
        self._current_path = None
        self._has_image = False
        self._content.setCursor(Qt.CursorShape.ArrowCursor)
        self._content.setToolTip("")
        self._content.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._content.setPixmap(QPixmap())
        self._content.setText(t("preview.no_file") if placeholder is None else placeholder)
        self._meta.setText("")

    def load_file(self, path: Path | None) -> None:
        self._stop_worker()
        if path is None or not path.is_file():
            self.clear_preview()
            return

        self._current_path = path
        self._has_image = False
        self._content.setCursor(Qt.CursorShape.ArrowCursor)
        self._content.setToolTip("")
        self._content.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._content.setPixmap(QPixmap())
        self._content.setText(t("preview.loading"))
        self._meta.setText(f"{path.name} ({_human_size(path.stat().st_size)})")

        # Render SVG synchronously on the GUI thread (QSvgRenderer requires GUI thread)
        if path.suffix.lower() == ".svg":
            try:
                im = _render_svg_to_pil(path)
                im.thumbnail((220, 120))
                im_rgba = im.convert("RGBA")
                raw = im_rgba.tobytes("raw", "RGBA")
                qimg = QImage(
                    raw, im_rgba.width, im_rgba.height, QImage.Format.Format_RGBA8888
                ).copy()
                self._on_qimage(qimg)
            except Exception as exc:
                self._on_text(t("preview.err_svg", err=exc))
            return

        w = PreviewLoaderWorker(path, max_size=(220, 120), parent=self)
        w.image_ready.connect(self._on_qimage)
        w.text_ready.connect(self._on_text)
        w.finished.connect(lambda worker=w: self._cleanup_worker(worker))
        self._worker = w
        w.start()

    def _on_qimage(self, qimg: QImage) -> None:
        sender = self.sender()
        if sender is not None and sender is not self._worker:
            return
        if qimg.isNull():
            return
        self._has_image = True
        self._content.setCursor(Qt.CursorShape.PointingHandCursor)
        self._content.setToolTip(t("preview.click_zoom"))
        self._content.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._content.setText("")
        self._content.setPixmap(QPixmap.fromImage(qimg))

    def _on_pixmap(self, pix: QPixmap) -> None:
        sender = self.sender()
        if sender is not None and sender is not self._worker:
            return
        self._has_image = True
        self._content.setCursor(Qt.CursorShape.PointingHandCursor)
        self._content.setToolTip(t("preview.click_zoom"))
        self._content.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._content.setText("")
        self._content.setPixmap(pix)

    def _on_text(self, text: str) -> None:
        sender = self.sender()
        if sender is not None and sender is not self._worker:
            return
        self._has_image = False
        self._content.setCursor(Qt.CursorShape.ArrowCursor)
        self._content.setToolTip("")
        self._content.setPixmap(QPixmap())
        self._content.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        self._content.setText(text)

    def shutdown(self) -> None:
        self._stop_worker()

    def _stop_worker(self) -> None:
        if self._worker is not None:
            self._worker.request_cancel()
            self._worker.wait(500)
            self._worker = None

    def _cleanup_worker(self, w: PreviewLoaderWorker) -> None:
        if self._worker is w:
            self._worker = None
        w.deleteLater()


class PreviewPanel(QFrame):
    """Stacked Before/After preview panel sized cleanly for the side column."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setProperty("card", True)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 8, 10, 8)
        lay.setSpacing(8)

        self._title_lbl = QLabel(t("preview.title"), self)
        self._title_lbl.setStyleSheet("font-weight: 700;")
        lay.addWidget(self._title_lbl)

        self.before_box = _SinglePreviewBox(t("preview.source"), self)
        self.after_box = _SinglePreviewBox(t("preview.output"), self)
        lay.addWidget(self.before_box, stretch=1)
        lay.addWidget(self.after_box, stretch=1)

        self._delta_lbl = QLabel("", self)
        self._delta_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._delta_lbl.setWordWrap(True)
        self._delta_lbl.setVisible(False)
        self._theme = "dark"
        self._last_pair: tuple[Path | None, Path | None, int | None] | None = None
        lay.addWidget(self._delta_lbl)

    def set_theme(self, theme: str) -> None:
        self._theme = theme or "dark"
        self.before_box.set_theme(self._theme)
        self.after_box.set_theme(self._theme)
        if self._last_pair is not None:
            self._update_size_delta(*self._last_pair)

    def apply_language(self) -> None:
        self._title_lbl.setText(t("preview.title"))
        self.before_box._heading.setText(t("preview.source"))
        self.after_box._heading.setText(t("preview.output"))
        for box, empty_key in (
            (self.before_box, "preview.no_file"),
            (self.after_box, "preview.no_output"),
        ):
            if box._current_path is None:
                box._content.setText(t(empty_key))
            elif box._has_image:
                box._content.setToolTip(t("preview.click_zoom"))
        if self._last_pair is not None and self._delta_lbl.isVisible():
            self._update_size_delta(*self._last_pair)

    def show_source(self, src: Path | None) -> None:
        self._last_pair = None
        self.before_box.load_file(src)
        self.after_box.clear_preview(t("preview.no_output"))
        self._delta_lbl.setVisible(False)

    def show_output(self, dst: Path | None, source_label: str = "") -> None:
        self._last_pair = None
        if source_label:
            self.before_box.clear_preview(source_label)
        self.after_box.load_file(dst)
        self._delta_lbl.setVisible(False)

    def show_pair(
        self, src: Path | None, dst: Path | None, src_size_override: int | None = None
    ) -> None:
        self._last_pair = (src, dst, src_size_override)
        self.before_box.load_file(src)
        self.after_box.load_file(dst)
        self._update_size_delta(src, dst, src_size_override)

    def _update_size_delta(
        self, src: Path | None, dst: Path | None, src_size_override: int | None = None
    ) -> None:
        src_sz = (
            src_size_override
            if src_size_override is not None and src_size_override > 0
            else (src.stat().st_size if src is not None and src.is_file() else 0)
        )
        dst_sz = dst.stat().st_size if dst is not None and dst.is_file() else 0
        if src_sz <= 0 or dst_sz <= 0:
            self._delta_lbl.setVisible(False)
            return
        pal = get_palette(self._theme)
        diff_pct = round(((dst_sz - src_sz) / src_sz) * 100)
        if diff_pct < 0:
            self._delta_lbl.setText(
                t(
                    "preview.smaller",
                    src=_human_size(src_sz),
                    dst=_human_size(dst_sz),
                    pct=abs(diff_pct),
                )
            )
            self._delta_lbl.setStyleSheet(
                f"color: {pal.success}; font-size: 11px; font-weight: 700; padding: 2px 4px;"
            )
        elif diff_pct == 0:
            self._delta_lbl.setText(f"{_human_size(src_sz)} → {_human_size(dst_sz)} (0%)")
            self._delta_lbl.setStyleSheet(
                f"color: {pal.text_muted}; font-size: 11px; padding: 2px 4px;"
            )
        else:
            self._delta_lbl.setText(
                f"{_human_size(src_sz)} → {_human_size(dst_sz)} (+{diff_pct}%)"
            )
            self._delta_lbl.setStyleSheet(
                f"color: {pal.text_muted}; font-size: 11px; padding: 2px 4px;"
            )
        self._delta_lbl.setVisible(True)

    def shutdown(self) -> None:
        self.before_box.shutdown()
        self.after_box.shutdown()
