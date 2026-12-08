from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QHBoxLayout, QLabel, QLineEdit, QMessageBox, QPushButton,
    QVBoxLayout, QWidget,
)

from ui import theme
from services.shape_service import ShapeLocator
from ui.widgets import BusyOverlay, SectionTitle, Separator, Worker
from ui.shape_preview_widget import ShapePreviewWidget
from ui.consist_strip import ConsistStrip
from ui.consist_content_panel import ConsistContentPanel
from ui.stock_catalog_panel import StockCatalogPanel, section_label
from ui.consist_editor_page import COL_CATALOG, COL_CONTENT
from core.consist_editor import ConsistEditor
from models.consist import StockEntry


class NewConsistPage(QWidget):
    """Build a brand-new consist from scratch, laid out like the Edit Consists
    page (minus the list of existing consists): consist content · all stock with
    search and Add Beg / Add Cur / Add End · large preview · whole-consist strip.
    Name it along the bottom and write it out as a new .con file in
    TRAINS\\CONSISTS."""

    status_message = Signal(str)
    back_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._file_service = None
        self._editor: ConsistEditor | None = None
        self._worker: Worker | None = None
        self._previewer = None
        self._dirty = False
        self._build_ui()
        self._overlay = BusyOverlay(self)

    def set_file_service(self, fs) -> None:
        self._file_service = fs
        self._catalog.set_file_service(fs)
        locator = ShapeLocator(fs) if fs else None
        self._content.set_file_fn(
            (lambda e: fs.stock_file(e.kind, e.name, e.folder)) if fs else (lambda _e: None))
        self._content.set_length_fn(
            (lambda e: locator.stock_length(e.kind, e.name, e.folder)) if locator
            else (lambda _e: None))
        if self.isVisible():
            self._catalog.ensure_loaded()

    def set_consist_editor(self, editor: ConsistEditor) -> None:
        self._editor = editor

    def set_shape_previewer(self, previewer) -> None:
        self._previewer = previewer
        self._preview.set_previewer(previewer)
        self._strip.set_previewer(previewer)

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self._catalog.ensure_loaded()     # lazy: scanning a big TRAINSET takes a moment

    # ── UI ───────────────────────────────────────────────────────────────

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 20, 24, 14)
        root.setSpacing(10)

        header_row = QHBoxLayout()
        header_row.addWidget(SectionTitle("New Consist", "Build a new consist from scratch"))
        header_row.addStretch()
        self._back_btn = QPushButton("← Back")
        self._back_btn.setObjectName("primary")
        self._back_btn.clicked.connect(self._on_back)
        header_row.addWidget(self._back_btn)
        root.addLayout(header_row)
        root.addWidget(Separator())

        body = QHBoxLayout()
        body.setSpacing(14)

        # Column 1: the consist being built
        self._content = ConsistContentPanel(COL_CONTENT)
        self._content.edited.connect(self._mark_dirty)
        self._content.current_entry_changed.connect(self._on_content_selected)
        self._content.set_editable(True)
        self._content.set_drop_mode("insert")     # drag stock in to add it
        body.addWidget(self._content)

        # Column 2: all stock + search + add buttons
        self._catalog = StockCatalogPanel(COL_CATALOG)
        self._catalog.add_requested.connect(self._on_add_requested)
        self._catalog.selection_changed.connect(self._on_catalog_selected)
        self._catalog.set_editable(True)
        body.addWidget(self._catalog)

        # Column 3: large preview of the selected stock
        col3 = QVBoxLayout()
        col3.addWidget(section_label("PREVIEW"))
        self._preview = ShapePreviewWidget()
        self._preview.setMinimumWidth(380)
        col3.addWidget(self._preview)
        col3.addStretch()
        body.addLayout(col3, 1)
        root.addLayout(body, 1)

        # Name row + create
        name_row = QHBoxLayout()
        name_row.setSpacing(8)
        file_lbl = QLabel("File Name:")
        file_lbl.setStyleSheet(f"color:{theme.TEXT_MUTED};")
        name_row.addWidget(file_lbl)
        self._name_edit = QLineEdit()
        self._name_edit.setPlaceholderText("e.g. 12301 Howrah Rajdhani")
        self._name_edit.textEdited.connect(self._mark_dirty)
        name_row.addWidget(self._name_edit, 1)
        display_lbl = QLabel("Display Name:")
        display_lbl.setStyleSheet(f"color:{theme.TEXT_MUTED};")
        name_row.addWidget(display_lbl)
        self._display_edit = QLineEdit()
        self._display_edit.setPlaceholderText("Shown in-game (defaults to the file name)")
        self._display_edit.textEdited.connect(self._mark_dirty)
        name_row.addWidget(self._display_edit, 1)
        self._create_btn = QPushButton("Create Consist")
        self._create_btn.setObjectName("primary")
        self._create_btn.clicked.connect(self._create)
        name_row.addWidget(self._create_btn)
        root.addLayout(name_row)

        self._status_lbl = QLabel("")
        self._status_lbl.setWordWrap(True)
        self._status_lbl.setTextFormat(Qt.TextFormat.RichText)
        root.addWidget(self._status_lbl)

        # Bottom: the whole consist, side-on and to scale
        self._strip = ConsistStrip()
        self._strip.bind_list(self._content.list_widget)
        self._strip.unit_menu_requested.connect(self._content.show_unit_menu)
        root.addWidget(self._strip)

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
        self._content.insert_stock(position, kind, name, folder, qty)

    def _mark_dirty(self, *_args) -> None:
        self._dirty = True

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
        entries = self._content.entries()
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
            self._content.clear()
            self.status_message.emit(result.message)

    def _on_create_error(self, msg: str) -> None:
        self._set_busy(False)
        self._status_lbl.setText(f"<span style='color:{theme.ERROR};'>Error: {msg}</span>")

    def _set_busy(self, busy: bool, message: str = "") -> None:
        self._back_btn.setEnabled(not busy)
        self._name_edit.setEnabled(not busy)
        self._display_edit.setEnabled(not busy)
        self._create_btn.setEnabled(not busy)
        self._content.set_editable(not busy)
        self._catalog.set_editable(not busy)
        if busy:
            self._overlay.start(message)
        else:
            self._overlay.stop()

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
