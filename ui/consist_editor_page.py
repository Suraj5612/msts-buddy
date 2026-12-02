from __future__ import annotations
from pathlib import Path

from PySide6.QtCore import Qt, QSize, Signal
from PySide6.QtWidgets import (
    QCheckBox, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QMessageBox,
    QPushButton, QSizePolicy, QVBoxLayout, QWidget,
)

from ui import theme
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
        self._set_elided(self._used, f"Used by: {used_by}")

        tip = [name, f"Broken — {health.problem}" if health.broken else "No problems found"]
        if health.missing:
            tip.append(_limited_lines(
                [f"{e.kind}: {e.name}  ({e.folder})" for e in health.missing]))
        tip.append("Used by:")
        tip.append(_limited_lines(self._usage.used_by))
        self.setToolTip("\n".join(tip))

    @staticmethod
    def _set_elided(label: QLabel, text: str) -> None:
        label.ensurePolished()   # apply the stylesheet font before measuring
        label.setTextFormat(Qt.TextFormat.PlainText)
        label.setText(label.fontMetrics().elidedText(
            text, Qt.TextElideMode.ElideRight, _COL_CONSISTS - 36))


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
        self._summary_lbl = QLabel("")
        col1.addWidget(self._summary_lbl)
        self._broken_only = QCheckBox("Show broken only")
        self._broken_only.toggled.connect(self._on_broken_only_toggled)
        col1.addWidget(self._broken_only)
        self._consist_list = QListWidget()
        self._consist_list.setFixedWidth(_COL_CONSISTS)
        self._consist_list.setStyleSheet(
            f"QListWidget::item {{ padding: 0; border-bottom: 1px solid {theme.BORDER}; }}"
            f"QListWidget::item:selected {{ background: {theme.SELECTION}; }}"
        )
        self._consist_list.currentRowChanged.connect(self._on_consist_selected)
        col1.addWidget(self._consist_list, 1)
        body.addLayout(col1)

        # Column 2: content of the selected consist
        self._content = ConsistContentPanel(COL_CONTENT)
        self._content.set_exists_fn(self._stock_exists)
        self._content.edited.connect(self._mark_dirty)
        self._content.current_entry_changed.connect(self._on_content_selected)
        self._content.unit_replaced.connect(
            lambda old, new: self._set_status(
                f"Replaced {old.name} with {new.name} — click Save Changes to keep it",
                theme.SUCCESS))
        body.addWidget(self._content)

        # Column 3: all stock + search + add buttons
        self._catalog = StockCatalogPanel(COL_CATALOG)
        self._catalog.add_requested.connect(self._on_add_requested)
        self._catalog.selection_changed.connect(self._on_catalog_selected)
        self._catalog.replace_requested.connect(self._on_replace_requested)
        self._catalog.enable_replace(True)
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
        self._health = [self._editor.check_health(u.consist) for u in self._usages]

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
        current = self._consist_list.currentRow()
        for row in range(min(self._consist_list.count(), len(self._health))):
            # The open consist stays visible even once it has been fixed.
            hidden = only_broken and not self._health[row].broken and row != current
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

        # Other consists in the list may be fixed now.
        if self._editor:
            for row, usage in enumerate(self._usages):
                if row != self._consist_list.currentRow():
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
