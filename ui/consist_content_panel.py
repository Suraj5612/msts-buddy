from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QEvent, QPoint, QSize, Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView, QFrame, QHBoxLayout, QLabel, QListWidget, QListWidgetItem,
    QMenu, QMessageBox, QPushButton, QVBoxLayout, QWidget,
)

from ui import theme
from ui.stock_catalog_panel import decode_stock_mime, section_label, stock_mime_qty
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
      current_entry_changed(entry)   selection moved; entry is None when cleared
      unit_replaced(old, new)        a stock item dragged from the stock list was
                                     dropped on a unit and replaced it"""

    edited = Signal()
    current_entry_changed = Signal(object)
    unit_replaced = Signal(object, object)

    def __init__(self, width: int = 320, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedWidth(width)
        self._exists: Callable[[StockEntry], bool] = lambda _e: True
        self._length: Callable[[StockEntry], float | None] = lambda _e: None
        self._stock_file: Callable[[StockEntry], Path | None] = lambda _e: None
        self._editable = False
        self._filling = False      # set_entries is adding rows

        col = QVBoxLayout(self)
        col.setContentsMargins(0, 0, 0, 0)

        head = QHBoxLayout()
        self._title = section_label("CONSIST CONTENT")
        head.addWidget(self._title, 1)
        self._units_lbl = QLabel("Units: 0")
        self._units_lbl.setStyleSheet(f"color:{theme.TEXT_MUTED};")
        head.addWidget(self._units_lbl)
        col.addLayout(head)

        self._length_lbl = QLabel("Length: 0.0 m")
        self._length_lbl.setStyleSheet(f"color:{theme.TEXT}; font-weight:600;")
        col.addWidget(self._length_lbl)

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
        # Stock dragged in from the stock list (see set_drop_mode).
        self._list.setAcceptDrops(True)
        self._list.viewport().installEventFilter(self)
        self._drop_mode = "replace"
        self._drop_row = -1
        self._row_before_drag = -1
        self._drop_line = QFrame(self._list.viewport())
        self._drop_line.setStyleSheet(f"background: {theme.ACCENT}; border: none;")
        self._drop_line.hide()
        col.addWidget(self._list, 1)

        self._up_btn.clicked.connect(lambda: self._move(-1))
        self._down_btn.clicked.connect(lambda: self._move(1))
        self._remove_btn.clicked.connect(self._remove)
        self._flip_btn.clicked.connect(self._flip)
        self._list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self._list.customContextMenuRequested.connect(self._on_list_menu)
        self._update_buttons()

    # ── public API ───────────────────────────────────────────────────────

    @property
    def list_widget(self) -> QListWidget:
        """The underlying list — the consist strip binds to it."""
        return self._list

    def show_unit_menu(self, row: int, global_pos: QPoint) -> None:
        """Select unit `row` and pop up Flip / Move Left / Move Right / Delete
        for it. The consist strip's right-click is wired here by the pages."""
        if not 0 <= row < self._list.count():
            return
        self._list.setCurrentRow(row)
        entry = self.current_entry()
        count = self._list.count()
        edit = self._editable
        menu = QMenu(self)
        flip = menu.addAction("Unflip" if entry.flip else "Flip", self._flip)
        flip.setEnabled(edit)
        menu.addSeparator()
        menu.addAction("Move Left", lambda: self._move(-1)).setEnabled(edit and row > 0)
        menu.addAction("Move Right", lambda: self._move(1)).setEnabled(edit and row < count - 1)
        menu.addSeparator()
        menu.addAction("Delete", self._remove).setEnabled(edit)
        menu.addSeparator()
        path = self._stock_file(entry)
        ext = ".eng" if entry.kind == "Engine" else ".wag"
        if path is not None:
            menu.addAction(f"Open {ext} in Notepad", lambda: self._open_in_notepad(path))
        else:
            menu.addAction(f"Open {ext} in Notepad (file not found)").setEnabled(False)
        menu.exec(global_pos)

    @staticmethod
    def _open_in_notepad(path: Path) -> None:
        try:
            subprocess.Popen(["notepad.exe", str(path)])
        except OSError as exc:
            QMessageBox.warning(None, "Open in Notepad", f"Could not open Notepad:\n{exc}")

    def _on_list_menu(self, pos) -> None:
        item = self._list.itemAt(pos)
        if item is not None:
            self.show_unit_menu(self._list.row(item), self._list.viewport().mapToGlobal(pos))

    def set_title(self, text: str) -> None:
        self._title.setText(text)

    def set_exists_fn(self, fn: Callable[[StockEntry], bool]) -> None:
        self._exists = fn

    def set_file_fn(self, fn: Callable[[StockEntry], Path | None]) -> None:
        """Where a unit's .eng / .wag file is (None when missing) — for "Open in Notepad"."""
        self._stock_file = fn

    def set_length_fn(self, fn: Callable[[StockEntry], float | None]) -> None:
        """How long one unit is in metres (None when unknown)."""
        self._length = fn
        self._update_units()

    def set_editable(self, editable: bool) -> None:
        self._editable = editable
        self._list.setEnabled(editable)
        self._update_buttons()

    def clear(self) -> None:
        self._list.clear()

    def set_entries(self, entries: list[StockEntry]) -> None:
        self._filling = True       # total up once at the end, not per row
        try:
            self._list.clear()
            for e in entries:
                self._list.addItem(self._make_item(e))
        finally:
            self._filling = False
        self._update_units()

    def refresh_length(self) -> None:
        """Show the total again after unit lengths became known."""
        self._update_length()

    def recheck(self) -> None:
        """Rebuild the rows (edits kept) after stock changed on disk."""
        row = self._list.currentRow()
        self.set_entries(self.entries())
        self._list.setCurrentRow(row)

    def entries(self) -> list[StockEntry]:
        return [self._list.item(i).data(Qt.ItemDataRole.UserRole) for i in range(self._list.count())]

    def count(self) -> int:
        return self._list.count()

    def current_row(self) -> int:
        return self._list.currentRow()

    def current_entry(self) -> StockEntry | None:
        item = self._list.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item is not None else None

    def replace_matching(self, old: StockEntry, kind: str, name: str, folder: str) -> int:
        """Swap every unit that is `old` (same name and folder) for the given
        stock, keeping each unit's place, UiD and flip. Returns how many changed."""
        def same(e: StockEntry) -> bool:
            return (e.kind == old.kind and e.name.casefold() == old.name.casefold()
                    and e.folder.casefold() == old.folder.casefold())

        changed = 0
        for i in range(self._list.count()):
            item = self._list.item(i)
            if same(item.data(Qt.ItemDataRole.UserRole)):
                self._swap(item, kind, name, folder)
                changed += 1
        if changed:
            self._update_length()
            self.current_entry_changed.emit(self.current_entry())
            self.edited.emit()
        return changed

    def replace_wagons(self, swaps: dict[int, tuple[str, str]]) -> None:
        """Swap the wagons at these rows for (name, folder), keeping each
        unit's place, UiD and flip."""
        for row, (name, folder) in swaps.items():
            self._swap(self._list.item(row), "Wagon", name, folder)
        if swaps:
            self._update_length()
            self.current_entry_changed.emit(self.current_entry())
            self.edited.emit()

    def replace_row(self, row: int, kind: str, name: str, folder: str) -> StockEntry | None:
        """Swap the unit at `row` for the given stock (place, UiD and flip kept).
        Returns the old entry, or None if nothing changed."""
        item = self._list.item(row)
        if item is None:
            return None
        old: StockEntry = item.data(Qt.ItemDataRole.UserRole)
        if (old.kind == kind and old.name.casefold() == name.casefold()
                and old.folder.casefold() == folder.casefold()):
            return None
        new = self._swap(item, kind, name, folder)
        self._update_length()
        self._list.setCurrentRow(row)
        self.current_entry_changed.emit(new)
        self.edited.emit()
        self.unit_replaced.emit(old, new)
        return old

    def _swap(self, item: QListWidgetItem, kind: str, name: str, folder: str) -> StockEntry:
        old: StockEntry = item.data(Qt.ItemDataRole.UserRole)
        new = StockEntry(kind=kind, name=name, folder=folder, uid=old.uid,
                         flip=old.flip)
        fresh = self._make_item(new)
        item.setData(Qt.ItemDataRole.UserRole, new)
        item.setText(fresh.text())
        item.setIcon(fresh.icon())
        item.setToolTip(fresh.toolTip())
        item.setForeground(fresh.foreground())
        return new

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

    # ── drag stock in from the stock list ────────────────────────────────
    #
    # "replace" mode (Edit Consists): dropped on a unit, it replaces that unit.
    # "insert" mode (New Consist): it is added before / after the unit under
    # the cursor, shown by a line. In both, empty space below the units adds
    # it at the end, and "Num to add" copies are added.

    def set_drop_mode(self, mode: str) -> None:
        """'replace' or 'insert' (see above)."""
        self._drop_mode = mode

    def _drop_target(self, pos) -> tuple[str, int]:
        """('replace', row) or ('insert', index) for a drop at `pos`."""
        item = self._list.itemAt(pos)
        if item is None:
            return "insert", self._list.count()
        row = self._list.row(item)
        if self._drop_mode == "replace":
            return "replace", row
        rect = self._list.visualItemRect(item)
        return "insert", row + (pos.y() > rect.center().y())

    def eventFilter(self, obj, event) -> bool:  # noqa: N802 (Qt override)
        if obj is not self._list.viewport():
            return super().eventFilter(obj, event)
        kind = event.type()
        if kind in (QEvent.Type.DragEnter, QEvent.Type.DragMove, QEvent.Type.Drop):
            stock = decode_stock_mime(event.mimeData())
            if stock is None:
                return False             # e.g. dragging units to reorder them
            if not self._editable:
                self._show_drop(None, -1)
                event.ignore()
                return True
            action, where = self._drop_target(event.position().toPoint())
            if kind == QEvent.Type.Drop:
                self._show_drop(None, -1)
                event.acceptProposedAction()
                if action == "replace":
                    self.replace_row(where, *stock)
                else:
                    self.insert_at(where, *stock, stock_mime_qty(event.mimeData()))
            else:
                self._show_drop(action, where)
                event.acceptProposedAction()
            return True
        if kind == QEvent.Type.DragLeave:
            self._show_drop(None, -1)
        return False

    def insert_at(self, index: int, kind: str, name: str, folder: str, qty: int = 1) -> None:
        """Insert `qty` copies at list position `index`; the last becomes current."""
        index = max(0, min(index, self._list.count()))
        for i in range(qty):
            entry = StockEntry(kind=kind, name=name, folder=folder, uid=None, flip=False)
            self._list.insertItem(index + i, self._make_item(entry))
        self._list.setCurrentRow(index + qty - 1)
        self.edited.emit()

    def _show_drop(self, action: str | None, where: int) -> None:
        """Show where a drop would land: the unit it replaces is selected, or
        a line marks where it is inserted. (None, -1) clears it."""
        self._highlight_drop(where if action == "replace" else -1)
        if action != "insert":
            self._drop_line.hide()
            return
        count = self._list.count()
        if count == 0:
            y = 2
        elif where < count:
            y = self._list.visualItemRect(self._list.item(where)).top()
        else:
            y = self._list.visualItemRect(self._list.item(count - 1)).bottom() + 1
        self._drop_line.setGeometry(0, max(0, y - 1), self._list.viewport().width(), 3)
        self._drop_line.show()
        self._drop_line.raise_()

    def _highlight_drop(self, row: int) -> None:
        """Show the unit a drop would replace by selecting it (signals blocked,
        so the preview does not follow); -1 puts the real selection back."""
        if row == self._drop_row:
            return
        if self._drop_row < 0:
            self._row_before_drag = self._list.currentRow()
        self._drop_row = row
        self._list.blockSignals(True)
        self._list.setCurrentRow(row if row >= 0 else self._row_before_drag)
        self._list.blockSignals(False)
        self._list.viewport().update()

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
        if self._filling:
            return
        self._units_lbl.setText(f"Units: {self._list.count()}")
        self._update_length()
        self._update_buttons()

    def _update_length(self) -> None:
        total, unknown = 0.0, 0
        for entry in self.entries():
            length = self._length(entry)
            if length is None:
                unknown += 1
            else:
                total += length
        text = f"Length: {total:,.1f} m"
        tip = "Total length of the consist, from each unit's Size in its .eng / .wag file."
        if unknown:
            text += f"  (+{unknown} unknown)"
            tip += (f"\n{unknown} unit{'s' if unknown != 1 else ''} not counted: "
                    "the stock file is missing or gives no size.")
        self._length_lbl.setText(text)
        self._length_lbl.setToolTip(tip)

    def _on_row_changed(self, _row: int) -> None:
        self._update_buttons()
        self.current_entry_changed.emit(self.current_entry())

    def _update_buttons(self) -> None:
        row, count = self._list.currentRow(), self._list.count()
        sel = self._editable and row >= 0
        self._remove_btn.setEnabled(sel)
        self._up_btn.setEnabled(sel and row > 0)
        self._down_btn.setEnabled(sel and row < count - 1)
        self._flip_btn.setEnabled(sel)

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
        entry.flip = not entry.flip
        item.setData(Qt.ItemDataRole.UserRole, entry)
        item.setText(row_text(entry, self._exists(entry)))
        self.edited.emit()
