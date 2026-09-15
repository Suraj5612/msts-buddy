from __future__ import annotations

from PySide6.QtCore import Qt, QSize, Signal
from PySide6.QtWidgets import (
    QAbstractItemView, QDialog, QHBoxLayout, QLabel, QLineEdit,
    QListWidget, QListWidgetItem, QMessageBox, QPushButton,
    QVBoxLayout, QWidget,
)

from ui import theme
from ui.widgets import BusyOverlay, SectionTitle, Separator, Worker
from ui.stock_editor_widgets import AddStockDialog, stock_icon, stock_row_text
from core.consist_editor import ConsistEditor
from models.consist import StockEntry


class NewConsistPage(QWidget):
    """Build a brand-new consist from scratch: name it, then add engines and
    wagons the same way the Edit Consists page does, and write it out as a
    new .con file in TRAINS\\CONSISTS."""

    status_message = Signal(str)
    back_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._file_service = None
        self._editor: ConsistEditor | None = None
        self._worker: Worker | None = None
        self._dirty = False
        self._build_ui()
        self._overlay = BusyOverlay(self)
        self._update_toolbar_state()

    def set_file_service(self, fs) -> None:
        self._file_service = fs

    def set_consist_editor(self, editor: ConsistEditor) -> None:
        self._editor = editor

    # ── UI ───────────────────────────────────────────────────────────────

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(32, 28, 32, 28)
        root.setSpacing(14)

        header_row = QHBoxLayout()
        header_row.addWidget(SectionTitle("New Consist", "Build a new consist from scratch"))
        header_row.addStretch()
        self._back_btn = QPushButton("← Back")
        self._back_btn.setObjectName("primary")
        self._back_btn.clicked.connect(self._on_back)
        header_row.addWidget(self._back_btn)
        root.addLayout(header_row)
        root.addWidget(Separator())

        name_row = QHBoxLayout()
        name_row.setSpacing(18)

        name_col = QVBoxLayout()
        name_col.addWidget(QLabel("Consist name (filename):"))
        self._name_edit = QLineEdit()
        self._name_edit.setPlaceholderText("e.g. 12301 Howrah Rajdhani")
        self._name_edit.textEdited.connect(self._mark_dirty)
        name_col.addWidget(self._name_edit)
        name_row.addLayout(name_col, 1)

        display_col = QVBoxLayout()
        display_col.addWidget(QLabel("Display name (shown in-game):"))
        self._display_edit = QLineEdit()
        self._display_edit.setPlaceholderText("Defaults to the consist name")
        self._display_edit.textEdited.connect(self._mark_dirty)
        display_col.addWidget(self._display_edit)
        name_row.addLayout(display_col, 1)

        root.addLayout(name_row)

        list_lbl = QLabel("STOCK")
        list_lbl.setObjectName("section")
        root.addWidget(list_lbl)

        self._stock_list = QListWidget()
        self._stock_list.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self._stock_list.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self._stock_list.setIconSize(QSize(18, 18))
        self._stock_list.setStyleSheet("QListWidget::item { padding: 5px 4px; min-height: 22px; }")
        self._stock_list.model().rowsMoved.connect(self._mark_dirty)
        self._stock_list.currentRowChanged.connect(self._update_toolbar_state)
        root.addWidget(self._stock_list, 1)

        toolbar = QHBoxLayout()
        self._add_engine_btn = QPushButton("Add Engine…")
        self._add_engine_btn.setIcon(stock_icon("Engine"))
        self._add_wagon_btn = QPushButton("Add Wagon…")
        self._add_wagon_btn.setIcon(stock_icon("Wagon"))
        self._remove_btn = QPushButton("Remove Selected")
        self._flip_btn = QPushButton("Toggle Flip")
        self._create_btn = QPushButton("Create Consist")
        self._create_btn.setObjectName("primary")

        self._add_engine_btn.clicked.connect(lambda: self._add_stock("Engine"))
        self._add_wagon_btn.clicked.connect(lambda: self._add_stock("Wagon"))
        self._remove_btn.clicked.connect(self._remove_selected)
        self._flip_btn.clicked.connect(self._toggle_flip)
        self._create_btn.clicked.connect(self._create)

        toolbar.addWidget(self._add_engine_btn)
        toolbar.addWidget(self._add_wagon_btn)
        toolbar.addWidget(self._remove_btn)
        toolbar.addWidget(self._flip_btn)
        toolbar.addStretch()
        toolbar.addWidget(self._create_btn)
        root.addLayout(toolbar)

        self._status_lbl = QLabel("")
        self._status_lbl.setWordWrap(True)
        self._status_lbl.setTextFormat(Qt.TextFormat.RichText)
        root.addWidget(self._status_lbl)

    # ── Toolbar state ──────────────────────────────────────────────────────

    def _update_toolbar_state(self, *_args) -> None:
        has_selection = self._stock_list.currentRow() >= 0
        self._remove_btn.setEnabled(has_selection)
        item = self._stock_list.currentItem() if has_selection else None
        is_wagon = bool(item) and item.data(Qt.ItemDataRole.UserRole).kind == "Wagon"
        self._flip_btn.setEnabled(has_selection and is_wagon)

    def _mark_dirty(self, *_args) -> None:
        self._dirty = True

    # ── Editing actions ──────────────────────────────────────────────────

    def _add_stock(self, kind: str) -> None:
        if not self._file_service:
            return
        current_row = self._stock_list.currentRow()
        dlg = AddStockDialog(kind, self._file_service, has_current=current_row >= 0, parent=self)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        selected = dlg.selected_stock()
        if not selected:
            return
        name, folder, qty, position = selected
        insert_at = {
            "start": 0,
            "end": self._stock_list.count(),
            "current": current_row + 1,
        }[position]
        for i in range(qty):
            entry = StockEntry(kind=kind, name=name, folder=folder, uid=None, flip=False)
            item = QListWidgetItem(stock_icon(entry.kind), stock_row_text(entry))
            item.setData(Qt.ItemDataRole.UserRole, entry)
            self._stock_list.insertItem(insert_at + i, item)
        self._mark_dirty()

    def _remove_selected(self) -> None:
        row = self._stock_list.currentRow()
        if row < 0:
            return
        self._stock_list.takeItem(row)
        self._mark_dirty()
        self._update_toolbar_state()

    def _toggle_flip(self) -> None:
        item = self._stock_list.currentItem()
        if not item:
            return
        entry: StockEntry = item.data(Qt.ItemDataRole.UserRole)
        if entry.kind != "Wagon":
            return
        entry.flip = not entry.flip
        item.setData(Qt.ItemDataRole.UserRole, entry)
        item.setText(stock_row_text(entry))
        self._mark_dirty()

    # ── Create ──────────────────────────────────────────────────────────────

    def _create(self) -> None:
        if not self._editor:
            return
        name = self._name_edit.text().strip()
        if not name:
            self._status_lbl.setText(
                f"<span style='color:{theme.WARNING};'>Consist name is required</span>"
            )
            return
        display_name = self._display_edit.text().strip()
        entries = [
            self._stock_list.item(i).data(Qt.ItemDataRole.UserRole)
            for i in range(self._stock_list.count())
        ]
        if not entries:
            self._status_lbl.setText(
                f"<span style='color:{theme.WARNING};'>A consist must have at least one item</span>"
            )
            return

        self._set_busy(True, "Creating consist, please wait…")
        self._worker = Worker(lambda progress=None: self._editor.create(name, display_name, entries))
        self._worker.succeeded.connect(self._on_create_done)
        self._worker.error.connect(self._on_create_error)
        self._worker.start()

    def _on_create_done(self, result) -> None:
        self._set_busy(False)
        color = theme.SUCCESS if result.success else theme.ERROR
        self._status_lbl.setText(f"<span style='color:{color};'>{result.message}</span>")
        if result.success:
            self._dirty = False
            self._name_edit.clear()
            self._display_edit.clear()
            self._stock_list.clear()
            self._update_toolbar_state()
            self.status_message.emit(result.message)

    def _on_create_error(self, msg: str) -> None:
        self._set_busy(False)
        self._status_lbl.setText(f"<span style='color:{theme.ERROR};'>Error: {msg}</span>")

    def _set_busy(self, busy: bool, message: str = "") -> None:
        self._back_btn.setEnabled(not busy)
        self._name_edit.setEnabled(not busy)
        self._display_edit.setEnabled(not busy)
        for w in (self._add_engine_btn, self._add_wagon_btn, self._remove_btn,
                  self._flip_btn, self._create_btn, self._stock_list):
            w.setEnabled(not busy)
        if busy:
            self._overlay.start(message)
        else:
            self._overlay.stop()
            self._update_toolbar_state()

    # ── Navigation ────────────────────────────────────────────────────────

    def _confirm_discard_if_dirty(self) -> bool:
        if not self._dirty:
            return True
        reply = QMessageBox.question(
            self, "Discard new consist?",
            "You have unsaved changes to this new consist. Discard them?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        return reply == QMessageBox.StandardButton.Yes

    def _on_back(self) -> None:
        if not self._confirm_discard_if_dirty():
            return
        self._dirty = False
        self.back_requested.emit()
