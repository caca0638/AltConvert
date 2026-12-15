"""Windows Explorer HKCU right-click context menu integration (no UAC required)."""

from __future__ import annotations

import os
import sys
import winreg
from pathlib import Path

SUBKEY = r"Software\Classes\*\shell\AltConvert"


def _resolve_command_target(exe_path: Path | None = None) -> tuple[str, str]:
    """Return (command_line, icon_path) for Explorer shell registration."""
    if exe_path is not None:
        exe = str(exe_path)
        return f'"{exe}" "%1"', f'"{exe}",0'

    if getattr(sys, "frozen", False):
        exe = str(Path(sys.executable))
        return f'"{exe}" "%1"', f'"{exe}",0'

    local_app = Path(os.environ.get("LOCALAPPDATA", "")) / "AltConvert" / "AltConvert.exe"
    if local_app.is_file():
        return f'"{local_app}" "%1"', f'"{local_app}",0'

    main_py = Path(__file__).resolve().parents[1] / "main.py"
    return f'"{sys.executable}" "{main_py}" "%1"', f'"{sys.executable}",0'


def install_context_menu(exe_path: Path | None = None) -> tuple[bool, str]:
    """Register 'AltConvert ile Dönüştür' in HKCU Explorer file context menu."""
    cmd_str, icon_str = _resolve_command_target(exe_path)
    try:
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, SUBKEY) as key:
            winreg.SetValueEx(key, "", 0, winreg.REG_SZ, "AltConvert ile Dönüştür")
            winreg.SetValueEx(key, "MUIVerb", 0, winreg.REG_SZ, "AltConvert ile Dönüştür")
            winreg.SetValueEx(key, "Icon", 0, winreg.REG_SZ, icon_str)
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, SUBKEY + r"\command") as cmd_key:
            winreg.SetValueEx(cmd_key, "", 0, winreg.REG_SZ, cmd_str)
        return True, "Sağ tık menüsü başarıyla eklendi."
    except OSError as exc:
        return False, f"Sağ tık menüsü eklenemedi: {exc}"


def uninstall_context_menu() -> tuple[bool, str]:
    """Remove AltConvert entry from HKCU Explorer file context menu."""
    try:
        try:
            winreg.DeleteKey(winreg.HKEY_CURRENT_USER, SUBKEY + r"\command")
        except FileNotFoundError:
            pass
        try:
            winreg.DeleteKey(winreg.HKEY_CURRENT_USER, SUBKEY)
        except FileNotFoundError:
            pass
        return True, "Sağ tık menüsü başarıyla kaldırıldı."
    except OSError as exc:
        return False, f"Sağ tık menüsü kaldırılamadı: {exc}"


def is_context_menu_installed() -> bool:
    """Return True if AltConvert HKCU Explorer context menu entry exists."""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, SUBKEY):
            return True
    except OSError:
        return False
