from __future__ import annotations

import html

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QHBoxLayout, QLabel, QLineEdit, QMessageBox, QPushButton,
    QVBoxLayout, QWidget,
)

from ui import theme
from ui.auto_builder_dialog import AutoBuilderDialog
from services.settings_service import SettingsService
from services.shape_service import ShapeLocator
from ui.widgets import BusyOverlay, SectionTitle, Separator, Worker
from ui.shape_preview_widget import ShapePreviewWidget
from ui.consist_strip import ConsistStrip
from ui.consist_content_panel import ConsistContentPanel
from ui.stock_catalog_panel import StockCatalogPanel, section_label
from ui.consist_editor_page import COL_CATALOG, COL_CONTENT
from core.consist_editor import ConsistEditor
from core.freight_builder import BuildError, FreightBuilder, FreightCatalog
from core.passenger_builder import PassengerBuilder, PassengerCatalog
from services.etrain_service import ETrainService
from models.consist import StockEntry


class NewConsistPage(QWidget):
    """Build a brand-new consist from scratch, laid out like the Edit Consists
    page (minus the list of existing consists): consist content · all stock with
    search and Add Beg / Add Cur / Add End · large preview · whole-consist strip.
    Name it along the bottom and write it out as a new .con file in
    TRAINS\\CONSISTS."""

    status_message = Signal(str)
    back_requested = Signal()
    stock_refreshed = Signal()      # disk caches were dropped: other pages are out of date

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._file_service = None
        self._editor: ConsistEditor | None = None
        self._worker: Worker | None = None
        self._previewer = None
        self._dirty = False
        self._locator = None
        self._freight_catalog: FreightCatalog | None = None
        self._passenger_catalog: PassengerCatalog | None = None
        self._build_ui()
        self._overlay = BusyOverlay(self)

    def set_file_service(self, fs) -> None:
        self._file_service = fs
        self._catalog.set_file_service(fs)
        locator = ShapeLocator(fs) if fs else None
        self._locator = locator
        self._freight_catalog = None       # stock may differ under a new root
        self._passenger_catalog = None
        self._builder_btn.setEnabled(fs is not None)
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

    # ── Refresh ──────────────────────────────────────────────────────────

    def refresh(self) -> None:
        """Pick up stock and consists added to the MSTS folder while the app is open."""
        if not self._file_service:
            return
        self._file_service.invalidate_cache()
        if self._previewer:
            self._previewer.clear_cache()
        self.mark_stale()
        self._content.recheck()
        self._catalog.ensure_loaded()
        self.stock_refreshed.emit()
        self.status_message.emit("Refreshed trainset and consists")

    def mark_stale(self) -> None:
        """Stock changed on disk: list it again when next shown."""
        self._freight_catalog = None       # the Auto Builder scans again too
        self._passenger_catalog = None
        if self._locator:
            self._locator.clear_cache()
        self._strip.forget_pictures()
        self._catalog.mark_stale()

    # ── UI ───────────────────────────────────────────────────────────────

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 20, 24, 14)
        root.setSpacing(10)

        header_row = QHBoxLayout()
        header_row.addWidget(SectionTitle("New Consist", "Build a new consist from scratch"))
        header_row.addStretch()
        self._builder_btn = QPushButton("⚡ Auto Builder")
        self._builder_btn.setToolTip(
            "Make consists automatically: a real passenger train by its number, or "
            "freight consists (one to review here, or many at once)")
        self._builder_btn.setEnabled(False)
        self._builder_btn.clicked.connect(self._open_auto_builder)
        header_row.addWidget(self._builder_btn)
        self._refresh_btn = QPushButton("⟳  Refresh")
        self._refresh_btn.setToolTip(
            "Look for engines, wagons and consists added since the app was opened.\n"
            "The consist you are building is kept.")
        self._refresh_btn.clicked.connect(self.refresh)
        header_row.addWidget(self._refresh_btn)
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

    # ── Auto Builder ───────────────────────────────────────────────────────

    def _open_auto_builder(self) -> None:
        if not self._file_service or not self._editor:
            return
        if self._freight_catalog is not None:
            self._show_auto_builder()
            return
        fs = self._file_service
        self._set_busy(True, "Looking through your trainset…")

        def scan(progress=None):
            engines, wagons = fs.list_all_engines(), fs.list_all_wagons()
            return (FreightCatalog.from_stock(engines, wagons),
                    PassengerCatalog.from_stock(engines, wagons))

        self._worker = Worker(scan)
        self._worker.succeeded.connect(self._on_catalog_ready)
        self._worker.error.connect(self._on_create_error)
        self._worker.start()

    def _on_catalog_ready(self, catalogs) -> None:
        self._set_busy(False)
        self._freight_catalog, self._passenger_catalog = catalogs
        self._show_auto_builder()

    def _show_auto_builder(self) -> None:
        # The dialog always opens with its defaults; earlier versions saved the
        # last choices here, so drop them.
        SettingsService.instance().remove("auto_builder")
        taken = self._file_service.get_consist_names_lower()
        dialog = AutoBuilderDialog(self._freight_catalog, self._passenger_catalog,
                                   {}, taken, self)
        if dialog.exec() != AutoBuilderDialog.DialogCode.Accepted:
            return
        if dialog.is_passenger:
            self._build_passenger(dialog.passenger_spec())
            return
        spec = dialog.spec()
        locator = self._locator
        builder = FreightBuilder(self._freight_catalog,
                                 lambda kind, name, folder: locator.stock_length(kind, name, folder))

        if not dialog.is_bulk:
            if self._content.count() and not self._confirm_replace_content():
                return
            self._set_busy(True, "Building the consist…")
            self._worker = Worker(lambda progress=None: builder.build(spec))
            self._worker.succeeded.connect(self._on_built)
            self._worker.error.connect(self._on_create_error)
            self._worker.start()
            return

        names = dialog.names()

        def build_all(progress=None):
            consists, failed = [], []
            for index, name in enumerate(names, 1):
                if progress:
                    progress(int(index * 50 / len(names)), f"Building {name}")
                try:
                    consists.append((name, builder.build(spec).entries))
                except BuildError as e:
                    failed.append(f"{name}: {e}")
            created, errors = self._editor.create_many(
                consists, lambda pct, msg: progress(50 + pct // 2, msg) if progress else None)
            return created, failed + errors

        self._set_busy(True, f"Creating {len(names)} consists…")
        self._worker = Worker(build_all)
        self._worker.progress.connect(
            lambda pct, msg: self._overlay.set_progress(pct, f"Creating consists…\n{msg}"))
        self._worker.succeeded.connect(self._on_bulk_done)
        self._worker.error.connect(self._on_create_error)
        self._worker.start()

    def _build_passenger(self, spec) -> None:
        if self._content.count() and not self._confirm_replace_content():
            return
        builder = PassengerBuilder(self._passenger_catalog)

        def build(progress=None):
            service = ETrainService()
            if progress:
                progress(10, f"Looking up train {spec.train_number} on etrain.info…")
            train = service.train(spec.train_number)
            if progress:
                progress(50, "Looking up its return train…")
            return_train = service.return_train(train)
            if progress:
                progress(90, "Choosing coaches…")
            return builder.build(spec, train, return_train), return_train

        self._set_busy(True, f"Building train {spec.train_number}…")
        self._worker = Worker(build)
        self._worker.progress.connect(lambda pct, msg: self._overlay.set_progress(pct, msg))
        self._worker.succeeded.connect(self._on_passenger_built)
        self._worker.error.connect(self._on_create_error)
        self._worker.start()

    def _on_passenger_built(self, result) -> None:
        built, return_train = result
        self._set_busy(False)
        self._content.set_entries(built.entries)
        self._content.select_first()
        self._dirty = True
        train = built.train
        name = f"{train.number} {train.name.title()}".strip()
        self._name_edit.setText(name)
        self._display_edit.setText(name)
        pair = (f" Return train: {return_train.number}." if return_train
                else " No return train found online, so only its own train boards were looked for.")
        color = theme.WARNING if built.skipped else theme.SUCCESS
        text = (f"Generated {name} ({train.origin} → {train.destination}): {built.summary}.{pair} "
                "Check it, change anything you like, then click Create Consist.")
        self._status_lbl.setText(f"<span style='color:{color};'>{html.escape(text)}</span>")

    def _confirm_replace_content(self) -> bool:
        reply = QMessageBox.question(
            self, "Replace this consist?",
            "The consist being built here will be replaced by the generated one. Continue?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        return reply == QMessageBox.StandardButton.Yes

    def _on_built(self, built) -> None:
        self._set_busy(False)
        self._content.set_entries(built.entries)
        self._content.select_first()
        self._dirty = True
        if not self._name_edit.text().strip():
            loco = built.entries[0].name
            wagons = next((e.name for e in reversed(built.entries[:-1]) if e.kind == "Wagon"), "")
            self._name_edit.setText(f"{loco} {wagons} {built.wagons}".strip())
        self._status_lbl.setText(
            f"<span style='color:{theme.SUCCESS};'>Generated: {built.summary}. "
            "Check it, change anything you like, then click Create Consist.</span>")

    def _on_bulk_done(self, result) -> None:
        self._set_busy(False)
        created, errors = result
        color = theme.SUCCESS if not errors else theme.WARNING
        text = f"Created {len(created)} consist{'s' if len(created) != 1 else ''}"
        if created:
            text += f": {created[0].stem}" + (f" … {created[-1].stem}" if len(created) > 1 else "")
        if errors:
            text += f". {len(errors)} could not be made: " + "; ".join(errors[:3])
            if len(errors) > 3:
                text += " …"
        self._status_lbl.setText(f"<span style='color:{color};'>{text}</span>")
        self.status_message.emit(text)

    def _set_busy(self, busy: bool, message: str = "") -> None:
        self._back_btn.setEnabled(not busy)
        self._refresh_btn.setEnabled(not busy)
        self._builder_btn.setEnabled(not busy and self._file_service is not None)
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
