"""AltConvert entry point."""

from __future__ import annotations

import atexit
import ctypes
import os
import sys
from pathlib import Path
from typing import TYPE_CHECKING

from altconvert import __version__
from altconvert.config import APP_NAME
from altconvert.i18n import t
from altconvert.logging_setup import get_logger

if TYPE_CHECKING:
    from altconvert.ui.ocr_tab import OcrExtractWorker
    from altconvert.ui.radial_menu import RadialSlice
    from altconvert.ui.screen_ocr import ScreenCaptureOverlay
    from altconvert.worker import BatchResult, ConversionWorker, UrlConvertWorker

_log = get_logger("altconvert.main")
ERROR_ALREADY_EXISTS = 183
MAIN_WINDOW_TITLE = f"{APP_NAME} v{__version__}"
CLI_COMMANDS = {
    "convert",
    "pdf-tools",
    "image-tools",
    "pipeline",
    "engines",
    "formats",
    "doctor",
    "context-menu",
    "version",
    "--version",
    "-V",
    "-v",
    "--help",
    "-h",
}


def acquire_single_instance_mutex() -> int | None:
    """Acquire a Windows named mutex; return handle or None if already running."""
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    create_mutex = kernel32.CreateMutexW
    create_mutex.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
    create_mutex.restype = ctypes.c_void_p
    close_handle = kernel32.CloseHandle
    close_handle.argtypes = [ctypes.c_void_p]
    close_handle.restype = wintypes.BOOL

    handle = create_mutex(None, False, "AltConvert_SingleInstance_Mutex")
    if not handle:
        return None
    if ctypes.get_last_error() == ERROR_ALREADY_EXISTS:
        close_handle(ctypes.c_void_p(handle))
        return None
    return int(handle)


def _close_win_handle(handle: int | None) -> None:
    if not handle:
        return
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    close_handle = kernel32.CloseHandle
    close_handle.argtypes = [ctypes.c_void_p]
    close_handle.restype = wintypes.BOOL
    close_handle(ctypes.c_void_p(handle))


def _bring_existing_window_to_front() -> bool:
    """Try to locate an already-open AltConvert window and bring it to foreground."""
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.GetWindowTextLengthW.argtypes = [ctypes.c_void_p]
    user32.GetWindowTextLengthW.restype = ctypes.c_int
    user32.GetWindowTextW.argtypes = [ctypes.c_void_p, wintypes.LPWSTR, ctypes.c_int]
    user32.GetWindowTextW.restype = ctypes.c_int
    user32.ShowWindow.argtypes = [ctypes.c_void_p, ctypes.c_int]
    user32.ShowWindow.restype = wintypes.BOOL
    user32.SetForegroundWindow.argtypes = [ctypes.c_void_p]
    user32.SetForegroundWindow.restype = wintypes.BOOL
    found_hwnd = 0

    @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    def _enum_cb(hwnd, _lparam) -> bool:
        nonlocal found_hwnd
        length = user32.GetWindowTextLengthW(hwnd)
        if length > 0:
            buf = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buf, length + 1)
            if buf.value.startswith(f"{APP_NAME} "):
                found_hwnd = int(hwnd)
                return False
        return True

    user32.EnumWindows(_enum_cb, 0)
    if not found_hwnd:
        return False
    sw_restore = 9
    user32.ShowWindow(ctypes.c_void_p(found_hwnd), sw_restore)
    user32.SetForegroundWindow(ctypes.c_void_p(found_hwnd))
    return True


class AltConvertApp:
    """Coordinates hotkey watcher, Explorer file detector, main window, radial menu, and workers."""

    def __init__(
        self, initial_files: list[Path] | None = None, *, start_minimized: bool = False
    ) -> None:
        from altconvert.config import AppConfig
        from altconvert.detector import is_explorer_or_desktop_foreground
        from altconvert.hotkey import GlobalAltWatcher
        from altconvert.ipc import SingleInstanceServer
        from altconvert.registry import create_default_registry
        from altconvert.ui.main_window import MainWindow
        from altconvert.ui.radial_menu import RadialMenu
        from altconvert.ui.tray import AltConvertTray, set_windows_startup
        from altconvert.watch_folder import WatchFolderService

        self.config = AppConfig.load()
        if self.config.start_with_windows:
            set_windows_startup(True)

        # Start single-instance IPC early so multi-file Explorer context-menu launches connect
        # immediately without timing out during engine probing.
        self.ipc_server = SingleInstanceServer()
        self.ipc_server.start()
        self._pending_ipc_files: list[Path] = []
        self._main_window_ready = False

        self.registry = create_default_registry(
            ocr_kwargs={
                "language": self.config.ocr_language,
                "enhance_contrast": self.config.ocr_enhance_contrast,
                "provider": self.config.ocr_provider,
                "preprocess_mode": self.config.ocr_preprocess_mode,
                "ollama_base_url": self.config.ollama_base_url,
                "ollama_vision_model": self.config.ollama_vision_model,
            }
        )
        self.menu = RadialMenu()
        self.menu.set_theme(self.config.theme)

        self.watch_service = WatchFolderService(self.config, self.registry)
        self.main_window = MainWindow(self.config, self.registry)
        self.main_window._tools_page.set_watch_service(self.watch_service)
        self.tray = AltConvertTray(self.config, self.registry)
        self.watch_service.file_converted.connect(
            lambda src, dst, rule: self.tray.notify(
                f"{APP_NAME} ({rule})", f"{Path(src).name} → {Path(dst).name}"
            )
        )
        self.watch_service.file_failed.connect(
            lambda src, err, rule: self.tray.notify(
                f"{APP_NAME} ({rule})", f"{Path(src).name}: {err}", error=True
            )
        )
        self.watcher = GlobalAltWatcher(
            hold_ms=self.config.alt_hold_ms,
            include_right_alt=self.config.include_right_alt,
            should_activate=is_explorer_or_desktop_foreground,
            screen_ocr_hotkey=self.config.screen_ocr_hotkey,
        )
        atexit.register(self.watcher.stop)

        self.ipc_server.files_received.connect(self._on_ipc_files_received)
        self.ipc_server.action_received.connect(self._on_ipc_action_received)
        self._main_window_ready = True

        self._initial_files = list(initial_files or [])
        self._start_minimized = bool(start_minimized)
        self._active_files: list[Path] = []
        self._workers: list[ConversionWorker] = []
        self._url_workers: list[UrlConvertWorker] = []
        self._screen_overlay: ScreenCaptureOverlay | None = None
        self._screen_ocr_workers: list[OcrExtractWorker] = []
        self._screen_restore_window = False
        self._tray_hint_shown = False
        self._quitting = False

        self.watcher.alt_held.connect(self._on_alt_held)
        self.watcher.alt_released.connect(self._on_alt_released)
        self.watcher.alt_cancelled.connect(self.menu.hide_menu)
        self.watcher.screen_ocr_requested.connect(self._trigger_screen_ocr_hotkey)
        self.menu.slice_selected.connect(self._on_slice_selected)

        self.main_window.conversion_requested.connect(self._start_conversion)
        self.main_window.batch_queue_requested.connect(self._start_batch_queue)
        self.main_window.url_convert_requested.connect(self._start_url_conversion)
        self.main_window.cancel_requested.connect(self._cancel_active_workers)
        self.main_window.pause_resume_requested.connect(self._toggle_pause_resume)
        self.main_window.screen_ocr_requested.connect(self._trigger_screen_ocr_from_window)
        self.main_window.settings_changed.connect(self._on_settings_changed)
        self.main_window.refresh_engines_requested.connect(self._on_refresh_engines)
        self.main_window.install_engine_requested.connect(self._on_install_engine)
        self.main_window.minimized_to_tray.connect(self._on_minimized_to_tray)
        self.main_window.quit_requested.connect(self._on_quit)

        self.tray.main_window_requested.connect(self._show_main_window)
        self.tray.screen_ocr_requested.connect(self._trigger_screen_ocr_hotkey)
        self.tray.settings_requested.connect(self._show_settings_tab)
        self.tray.settings_changed.connect(self._on_settings_changed)
        self.tray.refresh_requested.connect(self._on_refresh_engines)
        self.tray.quit_requested.connect(self._on_quit)

    def _sync_registry_ocr_config(self) -> None:
        from altconvert.engines.ocr_engine import OcrEngine

        ocr_eng = self.registry.get_engine("ocr")
        if isinstance(ocr_eng, OcrEngine):
            ocr_eng.language = self.config.ocr_language
            ocr_eng.enhance_contrast = self.config.ocr_enhance_contrast
            ocr_eng.provider = self.config.ocr_provider
            ocr_eng.preprocess_mode = self.config.ocr_preprocess_mode
            ocr_eng.ollama_base_url = self.config.ollama_base_url
            ocr_eng.ollama_vision_model = self.config.ollama_vision_model
            self.registry.refresh_engine("ocr")

    def start(self) -> None:
        from altconvert.i18n import set_language

        set_language(self.config.ui_language)
        self.ipc_server.start()
        self.tray.show()
        if self._initial_files:
            self.main_window.add_to_queue(self._initial_files)
            self.main_window.show()
        elif not self._start_minimized:
            self.main_window.show()
            if not self.config.first_run_completed and not os.environ.get("PYTEST_CURRENT_TEST"):
                from PySide6.QtCore import QTimer

                QTimer.singleShot(250, self.main_window.show_onboarding_dialog)
        self.watcher.start()
        self.watch_service.start()

    def _on_ipc_files_received(self, paths: list) -> None:
        from altconvert.detector import filter_existing_files

        files = filter_existing_files([str(p) for p in paths])
        if files:
            self.main_window.add_to_queue(files)
        self._show_main_window()

    def _on_ipc_action_received(self, action: str, paths: list) -> None:
        if action == "activate" and not paths:
            self._show_main_window()

    def _show_main_window(self) -> None:
        self.main_window.switch_tab(self.main_window.TAB_CONVERT)
        self.main_window.showNormal()
        self.main_window.raise_()
        self.main_window.activateWindow()

    def _show_settings_tab(self) -> None:
        self.main_window.switch_tab(self.main_window.TAB_SETTINGS)
        self.main_window.showNormal()
        self.main_window.raise_()
        self.main_window.activateWindow()

    def _on_minimized_to_tray(self) -> None:
        if not self._tray_hint_shown:
            self._tray_hint_shown = True
            self.tray.notify(APP_NAME, t("notify.minimized_tray"))

    def _on_alt_held(self) -> None:
        from PySide6.QtGui import QCursor

        from altconvert.detector import get_selected_explorer_files
        from altconvert.registry import get_target_slices

        files = get_selected_explorer_files()
        if not files:
            self.watcher.cancel_menu_active()
            return

        slices = get_target_slices(
            files,
            self.registry,
            preferred_doc_engine=self.config.preferred_doc_engine,
            pinned_targets=self.config.pinned_targets,
            max_slices=self.config.radial_slices_count,
        )
        if not slices:
            self.watcher.cancel_menu_active()
            self.tray.notify(APP_NAME, t("notify.no_common_format"))
            return

        self._active_files = files
        label = files[0].name if len(files) == 1 else t("notify.files_count", count=len(files))
        self.menu.show_at(QCursor.pos(), slices, center_label=label)

    def _on_alt_released(self) -> None:
        if self.menu.isVisible():
            self.menu.select_current()

    def _on_slice_selected(self, chosen: RadialSlice) -> None:
        files = list(self._active_files)
        self._active_files = []
        if not files:
            return
        self._start_conversion(files, chosen)

    def _on_install_engine(self, engine_id: str) -> None:
        from altconvert.ui.downloader import prompt_and_install_engine

        prompt_and_install_engine(
            engine_id,
            on_complete=self._on_install_done,
            parent=self.main_window,
        )

    def _on_install_done(self, ok: bool) -> None:
        if ok:
            self.registry.refresh()
            self.main_window.refresh_engine_cards()
            self.main_window._rebuild_target_buttons()

    def _start_conversion(self, files: list[Path], chosen: RadialSlice) -> None:
        if not chosen.enabled:
            self._on_install_engine(chosen.missing_engine)
            return

        worker = self._build_worker(files=files, target_ext=chosen.ext, action=chosen.action)
        self._launch_worker(worker)

    def _start_batch_queue(
        self,
        files: list[Path],
        target_overrides: dict[str, str],
    ) -> None:
        if not files:
            return
        fallback_target = next(iter(target_overrides.values()), "pdf")
        worker = self._build_worker(
            files=files,
            target_ext=fallback_target,
            action="convert",
            target_overrides=target_overrides,
        )
        self._launch_worker(worker)

    def _build_worker(
        self,
        files: list[Path],
        target_ext: str,
        action: str = "convert",
        target_overrides: dict[str, str] | None = None,
    ) -> ConversionWorker:
        from altconvert.worker import ConversionWorker

        return ConversionWorker(
            files=files,
            target_ext=target_ext,
            registry=self.registry,
            preferred_doc_engine=self.config.preferred_doc_engine,
            image_quality=self.config.image_quality,
            audio_bitrate=self.config.audio_bitrate,
            video_quality_preset=self.config.video_quality_preset,
            pdf_compress_dpi=self.config.pdf_compress_dpi,
            output_to_subfolder=self.config.output_to_subfolder,
            subfolder_name=self.config.subfolder_name,
            output_mode=self.config.output_mode,
            custom_output_dir=self.config.custom_output_dir,
            trash_original=self.config.trash_original_after_convert,
            action=action,
            target_overrides=target_overrides,
            ocr_language=self.config.ocr_language,
            ocr_enhance_contrast=self.config.ocr_enhance_contrast,
            ocr_provider=self.config.ocr_provider,
            ocr_preprocess_mode=self.config.ocr_preprocess_mode,
            ollama_base_url=self.config.ollama_base_url,
            ollama_vision_model=self.config.ollama_vision_model,
        )

    def _cleanup_worker(self, pool: list, worker) -> None:
        if worker in pool:
            pool.remove(worker)
        worker.deleteLater()
        if not self._workers and not self._url_workers:
            self.main_window.reset_batch_controls()

    def _launch_worker(self, worker: ConversionWorker) -> None:
        worker.progress_changed.connect(self.main_window.set_progress)
        worker.item_status_changed.connect(self.main_window.update_queue_item_status)
        worker.paused_state_changed.connect(self.main_window.set_paused_state)
        worker.finished_batch.connect(lambda res, w=worker: self._on_batch_done(res, w))
        worker.finished.connect(lambda w=worker: self._cleanup_worker(self._workers, w))
        self._workers.append(worker)
        worker.start()

    def _toggle_pause_resume(self) -> None:
        active = list(self._workers)
        if not active:
            return
        should_resume = any(w.is_paused() for w in active)
        for worker in active:
            if should_resume:
                worker.resume()
            else:
                worker.pause()

    def _cancel_active_workers(self) -> None:
        for worker in list(self._workers):
            worker.request_cancel()
        for url_worker in list(self._url_workers):
            url_worker.request_cancel()

    def _start_url_conversion(
        self, urls: list[str], target_path: Path, is_file_target: bool, target_ext: str
    ) -> None:
        if not urls:
            return
        from altconvert.worker import UrlConvertWorker

        ext = target_ext.lower().lstrip(".") or "pdf"
        worker = UrlConvertWorker(
            urls=urls,
            target_path=target_path,
            is_file_target=is_file_target,
            registry=self.registry,
            target_ext=ext,
            audio_bitrate=self.config.audio_bitrate,
        )
        worker.progress_changed.connect(
            lambda done, total, name, pct: self.main_window.set_progress(
                done, total, name, pct, allow_pause=False
            )
        )
        worker.finished_urls.connect(
            lambda pairs, failed, first_out, w=worker, e=ext: self._on_url_batch_done(
                pairs, failed, first_out, w, e
            )
        )
        worker.finished.connect(lambda w=worker: self._cleanup_worker(self._url_workers, w))
        self._url_workers.append(worker)
        worker.start()

    def _on_url_batch_done(
        self,
        pairs: list[tuple[str, Path]],
        failed: list[tuple[str, str]],
        first_out: Path | None,
        worker: UrlConvertWorker,
        target_ext: str = "pdf",
    ) -> None:
        from altconvert.config import HistoryStore

        records: list[tuple[Path | str, Path | None, bool, str, int | None]] = [
            (src_url, dst, True, "", 0) for src_url, dst in pairs
        ] + [(src_url, None, False, err, 0) for src_url, err in failed]
        HistoryStore.append_many(records)

        ok_count = len(pairs)
        err_count = len(failed)
        err_msg = failed[0][1] if failed else ""
        still_running = any(w is not worker for w in self._url_workers) or bool(self._workers)
        self.main_window.set_batch_completed(
            ok_count,
            err_count,
            first_out,
            err_msg=err_msg,
            keep_controls_active=still_running,
        )
        if first_out is not None and first_out.is_file():
            src_label = pairs[0][0] if pairs else t("notify.web_link")
            self.main_window._preview_panel.show_output(first_out, source_label=src_label)

        ext_upper = target_ext.upper()
        if ok_count > 0 and err_count == 0:
            names = ", ".join(dst.name for _, dst in pairs[:2])
            self.tray.notify(t("notify.web_ready_title", ext=ext_upper), names)
        elif ok_count > 0 and err_count > 0:
            self.tray.notify(
                t("notify.partial_title"),
                t("notify.web_partial_body", ok=ok_count, err=err_count, detail=err_msg),
                error=True,
            )
        elif err_count > 0:
            self.tray.notify(t("notify.web_err_title", ext=ext_upper), err_msg, error=True)

    def _on_batch_done(self, result: BatchResult, worker: ConversionWorker) -> None:
        from altconvert.config import HistoryStore

        records: list[tuple[Path | str, Path | None, bool, str, int | None]] = [
            (src, dst, True, "", result.source_sizes.get(str(src)))
            for src, dst in result.pairs
        ] + [
            (src, None, False, err, result.source_sizes.get(str(src)))
            for src, err in result.failed
        ]
        HistoryStore.append_many(records)

        ok_count = len(result.succeeded)
        err_count = len(result.failed)
        first_out = result.succeeded[0] if result.succeeded else None
        err_msg = result.failed[0][1] if result.failed else ""

        if result.action == "extract_text_clipboard":
            self._handle_clipboard_ocr_result(
                result.extracted_text,
                src_path=worker.files[0] if worker.files else None,
                err_msg=err_msg,
            )
            return

        still_running = any(w is not worker for w in self._workers) or bool(self._url_workers)
        self.main_window.set_batch_completed(
            ok_count,
            err_count,
            first_out,
            err_msg=err_msg,
            pairs=result.pairs,
            keep_controls_active=still_running,
            source_sizes=result.source_sizes,
        )

        if ok_count > 0 and err_count == 0:
            names = ", ".join(p.name for p in result.succeeded[:2])
            extra = f" (+{ok_count - 2})" if ok_count > 2 else ""
            self.tray.notify(t("notify.done_title"), f"{names}{extra}")
        elif ok_count > 0 and err_count > 0:
            self.tray.notify(
                t("notify.partial_title"),
                t("notify.batch_partial_body", ok=ok_count, err=err_count, detail=err_msg),
                error=True,
            )
        elif err_count > 0:
            self.tray.notify(t("notify.err_title"), err_msg, error=True)

    def _copy_to_clipboard(self, text: str) -> None:
        from PySide6.QtWidgets import QApplication

        cb = QApplication.clipboard()
        if cb is not None:
            cb.setText(text)

    def _handle_clipboard_ocr_result(
        self,
        text: str,
        *,
        pil_image=None,
        src_path: Path | None = None,
        label: str = "",
        err_msg: str = "",
    ) -> None:
        cleaned = text.strip()
        if cleaned:
            self._copy_to_clipboard(text)
            snippet = cleaned.replace("\n", " ")[:90]
            self.tray.notify(t("notify.ocr_copied_title"), snippet)
        elif err_msg:
            self.tray.notify(t("notify.ocr_err_title"), err_msg, error=True)
        else:
            self.tray.notify(t("notify.ocr_empty_title"), t("notify.ocr_empty_body"))

        self.main_window.set_ocr_result(
            text, pil_image=pil_image, src_path=src_path, label=label
        )
        self.main_window.set_clipboard_ocr_completed(bool(cleaned), err_msg=err_msg)
        if cleaned:
            self.main_window.show_toast(t("notify.ocr_copied_toast"), kind="success")
        elif err_msg:
            self.main_window.show_toast(t("notify.ocr_err_toast", err=err_msg), kind="error")

    def _trigger_screen_ocr_from_window(self) -> None:
        from PySide6.QtCore import QTimer

        self._screen_restore_window = self.main_window.isVisible()
        if self._screen_restore_window:
            self.main_window.hide()
            QTimer.singleShot(180, self._open_screen_capture_overlay)
        else:
            self._open_screen_capture_overlay()

    def _trigger_screen_ocr_hotkey(self) -> None:
        self._screen_restore_window = False
        self._open_screen_capture_overlay()

    def _open_screen_capture_overlay(self) -> None:
        if self._screen_overlay is not None:
            return
        from altconvert.ui.screen_ocr import ScreenCaptureOverlay

        overlay = ScreenCaptureOverlay()
        overlay.region_captured.connect(self._on_screen_region_captured)
        overlay.capture_cancelled.connect(self._on_screen_capture_cancelled)
        self._screen_overlay = overlay
        overlay.start_capture()

    def _on_screen_capture_cancelled(self) -> None:
        self._screen_overlay = None
        if self._screen_restore_window:
            self._screen_restore_window = False
            self.main_window.showNormal()

    def _on_screen_region_captured(self, pil_img) -> None:
        from altconvert.ui.ocr_tab import OcrExtractWorker

        self._screen_overlay = None
        if self._screen_restore_window:
            self._screen_restore_window = False
            self.main_window.switch_tab(self.main_window.TAB_OCR)
            self.main_window.showNormal()

        for prev_w in list(self._screen_ocr_workers):
            if prev_w.isRunning():
                prev_w.request_cancel()

        self.tray.notify(t("notify.screen_ocr_title"), t("notify.screen_ocr_reading"))
        self.main_window._progress_lbl.setText(t("notify.screen_ocr_reading"))

        worker = OcrExtractWorker(
            registry=self.registry,
            pil_image=pil_img,
            language=self.config.ocr_language,
            enhance_contrast=self.config.ocr_enhance_contrast,
            provider=self.config.ocr_provider,
            preprocess_mode=self.config.ocr_preprocess_mode,
            ollama_base_url=self.config.ollama_base_url,
            ollama_vision_model=self.config.ollama_vision_model,
        )
        worker.text_ready.connect(
            lambda txt, _p, img=pil_img: self._on_screen_ocr_done(txt, img)
        )
        worker.error_ready.connect(self._on_screen_ocr_error)

        def _cleanup_screen_worker(w: OcrExtractWorker = worker) -> None:
            if w in self._screen_ocr_workers:
                self._screen_ocr_workers.remove(w)
            w.deleteLater()

        worker.finished.connect(_cleanup_screen_worker)
        self._screen_ocr_workers.append(worker)
        worker.start()

    def _on_screen_ocr_done(self, text: str, pil_img) -> None:
        self._handle_clipboard_ocr_result(
            text, pil_image=pil_img, label=t("notify.screen_ocr_label")
        )

    def _on_screen_ocr_error(self, err: str) -> None:
        self.tray.notify(t("notify.screen_ocr_err_title"), err, error=True)
        self.main_window.set_clipboard_ocr_completed(False, err_msg=err)

    def _on_settings_changed(self) -> None:
        from altconvert.i18n import set_language
        from altconvert.ui.tray import set_windows_startup

        set_language(self.config.ui_language)
        self.watcher.set_hold_ms(self.config.alt_hold_ms)
        self.watcher.set_include_right_alt(self.config.include_right_alt)
        self.watcher.set_screen_ocr_hotkey(self.config.screen_ocr_hotkey)
        self.menu.set_theme(self.config.theme)
        self.tray.apply_language()
        self.tray.refresh_shortcuts()
        self._sync_registry_ocr_config()
        self.registry.refresh()
        set_windows_startup(self.config.start_with_windows)

    def _on_refresh_engines(self) -> None:
        self._sync_registry_ocr_config()
        self.registry.refresh()
        self.main_window.refresh_engine_cards()
        self.main_window._rebuild_target_buttons()
        ready = [
            e.display_name
            for e in self.registry.all_engines()
            if self.registry.is_available(e.id)
        ]
        self.tray.notify(
            t("notify.engines_scanned_title"),
            t("notify.engines_ready_list", engines=", ".join(ready)),
        )

    def _on_quit(self) -> None:
        if self._quitting:
            return
        from PySide6.QtWidgets import QApplication

        from altconvert.ui.downloader import cancel_active_installs

        self._quitting = True
        self.watcher.stop()
        self.watch_service.stop()
        self.ipc_server.close()
        if self._screen_overlay is not None:
            try:
                self._screen_overlay.close()
            except Exception:
                pass
            self._screen_overlay = None
        self.menu.hide_menu()
        cancel_active_installs(wait_ms=1500)
        for worker in list(self._workers):
            worker.request_cancel()
            worker.wait(3000)
        for url_worker in list(self._url_workers):
            url_worker.request_cancel()
            url_worker.wait(3000)
        for sw in list(self._screen_ocr_workers):
            if sw.isRunning():
                sw.request_cancel()
                sw.wait(1500)
        self.main_window.prepare_force_quit()
        self.main_window.close()
        self.tray.hide()
        QApplication.quit()


def _install_excepthook() -> None:
    from altconvert.crash_report import install_crash_hooks

    install_crash_hooks()


def main() -> int:
    _install_excepthook()
    if len(sys.argv) > 1 and sys.argv[1] in CLI_COMMANDS:
        from altconvert.cli import _attach_console, run_cli

        _attach_console()
        return run_cli(sys.argv[1:])

    from altconvert.detector import filter_existing_files

    raw_args = sys.argv[1:]
    start_minimized = "--minimized" in raw_args
    file_args = [a for a in raw_args if a != "--minimized"]
    initial_files = filter_existing_files(file_args) if file_args else []

    mutex = acquire_single_instance_mutex()
    if mutex is None:
        from PySide6.QtCore import QCoreApplication

        from altconvert.ipc import send_files_to_running_instance

        _ipc_app = QCoreApplication(sys.argv)
        if initial_files and send_files_to_running_instance(
            initial_files, retries=8, retry_delay_ms=150
        ):
            return 0
        if not send_files_to_running_instance(
            [], action="activate", retries=4, retry_delay_ms=120
        ):
            if not _bring_existing_window_to_front():
                from altconvert.config import AppConfig
                from altconvert.i18n import set_language

                set_language(AppConfig.load().ui_language)
                ctypes.windll.user32.MessageBoxW(
                    0,
                    t("notify.already_running"),
                    APP_NAME,
                    0x40,
                )
        del _ipc_app
        return 0

    from PySide6.QtWidgets import QApplication

    from altconvert.ui.theme import create_app_icon

    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setWindowIcon(create_app_icon())
    app.setQuitOnLastWindowClosed(False)

    try:
        controller = AltConvertApp(
            initial_files=initial_files, start_minimized=start_minimized
        )
        controller.start()
        return app.exec()
    finally:
        _close_win_handle(mutex)


if __name__ == "__main__":
    raise SystemExit(main())
