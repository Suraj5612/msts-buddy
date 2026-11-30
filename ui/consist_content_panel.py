from __future__ import annotations

from typing import Callable

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView, QHBoxLayout, QLabel, QListWidget, QListWidgetItem,
    QPushButton, QVBoxLayout, QWidget,
)

from ui import theme
from ui.stock_catalog_panel import section_label
from ui.stock_editor_widgets import stock_icon
from models.consist import StockEntry


def row_text(entry: StockEntry, found: bool = True) -> str:
    """Compact TSRE-style row: just the stock name, [F] prefix when flipped."""
    text = f"[F] {entry.name}" if entry.flip else entry.name
    return text if found else f"{text}   [MISSING]"


class ConsistContentPanel(QWidget):
    """TSRE-style "consist content" column: a title with the unit count, Up /
    Down / Delete / Flip buttons, and the ordered list of units (drag to reorder).

    Items carry their StockEntry in Qt.UserRole, which is what the consist strip
    binds to. Signals:
      edited()                       the user changed the consist (dirty)
      current_entry_changed(entry)   selection moved; entry is None when cleared"""

    edited = Signal()
    current_entry_changed = Signal(object)

    def __init__(self, width: int = 320, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedWidth(width)
        self._exists: Callable[[StockEntry], bool] = lambda _e: True
        self._editable = False

        col = QVBoxLayout(self)
        col.setContentsMargins(0, 0, 0, 0)

        head = QHBoxLayout()
        self._title = section_label("CONSIST CONTENT")
        head.addWidget(self._title, 1)
        self._units_lbl = QLabel("Units: 0")
        self._units_lbl.setStyleSheet(f"color:{theme.TEXT_MUTED};")
        head.addWidget(self._units_lbl)
        col.addLayout(head)

        btns = QHBoxLayout()
        btns.setSpacing(4)
        self._up_btn = QPushButton("Up")
        self._down_btn = QPushButton("Down")
        self._remove_btn = QPushButton("Delete")
        self._flip_btn = QPushButton("Flip")
        for b in (self._up_btn, self._down_btn, self._remove_btn, self._flip_btn):
            btns.addWidget(b)
        col.addLayout(btns)

        self._list = QListWidget()
        self._list.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self._list.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self._list.setIconSize(QSize(16, 16))
        self._list.setStyleSheet("QListWidget::item { padding: 3px 4px; }")
        model = self._list.model()
        model.rowsMoved.connect(lambda *_a: self.edited.emit())
        model.rowsInserted.connect(self._update_units)
        model.rowsRemoved.connect(self._update_units)
        self._list.currentRowChanged.connect(self._on_row_changed)
        col.addWidget(self._list, 1)

        self._up_btn.clicked.connect(lambda: self._move(-1))
        self._down_btn.clicked.connect(lambda: self._move(1))
        self._remove_btn.clicked.connect(self._remove)
        self._flip_btn.clicked.connect(self._flip)
        self._update_buttons()

    # ── public API ───────────────────────────────────────────────────────

    @property
    def list_widget(self) -> QListWidget:
        """The underlying list — the consist strip binds to it."""
        return self._list

    def set_title(self, text: str) -> None:
        self._title.setText(text)

    def set_exists_fn(self, fn: Callable[[StockEntry], bool]) -> None:
        self._exists = fn

    def set_editable(self, editable: bool) -> None:
        self._editable = editable
        self._list.setEnabled(editable)
        self._update_buttons()

    def clear(self) -> None:
        self._list.clear()

    def set_entries(self, entries: list[StockEntry]) -> None:
        self._list.clear()
        for e in entries:
            self._list.addItem(self._make_item(e))

    def entries(self) -> list[StockEntry]:
        return [self._list.item(i).data(Qt.ItemDataRole.UserRole) for i in range(self._list.count())]

    def count(self) -> int:
        return self._list.count()

    def current_row(self) -> int:
        return self._list.currentRow()

    def current_entry(self) -> StockEntry | None:
        item = self._list.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item is not None else None

    def select_first(self) -> None:
        if self._list.count():
            self._list.setCurrentRow(0)

    def insert_stock(self, position: str, kind: str, name: str, folder: str, qty: int) -> None:
        """Insert `qty` copies at the start, after the current row, or at the end;
        the last inserted unit becomes current so repeated "Add Cur" builds in order."""
        row, count = self._list.currentRow(), self._list.count()
        at = {"start": 0, "end": count, "current": row + 1 if row >= 0 else count}[position]
        for i in range(qty):
            entry = StockEntry(kind=kind, name=name, folder=folder, uid=None, flip=False)
            self._list.insertItem(at + i, self._make_item(entry))
        self._list.setCurrentRow(at + qty - 1)
        self.edited.emit()

    # ── internals ────────────────────────────────────────────────────────

    def _make_item(self, entry: StockEntry) -> QListWidgetItem:
        found = self._exists(entry)
        item = QListWidgetItem(stock_icon(entry.kind), row_text(entry, found))
        item.setData(Qt.ItemDataRole.UserRole, entry)
        item.setToolTip(f"{entry.kind}: {entry.name}\nFolder: {entry.folder}")
        if not found:
            item.setForeground(QColor(theme.ERROR))
        return item

    def _update_units(self, *_args) -> None:
        self._units_lbl.setText(f"Units: {self._list.count()}")
        self._update_buttons()

    def _on_row_changed(self, _row: int) -> None:
        self._update_buttons()
        self.current_entry_changed.emit(self.current_entry())

    def _update_buttons(self) -> None:
        row, count = self._list.currentRow(), self._list.count()
        sel = self._editable and row >= 0
        self._remove_btn.setEnabled(sel)
        self._up_btn.setEnabled(sel and row > 0)
        self._down_btn.setEnabled(sel and row < count - 1)
        entry = self.current_entry() if sel else None
        self._flip_btn.setEnabled(entry is not None and entry.kind == "Wagon")

    def _move(self, delta: int) -> None:
        row = self._list.currentRow()
        new = row + delta
        if row < 0 or not 0 <= new < self._list.count():
            return
        item = self._list.takeItem(row)
        self._list.insertItem(new, item)
        self._list.setCurrentRow(new)
        self.edited.emit()

    def _remove(self) -> None:
        row = self._list.currentRow()
        if row < 0:
            return
        self._list.takeItem(row)
        if self._list.count():
            self._list.setCurrentRow(min(row, self._list.count() - 1))
        self._update_buttons()
        self.edited.emit()

    def _flip(self) -> None:
        item = self._list.currentItem()
        if item is None:
            return
        entry: StockEntry = item.data(Qt.ItemDataRole.UserRole)
        if entry.kind != "Wagon":
            return
        entry.flip = not entry.flip
        item.setData(Qt.ItemDataRole.UserRole, entry)
        item.setText(row_text(entry, self._exists(entry)))
        self.edited.emit()
