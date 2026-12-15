"""Tests for the RadialMenu widget (Step 1)."""

import os

import pytest
from PySide6.QtCore import QPoint, QPointF
from PySide6.QtWidgets import QApplication

from altconvert.ui.radial_menu import RadialMenu, RadialSlice


@pytest.fixture(scope="session")
def qapp():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])
    return app


def test_radial_menu_slice_hit_testing(qapp):
    menu = RadialMenu()
    slices = [
        RadialSlice(ext="pdf", enabled=True, engine_name="Word"),
        RadialSlice(ext="odt", enabled=True, engine_name="LibreOffice"),
        RadialSlice(ext="txt", enabled=True, engine_name="Python"),
        RadialSlice(ext="html", enabled=False, missing_engine="libreoffice"),
    ]
    menu.show_at(QPoint(500, 500), slices, center_label=".DOCX")

    cx = menu.width() / 2.0
    cy = menu.height() / 2.0

    # Center dead-zone returns None
    assert menu.slice_index_at_local(QPointF(cx, cy)) is None
    assert menu.slice_index_at_local(QPointF(cx + 10, cy - 10)) is None

    # Far outside returns None
    assert menu.slice_index_at_local(QPointF(cx + 300, cy)) is None

    # 4 slices: 0=top-right, 1=bottom-right, 2=bottom-left, 3=top-left
    mid_r = (menu.INNER_RADIUS + menu.OUTER_RADIUS) / 2.0
    assert menu.slice_index_at_local(QPointF(cx + mid_r * 0.7, cy - mid_r * 0.7)) == 0
    assert menu.slice_index_at_local(QPointF(cx + mid_r * 0.7, cy + mid_r * 0.7)) == 1
    assert menu.slice_index_at_local(QPointF(cx - mid_r * 0.7, cy + mid_r * 0.7)) == 2
    assert menu.slice_index_at_local(QPointF(cx - mid_r * 0.7, cy - mid_r * 0.7)) == 3

    menu.hide_menu()


def test_radial_menu_render_and_select(qapp):
    menu = RadialMenu()
    slices = [
        RadialSlice(ext="png", enabled=True, engine_name="Pillow"),
        RadialSlice(ext="webp", enabled=True, engine_name="Pillow"),
    ]
    menu.show_at(QPoint(300, 300), slices, center_label=".JPG")
    menu._anim_progress = 1.0
    menu.repaint()

    # Without hovering a slice, select_current cancels
    assert menu.select_current() is None
    assert not menu.isVisible()


def test_radial_menu_clamps_to_screen_bounds(qapp):
    menu = RadialMenu()
    slices = [RadialSlice(ext="pdf", enabled=True, engine_name="Word")]
    menu.show_at(QPoint(0, 0), slices, center_label=".DOCX")
    assert menu.x() >= 0
    assert menu.y() >= 0
    menu.hide_menu()
