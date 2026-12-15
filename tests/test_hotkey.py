"""Tests for AltHoldStateMachine (Step 2)."""

import time

from altconvert.hotkey import VK_LMENU, VK_RMENU, AltHoldStateMachine


def test_alt_hold_activates_and_releases():
    events: list[str] = []
    sm = AltHoldStateMachine(
        hold_ms=50,
        on_activate=lambda: events.append("activate") or True,
        on_release=lambda: events.append("release"),
        on_cancel=lambda: events.append("cancel"),
    )
    try:
        sm.handle_key_event(VK_LMENU, is_keydown=True)
        time.sleep(0.12)
        assert sm.menu_active is True
        assert events == ["activate"]

        sm.handle_key_event(VK_LMENU, is_keydown=False)
        assert sm.menu_active is False
        assert events == ["activate", "release"]
    finally:
        sm.stop()


def test_alt_tab_cancels_hold_before_activation():
    events: list[str] = []
    sm = AltHoldStateMachine(
        hold_ms=80,
        on_activate=lambda: events.append("activate") or True,
        on_release=lambda: events.append("release"),
        on_cancel=lambda: events.append("cancel"),
    )
    try:
        sm.handle_key_event(VK_LMENU, is_keydown=True)
        # Simulate pressing Tab (0x09) before 80ms elapses
        sm.handle_key_event(0x09, is_keydown=True)
        time.sleep(0.12)
        assert sm.menu_active is False
        assert events == []
    finally:
        sm.stop()


def test_short_alt_tap_does_not_activate():
    events: list[str] = []
    sm = AltHoldStateMachine(
        hold_ms=100,
        on_activate=lambda: events.append("activate") or True,
        on_release=lambda: events.append("release"),
    )
    try:
        sm.handle_key_event(VK_LMENU, is_keydown=True)
        time.sleep(0.02)
        sm.handle_key_event(VK_LMENU, is_keydown=False)
        time.sleep(0.12)
        assert events == []
    finally:
        sm.stop()


def test_right_alt_ignored_by_default_and_enabled_when_configured():
    events: list[str] = []
    sm = AltHoldStateMachine(
        hold_ms=40,
        include_right_alt=False,
        on_activate=lambda: events.append("activate") or True,
    )
    try:
        sm.handle_key_event(VK_RMENU, is_keydown=True)
        time.sleep(0.08)
        assert events == []
        sm.handle_key_event(VK_RMENU, is_keydown=False)

        sm.include_right_alt = True
        sm.handle_key_event(VK_RMENU, is_keydown=True)
        time.sleep(0.08)
        assert events == ["activate"]
    finally:
        sm.stop()


def test_should_activate_false_skips_menu_active():
    events: list[str] = []
    sm = AltHoldStateMachine(
        hold_ms=40,
        should_activate=lambda: False,
        on_activate=lambda: events.append("activate") or True,
    )
    try:
        sm.handle_key_event(VK_LMENU, is_keydown=True)
        time.sleep(0.08)
        assert sm.menu_active is False
        assert events == []
    finally:
        sm.stop()
