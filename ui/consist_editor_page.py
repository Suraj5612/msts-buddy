from __future__ import annotations
from pathlib import Path

from PySide6.QtCore import Qt, QSize, Signal
from PySide6.QtWidgets import (
    QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QMessageBox,
    QPushButton, QVBoxLayout, QWidget,
)

from ui import theme
from ui.widgets import BusyOverlay, SectionTitle, Separator, Worker
from ui.shape_preview_widget import ShapePreviewWidget
from ui.consist_strip import ConsistStrip
from ui.consist_content_panel import ConsistContentPanel
from ui.stock_catalog_panel import StockCatalogPanel, section_label
from core.activity_checker import CheckStatus, DependencyReport
from core.consist_editor import ConsistEditor, ConsistUsage
from models.consist import OrderedConsist, StockEntry


_MARK = {
    CheckStatus.PASSED: "✓",
    CheckStatus.FAILED: "✗",
}

_COL_CONSISTS = 250
COL_CONTENT = 320
COL_CATALOG = 340


def _make_consist_row_widget(usage: ConsistUsage) -> QWidget:
    con = usage.consist
    w = QWidget()
    lay = QVBoxLayout(w)
    lay.setContentsMargins(8, 5, 8, 5)
    lay.setSpacing(1)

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
    """TSRE-style consist editor for the consists used by one specific activity.

    Left to right: the activity's consists · the selected consist's content ·
    the full stock library (type filter, search, Add Beg / Add Cur / Add End) ·
    a large preview of whichever stock is selected. The whole consist is drawn
    side-on along the bottom.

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
        self._previewer = None
        self._build_ui()
        self._overlay = BusyOverlay(self)
        self._refresh_button_states()

    def set_file_service(self, fs) -> None:
        self._file_service = fs
        self._catalog.set_file_service(fs)

    def set_consist_editor(self, editor: ConsistEditor) -> None:
        self._editor = editor

    def set_shape_previewer(self, previewer) -> None:
        self._previewer = previewer
        self._preview.set_previewer(previewer)
        self._strip.set_previewer(previewer)

    # ── UI ───────────────────────────────────────────────────────────────

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 20, 24, 14)
        root.setSpacing(10)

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
        body.setSpacing(14)

        # Column 1: consists used by this activity
        col1 = QVBoxLayout()
        col1.addWidget(section_label("CONSISTS"))
        self._consist_list = QListWidget()
        self._consist_list.setFixedWidth(_COL_CONSISTS)
        self._consist_list.currentRowChanged.connect(self._on_consist_selected)
        col1.addWidget(self._consist_list, 1)
        body.addLayout(col1)

        # Column 2: content of the selected consist
        self._content = ConsistContentPanel(COL_CONTENT)
        self._content.set_exists_fn(self._stock_exists)
        self._content.edited.connect(self._mark_dirty)
        self._content.current_entry_changed.connect(self._on_content_selected)
        body.addWidget(self._content)

        # Column 3: all stock + search + add buttons
        self._catalog = StockCatalogPanel(COL_CATALOG)
        self._catalog.add_requested.connect(self._on_add_requested)
        self._catalog.selection_changed.connect(self._on_catalog_selected)
        body.addWidget(self._catalog)

        # Column 4: large preview of the selected stock
        col4 = QVBoxLayout()
        col4.addWidget(section_label("PREVIEW"))
        self._preview = ShapePreviewWidget()
        self._preview.setMinimumWidth(380)
        col4.addWidget(self._preview)
        col4.addStretch()
        body.addLayout(col4, 1)
        root.addLayout(body, 1)

        # File row + save
        file_row = QHBoxLayout()
        file_lbl = QLabel("File Name:")
        file_lbl.setStyleSheet(f"color:{theme.TEXT_MUTED};")
        file_row.addWidget(file_lbl)
        self._file_lbl = QLabel("—")
        file_row.addWidget(self._file_lbl)
        file_row.addSpacing(18)
        self._status_lbl = QLabel("")
        self._status_lbl.setTextFormat(Qt.TextFormat.RichText)
        file_row.addWidget(self._status_lbl, 1)
        self._save_btn = QPushButton("Save Changes")
        self._save_btn.setObjectName("primary")
        self._save_btn.clicked.connect(self._save)
        file_row.addWidget(self._save_btn)
        root.addLayout(file_row)

        # Bottom: the whole consist, side-on and to scale
        self._strip = ConsistStrip()
        self._strip.bind_list(self._content.list_widget)
        root.addWidget(self._strip)

    # ── Entry point ──────────────────────────────────────────────────────

    def show_report(self, report: DependencyReport, act_path: Path | None = None) -> None:
        self._dirty = False
        self._current = None
        self._previous_row = None
        self._consist_list.clear()
        self._content.clear()
        self._content.set_title("Select a consist on the left")
        self._file_lbl.setText("—")
        self._status_lbl.setText("")

        self._usages = self._editor.list_consists_for_report(report) if self._editor else []

        self._consist_list.blockSignals(True)
        for usage in self._usages:
            item = QListWidgetItem()
            item.setSizeHint(QSize(0, 50))
            self._consist_list.addItem(item)
            self._consist_list.setItemWidget(item, _make_consist_row_widget(usage))
        self._consist_list.blockSignals(False)

        self._catalog.ensure_loaded()
        if self._usages:
            self._consist_list.setCurrentRow(0)
        else:
            self._content.set_title("This activity has no consists to edit")

        self._refresh_button_states()

    # ── Consist selection ────────────────────────────────────────────────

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
        self._content.clear()
        self._status_lbl.setText("")

        usage = self._usages[row]
        con = usage.consist
        if not con.found or not con.con_path or not self._editor:
            self._content.set_title(f"{con.name} — file not found")
            self._file_lbl.setText("—")
            self._current = None
            self._refresh_button_states()
            return

        self._current = self._editor.load(con.con_path)
        if self._current.parse_error:
            self._content.set_title(f"{con.name} — {self._current.parse_error}")
            self._file_lbl.setText(self._current.file_path.name)
            self._refresh_button_states()
            return

        self._content.set_title("CONSIST CONTENT")
        self._file_lbl.setText(self._current.file_path.name)
        self._content.set_entries(self._current.entries)
        self._refresh_button_states()
        self._content.select_first()

    def _stock_exists(self, entry: StockEntry) -> bool:
        if not self._file_service:
            return True
        if entry.kind == "Engine":
            return self._file_service.engine_exists(entry.name, entry.folder)
        return self._file_service.wagon_exists(entry.name, entry.folder)

    # ── Selection → preview / add ────────────────────────────────────────

    def _on_content_selected(self, entry: StockEntry | None) -> None:
        self._catalog.set_has_current(entry is not None)
        if entry is None:
            self._preview.clear()
        else:
            self._preview.show_stock(entry.kind, entry.name, entry.folder)

    def _on_catalog_selected(self, stock) -> None:
        if stock is not None:
            self._preview.show_stock(*stock)
        else:
            self._on_content_selected(self._content.current_entry())

    def _on_add_requested(self, position: str, kind: str, name: str, folder: str, qty: int) -> None:
        if self._current is None:
            return
        self._content.insert_stock(position, kind, name, folder, qty)

    # ── Editing state ────────────────────────────────────────────────────

    def _refresh_button_states(self) -> None:
        can_edit = self._current is not None and not self._current.parse_error
        self._save_btn.setEnabled(can_edit)
        self._content.set_editable(can_edit)
        self._catalog.set_editable(can_edit)

    def _mark_dirty(self) -> None:
        self._dirty = True

    # ── Save ──────────────────────────────────────────────────────────────

    def _save(self) -> None:
        if not self._current or not self._editor:
            return
        entries = self._content.entries()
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
            self._content.set_entries(self._current.entries)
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
            self._save_btn.setEnabled(False)
            self._content.set_editable(False)
            self._catalog.set_editable(False)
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
