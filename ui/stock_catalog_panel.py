from __future__ import annotations

import re

from PySide6.QtCore import QByteArray, QMimeData, QSize, Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMenu,
    QPushButton, QSpinBox, QVBoxLayout, QWidget,
)

from core.stock_labels import engine_label
from core.stock_matcher import _TRAIN_NUMBER, signature
from ui import theme
from ui.stock_editor_widgets import stock_icon
from ui.widgets import Worker


# Drag-and-drop format for one stock item: "kind\nname\nfolder\nqty".
STOCK_MIME = "application/x-msts-stock"


def _stock_mime_parts(mime) -> list[str]:
    if mime is None or not mime.hasFormat(STOCK_MIME):
        return []
    return bytes(mime.data(STOCK_MIME)).decode("utf-8").split("\n")


def decode_stock_mime(mime) -> tuple[str, str, str] | None:
    """(kind, name, folder) from a drag of a stock item, else None."""
    parts = _stock_mime_parts(mime)
    return tuple(parts[:3]) if len(parts) >= 3 else None


def stock_mime_qty(mime) -> int:
    """How many copies the drag adds ("Num to add" when it started)."""
    parts = _stock_mime_parts(mime)
    try:
        return max(1, int(parts[3]))
    except (IndexError, ValueError):
        return 1


def is_train_board_coach(kind: str, name: str, folder: str) -> bool:
    """A passenger coach painted for one train (VG_LHB_SLEEPER2_10115): it
    carries a train number. These are hidden unless a number is searched."""
    if kind != "Wagon" or not _TRAIN_NUMBER.search(name):
        return False
    sig = signature("wagon", name, folder)
    return sig is not None and sig.category == "coach"


# A search token holding a train number, even part-typed: 2+ digits standing
# on their own ("12", "humsafar_121"). Digits glued to a word ("sleeper2") or a
# single digit ("ac_3", "sleeper2_2") belong to generic coach names.
_NUMBER_SEARCH = re.compile(r"(?:^|[^a-z0-9])\d{2,}")


class _StockList(QListWidget):
    """The stock list; dragging an item carries it as STOCK_MIME so it can be
    dropped on the consist list (to add it, or to replace a unit)."""

    quantity = staticmethod(lambda: 1)    # replaced by StockCatalogPanel

    def mimeData(self, items):  # noqa: N802 (Qt override)
        mime = QMimeData()
        if items:
            kind, name, folder = items[0].data(Qt.ItemDataRole.UserRole)
            text = f"{kind}\n{name}\n{folder}\n{self.quantity()}"
            mime.setData(STOCK_MIME, QByteArray(text.encode("utf-8")))
        return mime

    def mimeTypes(self):  # noqa: N802 (Qt override)
        return [STOCK_MIME]


class _StockItem(QListWidgetItem):
    """A list row, ordered by its label regardless of case."""

    def __init__(self, kind: str, name: str, folder: str) -> None:
        super().__init__(stock_icon(kind), name)
        self.setData(Qt.ItemDataRole.UserRole, (kind, name, folder))
        self.describe()

    def describe(self, ingame_name: str = "") -> str:
        """Set the label and tooltip; returns the text a search looks in."""
        kind, name, folder = self.data(Qt.ItemDataRole.UserRole)
        label = engine_label(name, folder, ingame_name) if kind == "Engine" else name
        if label != self.text():
            self.setText(label)
        tip = f"{kind}: {name}\nFolder: {folder}"
        if ingame_name and ingame_name != name:
            tip += f"\nIn-game name: {ingame_name}"
        self.setToolTip(tip)
        return f"{label} {name} {folder} {ingame_name}".casefold()

    def __lt__(self, other) -> bool:
        return self.text().casefold() < other.text().casefold()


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
      add_requested(position, kind, name, folder, qty)   position: start|current|end
      replace_requested(scope, kind, name, folder)         scope: consist|all
        (right-click menu; only offered once `enable_replace` is on and a
        consist row is chosen with `set_replace_target`)"""

    selection_changed = Signal(object)
    add_requested = Signal(str, str, str, str, int)
    replace_requested = Signal(str, str, str, str)

    def __init__(self, width: int = 340, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedWidth(width)
        self._fs = None
        self._loaded = False
        self._loading = False
        self._reload_again = False         # refresh asked for during a scan
        self._worker: Worker | None = None
        self._names_worker: Worker | None = None
        self._generation = 0               # which listing a names scan belongs to
        # (item, search text, kind, is a train-board coach)
        self._items: list[tuple[QListWidgetItem, str, str, bool]] = []
        self._editable = False
        self._has_current = False
        self._replace_enabled = False
        self._replace_target = None        # StockEntry to be replaced, or None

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

        self._numbered_cb = QCheckBox("Show train-board coaches")
        self._numbered_cb.setToolTip(
            "Coaches painted for one train carry its number (e.g. VG_LHB_SLEEPER2_10115).\n"
            "They are hidden to keep the list tidy. Type a train number in the search\n"
            "to find that train's coaches, or tick this to list them all.")
        self._numbered_cb.toggled.connect(self._apply_filter)
        col.addWidget(self._numbered_cb)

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

        self._list = _StockList()
        self._list.quantity = self._qty.value     # a drag adds "Num to add" copies
        self._list.setDragEnabled(True)
        self._list.setDragDropMode(QAbstractItemView.DragDropMode.DragOnly)
        self._list.setUniformItemSizes(True)
        self._list.setIconSize(QSize(16, 16))
        self._list.setStyleSheet("QListWidget::item { padding: 3px 4px; }")
        self._list.currentItemChanged.connect(self._on_current_changed)
        self._list.itemDoubleClicked.connect(lambda _i: self._emit_add("end"))
        self._list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self._list.customContextMenuRequested.connect(self._show_context_menu)
        col.addWidget(self._list, 1)
        self._update_buttons()

    # ── public API ───────────────────────────────────────────────────────

    def set_file_service(self, fs) -> None:
        self._fs = fs
        self._loaded = False
        self._generation += 1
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

    def enable_replace(self, enabled: bool) -> None:
        """Offer the right-click "Replace all" actions (Edit Consists page)."""
        self._replace_enabled = enabled

    def set_replace_target(self, entry) -> None:
        """The consist row that "Replace all" would replace (None = no row)."""
        self._replace_target = entry

    def current_stock(self) -> tuple[str, str, str] | None:
        item = self._list.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item is not None else None

    def mark_stale(self) -> None:
        """Scan TRAINSET again at the next `ensure_loaded`. The current list
        stays up until the new one is ready."""
        self._loaded = False
        if self._loading:
            self._reload_again = True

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
            return [(k, n, f, is_train_board_coach(k, n, f)) for k, n, f in items]

        self._worker = Worker(load)
        self._worker.succeeded.connect(self._on_loaded)
        self._worker.error.connect(self._on_error)
        self._worker.start()

    # ── internals ────────────────────────────────────────────────────────

    def _on_loaded(self, items) -> None:
        self._loading = False
        if self._reload_again:
            # This scan began before the refresh and may have missed new stock.
            self._reload_again = False
            self._fs.invalidate_cache()
            self.ensure_loaded()
            return
        self._loaded = True
        selected = self.current_stock()
        scroll = self._list.verticalScrollBar().value()
        self._list.setUpdatesEnabled(False)
        self._list.clear()
        self._items.clear()
        for kind, name, folder, *rest in items:
            numbered = rest[0] if rest else is_train_board_coach(kind, name, folder)
            it = _StockItem(kind, name, folder)
            self._list.addItem(it)
            self._items.append((it, it.describe(), kind, numbered))
        self._list.sortItems()
        self._list.setUpdatesEnabled(True)
        self._apply_filter()
        for it, *_rest in self._items if selected else []:
            if it.data(Qt.ItemDataRole.UserRole) == selected and not it.isHidden():
                self._list.setCurrentItem(it)
                break
        self._list.verticalScrollBar().setValue(scroll)
        self._load_engine_names()

    def _load_engine_names(self) -> None:
        """Read every engine's in-game name, then relabel the list with them.
        Opening each .eng takes seconds, so the list is usable meanwhile."""
        fs = self._fs
        self._generation += 1
        generation = self._generation
        engines = [(name, folder) for kind, name, folder in
                   (it.data(Qt.ItemDataRole.UserRole) for it, *_rest in self._items)
                   if kind == "Engine"]

        def load(progress=None):
            return {(n, f): fs.engine_ingame_name(n, f) for n, f in engines}

        self._names_worker = Worker(load)
        self._names_worker.succeeded.connect(
            lambda names: self._on_engine_names(generation, names))
        self._names_worker.start()

    def _on_engine_names(self, generation: int, names: dict) -> None:
        if generation != self._generation:
            return                         # the list has been rebuilt since
        self._list.setUpdatesEnabled(False)
        for i, (it, _text, kind, numbered) in enumerate(self._items):
            if kind == "Engine":
                _kind, name, folder = it.data(Qt.ItemDataRole.UserRole)
                text = it.describe(names.get((name, folder), ""))
                self._items[i] = (it, text, kind, numbered)
        self._list.sortItems()
        self._list.setUpdatesEnabled(True)
        self._apply_filter()

    def _on_error(self, message: str) -> None:
        self._loading = False
        self._reload_again = False
        self._total_lbl.setText("Could not list stock")
        self._total_lbl.setToolTip(message)

    def _apply_filter(self, *_args) -> None:
        kind_filter = {1: "Engine", 2: "Wagon"}.get(self._type_combo.currentIndex())
        tokens = self._search.text().casefold().split()
        # Train-board coaches only when a train number is searched (or asked for).
        show_numbered = (self._numbered_cb.isChecked()
                         or any(_NUMBER_SEARCH.search(t) for t in tokens))
        matches = [(item, numbered) for item, haystack, kind, numbered in self._items
                   if (kind_filter is None or kind == kind_filter)
                   and all(t in haystack for t in tokens)]
        # A search that only train-board coaches match (e.g. a number being
        # typed, "..._SLEEPER2_1") shows them rather than an empty list.
        if tokens and not show_numbered and all(numbered for _i, numbered in matches):
            show_numbered = True
        visible = {id(item) for item, numbered in matches if show_numbered or not numbered}
        shown = len(visible)
        self._list.setUpdatesEnabled(False)
        for item, *_rest in self._items:
            item.setHidden(id(item) not in visible)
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

    def _show_context_menu(self, pos) -> None:
        item = self._list.itemAt(pos)
        if item is None or not self._replace_enabled:
            return
        self._list.setCurrentItem(item)
        kind, name, folder = item.data(Qt.ItemDataRole.UserRole)
        target = self._replace_target
        menu = QMenu(self)
        if target is None or not self._editable:
            hint = menu.addAction("Select a unit in the consist to replace first")
            hint.setEnabled(False)
        else:
            same = (target.name.casefold() == name.casefold()
                    and target.folder.casefold() == folder.casefold())
            this_one = menu.addAction(f"Replace all {target.name} in this consist")
            every = menu.addAction(f"Replace all {target.name} in all consists")
            this_one.triggered.connect(
                lambda: self.replace_requested.emit("consist", kind, name, folder))
            every.triggered.connect(
                lambda: self.replace_requested.emit("all", kind, name, folder))
            if same:
                this_one.setEnabled(False)
                every.setEnabled(False)
            elif target.kind != kind:
                # Other consist files are edited in place, so an engine can only
                # replace an engine and a wagon a wagon there.
                every.setEnabled(False)
                every.setText(every.text() + f"  (needs a {target.kind.lower()})")
        menu.exec(self._list.viewport().mapToGlobal(pos))

    def _update_buttons(self) -> None:
        ok = self._editable and self._list.currentItem() is not None
        self._beg_btn.setEnabled(ok)
        self._end_btn.setEnabled(ok)
        self._cur_btn.setEnabled(ok and self._has_current)
