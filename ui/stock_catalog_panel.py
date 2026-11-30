from __future__ import annotations

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtWidgets import (
    QComboBox, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem,
    QPushButton, QSpinBox, QVBoxLayout, QWidget,
)

from ui import theme
from ui.stock_editor_widgets import stock_icon
from ui.widgets import Worker


def section_label(text: str) -> QLabel:
    lbl = QLabel(text)
    lbl.setObjectName("section")
    return lbl


class StockCatalogPanel(QWidget):
    """TSRE-style "all stock" column: total count, type filter, search bar,
    quantity, Add Beg / Add Cur / Add End, and the full engine + wagon list.

    The library is listed lazily on a worker thread (`ensure_loaded`) because a
    big TRAINSET takes a while to scan. Emits:
      selection_changed((kind, name, folder) | None)
      add_requested(position, kind, name, folder, qty)   position: start|current|end"""

    selection_changed = Signal(object)
    add_requested = Signal(str, str, str, str, int)

    def __init__(self, width: int = 340, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedWidth(width)
        self._fs = None
        self._loaded = False
        self._loading = False
        self._worker: Worker | None = None
        self._items: list[tuple[QListWidgetItem, str, str]] = []   # (item, search text, kind)
        self._editable = False
        self._has_current = False

        col = QVBoxLayout(self)
        col.setContentsMargins(0, 0, 0, 0)

        head = QHBoxLayout()
        head.addWidget(section_label("ALL STOCK"), 1)
        self._total_lbl = QLabel("")
        self._total_lbl.setStyleSheet(f"color:{theme.TEXT_MUTED};")
        head.addWidget(self._total_lbl)
        col.addLayout(head)

        self._type_combo = QComboBox()
        self._type_combo.addItems(["All types", "Engines", "Wagons"])
        self._type_combo.currentIndexChanged.connect(self._apply_filter)
        col.addWidget(self._type_combo)

        self._search = QLineEdit()
        self._search.setPlaceholderText("Search stock…")
        self._search.setClearButtonEnabled(True)
        self._search.textChanged.connect(self._apply_filter)
        col.addWidget(self._search)

        qty_row = QHBoxLayout()
        qty_row.addWidget(QLabel("Num to add"))
        self._qty = QSpinBox()
        self._qty.setRange(1, 999)
        self._qty.setValue(1)
        qty_row.addWidget(self._qty)
        qty_row.addStretch()
        col.addLayout(qty_row)

        add_row = QHBoxLayout()
        add_row.setSpacing(4)
        self._beg_btn = QPushButton("Add Beg")
        self._cur_btn = QPushButton("Add Cur")
        self._end_btn = QPushButton("Add End")
        self._end_btn.setObjectName("primary")
        for b in (self._beg_btn, self._cur_btn, self._end_btn):
            add_row.addWidget(b)
        col.addLayout(add_row)
        self._beg_btn.clicked.connect(lambda: self._emit_add("start"))
        self._cur_btn.clicked.connect(lambda: self._emit_add("current"))
        self._end_btn.clicked.connect(lambda: self._emit_add("end"))

        self._list = QListWidget()
        self._list.setUniformItemSizes(True)
        self._list.setIconSize(QSize(16, 16))
        self._list.setStyleSheet("QListWidget::item { padding: 3px 4px; }")
        self._list.currentItemChanged.connect(self._on_current_changed)
        self._list.itemDoubleClicked.connect(lambda _i: self._emit_add("end"))
        col.addWidget(self._list, 1)
        self._update_buttons()

    # ── public API ───────────────────────────────────────────────────────

    def set_file_service(self, fs) -> None:
        self._fs = fs
        self._loaded = False
        self._list.clear()
        self._items.clear()
        self._total_lbl.setText("")

    def set_editable(self, editable: bool) -> None:
        """Whether a consist is open that stock can be added to."""
        self._editable = editable
        self._update_buttons()

    def set_has_current(self, has_current: bool) -> None:
        """Whether a row is selected in the consist (enables Add Cur)."""
        self._has_current = has_current
        self._update_buttons()

    def current_stock(self) -> tuple[str, str, str] | None:
        item = self._list.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item is not None else None

    def ensure_loaded(self) -> None:
        if self._loaded or self._loading or not self._fs:
            return
        self._loading = True
        self._total_lbl.setText("Loading…")
        fs = self._fs

        def load(progress=None):
            items = [("Engine", n, f) for n, f in fs.list_all_engines()]
            items += [("Wagon", n, f) for n, f in fs.list_all_wagons()]
            items.sort(key=lambda t: t[1].casefold())
            return items

        self._worker = Worker(load)
        self._worker.succeeded.connect(self._on_loaded)
        self._worker.error.connect(self._on_error)
        self._worker.start()

    # ── internals ────────────────────────────────────────────────────────

    def _on_loaded(self, items) -> None:
        self._loading = False
        self._loaded = True
        self._list.setUpdatesEnabled(False)
        self._list.clear()
        self._items.clear()
        for kind, name, folder in items:
            it = QListWidgetItem(stock_icon(kind), name)
            it.setData(Qt.ItemDataRole.UserRole, (kind, name, folder))
            it.setToolTip(f"{kind}: {name}\nFolder: {folder}")
            self._list.addItem(it)
            self._items.append((it, f"{name} {folder}".casefold(), kind))
        self._list.setUpdatesEnabled(True)
        self._apply_filter()

    def _on_error(self, message: str) -> None:
        self._loading = False
        self._total_lbl.setText("Could not list stock")
        self._total_lbl.setToolTip(message)

    def _apply_filter(self, *_args) -> None:
        kind_filter = {1: "Engine", 2: "Wagon"}.get(self._type_combo.currentIndex())
        tokens = self._search.text().casefold().split()
        shown = 0
        self._list.setUpdatesEnabled(False)
        for item, haystack, kind in self._items:
            ok = (kind_filter is None or kind == kind_filter) and all(t in haystack for t in tokens)
            item.setHidden(not ok)
            shown += ok
        self._list.setUpdatesEnabled(True)
        total = len(self._items)
        self._total_lbl.setText(f"Total: {total:,}" if shown == total else f"{shown:,} of {total:,}")
        cur = self._list.currentItem()
        if cur is not None and cur.isHidden():
            self._list.setCurrentItem(None)
        self._update_buttons()

    def _on_current_changed(self, current, _previous) -> None:
        self.selection_changed.emit(current.data(Qt.ItemDataRole.UserRole) if current is not None else None)
        self._update_buttons()

    def _emit_add(self, position: str) -> None:
        stock = self.current_stock()
        if stock is None or not self._editable:
            return
        if position == "current" and not self._has_current:
            return
        kind, name, folder = stock
        self.add_requested.emit(position, kind, name, folder, self._qty.value())

    def _update_buttons(self) -> None:
        ok = self._editable and self._list.currentItem() is not None
        self._beg_btn.setEnabled(ok)
        self._end_btn.setEnabled(ok)
        self._cur_btn.setEnabled(ok and self._has_current)
