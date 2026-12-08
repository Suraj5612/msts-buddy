from __future__ import annotations
from pathlib import Path

from PySide6.QtCore import Qt, QSize, QTimer, Signal
from PySide6.QtWidgets import (
    QCheckBox, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMessageBox,
    QPushButton, QSizePolicy, QSplitter, QVBoxLayout, QWidget,
)

from ui import theme
from services.settings_service import SettingsService
from services.shape_service import ShapeLocator
from ui.widgets import BusyOverlay, SectionTitle, Separator, Worker
from ui.shape_preview_widget import ShapePreviewWidget
from ui.consist_strip import ConsistStrip
from ui.consist_content_panel import ConsistContentPanel
from ui.stock_catalog_panel import StockCatalogPanel, section_label
from core.activity_checker import DependencyReport
from core.consist_editor import ConsistEditor, ConsistHealth, ConsistUsage
from models.consist import OrderedConsist, StockEntry


_COL_CONSISTS = 270
COL_CONTENT = 320
COL_CATALOG = 340

# Starting splitter sizes (px); the user can drag them and the result is saved.
_DEFAULT_COLUMNS = [230, 270, 300, 760]       # consists · content · stock · preview
_DEFAULT_ROWS = [600, 130]                    # editor · consist strip
_MIN_COLUMNS = [180, 260, 290, 300]
_LAYOUT_KEY = "consist_editor_layout"

_ROW_HEIGHT = 62
_TOOLTIP_LIMIT = 12


def _limited_lines(lines: list[str]) -> str:
    shown = lines[:_TOOLTIP_LIMIT]
    if len(lines) > len(shown):
        shown.append(f"… and {len(lines) - len(shown)} more")
    return "\n".join(f"  • {line}" for line in shown)


class _ConsistRow(QWidget):
    """One entry in the consist list: name, OK / broken status, and users."""

    def __init__(self, usage: ConsistUsage, health: ConsistHealth) -> None:
        super().__init__()
        self._usage = usage
        # Transparent so the list's selection highlight shows through.
        self.setStyleSheet("QWidget { background: transparent; }")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(8, 4, 8, 4)
        lay.setSpacing(0)

        self._name = QLabel()
        self._status = QLabel()
        self._used = QLabel()
        self._texts: dict[QLabel, str] = {}
        for label in (self._name, self._status, self._used):
            # Long text is elided rather than widening the column.
            label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            lay.addWidget(label)
        self._used.setStyleSheet(f"color:{theme.TEXT_MUTED}; font-size:11px;")
        self.set_health(health)

    def set_health(self, health: ConsistHealth) -> None:
        name = self._usage.consist.name
        used_by = ", ".join(self._usage.used_by)
        mark, color = ("✗", theme.ERROR) if health.broken else ("✓", theme.SUCCESS)

        self._name.setStyleSheet(
            f"color:{theme.ERROR if health.broken else theme.TEXT}; font-weight:600;")
        self._status.setStyleSheet(f"color:{color}; font-size:11px; font-weight:600;")
        self._set_elided(self._name, f"{mark}  {name}")
        self._set_elided(self._status,
                         f"BROKEN — {health.problem}" if health.broken else "OK")
        # The All Consists page lists files, not an activity's trains.
        self._set_elided(self._used, f"Used by: {used_by}" if used_by
                         else f"File: {self._usage.consist.filename}")

        tip = [name, f"Broken — {health.problem}" if health.broken else "No problems found"]
        if health.missing:
            tip.append(_limited_lines(
                [f"{e.kind}: {e.name}  ({e.folder})" for e in health.missing]))
        if self._usage.used_by:
            tip.append("Used by:")
            tip.append(_limited_lines(self._usage.used_by))
        else:
            tip.append(f"File: {self._usage.consist.filename}")
        self.setToolTip("\n".join(tip))

    def _set_elided(self, label: QLabel, text: str) -> None:
        self._texts[label] = text
        label.ensurePolished()   # apply the stylesheet font before measuring
        label.setTextFormat(Qt.TextFormat.PlainText)
        width = self.width() - 20 if self.width() > 60 else _COL_CONSISTS - 36
        label.setText(label.fontMetrics().elidedText(text, Qt.TextElideMode.ElideRight, width))

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        # The consists column can be dragged wider or narrower.
        for label, text in self._texts.items():
            self._set_elided(label, text)


# ── Consist Editor page ────────────────────────────────────────────────────────

class ConsistEditorPage(QWidget):
    """TSRE-style consist editor, in one of two modes.

    Left to right: the activity's consists · the selected consist's content ·
    the full stock library (type filter, search, Add Beg / Add Cur / Add End) ·
    a large preview of whichever stock is selected. The whole consist is drawn
    side-on along the bottom.

    Activity mode (default): reached via the Check Activity page's "Edit
    Consists" button and scoped to that activity's DependencyReport.

    All-consists mode (``all_consists=True``): its own sidebar entry, listing
    every .con file in TRAINS\\CONSISTS. The list is loaded in the background
    the first time the page is shown after services are (re)built, and again
    on Reload."""

    status_message = Signal(str)
    back_requested = Signal()

    def __init__(self, parent: QWidget | None = None, *, all_consists: bool = False) -> None:
        super().__init__(parent)
        self._all_mode = all_consists
        self._needs_load = all_consists
        self._file_service = None
        self._editor: ConsistEditor | None = None
        self._usages: list[ConsistUsage] = []
        self._health: list[ConsistHealth] = []   # parallel to _usages
        self._current: OrderedConsist | None = None
        self._previous_row: int | None = None
        self._dirty = False
        self._worker: Worker | None = None
        self._previewer = None
        self._stock_fixer = None
        self._build_ui()
        self._overlay = BusyOverlay(self)
        self._refresh_button_states()

    def set_file_service(self, fs) -> None:
        self._file_service = fs
        self._catalog.set_file_service(fs)
        locator = ShapeLocator(fs) if fs else None
        self._content.set_length_fn(
            (lambda e: locator.stock_length(e.kind, e.name, e.folder)) if locator
            else (lambda _e: None))

    def set_consist_editor(self, editor: ConsistEditor) -> None:
        self._editor = editor
        if self._all_mode:
            # New services mean a possibly different MSTS folder: reload on next show.
            self._needs_load = True
            if self.isVisible():
                self.load_all()

    def set_stock_fixer(self, fixer) -> None:
        """Enables "Replace all in all consists" (edits other .con files)."""
        self._stock_fixer = fixer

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
        if self._all_mode:
            header_row.addWidget(SectionTitle(
                "All Consists", "Every consist in TRAINS\\CONSISTS — pick any one to edit"))
        else:
            header_row.addWidget(SectionTitle("Edit Consists", "Consists used by the last-checked activity"))
        header_row.addStretch()
        if self._all_mode:
            self._back_btn = QPushButton("⟳  Reload")
            self._back_btn.setToolTip("Re-read every consist file from disk")
            self._back_btn.clicked.connect(self._on_reload)
        else:
            self._back_btn = QPushButton("← Back to Check")
            self._back_btn.setObjectName("primary")
            self._back_btn.clicked.connect(self._on_back)
        header_row.addWidget(self._back_btn)
        root.addLayout(header_row)
        root.addWidget(Separator())

        # Columns sit in a splitter: drag the bars between them to resize.
        body = QSplitter(Qt.Orientation.Horizontal)
        body.setChildrenCollapsible(False)

        # Column 1: consists used by this activity
        col1_host = QWidget()
        col1 = QVBoxLayout(col1_host)
        col1.setContentsMargins(0, 0, 0, 0)
        col1.addWidget(section_label("CONSISTS"))
        self._summary_lbl = QLabel("")
        col1.addWidget(self._summary_lbl)
        self._broken_only = QCheckBox("Show broken only")
        self._broken_only.toggled.connect(self._on_broken_only_toggled)
        col1.addWidget(self._broken_only)
        self._search = QLineEdit()
        self._search.setPlaceholderText("Search consists…")
        self._search.setClearButtonEnabled(True)
        self._search.textChanged.connect(lambda _t: self._apply_filter())
        col1.addWidget(self._search)
        self._consist_list = QListWidget()
        self._consist_list.setStyleSheet(
            f"QListWidget::item {{ padding: 0; border-bottom: 1px solid {theme.BORDER}; }}"
            f"QListWidget::item:selected {{ background: {theme.SELECTION}; }}"
        )
        self._consist_list.currentRowChanged.connect(self._on_consist_selected)
        col1.addWidget(self._consist_list, 1)
        body.addWidget(col1_host)

        # Column 2: content of the selected consist
        self._content = ConsistContentPanel(COL_CONTENT)
        self._content.set_exists_fn(self._stock_exists)
        self._content.edited.connect(self._mark_dirty)
        self._content.current_entry_changed.connect(self._on_content_selected)
        self._content.unit_replaced.connect(
            lambda old, new: self._set_status(
                f"Replaced {old.name} with {new.name} — click Save Changes to keep it",
                theme.SUCCESS))
        self._content.setMinimumWidth(_MIN_COLUMNS[1])
        self._content.setMaximumWidth(16777215)
        body.addWidget(self._content)

        # Column 3: all stock + search + add buttons
        self._catalog = StockCatalogPanel(COL_CATALOG)
        self._catalog.add_requested.connect(self._on_add_requested)
        self._catalog.selection_changed.connect(self._on_catalog_selected)
        self._catalog.replace_requested.connect(self._on_replace_requested)
        self._catalog.enable_replace(True)
        self._catalog.setMinimumWidth(_MIN_COLUMNS[2])
        self._catalog.setMaximumWidth(16777215)
        body.addWidget(self._catalog)

        # Column 4: large preview of the selected stock, filling its column
        col4_host = QWidget()
        col4 = QVBoxLayout(col4_host)
        col4.setContentsMargins(0, 0, 0, 0)
        col4.addWidget(section_label("PREVIEW"))
        self._preview = ShapePreviewWidget(fill=True)
        col4.addWidget(self._preview, 1)
        body.addWidget(col4_host)
        col1_host.setMinimumWidth(_MIN_COLUMNS[0])
        col4_host.setMinimumWidth(_MIN_COLUMNS[3])
        for i in range(4):
            body.setStretchFactor(i, 1 if i == 3 else 0)   # extra width goes to the preview

        top = QWidget()
        top_lay = QVBoxLayout(top)
        top_lay.setContentsMargins(0, 0, 0, 6)
        top_lay.setSpacing(10)
        top_lay.addWidget(body, 1)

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
        top_lay.addLayout(file_row)

        # Bottom: the whole consist, side-on and to scale. Drag the bar above
        # it to make it shorter (it scales down) and give the preview room.
        self._strip = ConsistStrip()
        self._strip.make_resizable()
        self._strip.bind_list(self._content.list_widget)

        rows = QSplitter(Qt.Orientation.Vertical)
        rows.setChildrenCollapsible(False)
        rows.addWidget(top)
        rows.addWidget(self._strip)
        rows.setStretchFactor(0, 1)
        rows.setStretchFactor(1, 0)
        root.addWidget(rows, 1)

        self._columns, self._rows = body, rows
        for splitter in (body, rows):
            splitter.setHandleWidth(7)
            splitter.setStyleSheet(
                f"QSplitter::handle {{ background: {theme.BORDER}; margin: 0 2px; }}"
                f"QSplitter::handle:vertical {{ margin: 2px 0; }}"
                f"QSplitter::handle:hover {{ background: {theme.ACCENT_HOVER}; }}")
            splitter.splitterMoved.connect(lambda *_a: self._save_layout_timer.start())
        self._save_layout_timer = QTimer(self)
        self._save_layout_timer.setSingleShot(True)
        self._save_layout_timer.setInterval(400)
        self._save_layout_timer.timeout.connect(self._save_layout)
        self._restore_layout()

    # ── Splitter sizes (shared by Edit Consists and All Consists) ────────

    def _restore_layout(self) -> None:
        saved = SettingsService.instance().get(_LAYOUT_KEY) or {}
        cols, rows = saved.get("columns"), saved.get("rows")
        ok = lambda v, n: isinstance(v, list) and len(v) == n and all(isinstance(x, int) and x > 0 for x in v)
        self._columns.setSizes(cols if ok(cols, 4) else _DEFAULT_COLUMNS)
        self._rows.setSizes(rows if ok(rows, 2) else _DEFAULT_ROWS)

    def _save_layout(self) -> None:
        SettingsService.instance().set(
            _LAYOUT_KEY, {"columns": self._columns.sizes(), "rows": self._rows.sizes()})

    def showEvent(self, event) -> None:  # noqa: N802
        # The other consist page may have saved a new layout meanwhile.
        if not self._save_layout_timer.isActive():
            self._restore_layout()
        super().showEvent(event)
        if self._all_mode and self._needs_load:
            self.load_all()

    # ── Entry point ──────────────────────────────────────────────────────

    def show_report(self, report: DependencyReport, act_path: Path | None = None) -> None:
        usages = self._editor.list_consists_for_report(report) if self._editor else []
        health = [self._editor.check_health(u.consist) for u in usages]
        self._populate(usages, health, "This activity has no consists to edit")

    # ── All Consists mode ────────────────────────────────────────────────

    def load_all(self) -> None:
        """Read every consist on disk in the background, then list them."""
        if not self._all_mode:
            return
        if not self._editor:
            self._populate([], [], "Set your MSTS folder in Settings first")
            return
        if self._worker is not None and self._worker.isRunning():
            return
        self._needs_load = False
        editor = self._editor
        self._set_busy(True, "Reading all consists, please wait…")
        self._worker = Worker(lambda progress=None: editor.list_all_consists(progress))
        self._worker.progress.connect(
            lambda pct, name: self._overlay.set_progress(
                pct, f"Reading all consists, please wait…\n{name}"))
        self._worker.succeeded.connect(self._on_all_loaded)
        self._worker.error.connect(self._on_load_all_error)
        self._worker.start()

    def _on_all_loaded(self, rows) -> None:
        self._set_busy(False)
        self._populate([u for u, _h in rows], [h for _u, h in rows],
                       "No consist files found in TRAINS\\CONSISTS")
        broken = sum(h.broken for _u, h in rows)
        self.status_message.emit(
            f"Loaded {len(rows)} consists" + (f" — {broken} broken" if broken else ""))

    def _on_load_all_error(self, msg: str) -> None:
        self._set_busy(False)
        self._needs_load = True
        self._populate([], [], "Could not read the consists folder")
        self._set_status(f"Error: {msg}", theme.ERROR)

    def _on_reload(self) -> None:
        if not self._confirm_discard_if_dirty():
            return
        self._dirty = False
        self.load_all()

    # ── Shared list population ───────────────────────────────────────────

    def _populate(self, usages: list[ConsistUsage], health: list[ConsistHealth],
                  empty_message: str) -> None:
        self._dirty = False
        self._current = None
        self._previous_row = None
        self._consist_list.clear()
        self._content.clear()
        self._content.set_title("Select a consist on the left")
        self._file_lbl.setText("—")
        self._status_lbl.setText("")

        self._usages = usages
        self._health = health

        self._broken_only.blockSignals(True)
        self._broken_only.setChecked(False)
        self._broken_only.blockSignals(False)

        self._consist_list.blockSignals(True)
        for usage, health in zip(self._usages, self._health):
            item = QListWidgetItem()
            item.setSizeHint(QSize(0, _ROW_HEIGHT))
            self._consist_list.addItem(item)
            self._consist_list.setItemWidget(item, _ConsistRow(usage, health))
        self._consist_list.blockSignals(False)
        self._update_summary()

        self._catalog.ensure_loaded()
        if self._usages:
            self._consist_list.setCurrentRow(0)
        else:
            self._content.set_title(empty_message)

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

        con = self._usages[row].consist
        con_path = self._health[row].con_path
        if not con_path or not con_path.exists() or not self._editor:
            self._content.set_title(f"{con.name} — file not found")
            self._file_lbl.setText("—")
            self._current = None
            self._refresh_button_states()
            self._apply_filter()
            return

        self._current = self._editor.load(con_path)
        self._set_health(row, self._editor.health_of(self._current))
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
        return self._editor.stock_exists(entry) if self._editor else True

    # ── Broken / OK status ───────────────────────────────────────────────

    def _set_health(self, row: int, health: ConsistHealth) -> None:
        self._health[row] = health
        widget = self._consist_list.itemWidget(self._consist_list.item(row))
        if isinstance(widget, _ConsistRow):
            widget.set_health(health)
        self._update_summary()

    def _update_summary(self) -> None:
        total = len(self._health)
        broken = sum(h.broken for h in self._health)
        if not total:
            text, color = "", theme.TEXT_MUTED
        elif broken:
            text, color = f"✗  {broken} of {total} broken", theme.ERROR
        else:
            text, color = f"✓  All {total} OK", theme.SUCCESS
        self._summary_lbl.setText(text)
        self._summary_lbl.setStyleSheet(f"color:{color}; font-size:12px; font-weight:600;")
        # Stays usable while ticked, so it can always be un-ticked.
        self._broken_only.setEnabled(broken > 0 or self._broken_only.isChecked())
        self._apply_filter()

    def _apply_filter(self) -> None:
        only_broken = self._broken_only.isChecked()
        needle = self._search.text().strip().casefold()
        current = self._consist_list.currentRow()
        for row in range(min(self._consist_list.count(), len(self._health))):
            # The open consist stays visible even once it has been fixed.
            consist = self._usages[row].consist
            unmatched = bool(needle) and needle not in consist.name.casefold() \
                and needle not in consist.filename.casefold()
            hidden = row != current and (unmatched or (only_broken and not self._health[row].broken))
            self._consist_list.setRowHidden(row, hidden)

    def _on_broken_only_toggled(self, checked: bool) -> None:
        current = self._consist_list.currentRow()
        if checked and not (0 <= current < len(self._health) and self._health[current].broken):
            first = next((i for i, h in enumerate(self._health) if h.broken), None)
            if first is not None:
                self._consist_list.setCurrentRow(first)
        self._update_summary()

    # ── Selection → preview / add ────────────────────────────────────────

    def _on_content_selected(self, entry: StockEntry | None) -> None:
        self._catalog.set_has_current(entry is not None)
        self._catalog.set_replace_target(entry)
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

    # ── Replace all (right-click on a stock item) ────────────────────────

    def _on_replace_requested(self, scope: str, kind: str, name: str, folder: str) -> None:
        old = self._content.current_entry()
        if self._current is None or old is None:
            return
        if scope == "consist":
            count = self._content.replace_matching(old, kind, name, folder)
            self._set_status(
                f"Replaced {count} × {old.name} with {name} — click Save Changes to keep it",
                theme.SUCCESS)
            return

        if not self._stock_fixer or kind != old.kind:
            return
        reply = QMessageBox.question(
            self, "Replace in all consists",
            f"Replace every {old.name}\n({old.folder})\n\nwith {name}\n({folder})\n\n"
            "in all consist files that use it? A backup is saved first.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.Yes)
        if reply != QMessageBox.StandardButton.Yes:
            return

        # Unsaved edits to the open consist are kept: the swap is made in it too.
        was_dirty = self._dirty
        self._content.replace_matching(old, kind, name, folder)
        fixer = self._stock_fixer
        self._set_busy(True, "Replacing in all consists, please wait…")
        self._worker = Worker(lambda progress=None: fixer.replace_in_all_consists(
            old_name=old.name, old_folder=old.folder, new_name=name, new_folder=folder,
            kind=kind.lower()))
        self._worker.succeeded.connect(lambda result: self._on_replace_all_done(result, was_dirty))
        self._worker.error.connect(self._on_save_error)
        self._worker.start()

    def _on_replace_all_done(self, result, was_dirty: bool) -> None:
        self._set_busy(False)
        files = len(result.updated)
        if result.success:
            message = f"Replaced in {files} consist file{'s' if files != 1 else ''}"
            if result.errors:
                message += f"; {len(result.errors)} could not be written"
            self._set_status(message, theme.WARNING if result.errors else theme.SUCCESS)
            self.status_message.emit(message)
        else:
            self._set_status(result.message, theme.WARNING)

        # Other consists in the list may be fixed now. In All Consists mode,
        # re-reading every file here would freeze the UI: recheck only the
        # files the replace touched.
        if self._editor:
            changed = {str(n).casefold() for n in result.updated}
            for row, usage in enumerate(self._usages):
                if row == self._consist_list.currentRow():
                    continue
                if self._all_mode and usage.consist.filename.casefold() not in changed:
                    continue
                self._set_health(row, self._editor.check_health(usage.consist))
        # The open consist's file changed on disk too; with no other unsaved
        # edits, reload it so the page matches the file.
        if not was_dirty and self._current is not None and self._editor:
            row = self._consist_list.currentRow()
            current_row = self._content.current_row()
            self._current = self._editor.load(self._current.file_path)
            self._content.set_entries(self._current.entries)
            self._dirty = False
            if 0 <= row < len(self._health):
                self._set_health(row, self._editor.health_of(self._current))
            if self._content.count():
                self._content.list_widget.setCurrentRow(
                    min(max(current_row, 0), self._content.count() - 1))
        self._refresh_button_states()

    def _set_status(self, text: str, color: str) -> None:
        self._status_lbl.setText(f"<span style='color:{color};'>{text}</span>")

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
            row = self._consist_list.currentRow()
            if self._editor and 0 <= row < len(self._health):
                self._set_health(row, self._editor.health_of(self._current))
            self.status_message.emit(result.message)

    def _on_save_error(self, msg: str) -> None:
        self._set_busy(False)
        self._status_lbl.setText(f"<span style='color:{theme.ERROR};'>Error: {msg}</span>")

    def _set_busy(self, busy: bool, message: str = "") -> None:
        self._back_btn.setEnabled(not busy)
        self._consist_list.setEnabled(not busy)
        self._search.setEnabled(not busy)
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
