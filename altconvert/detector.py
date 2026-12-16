"""Windows File Explorer and Desktop selected-file detector via Shell COM."""

from __future__ import annotations

import ctypes
import os
from ctypes import wintypes
from pathlib import Path

EXPLORER_CLASSES = {"CabinetWClass", "ExploreWClass"}
DESKTOP_CLASSES = {"Progman", "WorkerW"}

SWC_DESKTOP = 8
SWFO_NEEDDISPATCH = 1
CLSID_SHELL_WINDOWS = "{9BA05972-F6A8-11CF-A442-00A0C90A8F39}"

FILE_ATTRIBUTE_RECALL_ON_OPEN = 0x00040000
FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS = 0x00400000
CLOUD_ONLY_MASK = FILE_ATTRIBUTE_RECALL_ON_OPEN | FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS
INVALID_FILE_ATTRIBUTES = 0xFFFFFFFF


def get_foreground_context() -> tuple[int, str]:
    """Return (hwnd, window_class_name) of the current foreground window."""
    try:
        import win32gui

        hwnd = win32gui.GetForegroundWindow()
        if not hwnd:
            return 0, ""
        cls_name = win32gui.GetClassName(hwnd)
        return hwnd, cls_name
    except Exception:
        return 0, ""


def is_explorer_or_desktop_foreground() -> bool:
    """Return True if the active window is Windows File Explorer or the Desktop."""
    _, cls_name = get_foreground_context()
    return cls_name in EXPLORER_CLASSES or cls_name in DESKTOP_CLASSES


def is_cloud_only_file(path: str) -> bool:
    """Return True for OneDrive/cloud placeholder files not locally hydrated."""
    try:
        fn = ctypes.windll.kernel32.GetFileAttributesW
        fn.argtypes = [wintypes.LPCWSTR]
        fn.restype = wintypes.DWORD
        attrs = int(fn(path))
        if attrs == INVALID_FILE_ATTRIBUTES:
            return False
        return bool(attrs & CLOUD_ONLY_MASK)
    except Exception:
        return False


def filter_existing_files(paths: list[str]) -> list[Path]:
    """Keep only locally available regular files (skipping dirs, .lnk, cloud-only)."""
    result: list[Path] = []
    seen: set[str] = set()
    for raw in paths:
        if not raw:
            continue
        norm = os.path.normpath(raw)
        key = os.path.normcase(norm)
        if key in seen or key.endswith(".lnk"):
            continue
        if os.path.isfile(norm) and not is_cloud_only_file(norm):
            seen.add(key)
            result.append(Path(norm))
    return result


def get_selected_explorer_files() -> list[Path]:
    """Return selected file paths if Explorer or Desktop is in the foreground."""
    hwnd, cls_name = get_foreground_context()
    if not hwnd:
        return []

    is_explorer = cls_name in EXPLORER_CLASSES
    is_desktop = cls_name in DESKTOP_CLASSES
    if not (is_explorer or is_desktop):
        return []

    try:
        import pythoncom
        import pywintypes
        import win32com.client
    except ImportError:
        return []

    need_uninit = False
    try:
        pythoncom.CoInitializeEx(pythoncom.COINIT_APARTMENTTHREADED)
        need_uninit = True
    except pywintypes.com_error:
        # Already initialized in another threading model (e.g. MTA) on this thread.
        need_uninit = False

    try:
        raw_paths: list[str] = []
        if is_desktop:
            shell_windows = win32com.client.Dispatch(CLSID_SHELL_WINDOWS)
            desktop_win = shell_windows.FindWindowSW(
                0, 0, SWC_DESKTOP, 0, SWFO_NEEDDISPATCH
            )
            if desktop_win is not None and getattr(desktop_win, "Document", None) is not None:
                items = desktop_win.Document.SelectedItems()
                raw_paths = [item.Path for item in items if getattr(item, "Path", None)]
        else:
            # Windows 11 tabbed Explorer: all tabs share the same top-level CabinetWClass HWND.
            # Find active ShellTabWindowClass child HWND and match IShellBrowser.GetWindow().
            active_tab_hwnd = 0
            try:
                user32 = ctypes.windll.user32
                find_win = user32.FindWindowExW
                find_win.argtypes = [
                    ctypes.c_void_p,
                    ctypes.c_void_p,
                    wintypes.LPCWSTR,
                    wintypes.LPCWSTR,
                ]
                find_win.restype = ctypes.c_void_p
                active_tab_hwnd = int(
                    find_win(ctypes.c_void_p(int(hwnd)), None, "ShellTabWindowClass", None) or 0
                )
            except Exception:
                active_tab_hwnd = 0

            shell = win32com.client.Dispatch("Shell.Application")
            fallback_paths: list[str] = []
            matched_active_tab = False
            for win in shell.Windows():
                try:
                    if int(win.HWND) != int(hwnd):
                        continue
                    doc = getattr(win, "Document", None)
                    if doc is None:
                        continue
                    items = doc.SelectedItems()
                    paths = [item.Path for item in items if getattr(item, "Path", None)]
                    if not fallback_paths:
                        fallback_paths = paths
                    if active_tab_hwnd:
                        try:
                            from win32com.shell import shell as win32shell

                            sp = win._oleobj_.QueryInterface(pythoncom.IID_IServiceProvider)
                            browser = sp.QueryService(
                                win32shell.SID_STopLevelBrowser,
                                win32shell.IID_IShellBrowser,
                            )
                            if int(browser.GetWindow()) == active_tab_hwnd:
                                raw_paths = paths
                                matched_active_tab = True
                                break
                        except Exception:
                            pass
                    else:
                        raw_paths = paths
                        matched_active_tab = True
                        break
                except Exception:
                    continue
            if not matched_active_tab:
                raw_paths = fallback_paths

        return filter_existing_files(raw_paths)
    except Exception:
        return []
    finally:
        if need_uninit:
            pythoncom.CoUninitialize()
