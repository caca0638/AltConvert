"""Dedicated OCR workspace tab for interactive photo/PDF region text extraction."""

from __future__ import annotations

import difflib
import html as _html
import tempfile
import threading
from pathlib import Path
from typing import Any

import pymupdf
from PIL import Image
from PySide6.QtCore import QRect, Qt, QThread, QTimer, Signal
from PySide6.QtGui import QKeySequence, QShortcut, QTextCursor
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QSplitter,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from altconvert.config import AppConfig
from altconvert.engines import EngineRegistry
from altconvert.engines.ocr_engine import OcrEngine, get_available_ocr_languages
from altconvert.engines.ocr_preprocess import load_rgb_with_exif
from altconvert.engines.ocr_providers import (
    DEFAULT_OLLAMA_TEXT_MODEL,
    DEFAULT_OLLAMA_URL,
    DEFAULT_OLLAMA_VISION_MODEL,
    list_ollama_models,
    pick_best_ollama_text_model,
    pick_best_ollama_vision_model,
    probe_ollama_status,
    pull_ollama_model,
    run_ollama_turkish_cleanup,
)
from altconvert.i18n import t
from altconvert.ui.ocr_canvas import OcrImageCanvas, pil_to_qpixmap
from altconvert.ui.screen_ocr import qimage_to_pil
from altconvert.ui.theme import (
    apply_windows_titlebar_theme,
    build_app_palette,
    build_app_stylesheet,
)

OCR_PICK_FILTER = (
    "Görsel ve PDF Dosyaları (*.png *.jpg *.jpeg *.webp *.bmp "
    "*.tiff *.heic *.avif *.gif *.jfif *.pdf);;Tüm Dosyalar (*)"
)


def _ocr_pick_filter() -> str:
    val = t("ocr.dialog_filter_media")
    return OCR_PICK_FILTER if val == "ocr.dialog_filter_media" else val


def _rotate_pil(img: Image.Image, degrees_cw: int) -> Image.Image:
    deg = degrees_cw % 360
    if deg == 90:
        return img.transpose(Image.Transpose.ROTATE_270)
    if deg == 180:
        return img.transpose(Image.Transpose.ROTATE_180)
    if deg == 270:
        return img.transpose(Image.Transpose.ROTATE_90)
    return img


class OcrExtractWorker(QThread):
    """Runs full-page or cropped-region OCR asynchronously off the UI thread."""

    text_ready = Signal(str, object)  # extracted_text, source_path | None
    region_started = Signal(object, int, int)  # QRect, current_1_based, total
    region_done = Signal(object, str)  # QRect, extracted_text
    batch_regions_finished = Signal()
    error_ready = Signal(str)

    def __init__(
        self,
        *,
        registry: EngineRegistry,
        src_path: Path | None = None,
        pil_image: Image.Image | None = None,
        regions: list[tuple[QRect, Image.Image]] | None = None,
        language: str = "auto",
        enhance_contrast: bool = False,
        provider: str = "auto",
        preprocess_mode: str = "auto",
        ollama_base_url: str = DEFAULT_OLLAMA_URL,
        ollama_vision_model: str = DEFAULT_OLLAMA_VISION_MODEL,
        rotation_deg: int = 0,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._registry = registry
        self._src_path = src_path
        self._pil_image = pil_image
        self._regions = list(regions) if regions else None
        self._language = language
        self._enhance_contrast = enhance_contrast
        self._provider = provider
        self._preprocess_mode = preprocess_mode
        self._ollama_base_url = ollama_base_url
        self._ollama_vision_model = ollama_vision_model
        self._rotation_deg = rotation_deg % 360
        self._cancel_event = threading.Event()

    def request_cancel(self) -> None:
        self._cancel_event.set()

    def run(self) -> None:
        existing = self._registry.get_engine("ocr")
        eng = existing if isinstance(existing, OcrEngine) else OcrEngine()
        try:
            kwargs: dict[str, Any] = {
                "cancel_event": self._cancel_event,
                "language": self._language,
                "enhance_contrast": self._enhance_contrast,
                "provider": self._provider,
                "preprocess_mode": self._preprocess_mode,
                "ollama_base_url": self._ollama_base_url,
                "ollama_vision_model": self._ollama_vision_model,
            }
            if self._regions is not None:
                total = len(self._regions)
                for idx, (rect, crop_pil) in enumerate(self._regions, start=1):
                    if self._cancel_event.is_set():
                        return
                    self.region_started.emit(rect, idx, total)
                    txt = eng.extract_text_from_image(
                        crop_pil, region_crop=True, **kwargs
                    )
                    if self._cancel_event.is_set():
                        return
                    self.region_done.emit(rect, txt)
                if not self._cancel_event.is_set():
                    self.batch_regions_finished.emit()
                return

            if self._src_path is not None:
                if self._src_path.suffix.lower() == ".pdf" and self._rotation_deg != 0:
                    with tempfile.TemporaryDirectory(prefix="altconvert_rot_ocr_") as tmp_dir:
                        rot_pdf = Path(tmp_dir) / "rotated_source.pdf"
                        doc = pymupdf.open(self._src_path)
                        try:
                            for p_idx in range(len(doc)):
                                page = doc[p_idx]
                                page.set_rotation((page.rotation + self._rotation_deg) % 360)
                            doc.save(str(rot_pdf))
                        finally:
                            doc.close()
                        txt = eng.extract_text(rot_pdf, **kwargs)
                else:
                    txt = eng.extract_text(self._src_path, **kwargs)
                if not self._cancel_event.is_set():
                    self.text_ready.emit(txt, self._src_path)
            elif self._pil_image is not None:
                txt = eng.extract_text_from_image(self._pil_image, **kwargs)
                if not self._cancel_event.is_set():
                    self.text_ready.emit(txt, None)
        except Exception as exc:
            if not self._cancel_event.is_set():
                self.error_ready.emit(str(exc))


class OcrCleanupWorker(QThread):
    """Runs offline Turkish spelling/diacritic refinement via local Ollama text model."""

    cleaned_ready = Signal(str)
    error_ready = Signal(str)

    def __init__(
        self,
        raw_text: str,
        *,
        base_url: str = DEFAULT_OLLAMA_URL,
        model: str = DEFAULT_OLLAMA_TEXT_MODEL,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._raw_text = raw_text
        self._base_url = base_url
        self._model = model
        self._cancel_event = threading.Event()

    def request_cancel(self) -> None:
        self._cancel_event.set()

    def run(self) -> None:
        try:
            models = list_ollama_models(self._base_url)
            chosen = pick_best_ollama_text_model(models, preferred=self._model)
            if not chosen:
                if not self._cancel_event.is_set():
                    self.error_ready.emit(t("ocr.err_no_text_model"))
                return
            refined = run_ollama_turkish_cleanup(
                self._raw_text,
                model=chosen,
                base_url=self._base_url,
                cancel_event=self._cancel_event,
            )
            if not self._cancel_event.is_set():
                self.cleaned_ready.emit(refined)
        except Exception as exc:
            if not self._cancel_event.is_set():
                self.error_ready.emit(str(exc))


class OcrLanguagesWorker(QThread):
    """Loads available Windows Media OCR / Tesseract languages off the GUI thread."""

    languages_ready = Signal(object)  # list[tuple[str, str]]

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)

    def run(self) -> None:
        langs = get_available_ocr_languages()
        self.languages_ready.emit(langs)


class OllamaStatusWorker(QThread):
    """Probes local Ollama daemon and installed models without blocking UI."""

    status_ready = Signal(bool, object)  # running, list[str]

    def __init__(self, base_url: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._base_url = base_url

    def run(self) -> None:
        running, models = probe_ollama_status(self._base_url, timeout=0.8)
        self.status_ready.emit(running, models)


class OllamaPullWorker(QThread):
    """Pulls an Ollama model cleanly with progress notifications."""

    progress_text = Signal(str)
    pull_finished = Signal(bool, str)

    def __init__(self, model: str, base_url: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._model = model
        self._base_url = base_url
        self._cancel_event = threading.Event()

    def request_cancel(self) -> None:
        self._cancel_event.set()

    def run(self) -> None:
        try:
            def _emit_progress(msg: str) -> None:
                if not self._cancel_event.is_set():
                    self.progress_text.emit(msg)

            pull_ollama_model(
                self._model,
                base_url=self._base_url,
                progress_callback=_emit_progress,
                cancel_event=self._cancel_event,
            )
            if not self._cancel_event.is_set():
                self.pull_finished.emit(True, t("ocr.ollama_pull_ok", model=self._model))
        except Exception as exc:
            if not self._cancel_event.is_set():
                self.pull_finished.emit(False, str(exc))


class SearchablePdfWorker(QThread):
    """Exports an image or PDF (with optional rotation) into a searchable PDF off the UI thread."""

    progress_changed = Signal(int)
    finished_pdf = Signal(bool, str)  # (ok, message_or_filename)

    def __init__(
        self,
        *,
        dst_path: Path,
        ocr_options: dict[str, Any],
        src_path: Path | None = None,
        pil_image: Image.Image | None = None,
        rotation_deg: int = 0,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._dst_path = dst_path
        self._opts = dict(ocr_options)
        self._src_path = src_path
        self._pil_image = pil_image
        self._rotation_deg = rotation_deg % 360
        self._cancel_event = threading.Event()

    def request_cancel(self) -> None:
        self._cancel_event.set()

    def run(self) -> None:
        eng = OcrEngine(
            language=self._opts["language"],
            enhance_contrast=self._opts["enhance_contrast"],
            provider=self._opts["provider"],
            preprocess_mode=self._opts["preprocess_mode"],
            ollama_base_url=self._opts["ollama_base_url"],
            ollama_vision_model=self._opts["ollama_vision_model"],
        )
        try:
            with tempfile.TemporaryDirectory(prefix="altconvert_spdf_") as tmp_dir:
                tmp_root = Path(tmp_dir)
                if self._src_path is not None and self._src_path.suffix.lower() == ".pdf":
                    input_path = self._src_path
                    if self._rotation_deg != 0:
                        rot_pdf = tmp_root / "rotated_source.pdf"
                        doc = pymupdf.open(self._src_path)
                        try:
                            for p_idx in range(len(doc)):
                                page = doc[p_idx]
                                page.set_rotation((page.rotation + self._rotation_deg) % 360)
                            doc.save(str(rot_pdf))
                        finally:
                            doc.close()
                        input_path = rot_pdf
                    eng.make_searchable_pdf(
                        input_path,
                        self._dst_path,
                        cancel_event=self._cancel_event,
                        progress_callback=self.progress_changed.emit,
                    )
                elif self._src_path is not None and self._rotation_deg == 0:
                    eng.make_searchable_pdf(
                        self._src_path,
                        self._dst_path,
                        cancel_event=self._cancel_event,
                        progress_callback=self.progress_changed.emit,
                    )
                elif self._pil_image is not None:
                    tmp_png = tmp_root / "source.png"
                    self._pil_image.save(tmp_png, format="PNG")
                    eng.make_searchable_pdf(
                        tmp_png,
                        self._dst_path,
                        cancel_event=self._cancel_event,
                        progress_callback=self.progress_changed.emit,
                    )
                else:
                    raise RuntimeError(t("ocr.err_no_pdf_source"))
            if not self._cancel_event.is_set():
                self.finished_pdf.emit(True, self._dst_path.name)
        except Exception as exc:
            if not self._cancel_event.is_set():
                self.finished_pdf.emit(False, str(exc))


class OcrStudioWidget(QWidget):
    """Interactive OCR workspace with Adobe-style photo region selection and local AI."""

    screen_capture_requested = Signal()

    def __init__(
        self,
        config: AppConfig,
        registry: EngineRegistry,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._config = config
        self._registry = registry
        self._current_file: Path | None = None
        self._current_pil: Image.Image | None = None
        self._base_pil: Image.Image | None = None
        self._rotation_deg = 0
        self._pdf_page_index = 0
        self._pdf_page_count = 0
        self._current_caption: str = ""
        self._raw_ocr_text: str | None = None
        self._worker: OcrExtractWorker | None = None
        self._cleanup_worker: OcrCleanupWorker | None = None
        self._pdf_worker: SearchablePdfWorker | None = None
        self._pull_worker: OllamaPullWorker | None = None
        self._status_worker: OllamaStatusWorker | None = None
        self._lang_worker: OcrLanguagesWorker | None = None
        self._retiring_workers: list[QThread] = []
        self._langs_loaded = False
        self._shutting_down = False
        self._replace_next_result = False
        self._batch_extracted_any = False

        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 18, 20, 18)
        lay.setSpacing(8)

        # Row 1: Header + language + contrast
        top = QHBoxLayout()
        self._header_lbl = QLabel(t("ocr.title"), self)
        self._header_lbl.setStyleSheet("font-size: 18px; font-weight: 700;")
        top.addWidget(self._header_lbl, stretch=1)

        self._lang_combo = QComboBox(self)
        self._lang_combo.addItem(t("ocr.lang_auto"), "auto")
        self._lang_combo.setMinimumWidth(195)
        self._lang_combo.currentIndexChanged.connect(self._on_options_changed)
        top.addWidget(self._lang_combo)

        self._adv_toggle_btn = QPushButton(t("ocr.options_open"), self)
        self._adv_toggle_btn.setStyleSheet("QPushButton { padding: 4px 8px; font-size: 12px; }")
        self._adv_toggle_btn.clicked.connect(self._toggle_advanced_panel)
        top.addWidget(self._adv_toggle_btn)
        lay.addLayout(top)

        # Row 2: Collapsible Engine + preprocessing profile + local AI status
        self._advanced_panel = QWidget(self)
        mode_row = QHBoxLayout(self._advanced_panel)
        mode_row.setContentsMargins(0, 0, 0, 0)
        mode_row.setSpacing(8)
        self._provider_lbl = QLabel(t("ocr.provider_lbl"), self._advanced_panel)
        mode_row.addWidget(self._provider_lbl)
        self._provider_combo = QComboBox(self._advanced_panel)
        self._provider_combo.addItem(t("ocr.prov_auto"), "auto")
        self._provider_combo.addItem(t("ocr.prov_ollama"), "ollama_vision")
        self._provider_combo.addItem(t("ocr.prov_winrt"), "winrt")
        p_idx = self._provider_combo.findData(self._config.ocr_provider)
        if p_idx >= 0:
            self._provider_combo.setCurrentIndex(p_idx)
        self._provider_combo.currentIndexChanged.connect(self._on_options_changed)
        mode_row.addWidget(self._provider_combo)

        self._pre_lbl = QLabel(t("ocr.pre_lbl"), self._advanced_panel)
        mode_row.addWidget(self._pre_lbl)
        self._preprocess_combo = QComboBox(self._advanced_panel)
        self._preprocess_combo.addItem(t("ocr.pre_auto"), "auto")
        self._preprocess_combo.addItem(t("ocr.pre_screen"), "screenshot")
        self._preprocess_combo.addItem(t("ocr.pre_doc"), "document")
        self._preprocess_combo.addItem(t("ocr.pre_hw"), "handwriting_classic")
        self._preprocess_combo.addItem(t("ocr.pre_hw_vlm"), "handwriting_vlm")
        self._preprocess_combo.addItem(t("ocr.pre_none"), "none")
        m_idx = self._preprocess_combo.findData(self._config.ocr_preprocess_mode)
        if m_idx >= 0:
            self._preprocess_combo.setCurrentIndex(m_idx)
        self._preprocess_combo.currentIndexChanged.connect(self._on_options_changed)
        mode_row.addWidget(self._preprocess_combo)

        self._ollama_last_state: tuple[bool, list[str]] | None = None
        self._ollama_badge = QLabel("Ollama: ...", self._advanced_panel)
        self._ollama_badge.setProperty("muted", "true")
        mode_row.addWidget(self._ollama_badge, stretch=1)

        self._pull_model_btn = QPushButton(
            f"Ollama: {self._config.ollama_vision_model}",
            self._advanced_panel,
        )
        self._pull_model_btn.setVisible(False)
        self._pull_model_btn.clicked.connect(self._start_pull_vision_model)
        mode_row.addWidget(self._pull_model_btn)
        lay.addWidget(self._advanced_panel)

        _compact_action_css = "QPushButton { padding: 6px 10px; }"

        # Row 3a: Source input actions
        actions = QHBoxLayout()
        actions.setSpacing(6)
        self._pick_btn = QPushButton(t("ocr.pick_btn"), self)
        self._pick_btn.setProperty("primary", "true")
        self._pick_btn.setStyleSheet(_compact_action_css)
        self._pick_btn.clicked.connect(self._pick_image_dialog)
        actions.addWidget(self._pick_btn)

        self._paste_btn = QPushButton(t("ocr.paste_btn"), self)
        self._paste_btn.setStyleSheet(_compact_action_css)
        self._paste_btn.clicked.connect(self.paste_from_clipboard)
        actions.addWidget(self._paste_btn)

        self._screen_btn = QPushButton(t("ocr.snip_btn"), self)
        self._screen_btn.setStyleSheet(_compact_action_css)
        self._screen_btn.clicked.connect(self.screen_capture_requested.emit)
        actions.addWidget(self._screen_btn)

        actions.addStretch(1)

        self._extract_btn = QPushButton(t("ocr.extract_all"), self)
        self._extract_btn.setStyleSheet(_compact_action_css)
        self._extract_btn.clicked.connect(self.run_ocr)
        actions.addWidget(self._extract_btn)
        lay.addLayout(actions)

        # Row 3b: Selection workflow controls
        sel_actions = QHBoxLayout()
        sel_actions.setSpacing(8)
        self._multi_region_check = QCheckBox(t("ocr.multi_region"), self)
        self._multi_region_check.toggled.connect(self._on_multi_select_toggled)
        sel_actions.addWidget(self._multi_region_check)

        self._extract_regions_btn = QPushButton(t("ocr.extract_regions", count=0), self)
        self._extract_regions_btn.setProperty("primary", "true")
        self._extract_regions_btn.setStyleSheet(_compact_action_css)
        self._extract_regions_btn.setVisible(False)
        self._extract_regions_btn.setEnabled(False)
        self._extract_regions_btn.clicked.connect(self.run_queued_regions_ocr)
        sel_actions.addWidget(self._extract_regions_btn)

        self._append_mode_check = QCheckBox(t("ocr.append"), self)
        self._append_mode_check.setChecked(True)
        sel_actions.addWidget(self._append_mode_check)

        self._contrast_check = QCheckBox(t("ocr.enhance"), self)
        self._contrast_check.setChecked(self._config.ocr_enhance_contrast)
        self._contrast_check.stateChanged.connect(self._on_options_changed)
        sel_actions.addWidget(self._contrast_check)
        sel_actions.addStretch(1)

        self._cancel_ocr_btn = QPushButton(t("ocr.cancel"), self)
        self._cancel_ocr_btn.setStyleSheet(_compact_action_css)
        self._cancel_ocr_btn.setVisible(False)
        self._cancel_ocr_btn.clicked.connect(self._cancel_active_operations)
        sel_actions.addWidget(self._cancel_ocr_btn)
        lay.addLayout(sel_actions)

        # Body: Resizable horizontal splitter (60% Interactive Canvas / 40% Text Panel)
        self._splitter = QSplitter(Qt.Orientation.Horizontal, self)
        self._splitter.setChildrenCollapsible(False)

        self._preview_box = OcrImageCanvas(self)
        self._show_preprocessed_check = self._preview_box.show_preprocessed_check
        self._show_preprocessed_check.stateChanged.connect(
            lambda: self._update_preview_pixmap(reset_fit=False, clear_marks=False)
        )
        self._preview_box.file_dropped.connect(self.load_file)
        self._preview_box.region_drawn.connect(self._on_canvas_region_drawn)
        self._preview_box.queued_regions_changed.connect(self._on_queued_regions_changed)
        self._preview_box.rotate_requested.connect(self._rotate_source)
        self._preview_box.page_change_requested.connect(self._change_pdf_page)
        self._splitter.addWidget(self._preview_box)

        right = QFrame(self)
        right.setProperty("card", True)
        right.setMinimumWidth(285)
        r_lay = QVBoxLayout(right)
        r_lay.setContentsMargins(12, 12, 12, 12)
        r_lay.setSpacing(8)

        r_head = QHBoxLayout()
        self._status_lbl = QLabel(t("ocr.status_ready"), right)
        self._status_lbl.setProperty("muted", "true")
        self._status_lbl.setWordWrap(True)
        r_head.addWidget(self._status_lbl, stretch=1)

        self._stats_lbl = QLabel(t("ocr.chars", count=0), right)
        self._stats_lbl.setProperty("muted", "true")
        r_head.addWidget(self._stats_lbl)
        r_lay.addLayout(r_head)

        self._text_edit = QPlainTextEdit(right)
        self._text_edit.setPlaceholderText(t("ocr.output_ph"))
        self._text_edit.textChanged.connect(self._update_text_stats)
        r_lay.addWidget(self._text_edit, stretch=1)

        _compact_out_css = "QPushButton { padding: 5px 7px; }"

        out_row_1 = QHBoxLayout()
        out_row_1.setSpacing(6)
        self._copy_btn = QPushButton(t("ocr.copy"), right)
        self._copy_btn.setProperty("primary", "true")
        self._copy_btn.setStyleSheet(_compact_out_css)
        self._copy_btn.clicked.connect(self._copy_text_to_clipboard)
        out_row_1.addWidget(self._copy_btn)

        self._save_txt_btn = QPushButton(t("ocr.save_txt"), right)
        self._save_txt_btn.setStyleSheet(_compact_out_css)
        self._save_txt_btn.clicked.connect(self._save_as_txt)
        out_row_1.addWidget(self._save_txt_btn)

        self._save_pdf_btn = QPushButton(t("ocr.save_pdf"), right)
        self._save_pdf_btn.setStyleSheet(_compact_out_css)
        self._save_pdf_btn.clicked.connect(self._save_as_searchable_pdf)
        out_row_1.addWidget(self._save_pdf_btn)
        out_row_1.addStretch(1)
        r_lay.addLayout(out_row_1)

        out_row_2 = QHBoxLayout()
        out_row_2.setSpacing(6)
        self._ai_cleanup_btn = QPushButton(t("ocr.ai_clean"), right)
        self._ai_cleanup_btn.setStyleSheet(_compact_out_css)
        self._ai_cleanup_btn.clicked.connect(self.run_ai_cleanup)
        out_row_2.addWidget(self._ai_cleanup_btn)

        self._revert_raw_btn = QPushButton(t("ocr.revert"), right)
        self._revert_raw_btn.setStyleSheet(_compact_out_css)
        self._revert_raw_btn.setVisible(False)
        self._revert_raw_btn.clicked.connect(self._revert_raw_text)
        out_row_2.addWidget(self._revert_raw_btn)

        self._diff_btn = QPushButton(t("ocr.diff"), right)
        self._diff_btn.setStyleSheet(_compact_out_css)
        self._diff_btn.setVisible(False)
        self._diff_btn.clicked.connect(self._show_cleanup_diff)
        out_row_2.addWidget(self._diff_btn)

        out_row_2.addStretch(1)

        self._clear_btn = QPushButton(t("ocr.clear"), right)
        self._clear_btn.setStyleSheet(_compact_out_css)
        self._clear_btn.clicked.connect(self.clear)
        out_row_2.addWidget(self._clear_btn)
        r_lay.addLayout(out_row_2)

        self._splitter.addWidget(right)
        self._splitter.setStretchFactor(0, 3)
        self._splitter.setStretchFactor(1, 2)
        self._splitter.setSizes([640, 420])
        lay.addWidget(self._splitter, stretch=1)

        self._paste_shortcut = QShortcut(QKeySequence("Ctrl+V"), self)
        self._paste_shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self._paste_shortcut.activated.connect(self._on_paste_shortcut)
        self._update_empty_state_buttons()

        QTimer.singleShot(50, self.refresh_languages)
        QTimer.singleShot(120, self.refresh_ollama_status)

    def apply_theme(self, theme: str) -> None:
        self._preview_box.apply_theme(theme)

    def apply_language(self) -> None:
        self._header_lbl.setText(t("ocr.title"))
        if self._lang_combo.count() > 0 and self._lang_combo.itemData(0) == "auto":
            self._lang_combo.setItemText(0, t("ocr.lang_auto"))
        self._contrast_check.setText(t("ocr.enhance"))
        showing = not self._advanced_panel.isHidden()
        self._adv_toggle_btn.setText(t("ocr.options_open") if showing else t("ocr.options_closed"))
        self._provider_lbl.setText(t("ocr.provider_lbl"))
        for i, key in enumerate(("ocr.prov_auto", "ocr.prov_ollama", "ocr.prov_winrt")):
            if i < self._provider_combo.count():
                self._provider_combo.setItemText(i, t(key))
        self._pre_lbl.setText(t("ocr.pre_lbl"))
        for i, key in enumerate(
            (
                "ocr.pre_auto",
                "ocr.pre_screen",
                "ocr.pre_doc",
                "ocr.pre_hw",
                "ocr.pre_hw_vlm",
                "ocr.pre_none",
            )
        ):
            if i < self._preprocess_combo.count():
                self._preprocess_combo.setItemText(i, t(key))
        self._pick_btn.setText(t("ocr.pick_btn"))
        self._paste_btn.setText(t("ocr.paste_btn"))
        self._screen_btn.setText(t("ocr.snip_btn"))
        self._extract_btn.setText(t("ocr.extract_all"))
        self._multi_region_check.setText(t("ocr.multi_region"))
        self._append_mode_check.setText(t("ocr.append"))
        self._extract_regions_btn.setText(
            t("ocr.extract_regions", count=len(self._preview_box.queued_regions()))
        )
        self._cancel_ocr_btn.setText(t("ocr.cancel"))
        self._text_edit.setPlaceholderText(t("ocr.output_ph"))
        self._copy_btn.setText(t("ocr.copy"))
        self._save_txt_btn.setText(t("ocr.save_txt"))
        self._save_pdf_btn.setText(t("ocr.save_pdf"))
        self._ai_cleanup_btn.setText(t("ocr.ai_clean"))
        self._revert_raw_btn.setText(t("ocr.revert"))
        self._diff_btn.setText(t("ocr.diff"))
        self._clear_btn.setText(t("ocr.clear"))
        self._update_text_stats()
        if self._current_file is None and self._current_pil is None:
            self._status_lbl.setText(t("ocr.status_ready"))
        self._preview_box.apply_language()
        self._update_ollama_badge()

    def _toggle_advanced_panel(self) -> None:
        showing = self._advanced_panel.isHidden()
        self._advanced_panel.setVisible(showing)
        self._adv_toggle_btn.setText(t("ocr.options_open") if showing else t("ocr.options_closed"))

    def _on_paste_shortcut(self) -> None:
        if self._text_edit.hasFocus():
            self._text_edit.paste()
            return
        self.paste_from_clipboard()

    def _track_worker(self, worker: QThread, slot_attr: str) -> None:
        def _defer_cleanup(w: QThread = worker, attr: str = slot_attr) -> None:
            def _do_cleanup() -> None:
                if getattr(self, attr, None) is w:
                    setattr(self, attr, None)
                if w in self._retiring_workers:
                    self._retiring_workers.remove(w)
                w.deleteLater()

            QTimer.singleShot(0, _do_cleanup)

        worker.finished.connect(_defer_cleanup)

    def _retire_worker(self, slot_attr: str, wait_ms: int = 1200) -> None:
        worker = getattr(self, slot_attr, None)
        setattr(self, slot_attr, None)
        if worker is None:
            return
        if hasattr(worker, "request_cancel"):
            worker.request_cancel()
        if worker.isRunning():
            worker.wait(wait_ms)
        if worker.isRunning():
            if worker not in self._retiring_workers:
                self._retiring_workers.append(worker)

    def refresh_languages(self) -> None:
        if self._langs_loaded or self._shutting_down:
            return
        if self._lang_worker is not None and self._lang_worker.isRunning():
            return
        worker = OcrLanguagesWorker(parent=self)
        worker.languages_ready.connect(self._on_languages_ready)
        self._track_worker(worker, "_lang_worker")
        self._lang_worker = worker
        worker.start()

    def _on_languages_ready(self, langs_obj: object) -> None:
        sender = self.sender()
        if sender is not None and sender is not self._lang_worker:
            return
        if self._shutting_down or not isinstance(langs_obj, list):
            return
        current = self._config.ocr_language
        self._lang_combo.blockSignals(True)
        self._lang_combo.clear()
        seen_tags: set[str] = set()
        self._lang_combo.addItem(t("ocr.lang_auto"), "auto")
        seen_tags.add("auto")
        for tag, display in langs_obj:
            if tag in seen_tags:
                continue
            seen_tags.add(tag)
            self._lang_combo.addItem(display, tag)
        idx = self._lang_combo.findData(current)
        if idx >= 0:
            self._lang_combo.setCurrentIndex(idx)
        self._lang_combo.blockSignals(False)
        self._langs_loaded = True

    def refresh_ollama_status(self) -> None:
        if self._shutting_down:
            return
        if self._status_worker is not None and self._status_worker.isRunning():
            return
        worker = OllamaStatusWorker(self._config.ollama_base_url, parent=self)
        worker.status_ready.connect(self._on_ollama_status_ready)
        self._track_worker(worker, "_status_worker")
        self._status_worker = worker
        worker.start()

    def _update_ollama_badge(self) -> None:
        if self._ollama_last_state is None:
            return
        running, model_list = self._ollama_last_state
        vision_match = pick_best_ollama_vision_model(
            model_list, preferred=self._config.ollama_vision_model
        )
        if not running:
            self._ollama_badge.setText(t("ocr.ollama_offline"))
            self._pull_model_btn.setVisible(False)
            return
        if vision_match:
            self._ollama_badge.setText(t("ocr.ollama_ready", model=vision_match))
            self._pull_model_btn.setVisible(False)
        else:
            self._ollama_badge.setText(
                t("ocr.ollama_missing", model=self._config.ollama_vision_model)
            )
            self._pull_model_btn.setText(
                t("ocr.ollama_pull", model=self._config.ollama_vision_model)
            )
            self._pull_model_btn.setVisible(True)

    def _on_ollama_status_ready(self, running: bool, models: object) -> None:
        sender = self.sender()
        if sender is not None and sender is not self._status_worker:
            return
        if self._shutting_down:
            return
        model_list = list(models) if isinstance(models, list) else []
        self._ollama_last_state = (running, model_list)
        self._update_ollama_badge()

    def _start_pull_vision_model(self) -> None:
        if self._pull_worker is not None and self._pull_worker.isRunning():
            return
        self._pull_model_btn.setEnabled(False)
        self._cancel_ocr_btn.setVisible(True)
        self._ollama_badge.setText(t("ocr.ollama_pulling"))
        worker = OllamaPullWorker(
            self._config.ollama_vision_model,
            base_url=self._config.ollama_base_url,
            parent=self,
        )
        worker.progress_text.connect(self._ollama_badge.setText)
        worker.pull_finished.connect(self._on_pull_finished)
        self._track_worker(worker, "_pull_worker")
        self._pull_worker = worker
        worker.start()

    def _on_pull_finished(self, ok: bool, message: str) -> None:
        sender = self.sender()
        if sender is not None and sender is not self._pull_worker:
            return
        self._pull_model_btn.setEnabled(True)
        self._sync_cancel_button(exclude=self._pull_worker)
        self._status_lbl.setText(message)
        if ok:
            self.refresh_ollama_status()

    def sync_from_config(self) -> None:
        widgets = (
            self._provider_combo,
            self._preprocess_combo,
            self._contrast_check,
            self._lang_combo,
        )
        for w in widgets:
            w.blockSignals(True)
        try:
            p_idx = self._provider_combo.findData(self._config.ocr_provider)
            if p_idx >= 0:
                self._provider_combo.setCurrentIndex(p_idx)
            m_idx = self._preprocess_combo.findData(self._config.ocr_preprocess_mode)
            if m_idx >= 0:
                self._preprocess_combo.setCurrentIndex(m_idx)
            self._contrast_check.setChecked(self._config.ocr_enhance_contrast)
            l_idx = self._lang_combo.findData(self._config.ocr_language)
            if l_idx >= 0:
                self._lang_combo.setCurrentIndex(l_idx)
        finally:
            for w in widgets:
                w.blockSignals(False)
        self.refresh_ollama_status()

    def _on_options_changed(self) -> None:
        self._config.ocr_language = str(self._lang_combo.currentData() or "auto")
        self._config.ocr_enhance_contrast = self._contrast_check.isChecked()
        self._config.ocr_provider = str(self._provider_combo.currentData() or "auto")
        self._config.ocr_preprocess_mode = str(self._preprocess_combo.currentData() or "auto")
        self._config.save()
        if self._show_preprocessed_check.isChecked():
            self._update_preview_pixmap(reset_fit=False, clear_marks=False)

    def _current_ocr_options(self) -> dict[str, Any]:
        return {
            "language": str(self._lang_combo.currentData() or "auto"),
            "enhance_contrast": self._contrast_check.isChecked(),
            "provider": str(self._provider_combo.currentData() or "auto"),
            "preprocess_mode": str(self._preprocess_combo.currentData() or "auto"),
            "ollama_base_url": self._config.ollama_base_url,
            "ollama_vision_model": self._config.ollama_vision_model,
        }

    # --- Source / PDF / Rotation Helpers ---

    def _active_pil(self) -> Image.Image | None:
        if self._base_pil is not None:
            return _rotate_pil(self._base_pil, self._rotation_deg)
        if self._current_pil is not None:
            return _rotate_pil(self._current_pil, self._rotation_deg)
        if self._current_file is not None and self._current_file.is_file():
            if self._current_file.suffix.lower() != ".pdf":
                self._base_pil = load_rgb_with_exif(self._current_file)
                return _rotate_pil(self._base_pil, self._rotation_deg)
        return None

    def _render_pdf_page(self, pdf_path: Path, page_index: int) -> tuple[Image.Image, int]:
        doc = pymupdf.open(pdf_path)
        try:
            total = len(doc)
            if total <= 0:
                raise ValueError(t("ocr.err_pdf_empty"))
            clamped_idx = max(0, min(total - 1, page_index))
            page = doc[clamped_idx]
            pix = page.get_pixmap(matrix=pymupdf.Matrix(3.0, 3.0), alpha=False)
            pil = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
            return pil, total
        finally:
            doc.close()

    def _rotate_source(self, delta_deg: int) -> None:
        if self._active_pil() is None:
            return
        self._rotation_deg = (self._rotation_deg + delta_deg) % 360
        self._update_preview_pixmap(reset_fit=True, clear_marks=True)
        self._status_lbl.setText(t("ocr.msg_rotated", deg=self._rotation_deg))

    def _change_pdf_page(self, delta: int) -> None:
        if self._current_file is None or self._current_file.suffix.lower() != ".pdf":
            return
        if self._pdf_page_count <= 0:
            return
        new_idx = max(0, min(self._pdf_page_count - 1, self._pdf_page_index + delta))
        if new_idx == self._pdf_page_index:
            return
        self._pdf_page_index = new_idx
        self._rotation_deg = 0
        try:
            pil, total = self._render_pdf_page(self._current_file, new_idx)
            self._base_pil = pil
            self._pdf_page_count = total
            self._preview_box.set_pdf_page_info(new_idx, total)
            self._update_preview_pixmap(reset_fit=True, clear_marks=True)
            self._status_lbl.setText(
                t("ocr.msg_pdf_page_ready", cur=new_idx + 1, total=total)
            )
        except Exception as exc:
            self._status_lbl.setText(t("ocr.msg_pdf_page_err", err=exc))

    def _update_preview_pixmap(
        self, *, reset_fit: bool = True, clear_marks: bool = True
    ) -> None:
        active_pil = self._active_pil()
        if active_pil is None:
            self._preview_box.set_preview(None, "")
            self._preview_box.set_pdf_page_info(0, 0)
            return

        src_size = active_pil.size
        caption = self._current_caption
        if self._pdf_page_count > 0:
            page_info = t(
                "ocr.page_of",
                current=self._pdf_page_index + 1,
                total=self._pdf_page_count,
            )
            caption = f"{self._current_caption} • {page_info}"
        if self._rotation_deg:
            caption = f"{caption} • {self._rotation_deg}°"

        if not self._show_preprocessed_check.isChecked():
            self._preview_box.set_preview(
                pil_to_qpixmap(active_pil),
                caption=caption,
                source_size=src_size,
                reset_fit=reset_fit,
                clear_marks=clear_marks,
            )
            return

        try:
            opts = self._current_ocr_options()
            eng = OcrEngine(
                language=opts["language"],
                enhance_contrast=opts["enhance_contrast"],
                provider=opts["provider"],
                preprocess_mode=opts["preprocess_mode"],
                ollama_base_url=opts["ollama_base_url"],
                ollama_vision_model=opts["ollama_vision_model"],
            )
            preview_pil = eng.build_preprocessed_preview(active_pil)
            self._preview_box.set_preview(
                pil_to_qpixmap(preview_pil),
                caption=f"{caption} {t('ocr.preprocessed_tag')}",
                source_size=src_size,
                reset_fit=reset_fit,
                clear_marks=clear_marks,
            )
        except Exception:
            self._preview_box.set_preview(
                pil_to_qpixmap(active_pil),
                caption=caption,
                source_size=src_size,
                reset_fit=reset_fit,
                clear_marks=clear_marks,
            )

    def _pick_image_dialog(self) -> None:
        path_str, _ = QFileDialog.getOpenFileName(
            self, t("ocr.dialog_pick"), filter=_ocr_pick_filter()
        )
        if path_str:
            self.load_file(Path(path_str))

    def load_file(self, src: Path, auto_extract: bool = False) -> None:
        if not src.is_file():
            return
        self._stop_worker()
        self._raw_ocr_text = None
        self._revert_raw_btn.setVisible(False)
        self._diff_btn.setVisible(False)
        self._current_file = src
        self._current_pil = None
        self._rotation_deg = 0
        self._pdf_page_index = 0
        self._pdf_page_count = 0
        self._current_caption = src.name

        if src.suffix.lower() == ".pdf":
            try:
                pil, total = self._render_pdf_page(src, 0)
                self._base_pil = pil
                self._pdf_page_count = total
                self._preview_box.set_pdf_page_info(0, total)
            except Exception as exc:
                self._current_file = None
                self._base_pil = None
                self._preview_box.set_pdf_page_info(0, 0)
                self._preview_box.set_preview(None, caption=t("ocr.msg_pdf_err", err=exc))
                self._restore_action_buttons()
                self._status_lbl.setText(t("ocr.msg_pdf_open_err", err=exc))
                return
        else:
            try:
                self._base_pil = load_rgb_with_exif(src)
            except Exception as exc:
                self._current_file = None
                self._base_pil = None
                self._preview_box.set_pdf_page_info(0, 0)
                self._preview_box.set_preview(None, caption=t("ocr.msg_img_open_err", err=exc))
                self._restore_action_buttons()
                self._status_lbl.setText(t("ocr.msg_img_open_err", err=exc))
                return
            self._preview_box.set_pdf_page_info(0, 0)

        self._restore_action_buttons()
        self._update_preview_pixmap(reset_fit=True, clear_marks=True)
        self._status_lbl.setText(t("ocr.msg_file_opened", name=src.name))
        if auto_extract:
            self.run_ocr()

    def load_image(
        self,
        pil_img: Image.Image,
        label: str = "",
        auto_extract: bool = False,
    ) -> None:
        self._stop_worker()
        self._raw_ocr_text = None
        self._revert_raw_btn.setVisible(False)
        self._diff_btn.setVisible(False)
        self._current_file = None
        self._base_pil = pil_img.convert("RGB")
        self._current_pil = self._base_pil
        self._rotation_deg = 0
        self._pdf_page_index = 0
        self._pdf_page_count = 0
        eff_label = label or t("ocr.clip_label")
        self._current_caption = eff_label
        self._preview_box.set_pdf_page_info(0, 0)
        self._restore_action_buttons()
        self._update_preview_pixmap(reset_fit=True, clear_marks=True)
        self._status_lbl.setText(t("ocr.msg_img_opened", label=eff_label))
        if auto_extract:
            self.run_ocr()

    def paste_from_clipboard(self) -> None:
        cb = QApplication.clipboard()
        if cb is None:
            return
        qimg = cb.image()
        if not qimg.isNull():
            self.load_image(qimage_to_pil(qimg), label=t("ocr.clip_label"))
            return
        mime = cb.mimeData()
        if mime is not None and mime.hasUrls():
            for u in mime.urls():
                if u.isLocalFile():
                    p = Path(u.toLocalFile())
                    if p.is_file():
                        self.load_file(p)
                        return
        self._status_lbl.setText(t("ocr.msg_clip_no_img"))

    # --- Region Selection & OCR Dispatch ---

    def _on_multi_select_toggled(self, checked: bool) -> None:
        self._preview_box.set_multi_select(checked)
        self._extract_regions_btn.setVisible(checked)
        if not checked:
            self._preview_box.clear_queued_regions()
            self._extract_regions_btn.setText(t("ocr.extract_regions", count=0))
            self._extract_regions_btn.setEnabled(False)
            self._status_lbl.setText(t("ocr.msg_single_mode"))
        else:
            count = len(self._preview_box.queued_regions())
            self._extract_regions_btn.setText(t("ocr.extract_regions", count=count))
            self._extract_regions_btn.setEnabled(count > 0)
            self._status_lbl.setText(t("ocr.msg_multi_mode"))

    def _on_queued_regions_changed(self, count: int) -> None:
        self._extract_regions_btn.setText(t("ocr.extract_regions", count=count))
        self._extract_regions_btn.setEnabled(count > 0)

    def _crop_region(self, active_pil: Image.Image, rect: QRect) -> Image.Image:
        left = max(0, rect.left())
        top = max(0, rect.top())
        right = min(active_pil.width, rect.left() + rect.width())
        bottom = min(active_pil.height, rect.top() + rect.height())
        if right <= left or bottom <= top:
            return active_pil
        return active_pil.crop((left, top, right, bottom))

    def _on_canvas_region_drawn(self, rect: QRect) -> None:
        active_pil = self._active_pil()
        if active_pil is None:
            return
        crop = self._crop_region(active_pil, rect)
        replace_all = not self._append_mode_check.isChecked()
        self._start_region_worker([(rect, crop)], replace_all=replace_all)

    def run_queued_regions_ocr(self) -> None:
        active_pil = self._active_pil()
        rects = self._preview_box.queued_regions()
        if active_pil is None or not rects:
            self._status_lbl.setText(t("ocr.msg_draw_box_first"))
            return
        batch = [(r, self._crop_region(active_pil, r)) for r in rects]
        self._preview_box.clear_queued_regions()
        self._start_region_worker(batch, replace_all=not self._append_mode_check.isChecked())

    def _start_region_worker(
        self,
        regions: list[tuple[QRect, Image.Image]],
        *,
        replace_all: bool,
    ) -> None:
        self._stop_worker()
        self._replace_next_result = replace_all
        self._batch_extracted_any = False
        self._extract_btn.setEnabled(False)
        self._extract_regions_btn.setEnabled(False)
        self._cancel_ocr_btn.setVisible(True)
        self._raw_ocr_text = None
        self._revert_raw_btn.setVisible(False)
        self._diff_btn.setVisible(False)
        total = len(regions)
        self._status_lbl.setText(
            t("ocr.msg_region_running")
            if total == 1
            else t("ocr.msg_regions_running", total=total)
        )
        opts = self._current_ocr_options()
        worker = OcrExtractWorker(
            registry=self._registry,
            regions=regions,
            language=opts["language"],
            enhance_contrast=opts["enhance_contrast"],
            provider=opts["provider"],
            preprocess_mode=opts["preprocess_mode"],
            ollama_base_url=opts["ollama_base_url"],
            ollama_vision_model=opts["ollama_vision_model"],
            parent=self,
        )
        worker.region_started.connect(self._on_region_started)
        worker.region_done.connect(self._on_region_done)
        worker.batch_regions_finished.connect(self._on_regions_batch_done)
        worker.error_ready.connect(self._on_worker_error)
        self._track_worker(worker, "_worker")
        self._worker = worker
        worker.start()

    def _on_region_started(self, rect_obj: object, current: int, total: int) -> None:
        sender = self.sender()
        if sender is not None and sender is not self._worker:
            return
        if isinstance(rect_obj, QRect):
            self._preview_box.set_processing_region(rect_obj)
        if total > 1:
            self._status_lbl.setText(t("ocr.msg_region_step", cur=current, total=total))

    def _on_region_done(self, rect_obj: object, text: str) -> None:
        sender = self.sender()
        if sender is not None and sender is not self._worker:
            return
        cleaned = text.strip()
        if not cleaned:
            self._preview_box.set_processing_region(None)
            return
        self._batch_extracted_any = True
        if isinstance(rect_obj, QRect):
            self._preview_box.mark_region_completed(rect_obj)
        if self._replace_next_result:
            self._replace_next_result = False
            self._text_edit.setPlainText(cleaned)
            return
        existing = self._text_edit.toPlainText().rstrip()
        if not existing:
            self._text_edit.setPlainText(cleaned)
        else:
            cursor = self._text_edit.textCursor()
            cursor.movePosition(QTextCursor.MoveOperation.End)
            cursor.insertText(f"\n\n{cleaned}")
            self._text_edit.setTextCursor(cursor)

    def _on_regions_batch_done(self) -> None:
        sender = self.sender()
        if sender is not None and sender is not self._worker:
            return
        self._preview_box.set_processing_region(None)
        self._extract_btn.setEnabled(True)
        count = len(self._preview_box.queued_regions())
        self._extract_regions_btn.setEnabled(count > 0)
        self._sync_cancel_button(exclude=self._worker)
        if self._batch_extracted_any:
            self._status_lbl.setText(t("ocr.msg_region_done"))
        else:
            self._status_lbl.setText(t("ocr.msg_region_empty"))

    def run_ocr(self) -> None:
        if self._current_file is None and self._base_pil is None and self._current_pil is None:
            self._status_lbl.setText(t("ocr.msg_pick_first"))
            return
        self._stop_worker()
        self._preview_box.set_processing_region(None)
        self._extract_btn.setEnabled(False)
        self._extract_regions_btn.setEnabled(False)
        self._cancel_ocr_btn.setVisible(True)
        self._raw_ocr_text = None
        self._revert_raw_btn.setVisible(False)
        self._diff_btn.setVisible(False)
        self._status_lbl.setText(t("ocr.msg_full_running"))

        opts = self._current_ocr_options()
        use_pil = (
            self._active_pil()
            if (
                self._current_file is None
                or (
                    self._current_file.suffix.lower() != ".pdf"
                    and self._rotation_deg != 0
                )
            )
            else None
        )
        worker = OcrExtractWorker(
            registry=self._registry,
            src_path=None if use_pil is not None else self._current_file,
            pil_image=use_pil,
            language=opts["language"],
            enhance_contrast=opts["enhance_contrast"],
            provider=opts["provider"],
            preprocess_mode=opts["preprocess_mode"],
            ollama_base_url=opts["ollama_base_url"],
            ollama_vision_model=opts["ollama_vision_model"],
            rotation_deg=self._rotation_deg,
            parent=self,
        )
        worker.text_ready.connect(self._on_worker_text)
        worker.error_ready.connect(self._on_worker_error)
        self._track_worker(worker, "_worker")
        self._worker = worker
        worker.start()

    def _on_worker_text(self, text: str, _src: object) -> None:
        sender = self.sender()
        if sender is not None and sender is not self._worker:
            return
        self._extract_btn.setEnabled(True)
        count = len(self._preview_box.queued_regions())
        self._extract_regions_btn.setEnabled(count > 0)
        self._sync_cancel_button(exclude=self._worker)
        self._text_edit.setPlainText(text)
        if text.strip():
            self._status_lbl.setText(t("ocr.msg_full_done"))
        else:
            self._status_lbl.setText(t("ocr.msg_full_empty"))

    def _on_worker_error(self, err: str) -> None:
        sender = self.sender()
        if sender is not None and sender is not self._worker:
            return
        self._preview_box.set_processing_region(None)
        self._extract_btn.setEnabled(True)
        count = len(self._preview_box.queued_regions())
        self._extract_regions_btn.setEnabled(count > 0)
        self._sync_cancel_button(exclude=self._worker)
        self._status_lbl.setText(t("ocr.msg_ocr_err", err=err))

    def run_ai_cleanup(self) -> None:
        raw = self._text_edit.toPlainText().strip()
        if not raw:
            self._status_lbl.setText(t("ocr.msg_ai_need_text"))
            return
        self._stop_cleanup_worker()
        self._raw_ocr_text = self._text_edit.toPlainText()
        self._ai_cleanup_btn.setEnabled(False)
        self._cancel_ocr_btn.setVisible(True)
        self._status_lbl.setText(t("ocr.msg_ai_running"))
        worker = OcrCleanupWorker(
            raw,
            base_url=self._config.ollama_base_url,
            model=self._config.ollama_text_model,
            parent=self,
        )
        worker.cleaned_ready.connect(self._on_cleanup_ready)
        worker.error_ready.connect(self._on_cleanup_error)
        self._track_worker(worker, "_cleanup_worker")
        self._cleanup_worker = worker
        worker.start()

    def _on_cleanup_ready(self, refined: str) -> None:
        sender = self.sender()
        if sender is not None and sender is not self._cleanup_worker:
            return
        self._ai_cleanup_btn.setEnabled(True)
        self._sync_cancel_button(exclude=self._cleanup_worker)
        if refined.strip():
            self._text_edit.setPlainText(refined)
            has_raw = self._raw_ocr_text is not None
            self._revert_raw_btn.setVisible(has_raw)
            changed = 0
            total = 0
            if self._raw_ocr_text is not None:
                raw_lines = self._raw_ocr_text.splitlines()
                new_lines = refined.splitlines()
                total = max(len(raw_lines), len(new_lines))
                changed = sum(
                    1
                    for a, b in zip(raw_lines, new_lines, strict=False)
                    if a.strip() != b.strip()
                ) + abs(len(raw_lines) - len(new_lines))
            self._diff_btn.setVisible(has_raw and changed > 0)
            if changed > 0 and total > 0:
                self._status_lbl.setText(
                    t("ocr.msg_ai_done_diff", changed=changed, total=total)
                )
            else:
                self._status_lbl.setText(t("ocr.msg_ai_done"))
        else:
            self._status_lbl.setText(t("ocr.msg_ai_empty"))

    def _on_cleanup_error(self, err: str) -> None:
        sender = self.sender()
        if sender is not None and sender is not self._cleanup_worker:
            return
        self._ai_cleanup_btn.setEnabled(True)
        self._sync_cancel_button(exclude=self._cleanup_worker)
        self._status_lbl.setText(t("ocr.msg_ai_err", err=err))

    def _revert_raw_text(self) -> None:
        if self._raw_ocr_text is not None:
            self._text_edit.setPlainText(self._raw_ocr_text)
            self._revert_raw_btn.setVisible(False)
            self._diff_btn.setVisible(False)
            self._status_lbl.setText(t("ocr.msg_reverted"))

    def _show_cleanup_diff(self) -> None:
        if self._raw_ocr_text is None:
            return
        before_lines = self._raw_ocr_text.splitlines()
        after_lines = self._text_edit.toPlainText().splitlines()
        diff_lines = list(difflib.ndiff(before_lines, after_lines))

        is_light = str(self._config.theme).lower() == "light"
        del_bg = "rgba(220,38,38,0.14)" if is_light else "rgba(239,68,68,0.18)"
        del_fg = "#991b1b" if is_light else "#fca5a5"
        add_bg = "rgba(22,163,74,0.14)" if is_light else "rgba(34,197,94,0.18)"
        add_fg = "#166534" if is_light else "#86efac"

        html_rows: list[str] = []
        for ln in diff_lines:
            if ln.startswith("? "):
                continue
            esc = _html.escape(ln[2:]) or "&nbsp;"
            if ln.startswith("- "):
                html_rows.append(
                    f'<div style="background:{del_bg};color:{del_fg};'
                    f'padding:2px 6px;">- {esc}</div>'
                )
            elif ln.startswith("+ "):
                html_rows.append(
                    f'<div style="background:{add_bg};color:{add_fg};'
                    f'padding:2px 6px;">+ {esc}</div>'
                )
            else:
                html_rows.append(f'<div style="padding:2px 6px;opacity:0.75;">&nbsp; {esc}</div>')

        dlg = QDialog(self)
        dlg.setWindowTitle(f"AI {t('ocr.diff')}")
        dlg.setPalette(build_app_palette(self._config.theme))
        dlg.setStyleSheet(build_app_stylesheet(self._config.theme))
        apply_windows_titlebar_theme(int(dlg.winId()), self._config.theme)
        dlg.resize(620, 440)
        lay = QVBoxLayout(dlg)
        browser = QTextBrowser(dlg)
        browser.setHtml(
            '<div style="font-family:Consolas,monospace;font-size:12px;">'
            + "".join(html_rows)
            + "</div>"
        )
        lay.addWidget(browser)
        dlg.exec()

    def display_result(
        self,
        text: str,
        *,
        pil_image: Image.Image | None = None,
        src_path: Path | None = None,
        label: str = "",
    ) -> None:
        """Display externally triggered OCR results (e.g., Screen Capture or Radial Menu)."""
        self._raw_ocr_text = None
        self._revert_raw_btn.setVisible(False)
        self._diff_btn.setVisible(False)
        if src_path is not None and src_path.is_file():
            self.load_file(src_path, auto_extract=False)
            if label:
                self._current_caption = label
                self._update_preview_pixmap(reset_fit=False, clear_marks=False)
        elif pil_image is not None:
            self.load_image(
                pil_image, label=label or t("notify.screen_ocr_label"), auto_extract=False
            )
        self._text_edit.setPlainText(text)
        self._status_lbl.setText(
            t("notify.ocr_copied_toast") if text.strip() else t("ocr.msg_ext_empty")
        )

    def _update_text_stats(self) -> None:
        txt = self._text_edit.toPlainText()
        lines = len(txt.splitlines()) if txt else 0
        self._stats_lbl.setText(t("ocr.stats_fmt", lines=lines, chars=len(txt)))
        self._update_empty_state_buttons()

    def _has_source(self) -> bool:
        return (
            self._current_file is not None
            or self._base_pil is not None
            or self._current_pil is not None
        )

    def _update_empty_state_buttons(self) -> None:
        has_src = self._has_source()
        has_txt = bool(self._text_edit.toPlainText().strip())
        ocr_busy = self._worker is not None and self._worker.isRunning()
        pdf_busy = self._pdf_worker is not None and self._pdf_worker.isRunning()
        ai_busy = self._cleanup_worker is not None and self._cleanup_worker.isRunning()
        self._extract_btn.setEnabled(has_src and not ocr_busy)
        self._save_pdf_btn.setEnabled(has_src and not pdf_busy)
        self._copy_btn.setEnabled(has_txt)
        self._save_txt_btn.setEnabled(has_txt)
        self._ai_cleanup_btn.setEnabled(has_txt and not ai_busy)

    def _copy_text_to_clipboard(self) -> None:
        txt = self._text_edit.toPlainText()
        if not txt.strip():
            self._status_lbl.setText(t("ocr.msg_copy_empty"))
            return
        cb = QApplication.clipboard()
        if cb is not None:
            cb.setText(txt)
        self._status_lbl.setText(t("ocr.msg_copied"))

    def _save_as_txt(self) -> None:
        txt = self._text_edit.toPlainText()
        if not txt.strip():
            self._status_lbl.setText(t("ocr.msg_save_empty"))
            return
        suggested = (
            str(self._current_file.with_suffix(".txt"))
            if self._current_file is not None
            else t("ocr.default_txt_name")
        )
        out_str, _ = QFileDialog.getSaveFileName(
            self, t("ocr.dialog_save_txt"), suggested, t("ocr.dialog_filter_txt")
        )
        if not out_str:
            return
        try:
            Path(out_str).write_text(txt, encoding="utf-8")
            self._status_lbl.setText(t("ocr.msg_saved", name=Path(out_str).name))
        except OSError as exc:
            self._status_lbl.setText(t("ocr.msg_save_err", err=exc))

    def _save_as_searchable_pdf(self) -> None:
        if self._current_file is None and self._base_pil is None and self._current_pil is None:
            self._status_lbl.setText(t("ocr.msg_load_first"))
            return
        suggested = (
            str(self._current_file.with_name(f"{self._current_file.stem}_ocr.pdf"))
            if self._current_file is not None
            else t("ocr.default_pdf_name")
        )
        out_str, _ = QFileDialog.getSaveFileName(
            self, t("ocr.dialog_save_pdf"), suggested, t("dialog.filter_pdf")
        )
        if not out_str:
            return
        self._stop_pdf_worker()
        self._save_pdf_btn.setEnabled(False)
        self._cancel_ocr_btn.setVisible(True)
        self._status_lbl.setText(t("ocr.msg_spdf_running"))
        opts = self._current_ocr_options()
        worker = SearchablePdfWorker(
            dst_path=Path(out_str),
            ocr_options=opts,
            src_path=self._current_file,
            pil_image=self._active_pil(),
            rotation_deg=self._rotation_deg,
            parent=self,
        )
        worker.progress_changed.connect(self._on_pdf_progress)
        worker.finished_pdf.connect(self._on_pdf_finished)
        self._track_worker(worker, "_pdf_worker")
        self._pdf_worker = worker
        worker.start()

    def _on_pdf_progress(self, pct: int) -> None:
        sender = self.sender()
        if sender is not None and sender is not self._pdf_worker:
            return
        self._status_lbl.setText(t("ocr.msg_spdf_pct", pct=pct))

    def _on_pdf_finished(self, ok: bool, msg: str) -> None:
        sender = self.sender()
        if sender is not None and sender is not self._pdf_worker:
            return
        self._save_pdf_btn.setEnabled(self._has_source())
        self._sync_cancel_button(exclude=self._pdf_worker)
        if ok:
            self._status_lbl.setText(t("ocr.msg_spdf_saved", name=msg))
        else:
            self._status_lbl.setText(t("ocr.msg_pdf_err", err=msg))

    def _restore_action_buttons(self) -> None:
        has_src = self._has_source()
        has_txt = bool(self._text_edit.toPlainText().strip())
        self._extract_btn.setEnabled(has_src)
        count = len(self._preview_box.queued_regions())
        self._extract_regions_btn.setEnabled(has_src and count > 0)
        self._ai_cleanup_btn.setEnabled(has_txt)
        self._save_pdf_btn.setEnabled(has_src)
        self._copy_btn.setEnabled(has_txt)
        self._save_txt_btn.setEnabled(has_txt)
        self._pull_model_btn.setEnabled(True)
        self._sync_cancel_button()

    def _sync_cancel_button(self, exclude: QThread | None = None) -> None:
        any_running = any(
            w is not None and w is not exclude and w.isRunning()
            for w in (self._worker, self._cleanup_worker, self._pdf_worker, self._pull_worker)
        )
        self._cancel_ocr_btn.setVisible(any_running)

    def _cancel_active_operations(self) -> None:
        self._stop_worker()
        self._stop_cleanup_worker()
        self._stop_pdf_worker()
        self._retire_worker("_pull_worker", wait_ms=1000)
        self._preview_box.set_processing_region(None)
        self._restore_action_buttons()
        self._cancel_ocr_btn.setVisible(False)
        self._status_lbl.setText(t("ocr.msg_cancelled"))

    def clear(self) -> None:
        self._stop_worker()
        self._stop_cleanup_worker()
        self._stop_pdf_worker()
        self._current_file = None
        self._current_pil = None
        self._base_pil = None
        self._rotation_deg = 0
        self._pdf_page_index = 0
        self._pdf_page_count = 0
        self._current_caption = ""
        self._raw_ocr_text = None
        self._revert_raw_btn.setVisible(False)
        self._diff_btn.setVisible(False)
        self._diff_btn.setVisible(False)
        self._preview_box.set_pdf_page_info(0, 0)
        self._preview_box.set_preview(None, "")
        self._text_edit.clear()
        self._restore_action_buttons()
        self._status_lbl.setText(t("ocr.msg_ready"))

    def _stop_worker(self) -> None:
        self._retire_worker("_worker", wait_ms=1500)

    def _stop_cleanup_worker(self) -> None:
        self._retire_worker("_cleanup_worker", wait_ms=1000)

    def _stop_pdf_worker(self) -> None:
        self._retire_worker("_pdf_worker", wait_ms=1500)

    def shutdown(self) -> None:
        self._shutting_down = True
        self._stop_worker()
        self._stop_cleanup_worker()
        self._stop_pdf_worker()
        self._retire_worker("_pull_worker", wait_ms=1500)
        self._retire_worker("_status_worker", wait_ms=800)
        self._retire_worker("_lang_worker", wait_ms=800)
        for worker in list(self._retiring_workers):
            if worker.isRunning():
                worker.wait(500)


# Backward-compatible helper alias if external callers import _pil_to_qpixmap
_pil_to_qpixmap = pil_to_qpixmap
