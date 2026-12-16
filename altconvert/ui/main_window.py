"""Modern multi-page desktop window for AltConvert (Convert, History, Settings, Engines)."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from urllib.parse import urlparse

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from altconvert import __app_name__, __author__, __license__, __repo_url__, __version__
from altconvert.config import (
    APP_NAME,
    RADIAL_PRESET_PACKS,
    AppConfig,
    HistoryEntry,
    HistoryStore,
    _parse_pinned_targets,
    _sanitize_subfolder_name,
)
from altconvert.crash_report import check_for_updates, format_diagnostics_text
from altconvert.detector import filter_existing_files
from altconvert.engines import EngineRegistry
from altconvert.engines.ocr_providers import (
    DEFAULT_OLLAMA_TEXT_MODEL,
    DEFAULT_OLLAMA_URL,
    DEFAULT_OLLAMA_VISION_MODEL,
    normalize_ollama_url,
)
from altconvert.engines.web_pdf_engine import (
    ConversionError,
    is_web_url,
    parse_url_inputs,
    suggest_filename_for_url,
)
from altconvert.i18n import set_language, t
from altconvert.logging_setup import get_log_path
from altconvert.registry import CONVERSION_RULES, get_preset_slices, get_target_slices
from altconvert.shell_integration import (
    install_context_menu,
    is_context_menu_installed,
    uninstall_context_menu,
)
from altconvert.ui.ocr_tab import OcrStudioWidget
from altconvert.ui.preview import PreviewPanel
from altconvert.ui.queue_table import ConversionQueueTable
from altconvert.ui.radial_menu import RadialSlice
from altconvert.ui.theme import (
    apply_windows_titlebar_theme,
    build_app_palette,
    build_app_stylesheet,
    create_app_icon,
    create_nav_icon,
    get_format_accent,
    get_palette,
)
from altconvert.ui.toast import InAppToast
from altconvert.ui.tools_tab import ToolsHubWidget


def _format_bytes(size: int) -> str:
    if size < 1024:
        return f"{size} B"
    if size < 1024 * 1024:
        return f"{size / 1024:.1f} KB"
    return f"{size / (1024 * 1024):.1f} MB"


_MAX_FOLDER_SCAN_FILES = 500


def _collect_supported_files_from_dir(
    folder: Path, limit: int = _MAX_FOLDER_SCAN_FILES
) -> list[str]:
    """Recursively collect supported files from a folder up to a safety limit."""
    found: list[str] = []
    supported_exts = set(CONVERSION_RULES.keys())
    try:
        for root, dirs, filenames in os.walk(folder):
            dirs.sort()
            for fname in sorted(filenames):
                child = Path(root) / fname
                ext = child.suffix.lower().lstrip(".")
                if ext in supported_exts and child.is_file():
                    found.append(str(child))
                    if len(found) >= limit:
                        return found
    except OSError:
        pass
    return found


def _extract_dropped_files(mime_data) -> list[Path]:
    raw_paths = [u.toLocalFile() for u in mime_data.urls() if u.isLocalFile()]
    resolved: list[str] = []
    for raw in raw_paths:
        p = Path(raw)
        if p.is_dir():
            resolved.extend(_collect_supported_files_from_dir(p))
        else:
            resolved.append(raw)
    return filter_existing_files(resolved)


class _UpdateCheckWorker(QThread):
    """Non-blocking GitHub Releases update checker triggered explicitly by the user."""

    result_ready = Signal(object)  # dict

    def run(self) -> None:
        self.result_ready.emit(check_for_updates())


def _extract_dropped_urls(mime_data) -> list[str]:
    urls: list[str] = []
    seen: set[str] = set()
    for u in mime_data.urls():
        if u.isLocalFile():
            continue
        raw = u.toString().strip()
        if raw and is_web_url(raw) and raw not in seen:
            seen.add(raw)
            urls.append(raw)
    return urls


class _DropZoneFrame(QFrame):
    """Interactive drag-and-drop card that adapts between hero and compact modes."""

    files_dropped = Signal(object)  # list[Path]
    urls_dropped = Signal(object)  # list[str]

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setAcceptDrops(True)
        self.setProperty("card", True)
        self._compact = False
        self.setMinimumHeight(92)

        self._lay = QVBoxLayout(self)
        self._lay.setContentsMargins(14, 10, 14, 10)
        self._lay.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._lay.setSpacing(4)

        self.title_lbl = QLabel(t("convert.drop_title"), self)
        self.title_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.title_lbl.setStyleSheet("font-size: 14px; font-weight: 700;")
        self._lay.addWidget(self.title_lbl)

        self.sub_lbl = QLabel(t("convert.drop_hint"), self)
        self.sub_lbl.setProperty("muted", "true")
        self.sub_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._lay.addWidget(self.sub_lbl)

    def apply_language(self) -> None:
        self.sub_lbl.setText(t("convert.drop_hint"))
        if self._compact:
            self.title_lbl.setText(t("convert.drop_compact"))
        else:
            self.title_lbl.setText(t("convert.drop_title"))

    def set_compact(self, compact: bool) -> None:
        if self._compact == compact:
            return
        self._compact = compact
        if compact:
            self.setMinimumHeight(40)
            self.setMaximumHeight(44)
            self._lay.setContentsMargins(12, 6, 12, 6)
            self.title_lbl.setText(t("convert.drop_compact"))
            self.title_lbl.setStyleSheet("font-size: 12px; font-weight: 600;")
            self.sub_lbl.setVisible(False)
        else:
            self.setMaximumHeight(16777215)
            self.setMinimumHeight(92)
            self._lay.setContentsMargins(14, 10, 14, 10)
            self.title_lbl.setText(t("convert.drop_title"))
            self.title_lbl.setStyleSheet("font-size: 14px; font-weight: 700;")
            self.sub_lbl.setVisible(True)

    def dragEnterEvent(self, event) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            event.ignore()

    def dropEvent(self, event) -> None:
        files = _extract_dropped_files(event.mimeData())
        urls = _extract_dropped_urls(event.mimeData())
        if files:
            self.files_dropped.emit(files)
        if urls:
            self.urls_dropped.emit(urls)
        event.acceptProposedAction()


class MainWindow(QMainWindow):
    """Main AltConvert window containing Converter, History, Settings, and Engines tabs."""

    conversion_requested = Signal(object, object)  # (list[Path], RadialSlice)
    batch_queue_requested = Signal(object, object)  # (list[Path], dict[str, str])
    url_to_pdf_requested = Signal(object, object, bool)  # (list[str], Path, is_file_target)
    url_convert_requested = Signal(object, object, bool, str)  # (urls, Path, is_file, ext)
    cancel_requested = Signal()
    pause_resume_requested = Signal()
    screen_ocr_requested = Signal()
    settings_changed = Signal()
    refresh_engines_requested = Signal()
    install_engine_requested = Signal(str)
    minimized_to_tray = Signal()
    quit_requested = Signal()

    TAB_CONVERT = 0
    TAB_OCR = 1
    TAB_HISTORY = 2
    TAB_SETTINGS = 3
    TAB_ENGINES = 4
    TAB_TOOLS = 5

    def __init__(
        self,
        config: AppConfig,
        registry: EngineRegistry,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._config = config
        self._registry = registry
        self._files: list[Path] = []
        self._force_quit = False
        self._is_paused = False
        self._batch_running = False
        self._last_output_path: Path | None = None
        self._history_entries: list[HistoryEntry] = []
        self._update_worker: _UpdateCheckWorker | None = None

        set_language(self._config.ui_language)
        self.setWindowTitle(f"{APP_NAME} v{__version__} — {t('app.subtitle')}")
        self.setWindowIcon(create_app_icon())
        self.setMinimumSize(900, 620)
        self.resize(980, 680)
        self.setAcceptDrops(True)

        root = QWidget(self)
        root.setObjectName("RootContainer")
        self.setCentralWidget(root)

        outer = QHBoxLayout(root)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        outer.addWidget(self._build_sidebar())

        self._stack = QStackedWidget(root)
        self._stack.addWidget(self._build_convert_page())
        self._ocr_page = OcrStudioWidget(self._config, self._registry, self)
        self._ocr_page.screen_capture_requested.connect(self.screen_ocr_requested.emit)
        self._stack.addWidget(self._ocr_page)
        self._stack.addWidget(self._build_history_page())
        self._stack.addWidget(self._build_settings_page())
        self._stack.addWidget(self._build_engines_page())
        self._tools_page = ToolsHubWidget(
            self._config,
            self._registry,
            queue_provider=lambda: list(self._files),
            parent=self,
        )
        self._tools_page.toast_requested.connect(self._on_tools_toast)
        self._tools_page.history_updated.connect(self.reload_history)
        self._stack.addWidget(self._tools_page)
        outer.addWidget(self._stack, stretch=1)

        self._nav_buttons: list[QPushButton] = [
            self._nav_convert_btn,
            self._nav_ocr_btn,
            self._nav_history_btn,
            self._nav_settings_btn,
            self._nav_engines_btn,
            self._nav_tools_btn,
        ]
        self._nav_icon_names = ["convert", "ocr", "history", "settings", "engines", "tools"]
        self._toast = InAppToast(self)
        self._setup_shortcuts()
        self.switch_tab(self.TAB_CONVERT)
        self.apply_theme(self._config.theme)
        self.apply_language()
        self.reload_history()
        self.refresh_engine_cards()

    def _setup_shortcuts(self) -> None:
        """Register productivity keyboard shortcuts for the desktop window."""
        self._shortcuts: list[QShortcut] = []
        bindings = [
            ("Ctrl+O", self._on_open_shortcut),
            ("Ctrl+L", self._focus_url_input),
            ("Ctrl+1", lambda: self.switch_tab(self.TAB_CONVERT)),
            ("Ctrl+2", lambda: self.switch_tab(self.TAB_OCR)),
            ("Ctrl+3", lambda: self.switch_tab(self.TAB_TOOLS)),
            ("Ctrl+4", lambda: self.switch_tab(self.TAB_HISTORY)),
            ("Ctrl+5", lambda: self.switch_tab(self.TAB_SETTINGS)),
            ("Ctrl+6", lambda: self.switch_tab(self.TAB_ENGINES)),
            ("Ctrl+,", lambda: self.switch_tab(self.TAB_SETTINGS)),
            ("F5", self._on_rescan_clicked),
        ]
        for seq, handler in bindings:
            sc = QShortcut(QKeySequence(seq), self)
            sc.activated.connect(handler)
            self._shortcuts.append(sc)
        del_sc = QShortcut(QKeySequence(Qt.Key.Key_Delete), self._queue_table)
        del_sc.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        del_sc.activated.connect(self._remove_selected_file)
        self._del_shortcut = del_sc
        self._shortcuts.append(del_sc)

    def _on_open_shortcut(self) -> None:
        cur = self._stack.currentIndex()
        if cur == self.TAB_OCR:
            self._ocr_page._pick_image_dialog()
            return
        if cur == self.TAB_TOOLS:
            sub = self._tools_page._tabs.currentIndex()
            if sub == 0:
                self._tools_page._pick_pdf_file()
                return
            if sub == 1:
                self._tools_page._pick_images()
                return
        self.switch_tab(self.TAB_CONVERT)
        self._pick_files_dialog()

    def _focus_url_input(self) -> None:
        self.switch_tab(self.TAB_CONVERT)
        self._url_input.setFocus()
        self._url_input.selectAll()

    def apply_language(self) -> None:
        """Apply active TR/EN/ES translations to main window chrome and key controls."""
        set_language(self._config.ui_language)
        self.setWindowTitle(f"{APP_NAME} v{__version__} — {t('app.subtitle')}")
        if hasattr(self, "_brand_sub_lbl"):
            self._brand_sub_lbl.setText(f"{t('app.subtitle')} • v{__version__}")
        self._nav_convert_btn.setText(t("nav.convert"))
        self._nav_ocr_btn.setText(t("nav.ocr"))
        self._nav_tools_btn.setText(t("nav.tools"))
        self._nav_history_btn.setText(t("nav.history"))
        self._nav_settings_btn.setText(t("nav.settings"))
        self._nav_engines_btn.setText(t("nav.engines"))
        if hasattr(self, "_ocr_page"):
            self._ocr_page.apply_language()
        if hasattr(self, "_tools_page"):
            self._tools_page.apply_language()
        if hasattr(self, "_quit_btn"):
            self._quit_btn.setText(t("tray.quit"))
        if hasattr(self, "_convert_header_lbl"):
            self._convert_header_lbl.setText(t("convert.title"))
        if hasattr(self, "_snip_btn"):
            self._snip_btn.setText(t("convert.snip_btn"))
        if hasattr(self, "_drop_zone"):
            self._drop_zone.apply_language()
        if hasattr(self, "_url_lbl"):
            self._url_lbl.setText(t("convert.url_label"))
        if hasattr(self, "_url_input"):
            self._url_input.setPlaceholderText(t("convert.url_placeholder"))
        if hasattr(self, "_paste_url_btn"):
            self._paste_url_btn.setText(t("convert.url_paste"))
        if hasattr(self, "_url_to_pdf_btn"):
            self._url_to_pdf_btn.setText(t("convert.url_to_pdf"))
        if hasattr(self, "_url_to_mp3_btn"):
            self._url_to_mp3_btn.setText(t("convert.url_to_mp3"))
        if hasattr(self, "_pick_files_btn"):
            self._pick_files_btn.setText(t("convert.add_files"))
        if hasattr(self, "_add_folder_btn"):
            self._add_folder_btn.setText(t("convert.add_folder"))
        if hasattr(self, "_remove_sel_btn"):
            self._remove_sel_btn.setText(t("convert.remove_selected"))
        if hasattr(self, "_clear_list_btn"):
            self._clear_list_btn.setText(t("convert.clear"))
        if hasattr(self, "_clear_done_btn"):
            self._clear_done_btn.setText(t("convert.clear_done"))
        if hasattr(self, "_start_queue_btn"):
            self._start_queue_btn.setText(t("convert.start_queue"))
        if hasattr(self, "_open_out_btn"):
            self._open_out_btn.setText(t("convert.open_output"))
        if hasattr(self, "_pause_btn"):
            self._pause_btn.setText(
                t("convert.resume") if self._is_paused else t("convert.pause")
            )
        if hasattr(self, "_cancel_btn"):
            self._cancel_btn.setText(t("convert.cancel"))
        if hasattr(self, "_queue_table"):
            self._queue_table.apply_language()
        if hasattr(self, "_preview_panel"):
            self._preview_panel.apply_language()
        if hasattr(self, "_progress_lbl") and self._progress_bar.value() == 0:
            self._progress_lbl.setText(t("convert.status_ready"))
        if hasattr(self, "_history_header_lbl"):
            self._history_header_lbl.setText(t("history.title"))
        if hasattr(self, "_history_clear_btn"):
            self._history_clear_btn.setText(t("history.clear"))
        if hasattr(self, "_history_search"):
            self._history_search.setPlaceholderText(t("history.search_placeholder"))
        if hasattr(self, "_history_filter"):
            self._history_filter.setItemText(0, t("history.filter_all"))
            self._history_filter.setItemText(1, t("history.filter_ok"))
            self._history_filter.setItemText(2, t("history.filter_err"))
        if hasattr(self, "_history_reveal_btn"):
            self._history_reveal_btn.setText(t("history.reveal"))
        if hasattr(self, "_history_open_btn"):
            self._history_open_btn.setText(t("history.open_file"))
        if hasattr(self, "_engines_header_lbl"):
            self._engines_header_lbl.setText(t("engines.title"))
        if hasattr(self, "_engines_rescan_btn"):
            self._engines_rescan_btn.setText(t("engines.refresh"))
        if hasattr(self, "_engines_lay"):
            self.refresh_engine_cards()
        if hasattr(self, "_settings_save_btn"):
            self._apply_settings_language()
        if hasattr(self, "_about_lbl"):
            self._about_lbl.setText(
                t(
                    "settings.about_line",
                    app=__app_name__,
                    version=__version__,
                    author=__author__,
                    license=__license__,
                )
            )
        self._refresh_shortcut_labels_sidebar()
        self._refresh_snip_tooltip()
        if hasattr(self, "_targets_grid"):
            self._rebuild_target_buttons()
        if hasattr(self, "_history_list") and hasattr(self, "_history_entries"):
            self._apply_history_filter()

    def _build_sidebar(self) -> QWidget:
        side = QWidget(self)
        side.setObjectName("Sidebar")
        side.setFixedWidth(224)
        lay = QVBoxLayout(side)
        lay.setContentsMargins(14, 18, 14, 14)
        lay.setSpacing(8)

        brand = QLabel(APP_NAME, side)
        brand.setStyleSheet("font-size: 18px; font-weight: 800;")
        lay.addWidget(brand)

        self._brand_sub_lbl = QLabel(f"{t('app.subtitle')} • v{__version__}", side)
        self._brand_sub_lbl.setProperty("muted", "true")
        self._brand_sub_lbl.setStyleSheet("font-size: 11px; margin-bottom: 10px;")
        lay.addWidget(self._brand_sub_lbl)

        self._nav_convert_btn = self._make_nav_btn("Dönüştür", self.TAB_CONVERT, side)
        self._nav_ocr_btn = self._make_nav_btn("Metin Çek (OCR)", self.TAB_OCR, side)
        self._nav_tools_btn = self._make_nav_btn("Araçlar", self.TAB_TOOLS, side)
        self._nav_history_btn = self._make_nav_btn("Geçmiş", self.TAB_HISTORY, side)
        self._nav_settings_btn = self._make_nav_btn("Ayarlar", self.TAB_SETTINGS, side)
        self._nav_engines_btn = self._make_nav_btn("Motorlar", self.TAB_ENGINES, side)

        for btn in (
            self._nav_convert_btn,
            self._nav_ocr_btn,
            self._nav_tools_btn,
            self._nav_history_btn,
            self._nav_settings_btn,
            self._nav_engines_btn,
        ):
            lay.addWidget(btn)

        lay.addStretch(1)

        self._alt_badge = QLabel("", side)
        self._alt_badge.setProperty("muted", "true")
        self._alt_badge.setWordWrap(True)
        self._alt_badge.setStyleSheet("font-size: 11px; padding: 6px;")
        self._refresh_shortcut_labels_sidebar()
        lay.addWidget(self._alt_badge)

        self._quit_btn = QPushButton("Uygulamayı Kapat", side)
        self._quit_btn.clicked.connect(self._on_explicit_quit)
        lay.addWidget(self._quit_btn)
        return side

    def _make_nav_btn(self, text: str, tab_idx: int, parent: QWidget) -> QPushButton:
        btn = QPushButton(text, parent)
        btn.setObjectName("NavButton")
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.clicked.connect(lambda _=False, idx=tab_idx: self.switch_tab(idx))
        return btn

    def _refresh_nav_icons(self) -> None:
        if not hasattr(self, "_nav_icon_names"):
            return
        pal = get_palette(self._config.theme)
        cur = self._stack.currentIndex()
        for idx, (btn, icon_name) in enumerate(
            zip(self._nav_buttons, self._nav_icon_names, strict=True)
        ):
            color = "#FFFFFF" if idx == cur else pal.text_muted
            btn.setIcon(create_nav_icon(icon_name, color, size=16))

    def switch_tab(self, idx: int) -> None:
        self._stack.setCurrentIndex(idx)
        for i, btn in enumerate(self._nav_buttons):
            btn.setProperty("active", "true" if i == idx else "false")
            btn.style().unpolish(btn)
            btn.style().polish(btn)
        self._refresh_nav_icons()
        if idx == self.TAB_OCR:
            self._ocr_page.refresh_languages()
            self._ocr_page.refresh_ollama_status()
            self._ocr_page.setFocus()
        elif idx == self.TAB_HISTORY:
            self.reload_history()
        elif idx == self.TAB_ENGINES:
            self.refresh_engine_cards()

    # Convert tab
    def _build_convert_page(self) -> QWidget:
        page = QWidget(self)
        lay = QVBoxLayout(page)
        lay.setContentsMargins(20, 18, 20, 18)
        lay.setSpacing(14)

        head_row = QHBoxLayout()
        self._convert_header_lbl = QLabel(t("convert.title"), page)
        self._convert_header_lbl.setStyleSheet("font-size: 18px; font-weight: 700;")
        head_row.addWidget(self._convert_header_lbl, stretch=1)

        self._snip_btn = QPushButton(t("convert.snip_btn"), page)
        self._refresh_snip_tooltip()
        self._snip_btn.clicked.connect(self.screen_ocr_requested.emit)
        head_row.addWidget(self._snip_btn)
        lay.addLayout(head_row)

        self._drop_zone = _DropZoneFrame(page)
        self._drop_zone.files_dropped.connect(self._on_files_added)
        self._drop_zone.urls_dropped.connect(self._on_urls_dropped)
        lay.addWidget(self._drop_zone)

        # Linkten PDF (URL) card
        url_card = QFrame(page)
        url_card.setProperty("card", True)
        url_lay = QHBoxLayout(url_card)
        url_lay.setContentsMargins(12, 8, 12, 8)
        url_lay.setSpacing(8)

        self._url_lbl = QLabel(t("convert.url_label"), url_card)
        self._url_lbl.setStyleSheet("font-weight: 700;")
        url_lay.addWidget(self._url_lbl)

        self._url_input = QLineEdit(url_card)
        self._url_input.setPlaceholderText(t("convert.url_placeholder"))
        self._url_input.returnPressed.connect(self._emit_url_to_pdf)
        url_lay.addWidget(self._url_input, stretch=1)

        self._paste_url_btn = QPushButton(t("convert.url_paste"), url_card)
        self._paste_url_btn.clicked.connect(self._paste_url_from_clipboard)
        url_lay.addWidget(self._paste_url_btn)

        self._url_to_pdf_btn = QPushButton(t("convert.url_to_pdf"), url_card)
        self._url_to_pdf_btn.setProperty("primary", "true")
        self._url_to_pdf_btn.clicked.connect(self._emit_url_to_pdf)
        url_lay.addWidget(self._url_to_pdf_btn)

        self._url_to_mp3_btn = QPushButton(t("convert.url_to_mp3"), url_card)
        self._url_to_mp3_btn.setProperty("primary", "true")
        self._url_to_mp3_btn.clicked.connect(self._emit_url_to_mp3)
        url_lay.addWidget(self._url_to_mp3_btn)
        lay.addWidget(url_card)

        btn_row = QHBoxLayout()
        self._pick_files_btn = QPushButton(t("convert.add_files"), page)
        self._pick_files_btn.setProperty("primary", "true")
        self._pick_files_btn.clicked.connect(self._pick_files_dialog)
        btn_row.addWidget(self._pick_files_btn)

        self._add_folder_btn = QPushButton(t("convert.add_folder"), page)
        self._add_folder_btn.clicked.connect(self._pick_folder_dialog)
        btn_row.addWidget(self._add_folder_btn)

        btn_row.addStretch(1)

        self._remove_sel_btn = QPushButton(t("convert.remove_selected"), page)
        self._remove_sel_btn.clicked.connect(self._remove_selected_file)
        btn_row.addWidget(self._remove_sel_btn)

        self._clear_list_btn = QPushButton(t("convert.clear"), page)
        self._clear_list_btn.clicked.connect(self.clear_files)
        btn_row.addWidget(self._clear_list_btn)

        self._clear_done_btn = QPushButton(t("convert.clear_done"), page)
        self._clear_done_btn.clicked.connect(self._clear_completed_files)
        btn_row.addWidget(self._clear_done_btn)

        self._start_queue_btn = QPushButton(t("convert.start_queue"), page)
        self._start_queue_btn.setProperty("primary", "true")
        self._start_queue_btn.clicked.connect(self._emit_batch_queue)
        btn_row.addWidget(self._start_queue_btn)
        lay.addLayout(btn_row)

        queue_row = QHBoxLayout()
        queue_row.setSpacing(10)
        self._queue_table = ConversionQueueTable(page)
        self._queue_table.setMinimumHeight(140)
        self._queue_table.file_selected.connect(self._on_queue_selection_changed)
        self._queue_table.queue_changed.connect(self._on_queue_changed)
        self._queue_table.reveal_requested.connect(_reveal_in_explorer)
        queue_row.addWidget(self._queue_table, stretch=2)

        self._preview_panel = PreviewPanel(page)
        self._preview_panel.setMinimumWidth(230)
        self._preview_panel.setMaximumWidth(280)
        queue_row.addWidget(self._preview_panel, stretch=1)
        lay.addLayout(queue_row, stretch=1)

        targets_card = QFrame(page)
        targets_card.setProperty("card", True)
        t_lay = QVBoxLayout(targets_card)
        t_lay.setContentsMargins(14, 12, 14, 12)
        t_lay.setSpacing(10)

        self._targets_hint = QLabel(
            "Hedef format seçmek için yukarıya dosya ekleyin.", targets_card
        )
        self._targets_hint.setProperty("muted", "true")
        t_lay.addWidget(self._targets_hint)

        self._targets_host = QWidget(targets_card)
        self._targets_grid = QGridLayout(self._targets_host)
        self._targets_grid.setContentsMargins(0, 0, 0, 0)
        self._targets_grid.setSpacing(8)
        t_lay.addWidget(self._targets_host)

        self._presets_row = QHBoxLayout()
        self._presets_row.setSpacing(8)
        t_lay.addLayout(self._presets_row)
        lay.addWidget(targets_card)

        # Progress Card
        self._progress_card = QFrame(page)
        self._progress_card.setProperty("card", True)
        p_lay = QVBoxLayout(self._progress_card)
        p_lay.setContentsMargins(14, 10, 14, 10)
        p_lay.setSpacing(8)

        top_p = QHBoxLayout()
        self._progress_lbl = QLabel("Hazır", self._progress_card)
        top_p.addWidget(self._progress_lbl, stretch=1)

        self._open_out_btn = QPushButton("Çıktı Klasörünü Aç", self._progress_card)
        self._open_out_btn.setVisible(False)
        self._open_out_btn.clicked.connect(self._open_last_output)
        top_p.addWidget(self._open_out_btn)

        self._pause_btn = QPushButton("Duraklat", self._progress_card)
        self._pause_btn.setVisible(False)
        self._pause_btn.clicked.connect(self.pause_resume_requested.emit)
        top_p.addWidget(self._pause_btn)

        self._cancel_btn = QPushButton("İptal Et", self._progress_card)
        self._cancel_btn.setProperty("danger", "true")
        self._cancel_btn.setVisible(False)
        self._cancel_btn.clicked.connect(self.cancel_requested.emit)
        top_p.addWidget(self._cancel_btn)
        p_lay.addLayout(top_p)

        self._progress_bar = QProgressBar(self._progress_card)
        self._progress_bar.setRange(0, 100)
        self._progress_bar.setValue(0)
        p_lay.addWidget(self._progress_bar)

        lay.addWidget(self._progress_card)
        self._update_queue_action_buttons()
        return page

    def _refresh_shortcut_labels_sidebar(self) -> None:
        if hasattr(self, "_alt_badge"):
            side_txt = (
                t("nav.alt_both") if self._config.include_right_alt else t("nav.alt_left")
            )
            self._alt_badge.setText(
                t("nav.alt_badge", side=side_txt, ms=self._config.alt_hold_ms)
            )

    def _refresh_snip_tooltip(self) -> None:
        if hasattr(self, "_snip_btn"):
            hk = self._config.screen_ocr_hotkey
            hk_note = f" ({hk})" if hk and hk != "none" else ""
            self._snip_btn.setToolTip(t("convert.snip_tip", hk=hk_note))

    def _default_target_hint(self) -> str:
        return self._config.pinned_targets[0] if self._config.pinned_targets else "pdf"

    def _default_url_save_dir(self) -> Path:
        if self._config.output_mode == "custom":
            custom = self._config.custom_output_dir.strip()
            if custom:
                cand = Path(custom)
                if cand.is_dir():
                    return cand
        desktop = Path.home() / "Desktop"
        return desktop if desktop.is_dir() else Path.home()

    def _paste_url_from_clipboard(self) -> None:
        cb = QApplication.clipboard()
        raw = cb.text().strip() if cb is not None else ""
        if not raw:
            self._progress_lbl.setText(t("url.clip_empty"))
            return
        try:
            urls = parse_url_inputs(raw)
        except ConversionError as exc:
            self._progress_lbl.setText(str(exc))
            return
        if not urls:
            self._progress_lbl.setText(t("url.clip_invalid"))
            return
        self._url_input.setText(" ".join(urls))
        self._progress_lbl.setText(t("url.clip_pasted", count=len(urls)))

    def _on_urls_dropped(self, urls_obj: object) -> None:
        urls = [str(u) for u in urls_obj] if isinstance(urls_obj, list) else []
        if not urls:
            return
        existing = self._url_input.text().strip()
        combined = f"{existing} {' '.join(urls)}".strip() if existing else " ".join(urls)
        self._url_input.setText(combined)
        self._progress_lbl.setText(t("url.dropped", count=len(urls)))

    def _emit_url_to_pdf(self) -> None:
        self._emit_url_conversion("pdf")

    def _emit_url_to_mp3(self) -> None:
        self._emit_url_conversion("mp3")

    def _emit_url_conversion(self, target_ext: str) -> None:
        ext = target_ext.lower().lstrip(".")
        raw = self._url_input.text().strip()
        if not raw:
            self._progress_lbl.setText(t("url.empty_input"))
            return
        try:
            urls = parse_url_inputs(raw)
        except ConversionError as exc:
            self._progress_lbl.setText(t("url.err_generic", err=exc))
            return
        if not urls:
            self._progress_lbl.setText(t("url.none_valid"))
            return

        if ext == "mp3":
            if not self._registry.is_available("web_audio"):
                self.install_engine_requested.emit("web_audio")
                return
            dialog_title = t("dialog.save_web_mp3")
            dialog_filter = t("dialog.filter_mp3")
            dir_title = t("dialog.pick_mp3_dir")
        else:
            if not self._registry.is_available("web_pdf"):
                self._progress_lbl.setText(t("url.no_browser"))
                return
            dialog_title = t("dialog.save_web_pdf")
            dialog_filter = t("dialog.filter_pdf")
            dir_title = t("dialog.pick_pdf_dir")

        base_dir = self._default_url_save_dir()
        if len(urls) == 1:
            suggested = str(base_dir / suggest_filename_for_url(urls[0], ext=ext))
            out_str, _ = QFileDialog.getSaveFileName(self, dialog_title, suggested, dialog_filter)
            if not out_str:
                return
            out_path = Path(out_str)
            if out_path.suffix.lower() != f".{ext}":
                out_path = out_path.with_suffix(f".{ext}")
            is_file = True
        else:
            folder = QFileDialog.getExistingDirectory(self, dir_title, str(base_dir))
            if not folder:
                return
            out_path = Path(folder)
            is_file = False

        if ext == "pdf":
            self.url_to_pdf_requested.emit(urls, out_path, is_file)
        self.url_convert_requested.emit(urls, out_path, is_file, ext)

    def add_to_queue(self, files: list[Path]) -> None:
        self._on_files_added(files)

    def _pick_files_dialog(self) -> None:
        supported_globs = " ".join(f"*.{ext}" for ext in sorted(CONVERSION_RULES.keys()))
        file_filter = t("dialog.filter_supported", globs=supported_globs)
        paths, _ = QFileDialog.getOpenFileNames(
            self, t("dialog.pick_files"), filter=file_filter
        )
        if paths:
            self._on_files_added(filter_existing_files(paths))

    def _pick_folder_dialog(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, t("dialog.pick_folder"))
        if folder:
            children = [str(p) for p in sorted(Path(folder).iterdir()) if p.is_file()]
            local_files = filter_existing_files(children)
            supported = [
                p for p in local_files if p.suffix.lower().lstrip(".") in CONVERSION_RULES
            ]
            skipped = len(local_files) - len(supported)
            if supported:
                self._on_files_added(supported)
            if skipped > 0:
                self._progress_lbl.setText(
                    t("convert.folder_partial", ok=len(supported), skipped=skipped)
                )
            elif not supported:
                self._progress_lbl.setText(t("convert.folder_none"))

    def _on_files_added(self, new_files: list[Path]) -> None:
        self._queue_table.add_files(new_files, default_target=self._default_target_hint())
        if new_files and self._queue_table.selected_file() is None:
            self._preview_panel.show_source(new_files[0])

    def _remove_selected_file(self) -> None:
        if self._batch_running:
            return
        self._queue_table.remove_selected_rows()

    def _clear_completed_files(self) -> None:
        self._queue_table.clear_completed()

    def clear_files(self) -> None:
        self.set_files([])

    def set_files(self, files: list[Path]) -> None:
        self._queue_table.set_files(files, default_target=self._default_target_hint())
        self._preview_panel.show_source(files[0] if files else None)

    def _on_queue_selection_changed(self, path: object) -> None:
        if not isinstance(path, Path):
            self._preview_panel.show_source(None)
            return
        entry = self._queue_table.selected_entry()
        out_path = entry.get("output") if entry is not None else None
        if isinstance(out_path, Path) and out_path.is_file():
            self._preview_panel.show_pair(path, out_path)
        else:
            self._preview_panel.show_source(path)

    def _update_queue_action_buttons(self) -> None:
        has_files = bool(self._files)
        idle = not self._batch_running
        self._queue_table.set_row_removal_enabled(idle)
        if hasattr(self, "_start_queue_btn"):
            self._start_queue_btn.setEnabled(has_files and idle)
        if hasattr(self, "_remove_sel_btn"):
            self._remove_sel_btn.setEnabled(has_files and idle)
        if hasattr(self, "_clear_list_btn"):
            self._clear_list_btn.setEnabled(has_files and idle)
        if hasattr(self, "_clear_done_btn"):
            self._clear_done_btn.setEnabled(has_files and idle)
        if hasattr(self, "_del_shortcut"):
            self._del_shortcut.setEnabled(has_files and idle)

    def _on_queue_changed(self) -> None:
        self._files = self._queue_table.get_files()
        self._drop_zone.set_compact(bool(self._files))
        self._rebuild_target_buttons()
        self._update_queue_action_buttons()
        if not self._files:
            self._preview_panel.show_source(None)

    def _emit_batch_queue(self) -> None:
        if self._batch_running:
            return
        files = self._queue_table.get_files()
        if not files:
            return
        overrides = self._queue_table.get_target_overrides()
        self.batch_queue_requested.emit(files, overrides)

    def update_queue_item_status(self, src_path: str, status: str, pct: int = 0) -> None:
        self._queue_table.update_status_by_path(src_path, status, pct=pct)

    def set_paused_state(self, paused: bool) -> None:
        self._is_paused = bool(paused)
        self._pause_btn.setText(t("convert.resume") if paused else t("convert.pause"))
        if paused:
            self._progress_lbl.setText(t("convert.paused_msg"))

    def _clear_layout(self, layout) -> None:
        while layout.count():
            item = layout.takeAt(0)
            if item is None:
                continue
            w = item.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()

    def _rebuild_target_buttons(self) -> None:
        self._clear_layout(self._targets_grid)
        self._clear_layout(self._presets_row)

        if not self._files:
            self._targets_hint.setText(t("convert.targets_empty"))
            return

        slices = get_target_slices(
            self._files,
            self._registry,
            preferred_doc_engine=self._config.preferred_doc_engine,
            pinned_targets=self._config.pinned_targets,
            max_slices=12,
        )
        presets = get_preset_slices(self._files, self._registry)
        convert_and_merge = [
            s for s in slices if s.action in ("convert", "merge_pdf")
        ]

        if not convert_and_merge and not presets:
            self._targets_hint.setText(t("convert.no_common_targets"))
            return

        self._targets_hint.setText(t("convert.targets_pick"))
        for idx, sl in enumerate(convert_and_merge):
            text = (
                sl.display_label
                if sl.enabled
                else f"{sl.display_label} {t('convert.install_tag')}"
            )
            btn = QPushButton(text, self._targets_host)
            btn.setToolTip(sl.tooltip)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            accent = get_format_accent(sl.ext, sl.action)
            if sl.enabled:
                btn.setStyleSheet(
                    f"QPushButton {{ border-left: 3px solid {accent}; font-weight: 700; }}"
                    f"QPushButton:hover {{ border-color: {accent}; }}"
                )
            btn.clicked.connect(lambda _=False, s=sl: self._emit_conversion(s))
            self._targets_grid.addWidget(btn, idx // 4, idx % 4)

        if presets:
            card_parent = self._targets_host.parentWidget() or self
            lbl = QLabel(t("convert.presets_label"), card_parent)
            lbl.setProperty("muted", "true")
            self._presets_row.addWidget(lbl)
            for ps in presets:
                preset_key = f"preset.{ps.action}"
                short_label = t(preset_key, default=ps.display_label)
                btn = QPushButton(short_label, card_parent)
                btn.setToolTip(ps.tooltip)
                btn.setCursor(Qt.CursorShape.PointingHandCursor)
                p_accent = get_format_accent(ps.ext, ps.action)
                if ps.enabled:
                    btn.setStyleSheet(
                        f"QPushButton {{ border-left: 3px solid {p_accent}; font-weight: 600; }}"
                        f"QPushButton:hover {{ border-color: {p_accent}; }}"
                    )
                btn.clicked.connect(lambda _=False, s=ps: self._emit_conversion(s))
                self._presets_row.addWidget(btn)
            self._presets_row.addStretch(1)

    def _emit_conversion(self, sl: RadialSlice) -> None:
        if not self._files:
            return
        self.conversion_requested.emit(list(self._files), sl)

    def set_progress(
        self,
        done: int,
        total: int,
        current_name: str,
        sub_pct: int,
        allow_pause: bool = True,
    ) -> None:
        self._batch_running = True
        self._update_queue_action_buttons()
        self._cancel_btn.setVisible(True)
        self._pause_btn.setVisible(allow_pause)
        self._open_out_btn.setVisible(False)
        overall = int(((done + (sub_pct / 100.0)) / max(1, total)) * 100)
        overall = max(0, min(99 if done < total else 100, overall))
        self._progress_bar.setValue(overall)
        self._progress_lbl.setText(
            t("convert.progress", done=done + 1, total=total, name=current_name)
        )

    def show_toast(
        self,
        message: str,
        *,
        kind: str = "info",
        action_text: str = "",
        action_callback=None,
        duration_ms: int = 3800,
    ) -> None:
        if hasattr(self, "_toast"):
            self._toast.show_toast(
                message,
                kind=kind,
                action_text=action_text,
                action_callback=action_callback,
                duration_ms=duration_ms,
            )

    def reset_batch_controls(self) -> None:
        self._batch_running = False
        self._is_paused = False
        self._cancel_btn.setVisible(False)
        self._pause_btn.setVisible(False)
        self._pause_btn.setText(t("convert.pause"))
        self._update_queue_action_buttons()

    def set_batch_completed(
        self,
        ok_count: int,
        err_count: int,
        first_output: Path | None,
        err_msg: str = "",
        pairs: list[tuple[Path, Path]] | None = None,
        keep_controls_active: bool = False,
        source_sizes: dict[str, int] | None = None,
    ) -> None:
        if not keep_controls_active:
            self.reset_batch_controls()
        self._progress_bar.setValue(100 if ok_count > 0 and err_count == 0 else 0)
        self._last_output_path = first_output
        self._open_out_btn.setVisible(first_output is not None)
        if pairs:
            for src, dst in pairs:
                self._queue_table.set_row_output(str(src), dst)
            first_src, first_dst = pairs[0]
            src_sz = source_sizes.get(str(first_src)) if source_sizes else None
            self._preview_panel.show_pair(first_src, first_dst, src_size_override=src_sz)
        if err_count == 0 and ok_count > 0:
            msg = t("convert.done_all", ok=ok_count)
            self._progress_lbl.setText(msg)
            self.show_toast(
                msg,
                kind="success",
                action_text=t("convert.open_output") if first_output is not None else "",
                action_callback=self._open_last_output if first_output is not None else None,
            )
        elif ok_count > 0:
            msg = t("convert.done_partial", ok=ok_count, err=err_count)
            self._progress_lbl.setText(msg)
            self.show_toast(msg, kind="warning")
        else:
            msg = f"{t('queue.status_error')}: {err_msg}"
            self._progress_lbl.setText(msg)
            self.show_toast(msg, kind="error")
        self.reload_history()

    def set_clipboard_ocr_completed(self, found_text: bool, err_msg: str = "") -> None:
        self._batch_running = False
        self._is_paused = False
        self._update_queue_action_buttons()
        self._cancel_btn.setVisible(False)
        self._pause_btn.setVisible(False)
        self._pause_btn.setText(t("convert.pause"))
        self._open_out_btn.setVisible(False)
        if err_msg:
            self._progress_bar.setValue(0)
            self._progress_lbl.setText(t("notify.ocr_err_toast", err=err_msg))
        elif found_text:
            self._progress_bar.setValue(100)
            self._progress_lbl.setText(t("notify.ocr_copied_toast"))
        else:
            self._progress_bar.setValue(100)
            self._progress_lbl.setText(t("ocr.msg_full_empty"))

    def set_ocr_result(
        self,
        text: str,
        *,
        pil_image=None,
        src_path: Path | None = None,
        label: str = "",
    ) -> None:
        self._ocr_page.display_result(
            text, pil_image=pil_image, src_path=src_path, label=label
        )

    def _open_last_output(self) -> None:
        if self._last_output_path is None:
            return
        _reveal_in_explorer(self._last_output_path)

    # History tab
    def _build_history_page(self) -> QWidget:
        page = QWidget(self)
        lay = QVBoxLayout(page)
        lay.setContentsMargins(20, 18, 20, 18)
        lay.setSpacing(12)

        top = QHBoxLayout()
        self._history_header_lbl = QLabel(t("history.title"), page)
        self._history_header_lbl.setStyleSheet("font-size: 18px; font-weight: 700;")
        top.addWidget(self._history_header_lbl, stretch=1)

        self._history_clear_btn = QPushButton(t("history.clear"), page)
        self._history_clear_btn.clicked.connect(self._clear_history)
        top.addWidget(self._history_clear_btn)
        lay.addLayout(top)

        filter_row = QHBoxLayout()
        filter_row.setSpacing(8)
        self._history_search = QLineEdit(page)
        self._history_search.setPlaceholderText(t("history.search_placeholder"))
        self._history_search.setClearButtonEnabled(True)
        self._history_search.textChanged.connect(self._apply_history_filter)
        filter_row.addWidget(self._history_search, stretch=1)

        self._history_filter = QComboBox(page)
        self._history_filter.addItem(t("history.filter_all"), "all")
        self._history_filter.addItem(t("history.filter_ok"), "ok")
        self._history_filter.addItem(t("history.filter_err"), "err")
        self._history_filter.currentIndexChanged.connect(self._apply_history_filter)
        filter_row.addWidget(self._history_filter)
        lay.addLayout(filter_row)

        self._filtered_history: list[HistoryEntry] = []
        self._history_list = QListWidget(page)
        self._history_list.itemDoubleClicked.connect(lambda _item: self._open_selected_history())
        lay.addWidget(self._history_list, stretch=1)

        actions = QHBoxLayout()
        self._history_reveal_btn = QPushButton(t("history.reveal"), page)
        self._history_reveal_btn.setProperty("primary", "true")
        self._history_reveal_btn.clicked.connect(self._reveal_selected_history)
        actions.addWidget(self._history_reveal_btn)

        self._history_open_btn = QPushButton(t("history.open_file"), page)
        self._history_open_btn.clicked.connect(self._open_selected_history)
        actions.addWidget(self._history_open_btn)
        self._history_status_lbl = QLabel("", page)
        self._history_status_lbl.setProperty("muted", "true")
        actions.addWidget(self._history_status_lbl, stretch=1)
        lay.addLayout(actions)
        return page

    @staticmethod
    def _format_history_src(src: str) -> str:
        if is_web_url(src):
            parsed = urlparse(src)
            path_part = parsed.path.rstrip("/")
            short = f"{parsed.netloc}{path_part}" if path_part else parsed.netloc
            return short[:64] + ("…" if len(short) > 64 else "")
        return Path(src).name

    def reload_history(self) -> None:
        self._history_entries = HistoryStore.load()
        self._apply_history_filter()

    def _apply_history_filter(self) -> None:
        query = (
            self._history_search.text().strip().lower()
            if hasattr(self, "_history_search")
            else ""
        )
        mode = (
            str(self._history_filter.currentData() or "all")
            if hasattr(self, "_history_filter")
            else "all"
        )
        self._filtered_history = []
        self._history_list.clear()
        if hasattr(self, "_history_status_lbl"):
            self._history_status_lbl.setText("")
        for entry in self._history_entries:
            if mode == "ok" and not entry.ok:
                continue
            if mode == "err" and entry.ok:
                continue
            if query:
                haystack = f"{entry.src} {entry.dst} {entry.message}".lower()
                if query not in haystack:
                    continue
            self._filtered_history.append(entry)
            src_name = self._format_history_src(entry.src)
            if entry.ok and entry.dst:
                dst_name = Path(entry.dst).name
                sz_note = ""
                if entry.src_size > 0 and entry.dst_size > 0:
                    diff_pct = round(((entry.dst_size - entry.src_size) / entry.src_size) * 100)
                    pct_tag = (
                        t("history.smaller_tag", pct=abs(diff_pct)) if diff_pct < 0 else ""
                    )
                    sz_note = (
                        f" ({_format_bytes(entry.src_size)} → "
                        f"{_format_bytes(entry.dst_size)}{pct_tag})"
                    )
                txt = f"✓ [{entry.timestamp}]  {src_name}  →  {dst_name}{sz_note}"
            else:
                txt = f"✕ [{entry.timestamp}]  {src_name}  —  {entry.message}"
            item = QListWidgetItem(txt)
            item.setToolTip(entry.dst or entry.src)
            self._history_list.addItem(item)
        if not self._filtered_history:
            placeholder = (
                t("history.empty") if not self._history_entries else t("history.no_match")
            )
            empty_item = QListWidgetItem(placeholder)
            empty_item.setFlags(Qt.ItemFlag.NoItemFlags)
            self._history_list.addItem(empty_item)

    def _clear_history(self) -> None:
        if not self._history_entries:
            return
        reply = QMessageBox.question(
            self,
            t("history.clear"),
            t("history.clear_confirm"),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        HistoryStore.clear()
        self.reload_history()

    def _selected_history_dst(self) -> Path | None:
        row = self._history_list.currentRow()
        if 0 <= row < len(self._filtered_history):
            raw = self._filtered_history[row].dst
            if raw:
                return Path(raw)
        return None

    def _reveal_selected_history(self) -> None:
        dst = self._selected_history_dst()
        if dst is None:
            self._history_status_lbl.setText(t("history.err_no_output"))
            return
        if not dst.exists() and not dst.parent.is_dir():
            self._history_status_lbl.setText(t("history.err_missing", name=dst.name))
            return
        self._history_status_lbl.setText("")
        _reveal_in_explorer(dst)

    def _open_selected_history(self) -> None:
        dst = self._selected_history_dst()
        if dst is None:
            self._history_status_lbl.setText(t("history.err_no_output"))
            return
        if not dst.exists():
            self._history_status_lbl.setText(t("history.err_moved", name=dst.name))
            return
        self._history_status_lbl.setText("")
        try:
            os.startfile(str(dst))
        except OSError as exc:
            self._history_status_lbl.setText(t("history.err_open", err=exc))

    # Settings tab
    def _build_settings_page(self) -> QWidget:
        outer = QWidget(self)
        outer_lay = QVBoxLayout(outer)
        outer_lay.setContentsMargins(20, 18, 20, 18)
        outer_lay.setSpacing(12)

        self._settings_header_lbl = QLabel(t("settings.title"), outer)
        self._settings_header_lbl.setStyleSheet("font-size: 18px; font-weight: 700;")
        outer_lay.addWidget(self._settings_header_lbl)

        scroll = QScrollArea(outer)
        scroll.setWidgetResizable(True)
        holder = QWidget()
        lay = QVBoxLayout(holder)
        lay.setSpacing(12)

        # Card 1: Hotkey & Appearance
        c1 = QFrame(holder)
        c1.setProperty("card", True)
        f1 = QFormLayout(c1)
        f1.setContentsMargins(16, 14, 16, 14)
        f1.setSpacing(10)

        self._s_c1_head = QLabel(t("settings.card_general"), c1)
        self._s_c1_head.setStyleSheet("font-weight: 700; font-size: 13px;")
        f1.addRow(self._s_c1_head)

        self._hold_spin = QSpinBox(c1)
        self._hold_spin.setRange(150, 1500)
        self._hold_spin.setSingleStep(50)
        self._hold_spin.setSuffix(" ms")
        self._hold_spin.setValue(self._config.alt_hold_ms)
        self._s_hold_lbl = QLabel(t("settings.alt_hold"), c1)
        f1.addRow(self._s_hold_lbl, self._hold_spin)

        self._right_alt_check = QCheckBox(t("settings.right_alt"), c1)
        self._right_alt_check.setChecked(self._config.include_right_alt)
        f1.addRow(self._right_alt_check)

        self._theme_combo = QComboBox(c1)
        self._theme_combo.addItem(t("settings.theme_dark"), "dark")
        self._theme_combo.addItem(t("settings.theme_light"), "light")
        t_idx = self._theme_combo.findData(self._config.theme)
        if t_idx >= 0:
            self._theme_combo.setCurrentIndex(t_idx)
        self._theme_combo.currentIndexChanged.connect(self._on_live_theme_changed)
        self._s_theme_lbl = QLabel(t("settings.theme"), c1)
        f1.addRow(self._s_theme_lbl, self._theme_combo)

        self._lang_combo = QComboBox(c1)
        self._lang_combo.addItem(t("settings.lang_auto"), "auto")
        self._lang_combo.addItem(t("settings.lang_tr"), "tr")
        self._lang_combo.addItem(t("settings.lang_en"), "en")
        self._lang_combo.addItem(t("settings.lang_es"), "es")
        l_idx = self._lang_combo.findData(self._config.ui_language)
        if l_idx >= 0:
            self._lang_combo.setCurrentIndex(l_idx)
        self._lang_combo.currentIndexChanged.connect(self._on_live_language_changed)
        self._s_lang_lbl = QLabel(t("settings.language"), c1)
        f1.addRow(self._s_lang_lbl, self._lang_combo)

        self._minimize_tray_check = QCheckBox(t("settings.min_tray"), c1)
        self._minimize_tray_check.setChecked(self._config.minimize_to_tray_on_close)
        f1.addRow(self._minimize_tray_check)

        self._radial_count_spin = QSpinBox(c1)
        self._radial_count_spin.setRange(4, 12)
        self._radial_count_spin.setValue(self._config.radial_slices_count)
        self._s_radial_count_lbl = QLabel(t("settings.radial_count"), c1)
        f1.addRow(self._s_radial_count_lbl, self._radial_count_spin)

        self._radial_pack_combo = QComboBox(c1)
        self._radial_pack_combo.addItem(t("settings.pack_default"), "default")
        self._radial_pack_combo.addItem(t("settings.pack_photo"), "photo")
        self._radial_pack_combo.addItem(t("settings.pack_office"), "office")
        self._radial_pack_combo.addItem(t("settings.pack_media"), "media")
        p_idx = self._radial_pack_combo.findData(self._config.radial_preset_pack)
        if p_idx >= 0:
            self._radial_pack_combo.setCurrentIndex(p_idx)
        self._radial_pack_combo.currentIndexChanged.connect(self._on_radial_pack_changed)
        self._s_radial_pack_lbl = QLabel(t("settings.radial_pack"), c1)
        f1.addRow(self._s_radial_pack_lbl, self._radial_pack_combo)

        self._screen_ocr_combo = QComboBox(c1)
        self._screen_ocr_combo.addItem(t("settings.hk_default"), "Alt+Shift+T")
        self._screen_ocr_combo.addItem("Ctrl + Shift + T", "Ctrl+Shift+T")
        self._screen_ocr_combo.addItem("Ctrl + Alt + O", "Ctrl+Alt+O")
        self._screen_ocr_combo.addItem(t("settings.hk_disabled"), "none")
        hk_idx = self._screen_ocr_combo.findData(self._config.screen_ocr_hotkey)
        if hk_idx >= 0:
            self._screen_ocr_combo.setCurrentIndex(hk_idx)
        self._s_screen_ocr_lbl = QLabel(t("settings.screen_ocr_hk"), c1)
        f1.addRow(self._s_screen_ocr_lbl, self._screen_ocr_combo)
        lay.addWidget(c1)

        # Card 2: Output & Quality
        c2 = QFrame(holder)
        c2.setProperty("card", True)
        f2 = QFormLayout(c2)
        f2.setContentsMargins(16, 14, 16, 14)
        f2.setSpacing(10)

        self._s_c2_head = QLabel(t("settings.card_output"), c2)
        self._s_c2_head.setStyleSheet("font-weight: 700; font-size: 13px;")
        f2.addRow(self._s_c2_head)

        self._quality_spin = QSpinBox(c2)
        self._quality_spin.setRange(60, 100)
        self._quality_spin.setSuffix(" %")
        self._quality_spin.setValue(self._config.image_quality)
        self._s_quality_lbl = QLabel(t("settings.img_quality"), c2)
        f2.addRow(self._s_quality_lbl, self._quality_spin)

        self._audio_bitrate_combo = QComboBox(c2)
        for br in ("128k", "192k", "256k", "320k"):
            self._audio_bitrate_combo.addItem(f"{br.rstrip('k')} kbps", br)
        ab_idx = self._audio_bitrate_combo.findData(self._config.audio_bitrate)
        if ab_idx >= 0:
            self._audio_bitrate_combo.setCurrentIndex(ab_idx)
        self._s_audio_lbl = QLabel(t("settings.audio_bitrate"), c2)
        f2.addRow(self._s_audio_lbl, self._audio_bitrate_combo)

        self._video_preset_combo = QComboBox(c2)
        self._video_preset_combo.addItem(t("settings.video_small"), "small")
        self._video_preset_combo.addItem(t("settings.video_balanced"), "balanced")
        self._video_preset_combo.addItem(t("settings.video_high"), "high")
        vp_idx = self._video_preset_combo.findData(self._config.video_quality_preset)
        if vp_idx >= 0:
            self._video_preset_combo.setCurrentIndex(vp_idx)
        self._s_video_lbl = QLabel(t("settings.video_quality"), c2)
        f2.addRow(self._s_video_lbl, self._video_preset_combo)

        self._pdf_dpi_combo = QComboBox(c2)
        self._pdf_dpi_combo.addItem(t("settings.pdf_dpi_96"), 96)
        self._pdf_dpi_combo.addItem(t("settings.pdf_dpi_150"), 150)
        self._pdf_dpi_combo.addItem(t("settings.pdf_dpi_220"), 220)
        pd_idx = self._pdf_dpi_combo.findData(self._config.pdf_compress_dpi)
        if pd_idx >= 0:
            self._pdf_dpi_combo.setCurrentIndex(pd_idx)
        self._s_pdf_dpi_lbl = QLabel(t("settings.pdf_dpi"), c2)
        f2.addRow(self._s_pdf_dpi_lbl, self._pdf_dpi_combo)

        self._pinned_edit = QLineEdit(c2)
        self._pinned_edit.setText(", ".join(self._config.pinned_targets))
        self._pinned_edit.setPlaceholderText("pdf, webp, png, mp3")
        self._s_pinned_lbl = QLabel(t("settings.pinned"), c2)
        f2.addRow(self._s_pinned_lbl, self._pinned_edit)

        self._output_mode_combo = QComboBox(c2)
        self._output_mode_combo.addItem(t("settings.out_same"), "same")
        self._output_mode_combo.addItem(t("settings.out_sub"), "subfolder")
        self._output_mode_combo.addItem(t("settings.out_custom"), "custom")
        m_idx = self._output_mode_combo.findData(self._config.output_mode)
        if m_idx >= 0:
            self._output_mode_combo.setCurrentIndex(m_idx)
        self._output_mode_combo.currentIndexChanged.connect(self._sync_output_mode_inputs)
        self._s_out_mode_lbl = QLabel(t("settings.output_mode"), c2)
        f2.addRow(self._s_out_mode_lbl, self._output_mode_combo)

        self._subfolder_edit = QLineEdit(c2)
        self._subfolder_edit.setText(self._config.subfolder_name)
        self._s_subfolder_lbl = QLabel(t("settings.subfolder"), c2)
        f2.addRow(self._s_subfolder_lbl, self._subfolder_edit)

        custom_row = QHBoxLayout()
        self._custom_dir_edit = QLineEdit(c2)
        self._custom_dir_edit.setText(self._config.custom_output_dir)
        self._custom_dir_edit.setPlaceholderText(t("settings.custom_dir_ph"))
        custom_row.addWidget(self._custom_dir_edit, stretch=1)
        self._custom_browse_btn = QPushButton(t("settings.browse"), c2)
        self._custom_browse_btn.clicked.connect(self._browse_custom_dir)
        custom_row.addWidget(self._custom_browse_btn)
        self._s_custom_dir_lbl = QLabel(t("settings.custom_dir"), c2)
        f2.addRow(self._s_custom_dir_lbl, custom_row)
        self._sync_output_mode_inputs()

        self._trash_check = QCheckBox(t("settings.trash_orig"), c2)
        self._trash_check.setChecked(self._config.trash_original_after_convert)
        f2.addRow(self._trash_check)
        lay.addWidget(c2)

        # Card 3: Engines & Startup
        c3 = QFrame(holder)
        c3.setProperty("card", True)
        f3 = QFormLayout(c3)
        f3.setContentsMargins(16, 14, 16, 14)
        f3.setSpacing(10)

        self._s_c3_head = QLabel(t("settings.card_system"), c3)
        self._s_c3_head.setStyleSheet("font-weight: 700; font-size: 13px;")
        f3.addRow(self._s_c3_head)

        self._doc_combo = QComboBox(c3)
        self._doc_combo.addItem(t("settings.doc_auto"), "auto")
        self._doc_combo.addItem("Microsoft Office", "office_com")
        self._doc_combo.addItem("WPS Office", "wps_com")
        self._doc_combo.addItem("LibreOffice", "libreoffice")
        d_idx = self._doc_combo.findData(self._config.preferred_doc_engine)
        if d_idx >= 0:
            self._doc_combo.setCurrentIndex(d_idx)
        self._s_doc_lbl = QLabel(t("settings.doc_engine"), c3)
        f3.addRow(self._s_doc_lbl, self._doc_combo)

        self._ollama_url_edit = QLineEdit(c3)
        self._ollama_url_edit.setText(self._config.ollama_base_url)
        self._ollama_url_edit.setPlaceholderText(DEFAULT_OLLAMA_URL)
        self._s_ollama_url_lbl = QLabel(t("settings.ollama_url"), c3)
        f3.addRow(self._s_ollama_url_lbl, self._ollama_url_edit)

        self._ollama_vision_edit = QLineEdit(c3)
        self._ollama_vision_edit.setText(self._config.ollama_vision_model)
        self._ollama_vision_edit.setPlaceholderText(DEFAULT_OLLAMA_VISION_MODEL)
        self._s_ollama_vision_lbl = QLabel(t("settings.ollama_vision"), c3)
        f3.addRow(self._s_ollama_vision_lbl, self._ollama_vision_edit)

        self._ollama_text_edit = QLineEdit(c3)
        self._ollama_text_edit.setText(self._config.ollama_text_model)
        self._ollama_text_edit.setPlaceholderText(DEFAULT_OLLAMA_TEXT_MODEL)
        self._s_ollama_text_lbl = QLabel(t("settings.ollama_text"), c3)
        f3.addRow(self._s_ollama_text_lbl, self._ollama_text_edit)

        self._startup_check = QCheckBox(t("settings.startup"), c3)
        self._startup_check.setChecked(self._config.start_with_windows)
        f3.addRow(self._startup_check)

        self._context_menu_check = QCheckBox(t("settings.ctx_menu"), c3)
        self._context_menu_check.setChecked(
            is_context_menu_installed() or self._config.context_menu_enabled
        )
        f3.addRow(self._context_menu_check)
        lay.addWidget(c3)

        # Card 4: About, Diagnostics, Backup & Updates
        c4 = QFrame(holder)
        c4.setProperty("card", True)
        c4_lay = QVBoxLayout(c4)
        c4_lay.setContentsMargins(16, 14, 16, 14)
        c4_lay.setSpacing(10)

        self._s_c4_head = QLabel(t("settings.card_about"), c4)
        self._s_c4_head.setStyleSheet("font-weight: 700; font-size: 13px;")
        c4_lay.addWidget(self._s_c4_head)

        self._about_lbl = QLabel(
            t(
                "settings.about_line",
                app=__app_name__,
                version=__version__,
                author=__author__,
                license=__license__,
            ),
            c4,
        )
        self._about_lbl.setProperty("muted", "true")
        self._about_lbl.setWordWrap(True)
        c4_lay.addWidget(self._about_lbl)

        self._shortcuts_lbl = QLabel(t("shortcuts.hint"), c4)
        self._shortcuts_lbl.setProperty("muted", "true")
        self._shortcuts_lbl.setWordWrap(True)
        self._shortcuts_lbl.setStyleSheet("font-size: 11px;")
        c4_lay.addWidget(self._shortcuts_lbl)

        diag_grid = QGridLayout()
        diag_grid.setSpacing(8)
        self._open_log_btn = QPushButton(t("settings.open_logs"), c4)
        self._open_log_btn.clicked.connect(self._open_log_folder)
        diag_grid.addWidget(self._open_log_btn, 0, 0)

        self._copy_diag_btn = QPushButton(t("settings.copy_diag"), c4)
        self._copy_diag_btn.clicked.connect(self._copy_diagnostics)
        diag_grid.addWidget(self._copy_diag_btn, 0, 1)

        self._check_update_btn = QPushButton(t("settings.check_updates"), c4)
        self._check_update_btn.clicked.connect(self._check_updates_async)
        diag_grid.addWidget(self._check_update_btn, 1, 0)

        self._guide_btn = QPushButton(t("settings.show_onboarding"), c4)
        self._guide_btn.clicked.connect(self.show_onboarding_dialog)
        diag_grid.addWidget(self._guide_btn, 1, 1)
        c4_lay.addLayout(diag_grid)

        backup_row = QHBoxLayout()
        self._export_cfg_btn = QPushButton(t("settings.export_cfg"), c4)
        self._export_cfg_btn.clicked.connect(self._export_settings_dialog)
        backup_row.addWidget(self._export_cfg_btn)

        self._import_cfg_btn = QPushButton(t("settings.import_cfg"), c4)
        self._import_cfg_btn.clicked.connect(self._import_settings_dialog)
        backup_row.addWidget(self._import_cfg_btn)

        self._reset_cfg_btn = QPushButton(t("settings.reset_cfg"), c4)
        self._reset_cfg_btn.clicked.connect(self._reset_settings_to_defaults)
        backup_row.addWidget(self._reset_cfg_btn)
        backup_row.addStretch(1)
        c4_lay.addLayout(backup_row)

        self._update_status_lbl = QLabel(__repo_url__, c4)
        self._update_status_lbl.setProperty("muted", "true")
        self._update_status_lbl.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        c4_lay.addWidget(self._update_status_lbl)
        lay.addWidget(c4)

        lay.addStretch(1)

        scroll.setWidget(holder)
        outer_lay.addWidget(scroll, stretch=1)

        bottom = QHBoxLayout()
        self._settings_saved_lbl = QLabel("", outer)
        self._settings_saved_lbl.setProperty("muted", "true")
        bottom.addWidget(self._settings_saved_lbl, stretch=1)

        self._settings_save_btn = QPushButton(t("settings.save").replace("&", "&&"), outer)
        self._settings_save_btn.setProperty("primary", "true")
        self._settings_save_btn.clicked.connect(self._save_settings)
        bottom.addWidget(self._settings_save_btn)
        outer_lay.addLayout(bottom)
        return outer

    def _apply_settings_language(self) -> None:
        self._settings_header_lbl.setText(t("settings.title"))
        self._s_c1_head.setText(t("settings.card_general"))
        self._s_c2_head.setText(t("settings.card_output"))
        self._s_c3_head.setText(t("settings.card_system"))
        self._s_c4_head.setText(t("settings.card_about"))
        self._s_hold_lbl.setText(t("settings.alt_hold"))
        self._right_alt_check.setText(t("settings.right_alt"))
        self._s_theme_lbl.setText(t("settings.theme"))
        self._theme_combo.setItemText(0, t("settings.theme_dark"))
        self._theme_combo.setItemText(1, t("settings.theme_light"))
        self._s_lang_lbl.setText(t("settings.language"))
        self._lang_combo.setItemText(0, t("settings.lang_auto"))
        self._minimize_tray_check.setText(t("settings.min_tray"))
        self._s_radial_count_lbl.setText(t("settings.radial_count"))
        self._s_radial_pack_lbl.setText(t("settings.radial_pack"))
        self._radial_pack_combo.setItemText(0, t("settings.pack_default"))
        self._radial_pack_combo.setItemText(1, t("settings.pack_photo"))
        self._radial_pack_combo.setItemText(2, t("settings.pack_office"))
        self._radial_pack_combo.setItemText(3, t("settings.pack_media"))
        self._s_screen_ocr_lbl.setText(t("settings.screen_ocr_hk"))
        self._screen_ocr_combo.setItemText(0, t("settings.hk_default"))
        self._screen_ocr_combo.setItemText(3, t("settings.hk_disabled"))
        self._s_quality_lbl.setText(t("settings.img_quality"))
        self._s_audio_lbl.setText(t("settings.audio_bitrate"))
        self._s_video_lbl.setText(t("settings.video_quality"))
        self._video_preset_combo.setItemText(0, t("settings.video_small"))
        self._video_preset_combo.setItemText(1, t("settings.video_balanced"))
        self._video_preset_combo.setItemText(2, t("settings.video_high"))
        self._s_pdf_dpi_lbl.setText(t("settings.pdf_dpi"))
        self._pdf_dpi_combo.setItemText(0, t("settings.pdf_dpi_96"))
        self._pdf_dpi_combo.setItemText(1, t("settings.pdf_dpi_150"))
        self._pdf_dpi_combo.setItemText(2, t("settings.pdf_dpi_220"))
        self._s_pinned_lbl.setText(t("settings.pinned"))
        self._s_out_mode_lbl.setText(t("settings.output_mode"))
        self._output_mode_combo.setItemText(0, t("settings.out_same"))
        self._output_mode_combo.setItemText(1, t("settings.out_sub"))
        self._output_mode_combo.setItemText(2, t("settings.out_custom"))
        self._s_subfolder_lbl.setText(t("settings.subfolder"))
        self._s_custom_dir_lbl.setText(t("settings.custom_dir"))
        self._custom_dir_edit.setPlaceholderText(t("settings.custom_dir_ph"))
        self._custom_browse_btn.setText(t("settings.browse"))
        self._trash_check.setText(t("settings.trash_orig"))
        self._s_doc_lbl.setText(t("settings.doc_engine"))
        self._doc_combo.setItemText(0, t("settings.doc_auto"))
        self._s_ollama_url_lbl.setText(t("settings.ollama_url"))
        self._s_ollama_vision_lbl.setText(t("settings.ollama_vision"))
        self._s_ollama_text_lbl.setText(t("settings.ollama_text"))
        self._startup_check.setText(t("settings.startup"))
        self._context_menu_check.setText(t("settings.ctx_menu"))
        self._shortcuts_lbl.setText(t("shortcuts.hint"))
        self._open_log_btn.setText(t("settings.open_logs"))
        self._copy_diag_btn.setText(t("settings.copy_diag"))
        self._check_update_btn.setText(t("settings.check_updates"))
        self._guide_btn.setText(t("settings.show_onboarding"))
        self._export_cfg_btn.setText(t("settings.export_cfg"))
        self._import_cfg_btn.setText(t("settings.import_cfg"))
        self._reset_cfg_btn.setText(t("settings.reset_cfg"))
        self._settings_save_btn.setText(t("settings.save").replace("&", "&&"))

    def _open_log_folder(self) -> None:
        log_path = get_log_path()
        log_path.parent.mkdir(parents=True, exist_ok=True)
        _reveal_in_explorer(log_path if log_path.is_file() else log_path.parent)

    def _copy_diagnostics(self) -> None:
        report = format_diagnostics_text(self._config, self._registry)
        cb = QApplication.clipboard()
        if cb is not None:
            cb.setText(report)
        self._settings_saved_lbl.setText(t("settings.diag_copied"))
        self.show_toast(t("settings.diag_copied"), kind="success")

    def _check_updates_async(self) -> None:
        if self._update_worker is not None and self._update_worker.isRunning():
            return
        self._check_update_btn.setEnabled(False)
        self._update_status_lbl.setText(t("settings.update_checking"))
        worker = _UpdateCheckWorker(self)
        worker.result_ready.connect(self._on_update_check_done)
        worker.finished.connect(lambda w=worker: self._cleanup_update_worker(w))
        self._update_worker = worker
        worker.start()

    def _cleanup_update_worker(self, worker: _UpdateCheckWorker) -> None:
        if self._update_worker is worker:
            self._update_worker = None
        worker.deleteLater()

    def _on_update_check_done(self, info: dict) -> None:
        self._check_update_btn.setEnabled(True)
        if not info.get("ok"):
            msg = t("settings.update_error", error=info.get("error", "unknown"))
            self._update_status_lbl.setText(msg)
            self.show_toast(msg, kind="warning")
            return
        if info.get("has_update"):
            msg = t(
                "settings.update_available",
                latest=info.get("latest", ""),
                current=info.get("current", __version__),
            )
            self._update_status_lbl.setText(f"{msg}  —  {info.get('url', __repo_url__)}")
            self.show_toast(msg, kind="info")
        else:
            msg = t("settings.update_latest", version=info.get("current", __version__))
            self._update_status_lbl.setText(msg)
            self.show_toast(msg, kind="success")

    def show_onboarding_dialog(self) -> None:
        from altconvert.ui.onboarding import OnboardingDialog

        dlg = OnboardingDialog(self._config, self._registry, self)
        if dlg.exec():
            self._startup_check.setChecked(self._config.start_with_windows)
            self._context_menu_check.setChecked(
                is_context_menu_installed() or self._config.context_menu_enabled
            )
            self.settings_changed.emit()

    def _export_settings_dialog(self) -> None:
        target, _ = QFileDialog.getSaveFileName(
            self,
            t("settings.export_cfg"),
            "altconvert_settings.json",
            "JSON (*.json)",
        )
        if not target:
            return
        try:
            self._config.export_to(Path(target))
            self._settings_saved_lbl.setText(t("settings.export_ok"))
            self.show_toast(t("settings.export_ok"), kind="success")
        except Exception as exc:
            self.show_toast(str(exc), kind="error")

    def _import_settings_dialog(self) -> None:
        src, _ = QFileDialog.getOpenFileName(
            self,
            t("settings.import_cfg"),
            "",
            "JSON (*.json)",
        )
        if not src:
            return
        try:
            loaded = AppConfig.import_from(Path(src))
            for k, v in loaded.__dict__.items():
                setattr(self._config, k, v)
            self._config.first_run_completed = True
            set_language(self._config.ui_language)
            if self._config.context_menu_enabled:
                ok, _msg = install_context_menu()
                self._config.context_menu_enabled = ok
            elif is_context_menu_installed():
                ok, _msg = uninstall_context_menu()
                self._config.context_menu_enabled = not ok
            self._config.save()
            self._sync_settings_widgets_from_config()
            self.apply_theme(self._config.theme)
            self.apply_language()
            self._ocr_page.sync_from_config()
            self._tools_page.sync_from_config()
            self.settings_changed.emit()
            self._settings_saved_lbl.setText(t("settings.import_ok"))
            self.show_toast(t("settings.import_ok"), kind="success")
        except Exception as exc:
            QMessageBox.warning(self, APP_NAME, str(exc))

    def _reset_settings_to_defaults(self) -> None:
        reply = QMessageBox.question(
            self,
            t("settings.reset_cfg"),
            t("settings.reset_confirm"),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        defaults = AppConfig(first_run_completed=True)
        for k, v in defaults.__dict__.items():
            setattr(self._config, k, v)
        self._config.save()
        self._sync_settings_widgets_from_config()
        self.apply_theme(self._config.theme)
        self.apply_language()
        self._ocr_page.sync_from_config()
        self._tools_page.sync_from_config()
        self.settings_changed.emit()
        self._settings_saved_lbl.setText(t("settings.reset_ok"))
        self.show_toast(t("settings.reset_ok"), kind="info")

    def _sync_settings_widgets_from_config(self) -> None:
        self._hold_spin.setValue(self._config.alt_hold_ms)
        self._right_alt_check.setChecked(self._config.include_right_alt)
        for combo, val in (
            (self._theme_combo, self._config.theme),
            (self._lang_combo, self._config.ui_language),
            (self._radial_pack_combo, self._config.radial_preset_pack),
            (self._screen_ocr_combo, self._config.screen_ocr_hotkey),
            (self._audio_bitrate_combo, self._config.audio_bitrate),
            (self._video_preset_combo, self._config.video_quality_preset),
            (self._pdf_dpi_combo, self._config.pdf_compress_dpi),
            (self._output_mode_combo, self._config.output_mode),
            (self._doc_combo, self._config.preferred_doc_engine),
        ):
            idx = combo.findData(val)
            if idx >= 0:
                combo.blockSignals(True)
                combo.setCurrentIndex(idx)
                combo.blockSignals(False)
        self._minimize_tray_check.setChecked(self._config.minimize_to_tray_on_close)
        self._radial_count_spin.setValue(self._config.radial_slices_count)
        self._quality_spin.setValue(self._config.image_quality)
        self._pinned_edit.setText(", ".join(self._config.pinned_targets))
        self._subfolder_edit.setText(self._config.subfolder_name)
        self._custom_dir_edit.setText(self._config.custom_output_dir)
        self._trash_check.setChecked(self._config.trash_original_after_convert)
        self._ollama_url_edit.setText(self._config.ollama_base_url)
        self._ollama_vision_edit.setText(self._config.ollama_vision_model)
        self._ollama_text_edit.setText(self._config.ollama_text_model)
        self._startup_check.setChecked(self._config.start_with_windows)
        self._context_menu_check.setChecked(self._config.context_menu_enabled)
        self._sync_output_mode_inputs()

    def _on_live_theme_changed(self) -> None:
        theme = str(self._theme_combo.currentData() or "dark")
        if theme != self._config.theme:
            self._config.theme = theme
            self._config.save()
            self.apply_theme(theme)
            self.settings_changed.emit()

    def _on_live_language_changed(self) -> None:
        lang = str(self._lang_combo.currentData() or "auto")
        if lang != self._config.ui_language:
            self._config.ui_language = lang
            self._config.save()
            self.apply_language()
            if is_context_menu_installed():
                install_context_menu()
            self.settings_changed.emit()

    def _sync_output_mode_inputs(self) -> None:
        mode = str(self._output_mode_combo.currentData() or "same")
        self._subfolder_edit.setEnabled(mode == "subfolder")
        self._custom_dir_edit.setEnabled(mode == "custom")
        if hasattr(self, "_custom_browse_btn"):
            self._custom_browse_btn.setEnabled(mode == "custom")

    def _browse_custom_dir(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, t("dialog.pick_custom_out"))
        if folder:
            self._custom_dir_edit.setText(folder)

    def _on_radial_pack_changed(self) -> None:
        pack = str(self._radial_pack_combo.currentData() or "default")
        if pack in RADIAL_PRESET_PACKS:
            self._pinned_edit.setText(", ".join(RADIAL_PRESET_PACKS[pack]))

    def _save_settings(self) -> None:
        self._config.alt_hold_ms = self._hold_spin.value()
        self._config.include_right_alt = self._right_alt_check.isChecked()
        self._config.theme = str(self._theme_combo.currentData())
        self._config.ui_language = str(self._lang_combo.currentData() or "auto")
        self._config.minimize_to_tray_on_close = self._minimize_tray_check.isChecked()
        self._config.radial_slices_count = self._radial_count_spin.value()
        self._config.radial_preset_pack = str(self._radial_pack_combo.currentData() or "default")
        self._config.screen_ocr_hotkey = str(
            self._screen_ocr_combo.currentData() or "Alt+Shift+T"
        )
        self._config.image_quality = self._quality_spin.value()
        self._config.audio_bitrate = str(self._audio_bitrate_combo.currentData() or "192k")
        self._config.video_quality_preset = str(
            self._video_preset_combo.currentData() or "balanced"
        )
        self._config.pdf_compress_dpi = int(self._pdf_dpi_combo.currentData() or 150)
        self._config.pinned_targets = _parse_pinned_targets(self._pinned_edit.text())
        selected_mode = str(self._output_mode_combo.currentData())
        custom_dir = self._custom_dir_edit.text().strip()
        notes: list[str] = []
        if selected_mode == "custom" and not custom_dir:
            selected_mode = "same"
            idx_same = self._output_mode_combo.findData("same")
            if idx_same >= 0:
                self._output_mode_combo.setCurrentIndex(idx_same)
            notes.append(t("settings.note_custom_empty"))
        self._config.output_mode = selected_mode
        self._config.subfolder_name = _sanitize_subfolder_name(self._subfolder_edit.text())
        self._config.custom_output_dir = custom_dir
        self._config.trash_original_after_convert = self._trash_check.isChecked()
        self._config.preferred_doc_engine = str(self._doc_combo.currentData())
        self._config.ollama_base_url = normalize_ollama_url(self._ollama_url_edit.text())
        self._config.ollama_vision_model = (
            self._ollama_vision_edit.text().strip() or DEFAULT_OLLAMA_VISION_MODEL
        )
        self._config.ollama_text_model = (
            self._ollama_text_edit.text().strip() or DEFAULT_OLLAMA_TEXT_MODEL
        )
        self._config.start_with_windows = self._startup_check.isChecked()
        want_ctx = self._context_menu_check.isChecked()
        set_language(self._config.ui_language)

        if want_ctx:
            ok, msg = install_context_menu()
            self._config.context_menu_enabled = ok
            if not ok:
                self._context_menu_check.setChecked(False)
                notes.append(t("settings.note_ctx_install", msg=msg))
        elif is_context_menu_installed():
            ok, msg = uninstall_context_menu()
            self._config.context_menu_enabled = not ok
            if not ok:
                self._context_menu_check.setChecked(True)
                notes.append(t("settings.note_ctx_remove", msg=msg))
        else:
            self._config.context_menu_enabled = False

        self._config.save()

        self._refresh_shortcut_labels_sidebar()
        self._refresh_snip_tooltip()
        self.apply_theme(self._config.theme)
        self.apply_language()
        self._rebuild_target_buttons()
        self._ocr_page.sync_from_config()
        self._tools_page.sync_from_config()
        suffix = f" ({' | '.join(notes)})" if notes else ""
        self._settings_saved_lbl.setText(f"{t('settings.saved')}{suffix}")
        self.settings_changed.emit()

    # Engines tab
    def _build_engines_page(self) -> QWidget:
        page = QWidget(self)
        lay = QVBoxLayout(page)
        lay.setContentsMargins(20, 18, 20, 18)
        lay.setSpacing(12)

        top = QHBoxLayout()
        self._engines_header_lbl = QLabel(t("engines.title"), page)
        self._engines_header_lbl.setStyleSheet("font-size: 18px; font-weight: 700;")
        top.addWidget(self._engines_header_lbl, stretch=1)

        self._engines_rescan_btn = QPushButton(t("engines.refresh"), page)
        self._engines_rescan_btn.setProperty("primary", "true")
        self._engines_rescan_btn.clicked.connect(self._on_rescan_clicked)
        top.addWidget(self._engines_rescan_btn)
        lay.addLayout(top)

        scroll = QScrollArea(page)
        scroll.setWidgetResizable(True)
        self._engines_host = QWidget(scroll)
        self._engines_lay = QVBoxLayout(self._engines_host)
        self._engines_lay.setContentsMargins(0, 0, 6, 0)
        self._engines_lay.setSpacing(8)
        scroll.setWidget(self._engines_host)
        lay.addWidget(scroll, stretch=1)
        return page

    def _on_rescan_clicked(self) -> None:
        self.refresh_engines_requested.emit()
        self.refresh_engine_cards()
        self._rebuild_target_buttons()

    def refresh_engine_cards(self) -> None:
        self._clear_layout(self._engines_lay)
        pal = get_palette(self._config.theme)
        for eng in self._registry.all_engines():
            ready = self._registry.is_available(eng.id)
            pairs_count = len(eng.supported_conversions())
            if pairs_count == 0:
                pairs_count = sum(
                    1
                    for targets in CONVERSION_RULES.values()
                    for cands in targets.values()
                    if eng.id in cands
                )

            card = QFrame(self._engines_host)
            card.setProperty("card", True)
            row = QHBoxLayout(card)
            row.setContentsMargins(14, 10, 14, 10)

            info = QVBoxLayout()
            pairs_txt = t("engines.pairs", count=pairs_count)
            eng_name = t(f"engines.name.{eng.id}", default=eng.display_name)
            title = QLabel(f"{eng_name}  ({pairs_txt})", card)
            title.setStyleSheet("font-weight: 700;")
            info.addWidget(title)

            state_lbl = QLabel(
                t("engines.ready") if ready else t("engines.missing"), card
            )
            state_lbl.setStyleSheet(
                f"color: {pal.success if ready else pal.warning}; font-size: 12px;"
            )
            info.addWidget(state_lbl)
            row.addLayout(info, stretch=1)

            if not ready and eng.installable:
                install_btn = QPushButton(t("engines.install"), card)
                install_btn.setProperty("primary", "true")
                install_btn.clicked.connect(
                    lambda _=False, eid=eng.id: self.install_engine_requested.emit(eid)
                )
                row.addWidget(install_btn)

            self._engines_lay.addWidget(card)
        self._engines_lay.addStretch(1)

    def apply_theme(self, theme: str) -> None:
        pal_qt = build_app_palette(theme)
        app = QApplication.instance()
        if isinstance(app, QApplication):
            app.setPalette(pal_qt)
        self.setPalette(pal_qt)
        self.setStyleSheet(build_app_stylesheet(theme))
        apply_windows_titlebar_theme(int(self.winId()), theme)
        self._refresh_nav_icons()
        if hasattr(self, "_toast"):
            self._toast.set_theme(theme)
        if hasattr(self, "_preview_panel"):
            self._preview_panel.set_theme(theme)
        if hasattr(self, "_queue_table"):
            self._queue_table.set_theme(theme)
        if hasattr(self, "_ocr_page"):
            self._ocr_page.apply_theme(theme)
        if hasattr(self, "_engines_lay"):
            self.refresh_engine_cards()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        apply_windows_titlebar_theme(int(self.winId()), self._config.theme)
        if hasattr(self, "_toast") and self._toast.isVisible():
            self._toast.reposition()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if hasattr(self, "_toast") and self._toast.isVisible():
            self._toast.reposition()

    def dragEnterEvent(self, event) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            event.ignore()

    def dropEvent(self, event) -> None:
        dropped = _extract_dropped_files(event.mimeData())
        dropped_urls = _extract_dropped_urls(event.mimeData())
        if dropped:
            if self._stack.currentIndex() == self.TAB_OCR:
                self._ocr_page.load_file(dropped[0])
            elif self._stack.currentIndex() == self.TAB_TOOLS and (
                self._tools_page.handle_dropped_files(dropped)
            ):
                pass
            else:
                self.switch_tab(self.TAB_CONVERT)
                self._on_files_added(dropped)
        if dropped_urls:
            self.switch_tab(self.TAB_CONVERT)
            self._on_urls_dropped(dropped_urls)
        event.acceptProposedAction()

    def _on_tools_toast(self, msg: str, kind: str, out_path: object) -> None:
        if isinstance(out_path, Path):
            self.show_toast(
                msg,
                kind=kind,
                action_text=t("queue.open_folder"),
                action_callback=lambda p=out_path: _reveal_in_explorer(p),
            )
        else:
            self.show_toast(msg, kind=kind)

    def _on_explicit_quit(self) -> None:
        self._force_quit = True
        if self._update_worker is not None and self._update_worker.isRunning():
            self._update_worker.wait(1000)
        self._ocr_page.shutdown()
        self._tools_page.shutdown()
        self._preview_panel.shutdown()
        self.quit_requested.emit()

    def prepare_force_quit(self) -> None:
        self._force_quit = True
        if self._update_worker is not None and self._update_worker.isRunning():
            self._update_worker.wait(1000)
        self._ocr_page.shutdown()
        self._tools_page.shutdown()
        self._preview_panel.shutdown()

    def closeEvent(self, event) -> None:
        if not self._force_quit and self._config.minimize_to_tray_on_close:
            event.ignore()
            self.hide()
            self.minimized_to_tray.emit()
            return
        event.accept()
        if not self._force_quit:
            self.quit_requested.emit()


def _reveal_in_explorer(target: Path) -> None:
    if target.is_file():
        subprocess.Popen(["explorer", "/select,", str(target)])
    elif target.is_dir():
        subprocess.Popen(["explorer", str(target)])
    elif target.parent.is_dir():
        subprocess.Popen(["explorer", str(target.parent)])
