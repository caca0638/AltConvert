"""Global Alt hold detector using pynput and Win32 event filtering."""

from __future__ import annotations

import ctypes
import threading
import time
from collections.abc import Callable

from PySide6.QtCore import QObject, Signal

try:
    from pynput import keyboard
except ImportError:  # pragma: no cover
    keyboard = None

WM_KEYDOWN = 0x0100
WM_KEYUP = 0x0101
WM_SYSKEYDOWN = 0x0104
WM_SYSKEYUP = 0x0105

VK_SHIFT = 0x10
VK_CONTROL = 0x11
VK_LCONTROL = 0xA2
VK_RCONTROL = 0xA3
VK_MENU = 0x12
VK_LMENU = 0xA4
VK_RMENU = 0xA5
VK_O = 0x4F
VK_T = 0x54
LEFT_ALT_VKS = {VK_MENU, VK_LMENU}
ALL_ALT_VKS = {VK_MENU, VK_LMENU, VK_RMENU}

_HOTKEY_SPECS: dict[str, tuple[int, bool, bool, bool]] = {
    "Alt+Shift+T": (VK_T, False, True, True),
    "Ctrl+Shift+T": (VK_T, True, True, False),
    "Ctrl+Alt+O": (VK_O, True, False, True),
}

# Unassigned virtual key used to cancel Windows menu-bar activation on Alt release
# without leaving the Alt modifier stuck.
VK_UNASSIGNED = 0xE8
KEYEVENTF_KEYUP = 0x0002


def _tap_unassigned_vk() -> None:
    """Tap an unassigned virtual key so Explorer ignores the Alt-only menu trigger."""
    try:
        user32 = ctypes.windll.user32
        user32.keybd_event(VK_UNASSIGNED, 0, 0, 0)
        user32.keybd_event(VK_UNASSIGNED, 0, KEYEVENTF_KEYUP, 0)
    except Exception:
        pass


class AltHoldStateMachine:
    """Pure state machine for Alt long-press detection without shortcut interference."""

    def __init__(
        self,
        hold_ms: int = 300,
        include_right_alt: bool = False,
        should_activate: Callable[[], bool] | None = None,
        on_activate: Callable[[], bool | None] | None = None,
        on_release: Callable[[], None] | None = None,
        on_cancel: Callable[[], None] | None = None,
    ) -> None:
        self.hold_ms = hold_ms
        self.include_right_alt = include_right_alt
        self._should_activate = should_activate
        self._on_activate = on_activate
        self._on_release = on_release
        self._on_cancel = on_cancel

        self._lock = threading.Lock()
        self._alt_down = False
        self._other_key_pressed = False
        self._menu_active = False
        self._timer: threading.Timer | None = None
        self._press_id = 0

    @property
    def menu_active(self) -> bool:
        with self._lock:
            return self._menu_active

    def handle_key_event(self, vk_code: int, is_keydown: bool) -> bool:
        """Process a key event. Returns True if the event should be suppressed."""
        if vk_code == VK_UNASSIGNED:
            return False

        active_alt_vks = ALL_ALT_VKS if self.include_right_alt else LEFT_ALT_VKS
        if vk_code in active_alt_vks:
            if is_keydown:
                return self._on_alt_down()
            self._on_alt_up()
            return False

        # Any other key cancels pending Alt-hold so Alt+Tab / Alt+F4 / AltGr work normally.
        if is_keydown:
            self._on_other_key_down()
        return False

    def _is_alt_physically_down(self) -> bool:
        """Verify with Win32 whether Alt is actually held (recovers missed UAC/Lock keyup)."""
        try:
            user32 = ctypes.windll.user32
            if self.include_right_alt:
                return bool(
                    (user32.GetAsyncKeyState(VK_LMENU) & 0x8000)
                    or (user32.GetAsyncKeyState(VK_RMENU) & 0x8000)
                )
            return bool(user32.GetAsyncKeyState(VK_LMENU) & 0x8000)
        except Exception:
            return True

    def _on_alt_down(self) -> bool:
        with self._lock:
            if self._alt_down:
                # Recover if previous keyup was lost on UAC/Lock Screen.
                if not self._menu_active and not self._is_alt_physically_down():
                    self._alt_down = False
                else:
                    # Suppress OS key-repeat while menu is active.
                    return self._menu_active
            self._alt_down = True
            self._other_key_pressed = False
            self._menu_active = False
            self._press_id += 1
            current_id = self._press_id
            self._cancel_timer_locked()
            self._timer = threading.Timer(
                self.hold_ms / 1000.0,
                self._on_hold_timeout,
                args=(current_id,),
            )
            self._timer.daemon = True
            self._timer.start()
            return False

    def _on_other_key_down(self) -> None:
        should_cancel = False
        with self._lock:
            if self._alt_down:
                self._other_key_pressed = True
                self._cancel_timer_locked()
                if self._menu_active:
                    self._menu_active = False
                    should_cancel = True
        if should_cancel and self._on_cancel:
            self._on_cancel()

    def _on_alt_up(self) -> None:
        was_active = False
        with self._lock:
            self._alt_down = False
            self._cancel_timer_locked()
            if self._menu_active:
                self._menu_active = False
                was_active = True
        if was_active and self._on_release:
            self._on_release()

    def _on_hold_timeout(self, press_id: int) -> None:
        with self._lock:
            if (
                not self._alt_down
                or self._other_key_pressed
                or press_id != self._press_id
            ):
                return

        if self._should_activate is not None and not self._should_activate():
            return

        with self._lock:
            if (
                not self._alt_down
                or self._other_key_pressed
                or press_id != self._press_id
            ):
                return
            self._menu_active = True

        activated = True
        if self._on_activate:
            res = self._on_activate()
            if res is False:
                activated = False
                with self._lock:
                    if press_id == self._press_id:
                        self._menu_active = False
        if activated:
            _tap_unassigned_vk()

    def _cancel_timer_locked(self) -> None:
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None

    def cancel_menu_active(self) -> None:
        """Reset menu_active when UI decides not to open the radial menu."""
        with self._lock:
            self._menu_active = False

    def stop(self) -> None:
        with self._lock:
            self._alt_down = False
            self._menu_active = False
            self._cancel_timer_locked()


class GlobalAltWatcher(QObject):
    """Qt wrapper around pynput global keyboard listener for Alt long-press."""

    alt_held = Signal()
    alt_released = Signal()
    alt_cancelled = Signal()
    screen_ocr_requested = Signal()

    def __init__(
        self,
        hold_ms: int = 300,
        include_right_alt: bool = False,
        should_activate: Callable[[], bool] | None = None,
        screen_ocr_hotkey: str = "Alt+Shift+T",
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._listener = None
        self._screen_ocr_hotkey = screen_ocr_hotkey
        self._last_screen_trigger = 0.0
        self._state = AltHoldStateMachine(
            hold_ms=hold_ms,
            include_right_alt=include_right_alt,
            should_activate=should_activate,
            on_activate=self._handle_activate,
            on_release=self.alt_released.emit,
            on_cancel=self.alt_cancelled.emit,
        )

    def cancel_menu_active(self) -> None:
        self._state.cancel_menu_active()

    def set_hold_ms(self, hold_ms: int) -> None:
        self._state.hold_ms = max(150, min(1500, int(hold_ms)))

    def set_include_right_alt(self, enabled: bool) -> None:
        self._state.include_right_alt = bool(enabled)

    def set_screen_ocr_hotkey(self, hotkey: str) -> None:
        self._screen_ocr_hotkey = hotkey if hotkey in _HOTKEY_SPECS else "none"

    def _matches_screen_ocr_hotkey(self, vk: int) -> bool:
        spec = _HOTKEY_SPECS.get(self._screen_ocr_hotkey)
        if spec is None or vk != spec[0]:
            return False
        want_ctrl, want_shift, want_alt = spec[1], spec[2], spec[3]
        try:
            user32 = ctypes.windll.user32
            ctrl_down = bool(user32.GetAsyncKeyState(VK_CONTROL) & 0x8000)
            shift_down = bool(user32.GetAsyncKeyState(VK_SHIFT) & 0x8000)
            alt_down = bool(user32.GetAsyncKeyState(VK_MENU) & 0x8000)
            lmenu_down = bool(user32.GetAsyncKeyState(VK_LMENU) & 0x8000)
            rmenu_down = bool(user32.GetAsyncKeyState(VK_RMENU) & 0x8000)
            rctrl_down = bool(user32.GetAsyncKeyState(VK_RCONTROL) & 0x8000)
        except Exception:
            return False
        # On Turkish/European keyboards AltGr synthesizes LCtrl+RAlt; don't mistake AltGr+O
        # for Ctrl+Alt+O unless Left Alt or Right Ctrl is also genuinely pressed.
        if want_ctrl and want_alt and rmenu_down and not lmenu_down and not rctrl_down:
            return False
        if ctrl_down != want_ctrl or shift_down != want_shift or alt_down != want_alt:
            return False
        now = time.monotonic()
        if now - self._last_screen_trigger < 0.35:
            return False
        self._last_screen_trigger = now
        return True

    def _handle_activate(self) -> bool:
        self.alt_held.emit()
        return True

    def _win32_event_filter(self, msg: int, data) -> bool:
        is_keydown = msg in (WM_KEYDOWN, WM_SYSKEYDOWN)
        is_keyup = msg in (WM_KEYUP, WM_SYSKEYUP)
        if not (is_keydown or is_keyup):
            return True

        vk = getattr(data, "vkCode", 0)
        if is_keydown and self._matches_screen_ocr_hotkey(vk):
            self._state._on_other_key_down()
            self.screen_ocr_requested.emit()
            if self._listener is not None:
                self._listener.suppress_event()
            return False

        suppress = self._state.handle_key_event(vk, is_keydown=is_keydown)
        if suppress and self._listener is not None:
            self._listener.suppress_event()
            return False
        return True

    def start(self) -> None:
        if keyboard is None or self._listener is not None:
            return
        listener = keyboard.Listener(
            win32_event_filter=self._win32_event_filter,
        )
        listener.daemon = True
        listener.start()
        self._listener = listener

    def stop(self) -> None:
        self._state.stop()
        if self._listener is not None:
            self._listener.stop()
            self._listener = None
