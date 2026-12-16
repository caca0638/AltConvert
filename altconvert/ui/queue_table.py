"""Batch conversion queue table widget with per-row target selection and status."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QHBoxLayout,
    QHeaderView,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QWidget,
)

from altconvert.i18n import t
from altconvert.registry import CONVERSION_RULES
from altconvert.ui.theme import get_palette


def _infer_status_key(status: str) -> str | None:
    low = (
        (status or "")
        .strip()
        .replace("İ", "i")
        .lower()
        .replace("ı", "i")
        .replace("\u0307", "")
    )
    if low in ("queued", "bekliyor", "en cola"):
        return "queued"
    if any(k in low for k in ("tamam", "başarili", "done", "complet", "listo")):
        return "done"
    if any(k in low for k in ("hata", "başarisiz", "error", "fail")):
        return "error"
    if any(k in low for k in ("işlen", "dönüştür", "convert", "running")):
        return "running"
    if any(k in low for k in ("durak", "paus")):
        return "paused"
    if any(k in low for k in ("iptal", "cancel")):
        return "cancelled"
    return None


def _localized_status_text(status_key: str | None, pct: int, fallback: str) -> str:
    if status_key == "queued":
        return t("queue.status_queued")
    if status_key == "running":
        return (
            t("queue.status_running_pct", pct=pct)
            if pct > 0
            else t("queue.status_converting")
        )
    if status_key == "done":
        return t("queue.status_done")
    if status_key == "error":
        return t("queue.status_error")
    if status_key == "paused":
        return t("queue.status_paused")
    if status_key == "cancelled":
        return t("queue.status_cancelled")
    return fallback


def _status_color(status: str, theme: str = "dark") -> QColor:
    pal = get_palette(theme)
    key = _infer_status_key(status)
    if key == "done":
        return QColor(pal.success)
    if key == "error":
        return QColor(pal.danger)
    if key == "running":
        return QColor(pal.accent)
    if key in ("paused", "cancelled"):
        return QColor(pal.warning)
    return QColor(pal.text_muted)


def _human_size(size: int) -> str:
    if size < 1024:
        return f"{size} B"
    if size < 1024 * 1024:
        return f"{size / 1024:.1f} KB"
    return f"{size / (1024 * 1024):.1f} MB"


class ConversionQueueTable(QTableWidget):
    """QTableWidget managing queued files, per-row target formats, live status, and actions."""

    file_selected = Signal(object)  # Path | None
    queue_changed = Signal()
    reveal_requested = Signal(object)  # Path

    def __init__(self, parent=None) -> None:
        super().__init__(0, 6, parent)
        self._items_data: list[dict[str, object]] = []
        self._theme = "dark"
        self._row_removal_enabled = True
        self.apply_language()
        self.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        resize_to_contents = QHeaderView.ResizeMode.ResizeToContents
        for col in (1, 2, 3, 4):
            self.horizontalHeader().setSectionResizeMode(col, resize_to_contents)
        self.horizontalHeader().setSectionResizeMode(5, QHeaderView.ResizeMode.Fixed)
        self.setColumnWidth(5, 86)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.verticalHeader().setVisible(False)
        self.itemSelectionChanged.connect(self._on_selection_changed)

    def set_row_removal_enabled(self, enabled: bool) -> None:
        self._row_removal_enabled = enabled
        for row in range(self.rowCount()):
            cell = self.cellWidget(row, 5)
            if cell is not None:
                button = cell.findChild(QPushButton, "QueueRemoveBtn")
                if button is not None:
                    button.setEnabled(enabled)

    def set_theme(self, theme: str) -> None:
        self._theme = theme or "dark"
        for r in range(self.rowCount()):
            item = self.item(r, 4)
            if item is not None:
                item.setForeground(QBrush(_status_color(item.text(), self._theme)))

    def apply_language(self) -> None:
        """Update queue table headers, existing row statuses, and action buttons."""
        self.setHorizontalHeaderLabels(
            [
                t("queue.col_file"),
                t("queue.col_size"),
                t("queue.col_type"),
                t("queue.col_target"),
                t("queue.col_status"),
                t("queue.col_action"),
            ]
        )
        for row, entry in enumerate(self._items_data):
            status_key = entry.get("status_key")
            raw_pct = entry.get("pct", 0)
            pct = raw_pct if isinstance(raw_pct, int) else 0
            raw_status = str(entry.get("status", ""))
            label = _localized_status_text(
                status_key if isinstance(status_key, str) else None, pct, raw_status
            )
            item = self.item(row, 4)
            if item is not None:
                item.setText(label)
                item.setForeground(QBrush(_status_color(label, self._theme)))
            entry["status"] = label
            out_path = entry.get("output")
            cell = self.cellWidget(row, 5)
            if cell is not None:
                open_btn = cell.findChild(QPushButton, "QueueOpenBtn")
                if open_btn is not None:
                    open_btn.setText(t("queue.open_folder"))
                    if isinstance(out_path, Path):
                        open_btn.setToolTip(f"{t('history.reveal')}: {out_path.name}")
                rm_btn = cell.findChild(QPushButton, "QueueRemoveBtn")
                if rm_btn is not None:
                    rm_btn.setToolTip(t("queue.remove_tip"))

    def add_files(self, files: list[Path], default_target: str = "pdf") -> None:
        existing = {d["file"] for d in self._items_data}
        added = False
        for f in files:
            if f in existing:
                continue
            existing.add(f)
            row = self.rowCount()
            self.insertRow(row)

            name_item = QTableWidgetItem(f.name)
            name_item.setToolTip(str(f))
            size_str = _human_size(f.stat().st_size) if f.is_file() else "0 B"
            size_item = QTableWidgetItem(size_str)
            size_item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            ext = f.suffix.lower().lstrip(".")
            src_item = QTableWidgetItem(ext.upper() or "?")
            src_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)

            combo = QComboBox(self)
            valid_targets = list(CONVERSION_RULES.get(ext, {}).keys())
            choices = (
                [t.upper() for t in valid_targets]
                if valid_targets
                else ["PDF", "WEBP", "PNG", "JPG", "TXT", "DOCX", "XLSX", "MP3"]
            )
            combo.addItems(choices)
            want = default_target.upper().lstrip(".")
            if ext == "pdf" and want == "PDF":
                for smart in ("DOCX", "PNG", "TXT", "JPG"):
                    if smart in choices:
                        want = smart
                        break
            if want in choices:
                combo.setCurrentText(want)

            queued_lbl = t("queue.status_queued")
            status_item = QTableWidgetItem(queued_lbl)
            status_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            status_item.setForeground(QBrush(_status_color(queued_lbl, self._theme)))

            self.setItem(row, 0, name_item)
            self.setItem(row, 1, size_item)
            self.setItem(row, 2, src_item)
            self.setCellWidget(row, 3, combo)
            self.setItem(row, 4, status_item)
            self.setCellWidget(row, 5, self._build_action_cell(f))
            self._items_data.append(
                {
                    "file": f,
                    "status": queued_lbl,
                    "status_key": "queued",
                    "pct": 0,
                    "target": combo.currentText().lower(),
                    "output": None,
                }
            )
            added = True

        if added:
            self.queue_changed.emit()

    def _build_action_cell(self, src_file: Path, output_path: Path | None = None) -> QWidget:
        holder = QWidget()
        lay = QHBoxLayout(holder)
        lay.setContentsMargins(4, 2, 4, 2)
        lay.setSpacing(4)
        lay.setAlignment(Qt.AlignmentFlag.AlignCenter)

        if output_path is not None and output_path.exists():
            open_btn = QPushButton(t("queue.open_folder"), holder)
            open_btn.setObjectName("QueueOpenBtn")
            open_btn.setToolTip(f"{t('history.reveal')}: {output_path.name}")
            open_btn.setMinimumWidth(46)
            open_btn.setFixedHeight(22)
            open_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            open_btn.setStyleSheet("padding: 0 4px; font-size: 10px;")
            open_btn.clicked.connect(
                lambda _=False, dst=output_path: self.reveal_requested.emit(dst)
            )
            lay.addWidget(open_btn)

        rm_btn = QPushButton("×", holder)
        rm_btn.setObjectName("QueueRemoveBtn")
        rm_btn.setEnabled(self._row_removal_enabled)
        rm_btn.setToolTip(t("queue.remove_tip"))
        rm_btn.setFixedSize(22, 22)
        rm_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        rm_btn.setStyleSheet("padding: 0; font-size: 13px;")
        rm_btn.clicked.connect(lambda _=False, target=src_file: self.remove_by_path(target))
        lay.addWidget(rm_btn)
        return holder

    def remove_by_path(self, src_file: Path) -> None:
        if not self._row_removal_enabled:
            return
        for r, entry in enumerate(self._items_data):
            if entry["file"] == src_file:
                self._items_data.pop(r)
                self.removeRow(r)
                self._on_selection_changed()
                self.queue_changed.emit()
                break

    def set_row_output(self, src_path: str, dst_path: Path) -> None:
        for row, entry in enumerate(self._items_data):
            if str(entry["file"]) == src_path:
                entry["output"] = dst_path
                src_file = entry["file"]
                if isinstance(src_file, Path):
                    old = self.cellWidget(row, 5)
                    if old is not None:
                        self.removeCellWidget(row, 5)
                        old.setParent(None)
                        old.deleteLater()
                    self.setCellWidget(row, 5, self._build_action_cell(src_file, dst_path))
                break

    def set_files(self, files: list[Path], default_target: str = "pdf") -> None:
        self.setRowCount(0)
        self._items_data.clear()
        self.add_files(files, default_target=default_target)
        self.queue_changed.emit()

    def update_item_status(self, row: int, status: str, pct: int = 0) -> None:
        if 0 <= row < self.rowCount():
            status_key = _infer_status_key(status)
            display_txt = _localized_status_text(status_key, pct, status)
            item = self.item(row, 4)
            if item is not None:
                item.setText(display_txt)
                item.setForeground(QBrush(_status_color(display_txt, self._theme)))
                f = item.font()
                f.setBold(status_key != "queued")
                item.setFont(f)
            if row < len(self._items_data):
                self._items_data[row]["status"] = display_txt
                self._items_data[row]["status_key"] = status_key
                self._items_data[row]["pct"] = pct

    def update_status_by_path(self, src_path: str, status: str, pct: int = 0) -> None:
        for row, entry in enumerate(self._items_data):
            if str(entry["file"]) == src_path:
                self.update_item_status(row, status, pct=pct)
                break

    def remove_selected_rows(self) -> None:
        selected = sorted({idx.row() for idx in self.selectedIndexes()}, reverse=True)
        for r in selected:
            if 0 <= r < len(self._items_data):
                self._items_data.pop(r)
            self.removeRow(r)
        if selected:
            self._on_selection_changed()
            self.queue_changed.emit()

    def clear_completed(self) -> None:
        changed = False
        for r in range(self.rowCount() - 1, -1, -1):
            item = self.item(r, 4)
            entry_key = self._items_data[r].get("status_key") if r < len(self._items_data) else None
            if entry_key == "done" or (
                item is not None and _infer_status_key(item.text()) == "done"
            ):
                if 0 <= r < len(self._items_data):
                    self._items_data.pop(r)
                self.removeRow(r)
                changed = True
        if changed:
            self._on_selection_changed()
            self.queue_changed.emit()

    def get_files(self) -> list[Path]:
        return [d["file"] for d in self._items_data if isinstance(d["file"], Path)]

    def get_target_overrides(self) -> dict[str, str]:
        overrides: dict[str, str] = {}
        for row, entry in enumerate(self._items_data):
            f = entry["file"]
            combo = self.cellWidget(row, 3)
            if isinstance(f, Path) and isinstance(combo, QComboBox):
                overrides[str(f)] = combo.currentText().lower().lstrip(".")
        return overrides

    def get_summary_stats(self) -> str:
        succeeded = sum(
            1
            for d in self._items_data
            if d.get("status_key") == "done"
            or _infer_status_key(str(d.get("status", ""))) == "done"
        )
        failed = sum(
            1
            for d in self._items_data
            if d.get("status_key") == "error"
            or _infer_status_key(str(d.get("status", ""))) == "error"
        )
        return t("queue.summary_stats", ok=succeeded, err=failed)

    def selected_entry(self) -> dict[str, object] | None:
        rows = sorted({idx.row() for idx in self.selectedIndexes()})
        if rows and 0 <= rows[0] < len(self._items_data):
            return self._items_data[rows[0]]
        return None

    def selected_file(self) -> Path | None:
        entry = self.selected_entry()
        if entry is not None:
            f = entry["file"]
            return f if isinstance(f, Path) else None
        return None

    def _on_selection_changed(self) -> None:
        self.file_selected.emit(self.selected_file())
