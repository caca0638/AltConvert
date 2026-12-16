"""Tools & Automation Hub: PDF Toolkit, Image & Privacy, Custom Profiles, Watch Folders."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from altconvert.config import AppConfig, HistoryStore
from altconvert.engines import ConversionError, EngineRegistry
from altconvert.engines.image_tools import (
    SUPPORTED_IMAGE_TOOL_EXTS,
    inspect_image_metadata_count,
    process_image,
)
from altconvert.engines.pdf_tools import (
    decrypt_pdf,
    encrypt_pdf,
    reorder_or_delete_pages,
    split_pdf,
    watermark_pdf,
)
from altconvert.i18n import t
from altconvert.pipelines import PipelineProfile, default_pipelines, run_pipeline_on_file
from altconvert.watch_folder import WatchFolderRule, WatchFolderService
from altconvert.worker import _release_reserved_path, unique_output_path


class _TaskWorker(QThread):
    """Generic background QThread worker executing a callable safely off the GUI thread."""

    completed = Signal(bool, str, object)  # ok, message, first_output_path | None

    def __init__(self, fn: Callable[[], tuple[str, Path | None]], parent=None) -> None:
        super().__init__(parent)
        self._fn = fn

    def run(self) -> None:
        try:
            msg, out_path = self._fn()
            self.completed.emit(True, msg, out_path)
        except Exception as exc:
            self.completed.emit(False, str(exc), None)


def _wrap_scroll(parent: QWidget, inner: QWidget) -> QScrollArea:
    scroll = QScrollArea(parent)
    scroll.setWidgetResizable(True)
    scroll.setWidget(inner)
    return scroll


class ToolsHubWidget(QWidget):
    """Multi-tool panel housing PDF Toolkit, Image & Privacy, Custom Profiles, and Watch Folders."""

    toast_requested = Signal(str, str, object)  # message, kind, output_path | None
    history_updated = Signal()
    watch_rules_changed = Signal()

    def __init__(
        self,
        config: AppConfig,
        registry: EngineRegistry,
        watch_service: WatchFolderService | None = None,
        queue_provider: Callable[[], list[Path]] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._config = config
        self._registry = registry
        self._watch_service = watch_service
        self._queue_provider = queue_provider
        self._workers: list[_TaskWorker] = []
        self._pdf_path: Path | None = None
        self._pdf_page_count: int = 0
        self._img_files: list[Path] = []
        self._editing_profile_id: str | None = None
        self._watch_log_entries: list[str] = []

        if not self._config.pipelines:
            self._config.pipelines = [p.to_dict() for p in default_pipelines()]

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 18)
        root.setSpacing(12)

        self._header_lbl = QLabel(t("tools.title"), self)
        self._header_lbl.setStyleSheet("font-size: 18px; font-weight: 700;")
        root.addWidget(self._header_lbl)

        self._tabs = QTabWidget(self)
        self._tabs.addTab(self._build_pdf_tab(), t("tools.tab_pdf").replace("&", "&&"))
        self._tabs.addTab(self._build_image_tab(), t("tools.tab_image").replace("&", "&&"))
        self._tabs.addTab(
            self._build_pipelines_tab(), t("tools.tab_pipelines").replace("&", "&&")
        )
        self._tabs.addTab(self._build_watch_tab(), t("tools.tab_watch").replace("&", "&&"))
        root.addWidget(self._tabs, stretch=1)

        self._status_lbl = QLabel("", self)
        self._status_lbl.setProperty("muted", "true")
        root.addWidget(self._status_lbl)

        self._async_buttons: list[QPushButton] = [
            self._pdf_split_btn,
            self._pdf_reorder_btn,
            self._pdf_encrypt_btn,
            self._pdf_decrypt_btn,
            self._pdf_wm_btn,
            self._img_run_btn,
            self._pipe_run_btn,
            self._pipe_queue_btn,
        ]
        self._update_pdf_split_controls()
        self._update_image_quality_control()
        self._refresh_pipelines_list()
        self._refresh_watch_list()
        self._refresh_watch_log_view()
        self._update_watch_target_control()

    def set_watch_service(self, service: WatchFolderService) -> None:
        self._watch_service = service
        service.file_converted.connect(self._on_watch_converted)
        service.file_failed.connect(self._on_watch_failed)
        service.status_changed.connect(self._status_lbl.setText)

    def handle_dropped_files(self, files: list[Path]) -> bool:
        """Accept dragged PDFs or images directly inside Tools Hub."""
        pdfs = [p for p in files if p.suffix.lower() == ".pdf"]
        imgs = [p for p in files if p.suffix.lower().lstrip(".") in SUPPORTED_IMAGE_TOOL_EXTS]
        if pdfs and self._tabs.currentIndex() == 0:
            self.load_pdf(pdfs[0])
            return True
        if imgs and self._tabs.currentIndex() == 1:
            self.add_images(imgs)
            return True
        if pdfs:
            self._tabs.setCurrentIndex(0)
            self.load_pdf(pdfs[0])
            return True
        if imgs:
            self._tabs.setCurrentIndex(1)
            self.add_images(imgs)
            return True
        return False

    # PDF Toolkit sub-tab
    def _build_pdf_tab(self) -> QWidget:
        holder = QWidget(self)
        lay = QVBoxLayout(holder)
        lay.setContentsMargins(14, 14, 14, 14)
        lay.setSpacing(12)

        pick_card = QFrame(holder)
        pick_card.setProperty("card", True)
        p_row = QHBoxLayout(pick_card)
        p_row.setContentsMargins(12, 10, 12, 10)
        self._pdf_pick_btn = QPushButton(t("tools.pdf_pick"), pick_card)
        self._pdf_pick_btn.setProperty("primary", "true")
        self._pdf_pick_btn.clicked.connect(self._pick_pdf_file)
        p_row.addWidget(self._pdf_pick_btn)

        self._pdf_info_lbl = QLabel(t("tools.pdf_none"), pick_card)
        self._pdf_info_lbl.setProperty("muted", "true")
        p_row.addWidget(self._pdf_info_lbl, stretch=1)
        lay.addWidget(pick_card)

        c_split = QFrame(holder)
        c_split.setProperty("card", True)
        f_split = QFormLayout(c_split)
        f_split.setContentsMargins(14, 12, 14, 12)
        f_split.setSpacing(8)

        self._pdf_split_mode_lbl = QLabel(t("tools.pdf_split_mode_lbl"), c_split)
        self._pdf_split_mode = QComboBox(c_split)
        self._pdf_split_mode.addItem(t("tools.pdf_split_each"), "each")
        self._pdf_split_mode.addItem(t("tools.pdf_split_chunks"), "chunks")
        self._pdf_split_mode.addItem(t("tools.pdf_split_range"), "range")
        self._pdf_split_mode.currentIndexChanged.connect(self._update_pdf_split_controls)
        f_split.addRow(self._pdf_split_mode_lbl, self._pdf_split_mode)

        self._pdf_pages_lbl = QLabel(t("tools.pdf_pages_lbl"), c_split)
        split_opts = QHBoxLayout()
        self._pdf_range_edit = QLineEdit(c_split)
        self._pdf_range_edit.setPlaceholderText("1-3, 5, 7-9")
        split_opts.addWidget(self._pdf_range_edit, stretch=1)
        self._pdf_chunk_spin = QSpinBox(c_split)
        self._pdf_chunk_spin.setRange(1, 500)
        self._pdf_chunk_spin.setValue(2)
        self._pdf_chunk_spin.setPrefix("N=")
        split_opts.addWidget(self._pdf_chunk_spin)
        self._pdf_split_btn = QPushButton(t("tools.pdf_split_btn"), c_split)
        self._pdf_split_btn.setProperty("primary", "true")
        self._pdf_split_btn.clicked.connect(self._run_pdf_split)
        split_opts.addWidget(self._pdf_split_btn)
        f_split.addRow(self._pdf_pages_lbl, split_opts)

        self._pdf_reorder_lbl = QLabel(t("tools.pdf_reorder_lbl"), c_split)
        reorder_row = QHBoxLayout()
        self._pdf_reorder_mode = QComboBox(c_split)
        self._pdf_reorder_mode.addItem(t("tools.pdf_keep_mode"), "keep")
        self._pdf_reorder_mode.addItem(t("tools.pdf_delete_mode"), "delete")
        reorder_row.addWidget(self._pdf_reorder_mode)
        self._pdf_reorder_edit = QLineEdit(c_split)
        self._pdf_reorder_edit.setPlaceholderText(t("tools.pdf_reorder_ph"))
        reorder_row.addWidget(self._pdf_reorder_edit, stretch=1)
        self._pdf_reorder_btn = QPushButton(t("tools.pdf_reorder_btn"), c_split)
        self._pdf_reorder_btn.clicked.connect(self._run_pdf_reorder)
        reorder_row.addWidget(self._pdf_reorder_btn)
        f_split.addRow(self._pdf_reorder_lbl, reorder_row)
        lay.addWidget(c_split)

        c_sec = QFrame(holder)
        c_sec.setProperty("card", True)
        f_sec = QFormLayout(c_sec)
        f_sec.setContentsMargins(14, 12, 14, 12)
        f_sec.setSpacing(8)

        self._pdf_pw_lbl = QLabel(t("tools.pdf_pw_lbl"), c_sec)
        pw_row = QHBoxLayout()
        self._pdf_pw_edit = QLineEdit(c_sec)
        self._pdf_pw_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self._pdf_pw_edit.setPlaceholderText(t("tools.pdf_pw_ph"))
        pw_row.addWidget(self._pdf_pw_edit, stretch=1)

        self._pdf_pw_show_chk = QCheckBox(t("tools.pdf_pw_show"), c_sec)
        self._pdf_pw_show_chk.toggled.connect(
            lambda checked: self._pdf_pw_edit.setEchoMode(
                QLineEdit.EchoMode.Normal if checked else QLineEdit.EchoMode.Password
            )
        )
        pw_row.addWidget(self._pdf_pw_show_chk)

        self._pdf_encrypt_btn = QPushButton(t("tools.pdf_encrypt_btn"), c_sec)
        self._pdf_encrypt_btn.clicked.connect(self._run_pdf_encrypt)
        pw_row.addWidget(self._pdf_encrypt_btn)

        self._pdf_decrypt_btn = QPushButton(t("tools.pdf_decrypt_btn"), c_sec)
        self._pdf_decrypt_btn.clicked.connect(self._run_pdf_decrypt)
        pw_row.addWidget(self._pdf_decrypt_btn)
        f_sec.addRow(self._pdf_pw_lbl, pw_row)
        lay.addWidget(c_sec)

        c_wm = QFrame(holder)
        c_wm.setProperty("card", True)
        f_wm = QFormLayout(c_wm)
        f_wm.setContentsMargins(14, 12, 14, 12)
        f_wm.setSpacing(8)

        self._pdf_wm_lbl = QLabel(t("tools.pdf_wm_lbl"), c_wm)
        wm_row = QHBoxLayout()
        self._pdf_wm_text = QLineEdit(c_wm)
        self._pdf_wm_text.setPlaceholderText(t("tools.pdf_wm_ph"))
        wm_row.addWidget(self._pdf_wm_text, stretch=1)

        self._pdf_wm_opacity = QSpinBox(c_wm)
        self._pdf_wm_opacity.setRange(5, 100)
        self._pdf_wm_opacity.setValue(22)
        self._pdf_wm_opacity.setSuffix("%")
        wm_row.addWidget(self._pdf_wm_opacity)

        self._pdf_wm_angle = QSpinBox(c_wm)
        self._pdf_wm_angle.setRange(-180, 180)
        self._pdf_wm_angle.setValue(45)
        self._pdf_wm_angle.setSuffix("°")
        wm_row.addWidget(self._pdf_wm_angle)

        self._pdf_wm_btn = QPushButton(t("tools.pdf_watermark_btn"), c_wm)
        self._pdf_wm_btn.setProperty("primary", "true")
        self._pdf_wm_btn.clicked.connect(self._run_pdf_watermark)
        wm_row.addWidget(self._pdf_wm_btn)
        f_wm.addRow(self._pdf_wm_lbl, wm_row)
        lay.addWidget(c_wm)

        lay.addStretch(1)
        return _wrap_scroll(self, holder)

    def _update_pdf_split_controls(self) -> None:
        mode = str(self._pdf_split_mode.currentData() or "each")
        self._pdf_range_edit.setEnabled(mode == "range")
        self._pdf_chunk_spin.setEnabled(mode == "chunks")

    def _pick_pdf_file(self) -> None:
        selected, _ = QFileDialog.getOpenFileName(
            self, t("tools.pdf_pick"), "", "PDF (*.pdf)"
        )
        if selected:
            self.load_pdf(Path(selected))

    def load_pdf(self, path: Path) -> None:
        self._pdf_path = path
        pages = 0
        try:
            import pymupdf

            with pymupdf.open(path) as doc:
                pages = len(doc)
        except Exception:
            pages = 0
        self._pdf_page_count = pages
        self._pdf_info_lbl.setText(t("tools.pdf_pages_info", name=path.name, pages=pages))

    def _require_pdf(self) -> Path | None:
        if self._pdf_path is None or not self._pdf_path.is_file():
            self._emit_status(t("tools.pdf_none"), kind="warning")
            return None
        return self._pdf_path

    def _run_pdf_split(self) -> None:
        src = self._require_pdf()
        if src is None:
            return
        mode = str(self._pdf_split_mode.currentData() or "each")
        page_spec = self._pdf_range_edit.text().strip()
        chunk_size = self._pdf_chunk_spin.value()
        pw = self._pdf_pw_edit.text() or None
        out_dir = src.parent / f"{src.stem}_split"

        def _work() -> tuple[str, Path | None]:
            src_sz = src.stat().st_size if src.is_file() else 0
            try:
                outs = split_pdf(
                    src,
                    out_dir,
                    mode=mode,
                    page_spec=page_spec,
                    chunk_size=chunk_size,
                    password=pw,
                )
            except Exception as exc:
                HistoryStore.append(src, None, False, str(exc), src_size=src_sz)
                raise
            HistoryStore.append(
                src,
                outs[0] if outs else None,
                True,
                t("tools.hist_split", count=len(outs)),
                src_size=src_sz,
            )
            return t("tools.msg_done_count", count=len(outs)), outs[0] if outs else None

        self._run_async(_work)

    def _run_pdf_reorder(self) -> None:
        src = self._require_pdf()
        if src is None:
            return
        mode = str(self._pdf_reorder_mode.currentData() or "keep")
        spec = self._pdf_reorder_edit.text().strip()
        pw = self._pdf_pw_edit.text() or None
        dst = unique_output_path(src, "pdf", suffix_tag="_edited")

        def _work() -> tuple[str, Path | None]:
            src_sz = src.stat().st_size if src.is_file() else 0
            try:
                count = reorder_or_delete_pages(
                    src,
                    dst,
                    keep_spec=spec if mode == "keep" else "",
                    delete_spec=spec if mode == "delete" else "",
                    password=pw,
                )
            except Exception as exc:
                HistoryStore.append(src, None, False, str(exc), src_size=src_sz)
                raise
            finally:
                _release_reserved_path(dst)
            HistoryStore.append(
                src, dst, True, t("tools.hist_pages", count=count), src_size=src_sz
            )
            return f"{dst.name} ({count})", dst

        self._run_async(_work)

    def _run_pdf_encrypt(self) -> None:
        src = self._require_pdf()
        if src is None:
            return
        pw = self._pdf_pw_edit.text()
        dst = unique_output_path(src, "pdf", suffix_tag="_locked")

        def _work() -> tuple[str, Path | None]:
            src_sz = src.stat().st_size if src.is_file() else 0
            try:
                encrypt_pdf(src, dst, user_password=pw)
            except Exception as exc:
                HistoryStore.append(src, None, False, str(exc), src_size=src_sz)
                raise
            finally:
                _release_reserved_path(dst)
            HistoryStore.append(src, dst, True, t("tools.hist_locked"), src_size=src_sz)
            return f"{t('tools.hist_locked')}: {dst.name}", dst

        self._run_async(_work)

    def _run_pdf_decrypt(self) -> None:
        src = self._require_pdf()
        if src is None:
            return
        pw = self._pdf_pw_edit.text()
        dst = unique_output_path(src, "pdf", suffix_tag="_unlocked")

        def _work() -> tuple[str, Path | None]:
            src_sz = src.stat().st_size if src.is_file() else 0
            try:
                decrypt_pdf(src, dst, password=pw)
            except Exception as exc:
                HistoryStore.append(src, None, False, str(exc), src_size=src_sz)
                raise
            finally:
                _release_reserved_path(dst)
            HistoryStore.append(src, dst, True, t("tools.hist_unlocked"), src_size=src_sz)
            return f"{t('tools.hist_unlocked')}: {dst.name}", dst

        self._run_async(_work)

    def _run_pdf_watermark(self) -> None:
        src = self._require_pdf()
        if src is None:
            return
        wm_txt = self._pdf_wm_text.text().strip()
        opacity = self._pdf_wm_opacity.value() / 100.0
        angle = self._pdf_wm_angle.value()
        pw = self._pdf_pw_edit.text() or None
        dst = unique_output_path(src, "pdf", suffix_tag="_watermark")

        def _work() -> tuple[str, Path | None]:
            src_sz = src.stat().st_size if src.is_file() else 0
            try:
                pages = watermark_pdf(
                    src, dst, text=wm_txt, opacity=opacity, angle=angle, password=pw
                )
            except Exception as exc:
                HistoryStore.append(src, None, False, str(exc), src_size=src_sz)
                raise
            finally:
                _release_reserved_path(dst)
            HistoryStore.append(
                src, dst, True, t("tools.hist_watermark", count=pages), src_size=src_sz
            )
            return f"{dst.name} ({t('tools.hist_watermark', count=pages)})", dst

        self._run_async(_work)

    # Image & Privacy sub-tab
    def _build_image_tab(self) -> QWidget:
        holder = QWidget(self)
        lay = QVBoxLayout(holder)
        lay.setContentsMargins(14, 14, 14, 14)
        lay.setSpacing(10)

        top = QHBoxLayout()
        self._img_pick_btn = QPushButton(t("tools.img_pick"), holder)
        self._img_pick_btn.setProperty("primary", "true")
        self._img_pick_btn.clicked.connect(self._pick_images)
        top.addWidget(self._img_pick_btn)

        self._img_remove_btn = QPushButton(t("tools.img_remove"), holder)
        self._img_remove_btn.clicked.connect(self._remove_selected_image)
        top.addWidget(self._img_remove_btn)

        self._img_clear_btn = QPushButton(t("tools.img_clear"), holder)
        self._img_clear_btn.clicked.connect(self._clear_images)
        top.addWidget(self._img_clear_btn)
        top.addStretch(1)
        lay.addLayout(top)

        self._img_list = QListWidget(holder)
        self._img_list.setMinimumHeight(110)
        self._img_list.setMaximumHeight(180)
        lay.addWidget(self._img_list)

        card = QFrame(holder)
        card.setProperty("card", True)
        form = QFormLayout(card)
        form.setContentsMargins(14, 12, 14, 12)
        form.setSpacing(8)

        self._img_strip_check = QCheckBox(t("tools.img_strip_exif"), card)
        self._img_strip_check.setChecked(True)
        form.addRow(self._img_strip_check)

        self._img_resize_lbl = QLabel(t("tools.img_resize_lbl"), card)
        size_row = QHBoxLayout()
        self._img_scale_spin = QSpinBox(card)
        self._img_scale_spin.setRange(5, 400)
        self._img_scale_spin.setValue(100)
        self._img_scale_spin.setSuffix(" %")
        size_row.addWidget(self._img_scale_spin)

        self._img_maxw_spin = QSpinBox(card)
        self._img_maxw_spin.setRange(0, 16000)
        self._img_maxw_spin.setValue(0)
        self._img_maxw_spin.setPrefix("W: ")
        self._img_maxw_spin.setSuffix(" px")
        size_row.addWidget(self._img_maxw_spin)

        self._img_maxh_spin = QSpinBox(card)
        self._img_maxh_spin.setRange(0, 16000)
        self._img_maxh_spin.setValue(0)
        self._img_maxh_spin.setPrefix("H: ")
        self._img_maxh_spin.setSuffix(" px")
        size_row.addWidget(self._img_maxh_spin)
        form.addRow(self._img_resize_lbl, size_row)

        self._img_fmt_lbl = QLabel(t("tools.img_fmt_lbl"), card)
        out_row = QHBoxLayout()
        self._img_fmt_combo = QComboBox(card)
        self._img_fmt_combo.addItem(t("tools.img_keep_fmt"), "")
        for fmt in ("webp", "jpg", "png", "avif", "bmp", "tiff"):
            self._img_fmt_combo.addItem(fmt.upper(), fmt)
        self._img_fmt_combo.currentIndexChanged.connect(self._update_image_quality_control)
        out_row.addWidget(self._img_fmt_combo)

        self._img_quality_spin = QSpinBox(card)
        self._img_quality_spin.setRange(40, 100)
        self._img_quality_spin.setValue(self._config.image_quality)
        self._img_quality_spin.setSuffix(" %")
        out_row.addWidget(self._img_quality_spin)

        self._img_run_btn = QPushButton(t("tools.img_run_btn"), card)
        self._img_run_btn.setProperty("primary", "true")
        self._img_run_btn.clicked.connect(self._run_image_batch)
        out_row.addWidget(self._img_run_btn)
        form.addRow(self._img_fmt_lbl, out_row)
        lay.addWidget(card)
        lay.addStretch(1)
        return _wrap_scroll(self, holder)

    def _update_image_quality_control(self) -> None:
        fmt = str(self._img_fmt_combo.currentData() or "").lower()
        self._img_quality_spin.setEnabled(fmt not in {"png", "bmp", "tiff"})

    def _pick_images(self) -> None:
        flt = t("tools.img_dialog_filter")
        if flt == "tools.img_dialog_filter":
            flt = "Images (*.png *.jpg *.jpeg *.jfif *.webp *.bmp *.tiff *.heic *.heif *.avif)"
        files, _ = QFileDialog.getOpenFileNames(
            self,
            t("tools.img_pick"),
            "",
            flt,
        )
        if files:
            self.add_images([Path(raw) for raw in files])

    def add_images(self, paths: list[Path]) -> None:
        for p in paths:
            if p not in self._img_files:
                self._img_files.append(p)
                tags = inspect_image_metadata_count(p)
                self._img_list.addItem(f"{p.name}  ({t('tools.img_meta_tag', count=tags)})")

    def _remove_selected_image(self) -> None:
        row = self._img_list.currentRow()
        if 0 <= row < len(self._img_files):
            self._img_files.pop(row)
            self._img_list.takeItem(row)

    def _clear_images(self) -> None:
        self._img_files.clear()
        self._img_list.clear()

    def _run_image_batch(self) -> None:
        if not self._img_files:
            self._emit_status(t("tools.msg_pick_images"), kind="warning")
            return
        files = list(self._img_files)
        strip_meta = self._img_strip_check.isChecked()
        scale_pct = self._img_scale_spin.value()
        max_w = self._img_maxw_spin.value()
        max_h = self._img_maxh_spin.value()
        fmt = str(self._img_fmt_combo.currentData() or "")
        quality = self._img_quality_spin.value()

        def _work() -> tuple[str, Path | None]:
            first_out: Path | None = None
            ok = 0
            failed: list[str] = []
            for src in files:
                src_ext = src.suffix.lower().lstrip(".")
                dst_ext = fmt or src_ext
                tag = "_clean" if strip_meta else "_resized"
                dst = unique_output_path(
                    src, dst_ext, suffix_tag=tag if dst_ext == src_ext else ""
                )
                src_sz = src.stat().st_size if src.is_file() else 0
                try:
                    process_image(
                        src,
                        dst,
                        strip_metadata=strip_meta,
                        max_width=max_w,
                        max_height=max_h,
                        scale_percent=scale_pct,
                        quality=quality,
                    )
                    HistoryStore.append(
                        src, dst, True, t("tools.hist_image_tools"), src_size=src_sz
                    )
                    if first_out is None:
                        first_out = dst
                    ok += 1
                except Exception as exc:
                    HistoryStore.append(src, None, False, str(exc), src_size=src_sz)
                    failed.append(f"{src.name}: {exc}")
                finally:
                    _release_reserved_path(dst)
            if ok == 0 and failed:
                raise ConversionError(failed[0])
            if failed:
                return (
                    t("tools.msg_done_partial", ok=ok, err=len(failed), detail=failed[0]),
                    first_out,
                )
            return t("tools.msg_done_count", count=ok), first_out

        self._run_async(_work)

    # Custom Profiles sub-tab
    def _build_pipelines_tab(self) -> QWidget:
        holder = QWidget(self)
        lay = QVBoxLayout(holder)
        lay.setContentsMargins(14, 14, 14, 14)
        lay.setSpacing(10)

        self._pipe_list = QListWidget(holder)
        self._pipe_list.setMinimumHeight(115)
        self._pipe_list.setMaximumHeight(184)
        self._pipe_list.currentRowChanged.connect(self._on_pipeline_selected)
        lay.addWidget(self._pipe_list)

        btn_bar = QHBoxLayout()
        self._pipe_run_btn = QPushButton(t("tools.pipe_run"), holder)
        self._pipe_run_btn.setProperty("primary", "true")
        self._pipe_run_btn.clicked.connect(self._run_selected_pipeline)
        btn_bar.addWidget(self._pipe_run_btn)

        self._pipe_queue_btn = QPushButton(t("tools.pipe_run_queue"), holder)
        self._pipe_queue_btn.clicked.connect(self._run_selected_pipeline_on_queue)
        btn_bar.addWidget(self._pipe_queue_btn)

        self._pipe_new_btn = QPushButton(t("tools.pipe_new"), holder)
        self._pipe_new_btn.clicked.connect(self._start_new_pipeline)
        btn_bar.addWidget(self._pipe_new_btn)

        self._pipe_del_btn = QPushButton(t("tools.pipe_delete"), holder)
        self._pipe_del_btn.clicked.connect(self._delete_selected_pipeline)
        btn_bar.addWidget(self._pipe_del_btn)
        btn_bar.addStretch(1)
        lay.addLayout(btn_bar)

        card = QFrame(holder)
        card.setProperty("card", True)
        form = QFormLayout(card)
        form.setContentsMargins(14, 12, 14, 12)
        form.setSpacing(8)

        self._pipe_name_lbl = QLabel(t("tools.pipe_name_lbl"), card)
        self._pipe_name_edit = QLineEdit(card)
        self._pipe_name_edit.setPlaceholderText(t("tools.pipe_name_ph"))
        form.addRow(self._pipe_name_lbl, self._pipe_name_edit)

        self._pipe_target_lbl = QLabel(t("tools.pipe_target_lbl"), card)
        row1 = QHBoxLayout()
        self._pipe_ext_combo = QComboBox(card)
        for ext in ("webp", "jpg", "png", "pdf", "mp3", "mp4", ""):
            self._pipe_ext_combo.addItem(
                ext.upper() if ext else t("tools.pipe_keep_ext"), ext
            )
        row1.addWidget(self._pipe_ext_combo)

        self._pipe_maxw_spin = QSpinBox(card)
        self._pipe_maxw_spin.setRange(0, 16000)
        self._pipe_maxw_spin.setPrefix("MaxPx: ")
        row1.addWidget(self._pipe_maxw_spin)

        self._pipe_qual_spin = QSpinBox(card)
        self._pipe_qual_spin.setRange(40, 100)
        self._pipe_qual_spin.setValue(85)
        self._pipe_qual_spin.setSuffix("%")
        row1.addWidget(self._pipe_qual_spin)
        form.addRow(self._pipe_target_lbl, row1)

        self._pipe_steps_lbl = QLabel(t("tools.pipe_steps_lbl"), card)
        flags = QHBoxLayout()
        self._pipe_strip_chk = QCheckBox(t("tools.pipe_step_exif"), card)
        self._pipe_comp_pdf_chk = QCheckBox(t("tools.pipe_step_pdf"), card)
        self._pipe_trash_chk = QCheckBox(t("tools.pipe_step_trash"), card)
        flags.addWidget(self._pipe_strip_chk)
        flags.addWidget(self._pipe_comp_pdf_chk)
        flags.addWidget(self._pipe_trash_chk)
        flags.addStretch(1)
        form.addRow(self._pipe_steps_lbl, flags)

        self._pipe_wm_lbl = QLabel(t("tools.pipe_wm_lbl"), card)
        wm_row = QHBoxLayout()
        self._pipe_wm_edit = QLineEdit(card)
        self._pipe_wm_edit.setPlaceholderText(t("tools.pipe_wm_ph"))
        wm_row.addWidget(self._pipe_wm_edit, stretch=1)
        self._pipe_save_btn = QPushButton(t("tools.pipe_add"), card)
        self._pipe_save_btn.setProperty("primary", "true")
        self._pipe_save_btn.clicked.connect(self._save_pipeline_from_form)
        wm_row.addWidget(self._pipe_save_btn)
        form.addRow(self._pipe_wm_lbl, wm_row)
        lay.addWidget(card)
        lay.addStretch(1)
        return _wrap_scroll(self, holder)

    def _get_pipelines(self) -> list[PipelineProfile]:
        return [PipelineProfile.from_dict(d) for d in self._config.pipelines]

    def _refresh_pipelines_list(self, select_id: str | None = None) -> None:
        self._pipe_list.blockSignals(True)
        self._pipe_list.clear()
        profs = self._get_pipelines()
        target_row = 0
        for idx, prof in enumerate(profs):
            item = QListWidgetItem(f"{prof.name}   [{prof.summary()}]")
            item.setData(Qt.ItemDataRole.UserRole, prof.id)
            self._pipe_list.addItem(item)
            if select_id and prof.id == select_id:
                target_row = idx
        self._pipe_list.blockSignals(False)
        if self._pipe_list.count() > 0:
            self._pipe_list.setCurrentRow(target_row)
            self._on_pipeline_selected(target_row)
        else:
            self._editing_profile_id = None
        self._refresh_watch_pipeline_combo()
        if hasattr(self, "_watch_list"):
            self._refresh_watch_list()

    def _start_new_pipeline(self) -> None:
        self._editing_profile_id = None
        self._pipe_list.blockSignals(True)
        self._pipe_list.clearSelection()
        self._pipe_list.setCurrentRow(-1)
        self._pipe_list.blockSignals(False)
        self._pipe_name_edit.clear()
        self._pipe_ext_combo.setCurrentIndex(0)
        self._pipe_maxw_spin.setValue(0)
        self._pipe_qual_spin.setValue(self._config.image_quality)
        self._pipe_strip_chk.setChecked(False)
        self._pipe_comp_pdf_chk.setChecked(False)
        self._pipe_trash_chk.setChecked(False)
        self._pipe_wm_edit.clear()
        self._pipe_name_edit.setFocus()

    def _on_pipeline_selected(self, row: int) -> None:
        profs = self._get_pipelines()
        if not (0 <= row < len(profs)):
            self._editing_profile_id = None
            return
        p = profs[row]
        self._editing_profile_id = p.id
        self._pipe_name_edit.setText(p.name)
        idx = self._pipe_ext_combo.findData(p.target_ext)
        if idx >= 0:
            self._pipe_ext_combo.setCurrentIndex(idx)
        self._pipe_maxw_spin.setValue(p.max_width)
        self._pipe_qual_spin.setValue(p.quality)
        self._pipe_strip_chk.setChecked(p.strip_metadata)
        self._pipe_comp_pdf_chk.setChecked(p.compress_pdf)
        self._pipe_trash_chk.setChecked(p.trash_original)
        self._pipe_wm_edit.setText(p.watermark_text)

    def _save_pipeline_from_form(self) -> None:
        name = self._pipe_name_edit.text().strip()
        if not name:
            self._emit_status(t("tools.msg_pipe_name"), kind="warning")
            return
        max_px = self._pipe_maxw_spin.value()
        profs = self._get_pipelines()
        existing_ids = {p.id for p in profs}
        payload: dict[str, object] = {
            "name": name,
            "target_ext": str(self._pipe_ext_combo.currentData() or ""),
            "strip_metadata": self._pipe_strip_chk.isChecked(),
            "max_width": max_px,
            "max_height": max_px,
            "quality": self._pipe_qual_spin.value(),
            "compress_pdf": self._pipe_comp_pdf_chk.isChecked(),
            "pdf_dpi": self._config.pdf_compress_dpi,
            "watermark_text": self._pipe_wm_edit.text().strip(),
            "audio_bitrate": self._config.audio_bitrate,
            "video_quality_preset": self._config.video_quality_preset,
            "trash_original": self._pipe_trash_chk.isChecked(),
        }
        if self._editing_profile_id and self._editing_profile_id in existing_ids:
            payload["id"] = self._editing_profile_id
        prof = PipelineProfile.from_dict(payload)
        updated = False
        for i, existing in enumerate(profs):
            if existing.id == prof.id:
                profs[i] = prof
                updated = True
                break
        if not updated:
            profs.append(prof)
        self._config.pipelines = [p.to_dict() for p in profs]
        self._config.save()
        self._refresh_pipelines_list(select_id=prof.id)
        self._emit_status(t("tools.msg_pipe_saved", name=prof.name), kind="success")

    def _delete_selected_pipeline(self) -> None:
        row = self._pipe_list.currentRow()
        profs = self._get_pipelines()
        if not (0 <= row < len(profs)):
            return
        removed = profs.pop(row)
        self._config.pipelines = [p.to_dict() for p in profs]
        detached_rules = 0
        for raw_rule in self._config.watch_folders:
            if str(raw_rule.get("pipeline_id") or "") == removed.id:
                raw_rule["pipeline_id"] = ""
                detached_rules += 1
        self._config.save()
        self._refresh_pipelines_list()
        if detached_rules > 0 and self._watch_service is not None:
            self._watch_service.reload_rules()
        self._emit_status(t("tools.msg_pipe_deleted", name=removed.name), kind="info")

    def _run_pipeline_paths(self, prof: PipelineProfile, paths: list[Path]) -> None:
        def _work() -> tuple[str, Path | None]:
            first_out: Path | None = None
            ok = 0
            failed: list[str] = []
            for src in paths:
                src_sz = src.stat().st_size if src.is_file() else 0
                try:
                    dst = run_pipeline_on_file(
                        src,
                        prof,
                        self._registry,
                        preferred_doc_engine=self._config.preferred_doc_engine,
                    )
                    HistoryStore.append(src, dst, True, f"[{prof.name}]", src_size=src_sz)
                    if first_out is None:
                        first_out = dst
                    ok += 1
                except Exception as exc:
                    HistoryStore.append(src, None, False, str(exc), src_size=src_sz)
                    failed.append(f"{src.name}: {exc}")
            if ok == 0 and failed:
                raise ConversionError(failed[0])
            if failed:
                summary = t(
                    "tools.msg_done_partial", ok=ok, err=len(failed), detail=failed[0]
                )
                return f"{prof.name}: {summary}", first_out
            return f"{prof.name}: {t('tools.msg_done_count', count=ok)}", first_out

        self._run_async(_work)

    def _run_selected_pipeline(self) -> None:
        row = self._pipe_list.currentRow()
        profs = self._get_pipelines()
        if not (0 <= row < len(profs)):
            self._emit_status(t("tools.msg_pipe_select"), kind="warning")
            return
        prof = profs[row]
        files, _ = QFileDialog.getOpenFileNames(self, prof.name, "", "*.*")
        if files:
            self._run_pipeline_paths(prof, [Path(f) for f in files])

    def _run_selected_pipeline_on_queue(self) -> None:
        row = self._pipe_list.currentRow()
        profs = self._get_pipelines()
        if not (0 <= row < len(profs)):
            self._emit_status(t("tools.msg_pipe_select"), kind="warning")
            return
        queued = self._queue_provider() if self._queue_provider is not None else []
        if not queued:
            self._emit_status(t("tools.msg_queue_empty"), kind="warning")
            return
        self._run_pipeline_paths(profs[row], list(queued))

    # Watch Folders sub-tab
    def _build_watch_tab(self) -> QWidget:
        holder = QWidget(self)
        lay = QVBoxLayout(holder)
        lay.setContentsMargins(14, 14, 14, 14)
        lay.setSpacing(10)

        self._watch_rules_hdr = QLabel(t("tools.watch_rules_hdr"), holder)
        self._watch_rules_hdr.setStyleSheet("font-weight: 700; font-size: 13px;")
        lay.addWidget(self._watch_rules_hdr)

        self._watch_list = QListWidget(holder)
        self._watch_list.setMinimumHeight(90)
        self._watch_list.setMaximumHeight(140)
        lay.addWidget(self._watch_list)

        bar = QHBoxLayout()
        self._watch_toggle_btn = QPushButton(t("tools.watch_toggle"), holder)
        self._watch_toggle_btn.clicked.connect(self._toggle_selected_watch)
        bar.addWidget(self._watch_toggle_btn)

        self._watch_remove_btn = QPushButton(t("tools.watch_remove"), holder)
        self._watch_remove_btn.clicked.connect(self._remove_selected_watch)
        bar.addWidget(self._watch_remove_btn)

        self._watch_scan_btn = QPushButton(t("tools.watch_scan_now"), holder)
        self._watch_scan_btn.setProperty("primary", "true")
        self._watch_scan_btn.clicked.connect(self._scan_watch_now)
        bar.addWidget(self._watch_scan_btn)
        bar.addStretch(1)
        lay.addLayout(bar)

        card = QFrame(holder)
        card.setProperty("card", True)
        form = QFormLayout(card)
        form.setContentsMargins(14, 12, 14, 12)
        form.setSpacing(8)

        self._watch_src_lbl = QLabel(t("tools.watch_src_lbl"), card)
        src_row = QHBoxLayout()
        self._watch_src_edit = QLineEdit(card)
        self._watch_src_edit.setPlaceholderText(t("tools.watch_src_ph"))
        src_row.addWidget(self._watch_src_edit, stretch=1)
        self._watch_src_btn = QPushButton(t("tools.watch_pick_src"), card)
        self._watch_src_btn.clicked.connect(self._pick_watch_src)
        src_row.addWidget(self._watch_src_btn)
        form.addRow(self._watch_src_lbl, src_row)

        self._watch_dst_lbl = QLabel(t("tools.watch_dst_lbl"), card)
        dst_row = QHBoxLayout()
        self._watch_dst_edit = QLineEdit(card)
        self._watch_dst_edit.setPlaceholderText(t("tools.watch_dst_ph"))
        dst_row.addWidget(self._watch_dst_edit, stretch=1)
        self._watch_dst_btn = QPushButton(t("tools.watch_pick_dst"), card)
        self._watch_dst_btn.clicked.connect(self._pick_watch_dst)
        dst_row.addWidget(self._watch_dst_btn)
        form.addRow(self._watch_dst_lbl, dst_row)

        self._watch_rule_lbl = QLabel(t("tools.watch_rule_lbl"), card)
        rule_row = QHBoxLayout()
        self._watch_exts_edit = QLineEdit(card)
        self._watch_exts_edit.setText("heic, png, jpg")
        self._watch_exts_edit.setPlaceholderText("heic, png, jpg  |  *")
        rule_row.addWidget(self._watch_exts_edit, stretch=1)

        self._watch_target_combo = QComboBox(card)
        for ext in ("webp", "jpg", "png", "pdf", "mp3", "mp4"):
            self._watch_target_combo.addItem(ext.upper(), ext)
        rule_row.addWidget(self._watch_target_combo)

        self._watch_pipe_combo = QComboBox(card)
        self._watch_pipe_combo.currentIndexChanged.connect(self._update_watch_target_control)
        rule_row.addWidget(self._watch_pipe_combo)

        self._watch_add_btn = QPushButton(t("tools.watch_add"), card)
        self._watch_add_btn.setProperty("primary", "true")
        self._watch_add_btn.clicked.connect(self._add_watch_rule)
        rule_row.addWidget(self._watch_add_btn)
        form.addRow(self._watch_rule_lbl, rule_row)

        self._watch_trash_chk = QCheckBox(t("tools.watch_trash"), card)
        form.addRow(self._watch_trash_chk)
        lay.addWidget(card)

        self._watch_log_hdr = QLabel(t("tools.watch_log_hdr"), holder)
        self._watch_log_hdr.setStyleSheet("font-weight: 700; font-size: 13px;")
        lay.addWidget(self._watch_log_hdr)

        self._watch_log = QListWidget(holder)
        self._watch_log.setMinimumHeight(76)
        self._watch_log.setMaximumHeight(120)
        lay.addWidget(self._watch_log)
        lay.addStretch(1)
        return _wrap_scroll(self, holder)

    def _update_watch_target_control(self) -> None:
        if hasattr(self, "_watch_target_combo") and hasattr(self, "_watch_pipe_combo"):
            using_pipe = bool(self._watch_pipe_combo.currentData())
            self._watch_target_combo.setEnabled(not using_pipe)

    def _refresh_watch_log_view(self) -> None:
        self._watch_log.clear()
        if not self._watch_log_entries:
            empty_item = QListWidgetItem(t("tools.watch_log_empty"))
            empty_item.setFlags(Qt.ItemFlag.NoItemFlags)
            self._watch_log.addItem(empty_item)
            return
        for entry in self._watch_log_entries:
            self._watch_log.addItem(entry)

    def _refresh_watch_pipeline_combo(self) -> None:
        if not hasattr(self, "_watch_pipe_combo"):
            return
        cur = self._watch_pipe_combo.currentData()
        self._watch_pipe_combo.clear()
        self._watch_pipe_combo.addItem(t("tools.watch_no_pipe"), "")
        for prof in self._get_pipelines():
            self._watch_pipe_combo.addItem(prof.name, prof.id)
        if cur:
            idx = self._watch_pipe_combo.findData(cur)
            if idx >= 0:
                self._watch_pipe_combo.setCurrentIndex(idx)

    def _pick_watch_src(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, t("tools.watch_pick_src"))
        if folder:
            self._watch_src_edit.setText(folder)

    def _pick_watch_dst(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, t("tools.watch_pick_dst"))
        if folder:
            self._watch_dst_edit.setText(folder)

    def _refresh_watch_list(self) -> None:
        self._watch_list.clear()
        if not self._config.watch_folders:
            empty_item = QListWidgetItem(t("tools.watch_rules_empty"))
            empty_item.setFlags(Qt.ItemFlag.NoItemFlags)
            self._watch_list.addItem(empty_item)
            return
        pipe_names = {p.id: p.name for p in default_pipelines()}
        for p in self._get_pipelines():
            pipe_names[p.id] = p.name
        on_lbl = t("tools.watch_on")
        off_lbl = t("tools.watch_off")
        for idx, raw in enumerate(self._config.watch_folders):
            r = WatchFolderRule.from_dict(raw)
            state = on_lbl if r.enabled else off_lbl
            action = (
                pipe_names.get(r.pipeline_id, r.pipeline_id)
                if r.pipeline_id
                else r.target_ext.upper()
            )
            exts = ",".join(r.extensions)
            item = QListWidgetItem(f"[{state}] {r.source_dir} ({exts}) → {action}")
            item.setData(Qt.ItemDataRole.UserRole, idx)
            self._watch_list.addItem(item)

    def _add_watch_rule(self) -> None:
        src_dir = self._watch_src_edit.text().strip()
        if not src_dir or not Path(src_dir).is_dir():
            self._emit_status(t("tools.msg_watch_invalid"), kind="warning")
            return
        rule = WatchFolderRule.from_dict(
            {
                "source_dir": src_dir,
                "output_dir": self._watch_dst_edit.text().strip(),
                "extensions": self._watch_exts_edit.text().strip() or "*",
                "target_ext": str(self._watch_target_combo.currentData() or "webp"),
                "pipeline_id": str(self._watch_pipe_combo.currentData() or ""),
                "trash_original": self._watch_trash_chk.isChecked(),
                "enabled": True,
            }
        )
        if rule.has_overlapping_output_dir():
            self._emit_status(t("tools.msg_watch_same_dir"), kind="warning")
            return
        self._config.watch_folders.append(rule.to_dict())
        self._config.save()
        self._refresh_watch_list()
        if self._watch_service is not None:
            self._watch_service.reload_rules()
        self.watch_rules_changed.emit()
        self._emit_status(t("tools.msg_watch_added", path=rule.source_dir), kind="success")

    def _toggle_selected_watch(self) -> None:
        item = self._watch_list.currentItem()
        if item is None:
            return
        row = item.data(Qt.ItemDataRole.UserRole)
        if not isinstance(row, int) or not (0 <= row < len(self._config.watch_folders)):
            return
        cur = bool(self._config.watch_folders[row].get("enabled", True))
        self._config.watch_folders[row]["enabled"] = not cur
        self._config.save()
        self._refresh_watch_list()
        if self._watch_service is not None:
            self._watch_service.reload_rules()
        self.watch_rules_changed.emit()

    def _remove_selected_watch(self) -> None:
        item = self._watch_list.currentItem()
        if item is None:
            return
        row = item.data(Qt.ItemDataRole.UserRole)
        if not isinstance(row, int) or not (0 <= row < len(self._config.watch_folders)):
            return
        self._config.watch_folders.pop(row)
        self._config.save()
        self._refresh_watch_list()
        if self._watch_service is not None:
            self._watch_service.reload_rules()
        self.watch_rules_changed.emit()

    def _scan_watch_now(self) -> None:
        if self._watch_service is None:
            return
        queued = self._watch_service.scan_now(require_stability=False, include_seeded=True)
        self._emit_status(t("tools.msg_watch_scanned", count=queued), kind="info")

    def _on_watch_converted(self, src: str, dst: str, rule_name: str) -> None:
        self._watch_log_entries.insert(0, f"✓ [{rule_name}] {Path(src).name} → {Path(dst).name}")
        del self._watch_log_entries[100:]
        self._refresh_watch_log_view()
        self.history_updated.emit()

    def _on_watch_failed(self, src: str, err: str, rule_name: str) -> None:
        self._watch_log_entries.insert(0, f"✗ [{rule_name}] {Path(src).name}: {err}")
        del self._watch_log_entries[100:]
        self._refresh_watch_log_view()
        self.history_updated.emit()

    def sync_from_config(self) -> None:
        """Refresh controls, profiles, and watch rules after Settings Save/Import/Reset."""
        if not self._config.pipelines:
            self._config.pipelines = [p.to_dict() for p in default_pipelines()]
        self._img_quality_spin.setValue(self._config.image_quality)
        self._refresh_pipelines_list()
        self._refresh_watch_list()
        self._update_watch_target_control()
        if self._watch_service is not None:
            self._watch_service.reload_rules()

    # Shared async helpers and lifecycle
    def _set_async_buttons_enabled(self, enabled: bool) -> None:
        for btn in self._async_buttons:
            btn.setEnabled(enabled)

    def _run_async(self, fn: Callable[[], tuple[str, Path | None]]) -> None:
        self._status_lbl.setText(t("tools.processing"))
        self._set_async_buttons_enabled(False)
        worker = _TaskWorker(fn, self)
        worker.completed.connect(lambda ok, msg, out, w=worker: self._on_task_done(ok, msg, out, w))
        worker.finished.connect(lambda w=worker: self._cleanup_worker(w))
        self._workers.append(worker)
        worker.start()

    def _on_task_done(
        self, ok: bool, msg: str, out_path: Path | None, worker: _TaskWorker
    ) -> None:
        self._emit_status(msg, kind="success" if ok else "error", out_path=out_path)
        self.history_updated.emit()

    def _cleanup_worker(self, worker: _TaskWorker) -> None:
        if worker in self._workers:
            self._workers.remove(worker)
        if not self._workers:
            self._set_async_buttons_enabled(True)
        worker.deleteLater()

    def _emit_status(self, msg: str, *, kind: str = "info", out_path: Path | None = None) -> None:
        self._status_lbl.setText(msg)
        self.toast_requested.emit(msg, kind, out_path)

    def apply_language(self) -> None:
        self._header_lbl.setText(t("tools.title"))
        self._tabs.setTabText(0, t("tools.tab_pdf").replace("&", "&&"))
        self._tabs.setTabText(1, t("tools.tab_image").replace("&", "&&"))
        self._tabs.setTabText(2, t("tools.tab_pipelines").replace("&", "&&"))
        self._tabs.setTabText(3, t("tools.tab_watch").replace("&", "&&"))

        self._pdf_pick_btn.setText(t("tools.pdf_pick"))
        if self._pdf_path is None:
            self._pdf_info_lbl.setText(t("tools.pdf_none"))
        else:
            self._pdf_info_lbl.setText(
                t(
                    "tools.pdf_pages_info",
                    name=self._pdf_path.name,
                    pages=self._pdf_page_count,
                )
            )
        self._pdf_split_mode_lbl.setText(t("tools.pdf_split_mode_lbl"))
        self._pdf_split_mode.setItemText(0, t("tools.pdf_split_each"))
        self._pdf_split_mode.setItemText(1, t("tools.pdf_split_chunks"))
        self._pdf_split_mode.setItemText(2, t("tools.pdf_split_range"))
        self._pdf_pages_lbl.setText(t("tools.pdf_pages_lbl"))
        self._pdf_split_btn.setText(t("tools.pdf_split_btn"))
        self._pdf_reorder_lbl.setText(t("tools.pdf_reorder_lbl"))
        self._pdf_reorder_mode.setItemText(0, t("tools.pdf_keep_mode"))
        self._pdf_reorder_mode.setItemText(1, t("tools.pdf_delete_mode"))
        self._pdf_reorder_edit.setPlaceholderText(t("tools.pdf_reorder_ph"))
        self._pdf_reorder_btn.setText(t("tools.pdf_reorder_btn"))
        self._pdf_pw_lbl.setText(t("tools.pdf_pw_lbl"))
        self._pdf_pw_edit.setPlaceholderText(t("tools.pdf_pw_ph"))
        self._pdf_pw_show_chk.setText(t("tools.pdf_pw_show"))
        self._pdf_encrypt_btn.setText(t("tools.pdf_encrypt_btn"))
        self._pdf_decrypt_btn.setText(t("tools.pdf_decrypt_btn"))
        self._pdf_wm_lbl.setText(t("tools.pdf_wm_lbl"))
        self._pdf_wm_text.setPlaceholderText(t("tools.pdf_wm_ph"))
        self._pdf_wm_btn.setText(t("tools.pdf_watermark_btn"))

        self._img_pick_btn.setText(t("tools.img_pick"))
        self._img_remove_btn.setText(t("tools.img_remove"))
        self._img_clear_btn.setText(t("tools.img_clear"))
        self._img_strip_check.setText(t("tools.img_strip_exif"))
        self._img_resize_lbl.setText(t("tools.img_resize_lbl"))
        self._img_fmt_lbl.setText(t("tools.img_fmt_lbl"))
        self._img_fmt_combo.setItemText(0, t("tools.img_keep_fmt"))
        self._img_run_btn.setText(t("tools.img_run_btn"))

        self._pipe_name_lbl.setText(t("tools.pipe_name_lbl"))
        self._pipe_name_edit.setPlaceholderText(t("tools.pipe_name_ph"))
        self._pipe_target_lbl.setText(t("tools.pipe_target_lbl"))
        keep_idx = self._pipe_ext_combo.findData("")
        if keep_idx >= 0:
            self._pipe_ext_combo.setItemText(keep_idx, t("tools.pipe_keep_ext"))
        self._pipe_steps_lbl.setText(t("tools.pipe_steps_lbl"))
        self._pipe_strip_chk.setText(t("tools.pipe_step_exif"))
        self._pipe_comp_pdf_chk.setText(t("tools.pipe_step_pdf"))
        self._pipe_trash_chk.setText(t("tools.pipe_step_trash"))
        self._pipe_wm_lbl.setText(t("tools.pipe_wm_lbl"))
        self._pipe_wm_edit.setPlaceholderText(t("tools.pipe_wm_ph"))
        self._pipe_save_btn.setText(t("tools.pipe_add"))
        self._pipe_new_btn.setText(t("tools.pipe_new"))
        self._pipe_del_btn.setText(t("tools.pipe_delete"))
        self._pipe_run_btn.setText(t("tools.pipe_run"))
        self._pipe_queue_btn.setText(t("tools.pipe_run_queue"))

        self._watch_rules_hdr.setText(t("tools.watch_rules_hdr"))
        self._watch_log_hdr.setText(t("tools.watch_log_hdr"))
        self._watch_src_lbl.setText(t("tools.watch_src_lbl"))
        self._watch_src_edit.setPlaceholderText(t("tools.watch_src_ph"))
        self._watch_dst_lbl.setText(t("tools.watch_dst_lbl"))
        self._watch_dst_edit.setPlaceholderText(t("tools.watch_dst_ph"))
        self._watch_rule_lbl.setText(t("tools.watch_rule_lbl"))
        self._watch_trash_chk.setText(t("tools.watch_trash"))
        self._watch_add_btn.setText(t("tools.watch_add"))
        self._watch_toggle_btn.setText(t("tools.watch_toggle"))
        self._watch_remove_btn.setText(t("tools.watch_remove"))
        self._watch_scan_btn.setText(t("tools.watch_scan_now"))
        self._watch_src_btn.setText(t("tools.watch_pick_src"))
        self._watch_dst_btn.setText(t("tools.watch_pick_dst"))
        self._refresh_watch_pipeline_combo()
        self._refresh_watch_list()
        self._refresh_watch_log_view()

    def shutdown(self) -> None:
        for w in list(self._workers):
            if w.isRunning():
                w.wait(2000)
