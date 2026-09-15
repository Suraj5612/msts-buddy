from __future__ import annotations
from pathlib import Path

from PySide6.QtCore import Qt, QSize, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView, QDialog, QHBoxLayout, QLabel,
    QListWidget, QListWidgetItem, QMessageBox, QPushButton,
    QVBoxLayout, QWidget,
)

from ui import theme
from ui.widgets import BusyOverlay, SectionTitle, Separator, Worker
from ui.stock_editor_widgets import AddStockDialog, stock_icon, stock_row_text
from core.activity_checker import CheckStatus, DependencyReport
from core.consist_editor import ConsistEditor, ConsistUsage
from models.consist import OrderedConsist, StockEntry


_MARK = {
    CheckStatus.PASSED: "✓",
    CheckStatus.FAILED: "✗",
}


def _make_consist_row_widget(usage: ConsistUsage) -> QWidget:
    con = usage.consist
    w = QWidget()
    lay = QVBoxLayout(w)
    lay.setContentsMargins(8, 6, 8, 6)
    lay.setSpacing(2)

    mark = _MARK[CheckStatus.PASSED] if con.found else _MARK[CheckStatus.FAILED]
    color = theme.TEXT if con.found else theme.ERROR
    name_lbl = QLabel(f"<span style='color:{color};font-weight:600;'>{mark}  {con.name}</span>")
    name_lbl.setTextFormat(Qt.TextFormat.RichText)

    used_lbl = QLabel(
        f"<span style='color:{theme.TEXT_MUTED};font-size:11px;'>Used by: {', '.join(usage.used_by)}</span>"
    )
    used_lbl.setTextFormat(Qt.TextFormat.RichText)
    used_lbl.setWordWrap(True)

    lay.addWidget(name_lbl)
    lay.addWidget(used_lbl)
    return w


# ── Consist Editor page ────────────────────────────────────────────────────────

class ConsistEditorPage(QWidget):
    """TSRE-style editor for the consists used by one specific activity.

    Reached only via the Check Activity page's "Edit Consists" button and
    always scoped to that activity's DependencyReport — never a global
    browse-every-consist-on-disk page."""

    status_message = Signal(str)
    back_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._file_service = None
        self._editor: ConsistEditor | None = None
        self._usages: list[ConsistUsage] = []
        self._current: OrderedConsist | None = None
        self._previous_row: int | None = None
        self._dirty = False
        self._worker: Worker | None = None
        self._build_ui()
        self._overlay = BusyOverlay(self)
        self._refresh_button_states()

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
        header_row.addWidget(SectionTitle("Edit Consists", "Consists used by the last-checked activity"))
        header_row.addStretch()
        self._back_btn = QPushButton("← Back to Check")
        self._back_btn.setObjectName("primary")
        self._back_btn.clicked.connect(self._on_back)
        header_row.addWidget(self._back_btn)
        root.addLayout(header_row)
        root.addWidget(Separator())

        body = QHBoxLayout()
        body.setSpacing(18)

        # ── Left pane: consists used by this activity ──────────────────
        left = QVBoxLayout()
        left_lbl = QLabel("CONSISTS")
        left_lbl.setObjectName("section")
        left.addWidget(left_lbl)
        self._consist_list = QListWidget()
        self._consist_list.setMinimumWidth(320)
        self._consist_list.setMaximumWidth(360)
        self._consist_list.currentRowChanged.connect(self._on_consist_selected)
        left.addWidget(self._consist_list, 1)
        body.addLayout(left)

        # ── Right pane: selected consist's stock ────────────────────────
        right = QVBoxLayout()
        self._right_header = QLabel("Select a consist on the left")
        self._right_header.setObjectName("section")
        right.addWidget(self._right_header)

        self._stock_list = QListWidget()
        self._stock_list.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self._stock_list.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self._stock_list.setIconSize(QSize(18, 18))
        self._stock_list.setStyleSheet("QListWidget::item { padding: 5px 4px; min-height: 22px; }")
        self._stock_list.model().rowsMoved.connect(self._on_reordered)
        self._stock_list.currentRowChanged.connect(self._update_toolbar_state)
        right.addWidget(self._stock_list, 1)

        toolbar = QHBoxLayout()
        self._add_engine_btn = QPushButton("Add Engine…")
        self._add_engine_btn.setIcon(stock_icon("Engine"))
        self._add_wagon_btn  = QPushButton("Add Wagon…")
        self._add_wagon_btn.setIcon(stock_icon("Wagon"))
        self._remove_btn     = QPushButton("Remove Selected")
        self._flip_btn       = QPushButton("Toggle Flip")
        self._save_btn       = QPushButton("Save Changes")
        self._save_btn.setObjectName("primary")

        self._add_engine_btn.clicked.connect(lambda: self._add_stock("Engine"))
        self._add_wagon_btn.clicked.connect(lambda: self._add_stock("Wagon"))
        self._remove_btn.clicked.connect(self._remove_selected)
        self._flip_btn.clicked.connect(self._toggle_flip)
        self._save_btn.clicked.connect(self._save)

        toolbar.addWidget(self._add_engine_btn)
        toolbar.addWidget(self._add_wagon_btn)
        toolbar.addWidget(self._remove_btn)
        toolbar.addWidget(self._flip_btn)
        toolbar.addStretch()
        toolbar.addWidget(self._save_btn)
        right.addLayout(toolbar)

        self._status_lbl = QLabel("")
        self._status_lbl.setWordWrap(True)
        self._status_lbl.setTextFormat(Qt.TextFormat.RichText)
        right.addWidget(self._status_lbl)

        body.addLayout(right, 1)
        root.addLayout(body, 1)

    # ── Entry point ──────────────────────────────────────────────────────

    def show_report(self, report: DependencyReport, act_path: Path | None = None) -> None:
        self._dirty = False
        self._current = None
        self._previous_row = None
        self._consist_list.clear()
        self._stock_list.clear()
        self._right_header.setText("Select a consist on the left")
        self._status_lbl.setText("")

        self._usages = self._editor.list_consists_for_report(report) if self._editor else []

        self._consist_list.blockSignals(True)
        for usage in self._usages:
            item = QListWidgetItem()
            item.setSizeHint(QSize(0, 54))
            self._consist_list.addItem(item)
            self._consist_list.setItemWidget(item, _make_consist_row_widget(usage))
        self._consist_list.blockSignals(False)

        if self._usages:
            self._consist_list.setCurrentRow(0)
        else:
            self._right_header.setText("This activity has no consists to edit")

        self._refresh_button_states()

    # ── Left pane selection ──────────────────────────────────────────────

    def _on_consist_selected(self, row: int) -> None:
        if row < 0 or row >= len(self._usages):
            return
        if self._dirty and not self._confirm_discard_if_dirty():
            self._consist_list.blockSignals(True)
            self._consist_list.setCurrentRow(self._previous_row if self._previous_row is not None else -1)
            self._consist_list.blockSignals(False)
            return

        self._previous_row = row
        self._dirty = False
        self._stock_list.clear()
        self._status_lbl.setText("")

        usage = self._usages[row]
        con = usage.consist
        if not con.found or not con.con_path or not self._editor:
            self._right_header.setText(f"{con.name}  —  consist file not found, cannot edit")
            self._current = None
            self._refresh_button_states()
            return

        self._current = self._editor.load(con.con_path)
        if self._current.parse_error:
            self._right_header.setText(f"{con.name}  —  {self._current.parse_error}")
            self._refresh_button_states()
            return

        self._right_header.setText(f"{self._current.name}  —  {self._current.file_path.name}")
        self._populate_stock_list(self._current.entries)
        self._refresh_button_states()

    def _populate_stock_list(self, entries: list[StockEntry]) -> None:
        self._stock_list.clear()
        for e in entries:
            found = self._stock_exists(e)
            item = QListWidgetItem(stock_icon(e.kind), stock_row_text(e, found))
            item.setData(Qt.ItemDataRole.UserRole, e)
            if not found:
                item.setForeground(QColor(theme.ERROR))
            self._stock_list.addItem(item)

    def _stock_exists(self, entry: StockEntry) -> bool:
        if not self._file_service:
            return True
        if entry.kind == "Engine":
            return self._file_service.engine_exists(entry.name, entry.folder)
        return self._file_service.wagon_exists(entry.name, entry.folder)

    # ── Toolbar / editing state ──────────────────────────────────────────

    def _refresh_button_states(self) -> None:
        can_edit = self._current is not None and not self._current.parse_error
        self._add_engine_btn.setEnabled(can_edit)
        self._add_wagon_btn.setEnabled(can_edit)
        self._save_btn.setEnabled(can_edit)
        self._stock_list.setEnabled(can_edit)
        self._update_toolbar_state()

    def _update_toolbar_state(self, *_args) -> None:
        can_edit = self._current is not None and not self._current.parse_error
        has_selection = can_edit and self._stock_list.currentRow() >= 0
        self._remove_btn.setEnabled(has_selection)
        item = self._stock_list.currentItem() if has_selection else None
        is_wagon = bool(item) and item.data(Qt.ItemDataRole.UserRole).kind == "Wagon"
        self._flip_btn.setEnabled(has_selection and is_wagon)

    def _mark_dirty(self) -> None:
        self._dirty = True

    def _on_reordered(self, *_args) -> None:
        self._mark_dirty()

    # ── Editing actions ──────────────────────────────────────────────────

    def _add_stock(self, kind: str) -> None:
        if not self._file_service or self._current is None:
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
        item.setText(stock_row_text(entry, self._stock_exists(entry)))
        self._mark_dirty()

    # ── Save ──────────────────────────────────────────────────────────────

    def _save(self) -> None:
        if not self._current or not self._editor:
            return
        entries = [
            self._stock_list.item(i).data(Qt.ItemDataRole.UserRole)
            for i in range(self._stock_list.count())
        ]
        if not entries:
            self._status_lbl.setText(
                f"<span style='color:{theme.WARNING};'>A consist must have at least one item</span>"
            )
            return

        con_path = self._current.file_path
        self._set_busy(True, "Saving consist, please wait…")
        self._worker = Worker(lambda progress=None: self._editor.save(con_path, entries))
        self._worker.succeeded.connect(self._on_save_done)
        self._worker.error.connect(self._on_save_error)
        self._worker.start()

    def _on_save_done(self, result) -> None:
        self._set_busy(False)
        color = theme.SUCCESS if result.success else theme.ERROR
        self._status_lbl.setText(f"<span style='color:{color};'>{result.message}</span>")
        if result.success and result.updated is not None:
            self._current = result.updated
            self._populate_stock_list(self._current.entries)
            self._dirty = False
            self._refresh_button_states()
            self.status_message.emit(result.message)

    def _on_save_error(self, msg: str) -> None:
        self._set_busy(False)
        self._status_lbl.setText(f"<span style='color:{theme.ERROR};'>Error: {msg}</span>")

    def _set_busy(self, busy: bool, message: str = "") -> None:
        self._back_btn.setEnabled(not busy)
        self._consist_list.setEnabled(not busy)
        if busy:
            for w in (self._add_engine_btn, self._add_wagon_btn, self._remove_btn,
                      self._flip_btn, self._save_btn, self._stock_list):
                w.setEnabled(False)
            self._overlay.start(message)
        else:
            self._overlay.stop()
            self._refresh_button_states()

    # ── Navigation ────────────────────────────────────────────────────────

    def _confirm_discard_if_dirty(self) -> bool:
        if not self._dirty:
            return True
        name = self._current.name if self._current else "this consist"
        reply = QMessageBox.question(
            self, "Discard changes?",
            f'You have unsaved changes to "{name}". Discard them?',
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        return reply == QMessageBox.StandardButton.Yes

    def _on_back(self) -> None:
        if not self._confirm_discard_if_dirty():
            return
        self._dirty = False
        self.back_requested.emit()
