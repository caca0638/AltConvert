"""Application visual themes (Dark & Light) and shared app icon generator."""

from __future__ import annotations

import ctypes
from dataclasses import dataclass

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (
    QColor,
    QIcon,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPalette,
    QPen,
    QPixmap,
)


@dataclass(frozen=True)
class ThemePalette:
    name: str
    window_bg: str
    sidebar_bg: str
    card_bg: str
    card_alt_bg: str
    border: str
    text: str
    text_muted: str
    accent: str
    accent_hover: str
    accent_soft: str
    success: str
    warning: str
    danger: str
    input_bg: str


DARK_PALETTE = ThemePalette(
    name="dark",
    window_bg="#0B1120",
    sidebar_bg="#0F172A",
    card_bg="#1E293B",
    card_alt_bg="#162033",
    border="#334155",
    text="#F1F5F9",
    text_muted="#94A3B8",
    accent="#0EA5E9",
    accent_hover="#38BDF8",
    accent_soft="rgba(14, 165, 233, 0.16)",
    success="#22C55E",
    warning="#F59E0B",
    danger="#EF4444",
    input_bg="#0F172A",
)

LIGHT_PALETTE = ThemePalette(
    name="light",
    window_bg="#F1F5F9",
    sidebar_bg="#FFFFFF",
    card_bg="#FFFFFF",
    card_alt_bg="#F8FAFC",
    border="#CBD5E1",
    text="#0F172A",
    text_muted="#64748B",
    accent="#0284C7",
    accent_hover="#0EA5E9",
    accent_soft="rgba(2, 132, 199, 0.12)",
    success="#16A34A",
    warning="#D97706",
    danger="#DC2626",
    input_bg="#F8FAFC",
)


def get_palette(theme: str) -> ThemePalette:
    return LIGHT_PALETTE if str(theme).lower() == "light" else DARK_PALETTE


_FORMAT_CATEGORY_COLORS: dict[str, str] = {
    # Documents & E-Books (Warm Orange/Red)
    "pdf": "#EF4444",
    "docx": "#3B82F6",
    "doc": "#3B82F6",
    "odt": "#F97316",
    "rtf": "#F97316",
    "pptx": "#F97316",
    "ppt": "#F97316",
    "odp": "#F97316",
    "epub": "#F59E0B",
    "md": "#F59E0B",
    "html": "#F97316",
    "htm": "#F97316",
    # Images (Cyan/Sky)
    "png": "#0EA5E9",
    "jpg": "#0EA5E9",
    "jpeg": "#0EA5E9",
    "jfif": "#0EA5E9",
    "webp": "#06B6D4",
    "ico": "#06B6D4",
    "bmp": "#0EA5E9",
    "tiff": "#0EA5E9",
    "svg": "#06B6D4",
    "avif": "#06B6D4",
    "heic": "#06B6D4",
    "heif": "#06B6D4",
    "opt": "#06B6D4",
    # Audio & Video (Purple/Violet)
    "mp3": "#A855F7",
    "wav": "#A855F7",
    "flac": "#A855F7",
    "aac": "#A855F7",
    "ogg": "#A855F7",
    "m4a": "#A855F7",
    "opus": "#A855F7",
    "wma": "#A855F7",
    "mp4": "#8B5CF6",
    "mkv": "#8B5CF6",
    "avi": "#8B5CF6",
    "mov": "#8B5CF6",
    "webm": "#8B5CF6",
    "gif": "#EC4899",
    # Text / OCR / Spreadsheets (Emerald/Amber)
    "txt": "#22C55E",
    "xlsx": "#10B981",
    "xls": "#10B981",
    "ods": "#10B981",
    "csv": "#10B981",
    "json": "#EAB308",
}


def get_format_accent(ext: str, action: str = "convert") -> str:
    """Return a consistent category accent hex color for format badges and radial slices."""
    if action in ("extract_text_clipboard", "searchable_pdf"):
        return "#22C55E"
    if action == "merge_pdf":
        return "#EF4444"
    if action in ("compress_pdf", "compress_image", "compress_video"):
        return "#F59E0B"
    if action == "extract_audio_mp3":
        return "#A855F7"
    clean = (ext or "").lower().lstrip(".")
    return _FORMAT_CATEGORY_COLORS.get(clean, "#0EA5E9")


def apply_windows_titlebar_theme(hwnd: int, theme: str) -> bool:
    """Sync native Windows 10/11 window title bar with AltConvert dark/light theme."""
    if not hwnd:
        return False
    use_dark = ctypes.c_int(0 if str(theme).lower() == "light" else 1)
    try:
        dwmapi = ctypes.windll.dwmapi
        for attr in (20, 19):  # DWMWA_USE_IMMERSIVE_DARK_MODE (Win11 / Win10 1903+)
            res = dwmapi.DwmSetWindowAttribute(
                ctypes.c_void_p(hwnd),
                ctypes.c_uint(attr),
                ctypes.byref(use_dark),
                ctypes.sizeof(use_dark),
            )
            if res == 0:
                return True
    except Exception:
        pass
    return False


def create_nav_icon(name: str, color: str, size: int = 18) -> QIcon:
    """Render clean antialiased single-stroke vector icons for sidebar and inline actions."""
    pm = QPixmap(size, size)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    pen = QPen(QColor(color), 1.7, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.BrushStyle.NoBrush)

    s = float(size)
    if name == "convert":
        # Two curved swap arrows
        p.drawArc(QRectF(s * 0.16, s * 0.16, s * 0.68, s * 0.68), 35 * 16, 130 * 16)
        p.drawArc(QRectF(s * 0.16, s * 0.16, s * 0.68, s * 0.68), 215 * 16, 130 * 16)
        p.drawLine(QPointF(s * 0.72, s * 0.14), QPointF(s * 0.78, s * 0.30))
        p.drawLine(QPointF(s * 0.61, s * 0.28), QPointF(s * 0.78, s * 0.30))
        p.drawLine(QPointF(s * 0.28, s * 0.86), QPointF(s * 0.22, s * 0.70))
        p.drawLine(QPointF(s * 0.39, s * 0.72), QPointF(s * 0.22, s * 0.70))
    elif name == "ocr":
        # Viewfinder brackets + text lines
        m, k = s * 0.14, s * 0.22
        for x, y, dx, dy in (
            (m, m, k, k),
            (s - m, m, -k, k),
            (m, s - m, k, -k),
            (s - m, s - m, -k, -k),
        ):
            p.drawLine(QPointF(x, y), QPointF(x + dx, y))
            p.drawLine(QPointF(x, y), QPointF(x, y + dy))
        p.drawLine(QPointF(s * 0.32, s * 0.42), QPointF(s * 0.68, s * 0.42))
        p.drawLine(QPointF(s * 0.32, s * 0.58), QPointF(s * 0.58, s * 0.58))
    elif name == "history":
        # Clock circle + hands
        p.drawEllipse(QRectF(s * 0.15, s * 0.15, s * 0.70, s * 0.70))
        p.drawLine(QPointF(s * 0.50, s * 0.30), QPointF(s * 0.50, s * 0.52))
        p.drawLine(QPointF(s * 0.50, s * 0.52), QPointF(s * 0.66, s * 0.62))
    elif name == "settings":
        # Sliders (3 horizontal tracks with knobs)
        for y, knob_x in ((0.28, 0.38), (0.50, 0.65), (0.72, 0.44)):
            p.drawLine(QPointF(s * 0.14, s * y), QPointF(s * 0.86, s * y))
            p.setBrush(QColor(color))
            p.drawEllipse(QPointF(s * knob_x, s * y), s * 0.08, s * 0.08)
            p.setBrush(Qt.BrushStyle.NoBrush)
    elif name == "engines":
        # Stacked cube / layers
        path = QPainterPath()
        path.moveTo(s * 0.50, s * 0.14)
        path.lineTo(s * 0.84, s * 0.32)
        path.lineTo(s * 0.50, s * 0.50)
        path.lineTo(s * 0.16, s * 0.32)
        path.closeSubpath()
        p.drawPath(path)
        p.drawLine(QPointF(s * 0.16, s * 0.52), QPointF(s * 0.50, s * 0.70))
        p.drawLine(QPointF(s * 0.50, s * 0.70), QPointF(s * 0.84, s * 0.52))
        p.drawLine(QPointF(s * 0.16, s * 0.70), QPointF(s * 0.50, s * 0.86))
        p.drawLine(QPointF(s * 0.50, s * 0.86), QPointF(s * 0.84, s * 0.70))
    elif name == "tools":
        # Toolbox / 4-quadrant utility grid icon
        p.drawRoundedRect(QRectF(s * 0.16, s * 0.16, s * 0.28, s * 0.28), 2.0, 2.0)
        p.drawRoundedRect(QRectF(s * 0.56, s * 0.16, s * 0.28, s * 0.28), 2.0, 2.0)
        p.drawRoundedRect(QRectF(s * 0.16, s * 0.56, s * 0.28, s * 0.28), 2.0, 2.0)
        p.drawRoundedRect(QRectF(s * 0.56, s * 0.56, s * 0.28, s * 0.28), 2.0, 2.0)
    elif name == "folder":
        path = QPainterPath()
        path.moveTo(s * 0.14, s * 0.28)
        path.lineTo(s * 0.42, s * 0.28)
        path.lineTo(s * 0.50, s * 0.38)
        path.lineTo(s * 0.86, s * 0.38)
        path.lineTo(s * 0.86, s * 0.78)
        path.lineTo(s * 0.14, s * 0.78)
        path.closeSubpath()
        p.drawPath(path)
    elif name == "close":
        p.drawLine(QPointF(s * 0.26, s * 0.26), QPointF(s * 0.74, s * 0.74))
        p.drawLine(QPointF(s * 0.74, s * 0.26), QPointF(s * 0.26, s * 0.74))
    else:
        p.drawEllipse(QRectF(s * 0.22, s * 0.22, s * 0.56, s * 0.56))

    p.end()
    return QIcon(pm)


def build_app_palette(theme: str) -> QPalette:
    """Build a QPalette so native widgets (checkboxes, dialogs, scrollareas) stay themed."""
    p = get_palette(theme)
    pal = QPalette()
    pal.setColor(QPalette.ColorRole.Window, QColor(p.window_bg))
    pal.setColor(QPalette.ColorRole.WindowText, QColor(p.text))
    pal.setColor(QPalette.ColorRole.Base, QColor(p.input_bg))
    pal.setColor(QPalette.ColorRole.AlternateBase, QColor(p.card_alt_bg))
    pal.setColor(QPalette.ColorRole.ToolTipBase, QColor(p.card_bg))
    pal.setColor(QPalette.ColorRole.ToolTipText, QColor(p.text))
    pal.setColor(QPalette.ColorRole.Text, QColor(p.text))
    pal.setColor(QPalette.ColorRole.PlaceholderText, QColor(p.text_muted))
    pal.setColor(QPalette.ColorRole.Button, QColor(p.card_alt_bg))
    pal.setColor(QPalette.ColorRole.ButtonText, QColor(p.text))
    pal.setColor(QPalette.ColorRole.Mid, QColor("#94A3B8" if p.name == "light" else p.border))
    pal.setColor(QPalette.ColorRole.Dark, QColor("#64748B" if p.name == "light" else p.border))
    pal.setColor(QPalette.ColorRole.Highlight, QColor(p.accent))
    pal.setColor(QPalette.ColorRole.HighlightedText, QColor("#FFFFFF"))
    pal.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Text, QColor(p.text_muted))
    pal.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.ButtonText, QColor(p.text_muted))
    pal.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.WindowText, QColor(p.text_muted))
    return pal


def build_app_stylesheet(theme: str) -> str:
    p = get_palette(theme)
    progress_chunk = "#38BDF8" if p.name == "light" else p.accent
    return f"""
    QMainWindow, QWidget#RootContainer, QDialog, QMessageBox, QProgressDialog {{
        background-color: {p.window_bg};
        color: {p.text};
        font-family: "Segoe UI", sans-serif;
        font-size: 13px;
    }}
    QStackedWidget {{
        background-color: {p.window_bg};
    }}
    QWidget#Sidebar {{
        background-color: {p.sidebar_bg};
        border-right: 1px solid {p.border};
    }}
    QLabel {{
        color: {p.text};
    }}
    QLabel[muted="true"] {{
        color: {p.text_muted};
    }}
    QFrame[card="true"] {{
        background-color: {p.card_bg};
        border: 1px solid {p.border};
        border-radius: 12px;
    }}
    QPushButton#NavButton {{
        text-align: left;
        padding: 10px 14px;
        border-radius: 8px;
        border: none;
        background-color: transparent;
        color: {p.text_muted};
        font-weight: 600;
    }}
    QPushButton#NavButton:hover {{
        background-color: {p.accent_soft};
        color: {p.text};
    }}
    QPushButton#NavButton[active="true"] {{
        background-color: {p.accent};
        color: #FFFFFF;
    }}
    QPushButton {{
        background-color: {p.card_alt_bg};
        color: {p.text};
        border: 1px solid {p.border};
        border-radius: 8px;
        padding: 7px 14px;
        font-weight: 600;
    }}
    QPushButton:hover {{
        border-color: {p.accent};
    }}
    QPushButton[primary="true"] {{
        background-color: {p.accent};
        color: #FFFFFF;
        border: none;
    }}
    QPushButton[primary="true"]:hover {{
        background-color: {p.accent_hover};
    }}
    QPushButton[danger="true"] {{
        background-color: {p.danger};
        color: #FFFFFF;
        border: none;
    }}
    QPushButton:disabled {{
        background-color: {p.card_bg};
        color: {p.text_muted};
        border: 1px solid {p.border};
    }}
    QLineEdit, QSpinBox, QComboBox, QListWidget, QPlainTextEdit, QTextBrowser, QTableWidget {{
        background-color: {p.input_bg};
        color: {p.text};
        border: 1px solid {p.border};
        border-radius: 8px;
        padding: 6px 10px;
    }}
    QComboBox QAbstractItemView {{
        background-color: {p.card_bg};
        color: {p.text};
        border: 1px solid {p.border};
        selection-background-color: {p.accent_soft};
        selection-color: {p.text};
    }}
    QTableWidget {{
        gridline-color: {p.border};
        selection-background-color: {p.accent_soft};
        selection-color: {p.text};
        padding: 2px;
    }}
    QHeaderView::section {{
        background-color: {p.card_alt_bg};
        color: {p.text_muted};
        border: none;
        border-bottom: 1px solid {p.border};
        padding: 6px 8px;
        font-weight: 600;
    }}
    QListWidget::item {{
        padding: 6px 8px;
        border-radius: 6px;
    }}
    QListWidget::item:selected {{
        background-color: {p.accent_soft};
        color: {p.text};
    }}
    QScrollArea {{
        border: none;
        background-color: {p.window_bg};
    }}
    QScrollArea > QWidget > QWidget {{
        background-color: {p.window_bg};
    }}
    QSplitter::handle {{
        background-color: {p.border};
        width: 2px;
        height: 2px;
    }}
    QSplitter::handle:hover {{
        background-color: {p.accent};
    }}
    QProgressBar {{
        background-color: {p.input_bg};
        border: 1px solid {p.border};
        border-radius: 6px;
        text-align: center;
        color: {p.text};
        font-weight: 600;
        min-height: 18px;
    }}
    QProgressBar::chunk {{
        background-color: {progress_chunk};
        border-radius: 5px;
    }}
    QCheckBox {{
        color: {p.text};
        spacing: 8px;
    }}
    QLineEdit:focus, QPlainTextEdit:focus, QComboBox:focus, QSpinBox:focus {{
        border-color: {p.accent};
    }}
    QToolTip {{
        background-color: {p.card_bg};
        color: {p.text};
        border: 1px solid {p.border};
        border-radius: 6px;
        padding: 4px 8px;
    }}
    QTabWidget::pane {{
        border: 1px solid {p.border};
        border-radius: 10px;
        background: {p.window_bg};
        top: -1px;
    }}
    QTabBar::tab {{
        background: {p.card_bg};
        color: {p.text_muted};
        border: 1px solid {p.border};
        border-bottom: none;
        border-top-left-radius: 8px;
        border-top-right-radius: 8px;
        padding: 7px 14px;
        margin-right: 4px;
        font-weight: 600;
    }}
    QTabBar::tab:selected {{
        background: {p.accent};
        color: #FFFFFF;
        border-color: {p.accent};
    }}
    QTabBar::tab:hover:!selected {{
        background: {p.input_bg};
        color: {p.text};
    }}
    QScrollBar:vertical {{
        background: transparent;
        width: 8px;
        margin: 2px 0;
    }}
    QScrollBar::handle:vertical {{
        background: {p.border};
        border-radius: 4px;
        min-height: 24px;
    }}
    QScrollBar::handle:vertical:hover {{
        background: {p.text_muted};
    }}
    QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical,
    QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{
        background: transparent;
        height: 0px;
    }}
    QScrollBar:horizontal {{
        background: transparent;
        height: 8px;
        margin: 0 2px;
    }}
    QScrollBar::handle:horizontal {{
        background: {p.border};
        border-radius: 4px;
        min-width: 24px;
    }}
    QScrollBar::handle:horizontal:hover {{
        background: {p.text_muted};
    }}
    QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal,
    QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {{
        background: transparent;
        width: 0px;
    }}
    """


def create_app_pixmap(size: int = 128) -> QPixmap:
    """Render a crisp vector-like radial ring app icon."""
    pm = QPixmap(size, size)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

    grad = QLinearGradient(0, 0, size, size)
    grad.setColorAt(0.0, QColor(56, 189, 248))
    grad.setColorAt(1.0, QColor(2, 132, 199))

    margin = size * 0.06
    p.setBrush(grad)
    p.setPen(Qt.PenStyle.NoPen)
    p.drawRoundedRect(
        int(margin),
        int(margin),
        int(size - 2 * margin),
        int(size - 2 * margin),
        size * 0.24,
        size * 0.24,
    )

    ring_margin = size * 0.22
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.setPen(QPen(QColor(255, 255, 255, 240), max(2.0, size * 0.11)))
    p.drawEllipse(
        int(ring_margin),
        int(ring_margin),
        int(size - 2 * ring_margin),
        int(size - 2 * ring_margin),
    )

    hub_r = size * 0.12
    p.setBrush(QColor(15, 23, 42))
    p.setPen(Qt.PenStyle.NoPen)
    p.drawEllipse(
        int(size / 2 - hub_r),
        int(size / 2 - hub_r),
        int(hub_r * 2),
        int(hub_r * 2),
    )
    p.end()
    return pm


def create_app_icon() -> QIcon:
    icon = QIcon()
    for sz in (16, 24, 32, 48, 64, 128, 256):
        icon.addPixmap(create_app_pixmap(sz))
    return icon
