from __future__ import annotations
from pathlib import Path

from PySide6.QtCore import QRect, Qt, QSize, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QStyle, QStyledItemDelegate, QStyleOptionViewItem, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMessageBox,
    QMenu, QPushButton, QSizePolicy, QSplitter, QVBoxLayout, QWidget,
)

from ui import theme
from services.settings_service import SettingsService
from services.shape_service import ShapeLocator
from ui.widgets import BusyOverlay, SectionTitle, Separator, Worker
from ui.preview_jobs import PreviewJobs
from ui.shape_preview_widget import ShapePreviewWidget
from ui.consist_strip import ConsistStrip
from ui.consist_content_panel import ConsistContentPanel
from ui.stock_catalog_panel import StockCatalogPanel, section_label
from core.activity_checker import DependencyReport
from core.auto_fixer import AutoFixer
from core.tboard_replacer import TBoardReplacer, TBoardResult
from ui.auto_fix_dialog import AutoFixConfirmDialog, AutoFixResultDialog
from ui.tboard_dialog import ActivityTBoardDialog, TBoardDialog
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


_ROW_ROLE = Qt.ItemDataRole.UserRole + 1      # (name line, status line, used line, broken)


def _row_data(usage: ConsistUsage, health: ConsistHealth) -> tuple[tuple, str]:
    """The three text lines of a consist row, and its tooltip."""
    name = usage.consist.name
    used_by = ", ".join(usage.used_by)
    mark = "✗" if health.broken else "✓"
    lines = (f"{mark}  {name}",
             f"BROKEN — {health.problem}" if health.broken else "OK",
             # The All Consists page lists files, not an activity's trains.
             f"Used by: {used_by}" if used_by else f"File: {usage.consist.filename}",
             health.broken)
    tip = [name, f"Broken — {health.problem}" if health.broken else "No problems found"]
    if health.missing:
        tip.append(_limited_lines([f"{e.kind}: {e.name}  ({e.folder})" for e in health.missing]))
    if usage.used_by:
        tip.append("Used by:")
        tip.append(_limited_lines(usage.used_by))
    else:
        tip.append(f"File: {usage.consist.filename}")
    return lines, "\n".join(tip)


class _ConsistRowDelegate(QStyledItemDelegate):
    """Paints one consist row (name, OK / broken status, users) straight onto
    the list. A widget per row took over a minute to build for a few
    thousand consists; painting only the visible rows is instant."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._name_font = QFont()
        self._name_font.setWeight(QFont.Weight.DemiBold)
        self._small_bold = QFont()
        self._small_bold.setPixelSize(11)
        self._small_bold.setWeight(QFont.Weight.DemiBold)
        self._small = QFont()
        self._small.setPixelSize(11)

    def sizeHint(self, option, index) -> QSize:  # noqa: N802
        return QSize(0, _ROW_HEIGHT)

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index) -> None:
        # Background, selection and the bottom border come from the stylesheet.
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        opt.text = ""
        widget = opt.widget
        style = widget.style() if widget else QApplication.style()
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem, opt, painter, widget)

        data = index.data(_ROW_ROLE)
        if not data:
            return
        name, status, used, broken = data
        rect = option.rect.adjusted(8, 4, -8, -4)
        third = rect.height() / 3
        rows = (
            (name, self._name_font, theme.ERROR if broken else theme.TEXT),
            (status, self._small_bold, theme.ERROR if broken else theme.SUCCESS),
            (used, self._small, theme.TEXT_MUTED),
        )
        painter.save()
        for i, (text, font, color) in enumerate(rows):
            painter.setFont(font)
            painter.setPen(QColor(color))
            line = QRect(rect.left(), int(rect.top() + i * third), rect.width(), int(third))
            elided = QFontMetrics(font).elidedText(text, Qt.TextElideMode.ElideRight, line.width())
            painter.drawText(line, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, elided)
        painter.restore()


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
    on Refresh."""

    status_message = Signal(str)
    back_requested = Signal()
    stock_refreshed = Signal()      # disk caches were dropped: other pages are out of date

    def __init__(self, parent: QWidget | None = None, *, all_consists: bool = False) -> None:
        super().__init__(parent)
        self._all_mode = all_consists
        self._needs_load = all_consists
        self._stale = False             # another page refreshed: re-read when shown
        self._locator = None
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
        self._auto_fixer: AutoFixer | None = None
        self._tboard_replacer: TBoardReplacer | None = None
        # Consists are read in the background; only the latest one asked for is shown.
        self._loader = PreviewJobs(threads=1, parent=self)
        self._loader.done.connect(self._on_loader_done)
        self._load_gen = 0
        self._load_unit = 0             # unit to select once loaded
        self._lengths_queued = False
        self._known_stock: dict[tuple[str, str, str], bool] = {}   # of the open consist
        self._build_ui()
        self._overlay = BusyOverlay(self)
        self._refresh_button_states()

    def set_file_service(self, fs) -> None:
        self._file_service = fs
        self._catalog.set_file_service(fs)
        locator = ShapeLocator(fs) if fs else None
        self._locator = locator
        self._known_stock = {}
        self._content.set_file_fn(
            (lambda e: fs.stock_file(e.kind, e.name, e.folder)) if fs else (lambda _e: None))
        self._content.set_length_fn(
            (lambda e: self._unit_length(locator, e)) if locator else (lambda _e: None))

    def _unit_length(self, locator: ShapeLocator, entry: StockEntry) -> float | None:
        """A unit's length if already known; otherwise it is read in the background."""
        if locator.length_known(entry.kind, entry.name, entry.folder):
            return locator.stock_length(entry.kind, entry.name, entry.folder)
        if not self._lengths_queued:
            self._lengths_queued = True
            QTimer.singleShot(0, self._read_lengths)     # once all rows are in
        return None

    def _read_lengths(self) -> None:
        self._lengths_queued = False
        locator, gen = self._locator, self._load_gen
        stock = {(e.kind, e.name, e.folder) for e in self._content.entries()}
        if not locator or not stock:
            return

        def job(_emit):
            for key in stock:
                if gen != self._load_gen:      # another consist was opened
                    return
                locator.stock_length(*key)

        self._loader.submit(("lengths", gen), job, wanted=lambda: gen == self._load_gen)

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

    def set_auto_fixer(self, auto_fixer: AutoFixer | None) -> None:
        """Enables the Auto Fix button for the open consist."""
        self._auto_fixer = auto_fixer
        self._refresh_button_states()

    def set_tboard_replacer(self, replacer: TBoardReplacer | None) -> None:
        """Enables the T-Board Replacer button: for the activity's consists, or
        (All Consists) for the open one."""
        self._tboard_replacer = replacer
        self._refresh_button_states()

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
        self._refresh_btn = QPushButton("⟳  Refresh")
        self._refresh_btn.setToolTip(
            "Look for consists, engines and wagons added since the app was opened.\n"
            "Unsaved changes to the open consist are kept.")
        self._refresh_btn.clicked.connect(self.refresh)
        header_row.addWidget(self._refresh_btn)
        if not self._all_mode:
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
        self._consist_list.setItemDelegate(_ConsistRowDelegate(self._consist_list))
        self._consist_list.setUniformItemSizes(True)
        self._consist_list.currentRowChanged.connect(self._on_consist_selected)
        col1.addWidget(self._consist_list, 1)
        body.addWidget(col1_host)

        # Column 2: content of the selected consist
        self._content = ConsistContentPanel(COL_CONTENT)
        self._content.set_exists_fn(self._stock_exists)
        self._content.edited.connect(self._mark_dirty)
        self._content.edited.connect(self._update_fix_buttons)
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
        self._auto_fix_btn = QPushButton("⚡  Auto Fix")
        self._auto_fix_btn.setToolTip(
            "Replace this consist's missing engines and wagons with matching stock "
            "from your trainset. Nothing is saved until you click Save Changes.")
        self._auto_fix_btn.clicked.connect(self._run_auto_fix)
        file_row.addWidget(self._auto_fix_btn)
        self._tboard_btn = QPushButton("T-Board Replacer")
        if self._all_mode:
            self._tboard_btn.setToolTip(
                "Replace this consist's generic LHB / ICF coaches with coaches carrying a "
                "train's own boards. Available when nothing in the consist is missing. "
                "Nothing is saved until you click Save Changes.")
            self._tboard_btn.clicked.connect(self._run_tboard)
        else:
            self._tboard_btn.setToolTip(
                "Put train boards on the coaches of all this activity's consists, or remove them")
            menu = QMenu(self._tboard_btn)
            menu.addAction("T-Boards → Generic coaches", lambda: self._start_activity_tboard(False))
            menu.addAction("Generic coaches → T-Boards", lambda: self._start_activity_tboard(True))
            self._tboard_btn.setMenu(menu)
        file_row.addWidget(self._tboard_btn)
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
        self._strip.unit_menu_requested.connect(self._content.show_unit_menu)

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
        elif self._stale:
            self._reload_lists()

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

    # ── Refresh ──────────────────────────────────────────────────────────

    def refresh(self) -> None:
        """Pick up stock and consists added to the MSTS folder while the app
        is open. The open consist, and unsaved edits to it, are kept."""
        if not self._file_service or not self._editor:
            return
        if self._worker is not None and self._worker.isRunning():
            return
        self._file_service.invalidate_cache()
        if self._previewer:
            self._previewer.clear_cache()
        self.mark_stale()
        self._reload_lists()
        self.stock_refreshed.emit()

    def mark_stale(self) -> None:
        """Files changed on disk: read them again when next shown."""
        self._stale = True
        self._known_stock = {}
        if self._locator:
            self._locator.clear_cache()
        self._strip.forget_pictures()
        self._catalog.mark_stale()

    def _reload_lists(self) -> None:
        """Re-read the consist list and the stock list in the background."""
        if not self._editor or (self._worker is not None and self._worker.isRunning()):
            return
        self._stale = False
        self._needs_load = False
        self._catalog.ensure_loaded()
        editor, usages = self._editor, list(self._usages)
        if self._all_mode:
            job = lambda progress=None: editor.list_all_consists(progress)
        else:
            job = lambda progress=None: [(u, editor.check_health(u.consist)) for u in usages]
        self._set_busy(True, "Refreshing, please wait…")
        self._worker = Worker(job)
        self._worker.progress.connect(
            lambda pct, name: self._overlay.set_progress(pct, f"Refreshing, please wait…\n{name}"))
        self._worker.succeeded.connect(self._on_refreshed)
        self._worker.error.connect(self._on_refresh_error)
        self._worker.start()

    def _on_refreshed(self, rows) -> None:
        self._set_busy(False)
        row = self._consist_list.currentRow()
        key = self._usages[row].consist.name.casefold() if 0 <= row < len(self._usages) else None
        target = next((i for i, (u, _h) in enumerate(rows) if u.consist.name.casefold() == key), None)
        if self._dirty and (target is None or rows[target][1].con_path is None):
            # The file being edited is gone: leave everything as it is.
            self._content.recheck()
            self._set_status("This consist's file no longer exists, so the list was not refreshed. "
                             "Your unsaved changes are still here.", theme.WARNING)
            return
        unit = self._content.current_row()
        edits, current = (self._content.entries(), self._current) if self._dirty else (None, None)

        self._populate([u for u, _h in rows], [h for _u, h in rows],
                       "No consist files found in TRAINS\\CONSISTS" if self._all_mode
                       else "This activity has no consists to edit",
                       select_row=target or 0, keep_filter=True)
        if edits is not None:
            self._load_gen += 1            # keep the edits, not the file's content
            self._content.set_title("CONSIST CONTENT")
            self._file_lbl.setText(current.file_path.name)
            self._current = current
            self._content.set_entries(edits)
            self._dirty = True
            self._refresh_button_states()
            if target is not None and self._content.count():
                self._content.list_widget.setCurrentRow(
                    min(max(unit, 0), self._content.count() - 1))
        elif target is not None:
            self._load_unit = max(unit, 0)
        item = self._consist_list.currentItem()
        if item is not None:
            self._consist_list.scrollToItem(item)
        broken = sum(h.broken for h in self._health)
        self.status_message.emit(
            f"Refreshed trainset and {len(rows)} consists" + (f" — {broken} broken" if broken else ""))

    def _on_refresh_error(self, msg: str) -> None:
        self._set_busy(False)
        self._stale = True
        self._set_status(f"Could not refresh: {msg}", theme.ERROR)

    # ── Shared list population ───────────────────────────────────────────

    def _populate(self, usages: list[ConsistUsage], health: list[ConsistHealth],
                  empty_message: str, select_row: int = 0, keep_filter: bool = False) -> None:
        self._load_gen += 1
        self._known_stock = {}
        self._dirty = False
        self._stale = False
        self._current = None
        self._previous_row = None
        self._consist_list.clear()
        self._content.clear()
        self._content.set_title("Select a consist on the left")
        self._file_lbl.setText("—")
        self._status_lbl.setText("")

        self._usages = usages
        self._health = health

        if not keep_filter:
            self._broken_only.blockSignals(True)
            self._broken_only.setChecked(False)
            self._broken_only.blockSignals(False)

        self._consist_list.blockSignals(True)
        self._consist_list.setUpdatesEnabled(False)
        for usage, health in zip(self._usages, self._health):
            item = QListWidgetItem()
            lines, tip = _row_data(usage, health)
            item.setData(_ROW_ROLE, lines)
            item.setToolTip(tip)
            self._consist_list.addItem(item)
        self._consist_list.setUpdatesEnabled(True)
        self._consist_list.blockSignals(False)
        self._update_summary()

        self._catalog.ensure_loaded()
        if self._usages:
            self._consist_list.setCurrentRow(select_row)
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
        self._current = None
        self._known_stock = {}
        self._load_unit = 0
        self._load_gen += 1
        self._refresh_button_states()
        self._apply_filter()
        if not con_path or not self._editor:
            self._content.set_title(f"{con.name} — file not found")
            self._file_lbl.setText("—")
            return

        self._content.set_title("Loading…")
        self._file_lbl.setText(con_path.name)
        editor, gen = self._editor, self._load_gen

        def load(_emit):
            if not con_path.exists():
                return row, None, None, {}
            known: dict[tuple[str, str, str], bool] = {}

            def exists(entry: StockEntry) -> bool:
                key = (entry.kind, entry.folder.casefold(), entry.name.casefold())
                if key not in known:
                    known[key] = editor.stock_exists(entry)
                return known[key]

            consist = editor.load(con_path)
            return row, consist, editor.health_of(consist, exists), known

        self._loader.submit(("load", gen), load, priority=1,
                            wanted=lambda: gen == self._load_gen)

    def _on_loader_done(self, token, result, error) -> None:
        what, gen = token
        if gen != self._load_gen:
            return                         # another consist was opened meanwhile
        if what == "lengths":
            if not error:
                self._content.refresh_length()
            return
        row = self._consist_list.currentRow()
        if not 0 <= row < len(self._usages):
            return
        con = self._usages[row].consist
        consist = None
        if not error:
            row, consist, health, self._known_stock = result
        if consist is None:
            self._content.set_title(f"{con.name} — {error or 'file not found'}")
            self._file_lbl.setText("—")
            return

        self._current = consist
        self._set_health(row, health)
        if self._current.parse_error:
            self._content.set_title(f"{con.name} — {self._current.parse_error}")
            self._file_lbl.setText(self._current.file_path.name)
            self._refresh_button_states()
            return

        self._content.set_title("CONSIST CONTENT")
        self._file_lbl.setText(self._current.file_path.name)
        self._content.set_entries(self._current.entries)
        self._refresh_button_states()
        if self._content.count():
            self._content.list_widget.setCurrentRow(min(self._load_unit, self._content.count() - 1))

    def _stock_exists(self, entry: StockEntry) -> bool:
        if not self._editor:
            return True
        key = (entry.kind, entry.folder.casefold(), entry.name.casefold())
        if key not in self._known_stock:
            self._known_stock[key] = self._editor.stock_exists(entry)
        return self._known_stock[key]

    # ── Broken / OK status ───────────────────────────────────────────────

    def _set_health(self, row: int, health: ConsistHealth) -> None:
        if self._health[row] == health:
            return
        self._health[row] = health
        item = self._consist_list.item(row)
        if item is not None:
            lines, tip = _row_data(self._usages[row], health)
            item.setData(_ROW_ROLE, lines)
            item.setToolTip(tip)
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
        self._update_fix_buttons()

    # ── Auto Fix (the open consist only) ─────────────────────────────────

    def _missing_units(self) -> list[tuple[str, str, str]]:
        """(kind 'engine'/'wagon', name, folder) of every unit whose stock is missing."""
        return [(e.kind.lower(), e.name, e.folder) for e in self._content.entries()
                if not self._stock_exists(e)]

    def _update_fix_buttons(self) -> None:
        if not hasattr(self, "_tboard_btn"):
            return
        can_edit = self._current is not None and not self._current.parse_error
        missing = len(self._missing_units()) if can_edit else 0
        self._auto_fix_btn.setEnabled(self._auto_fixer is not None and missing > 0)
        self._auto_fix_btn.setObjectName("primary" if missing else "")
        self._auto_fix_btn.style().unpolish(self._auto_fix_btn)
        self._auto_fix_btn.style().polish(self._auto_fix_btn)
        if not self._all_mode:              # works on every consist of the activity
            self._tboard_btn.setEnabled(self._tboard_replacer is not None and bool(self._usages))
            return
        # Train boards are for consists that work; broken ones need Auto Fix first.
        self._tboard_btn.setEnabled(
            self._tboard_replacer is not None and can_edit and not missing
            and TBoardReplacer.has_generic_coach(self._content.entries()))

    def _run_auto_fix(self) -> None:
        missing = self._missing_units()
        if not self._auto_fixer or not missing or self._current is None:
            return
        if self._worker and self._worker.isRunning():
            return
        need_lhb = AutoFixer.has_missing_lhb(missing)
        need_freight = AutoFixer.has_missing_freight(missing)
        if not need_lhb and not need_freight:
            self._confirm_auto_fix(missing, None, None)
            return
        # Find out whose LHB coaches / freight wagons are installed first.
        fixer = self._auto_fixer
        self._set_busy(True, "Checking which coaches and wagons are in your trainset…")
        self._worker = Worker(lambda progress=None: (
            fixer.available_lhb_makers() if need_lhb else None,
            fixer.available_freight_makers() if need_freight else None))
        self._worker.succeeded.connect(
            lambda makers: (self._set_busy(False), self._confirm_auto_fix(missing, *makers)))
        self._worker.error.connect(self._on_auto_fix_error)
        self._worker.start()

    def _confirm_auto_fix(self, missing, lhb_makers, freight_makers) -> None:
        units = len(missing)
        settings = SettingsService.instance()
        name = self._current.name if self._current else "this consist"
        dialog = AutoFixConfirmDialog(
            units, lhb_makers, settings.get("auto_fix_lhb_maker", ""), parent=self,
            freight_makers=freight_makers,
            freight_default=settings.get("auto_fix_freight_maker", ""),
            near_default=settings.get("auto_fix_near_matches", True),
            text=(f"Look for matching stock in your trainset for the {units:,} missing "
                  f"unit{'s' if units != 1 else ''} in <b>{name}</b> and put it in their "
                  "place?<br><br>Nothing is saved until you click <b>Save Changes</b>."))
        if dialog.exec() != AutoFixConfirmDialog.DialogCode.Accepted:
            return
        lhb, freight = dialog.lhb_preference, dialog.freight_preference
        if lhb:
            settings.set("auto_fix_lhb_maker", lhb)
        near = dialog.near_matches if freight_makers is not None else False
        if freight_makers is not None:
            settings.set("auto_fix_near_matches", near)
        if freight_makers:
            settings.set("auto_fix_freight_maker", freight)

        fixer = self._auto_fixer
        self._set_busy(True, "Finding substitutes, please wait…")
        self._worker = Worker(lambda progress=None: fixer.suggest(missing, progress, lhb, freight, near))
        self._worker.progress.connect(
            lambda pct, msg: self._overlay.set_progress(pct, f"Finding substitutes, please wait…\n{msg}"))
        self._worker.succeeded.connect(self._on_auto_fix_done)
        self._worker.error.connect(self._on_auto_fix_error)
        self._worker.start()

    def _on_auto_fix_done(self, result) -> None:
        self._set_busy(False)
        for item in result.replaced:
            old = StockEntry(kind=item.kind.capitalize(), name=item.name, folder=item.folder,
                             uid=None, flip=False)
            self._content.replace_matching(
                old, item.kind.capitalize(), item.new_name, item.new_folder)
        units = sum(i.units for i in result.replaced)
        left = sum(i.units for i in result.left)
        if units:
            text = f"Auto Fix replaced {units} unit{'s' if units != 1 else ''}"
            if left:
                text += f", {left} left to fix by hand"
            self._set_status(text + " — click Save Changes to keep it",
                             theme.WARNING if left else theme.SUCCESS)
        else:
            self._set_status("Auto Fix found no suitable substitute", theme.WARNING)
        self.status_message.emit(f"Auto Fix: {units} replaced, {left} left")
        AutoFixResultDialog(result, parent=self, pending=True).exec()
        self._update_fix_buttons()

    def _on_auto_fix_error(self, msg: str) -> None:
        self._set_busy(False)
        self._set_status(f"Auto Fix failed: {msg}", theme.ERROR)
        self.status_message.emit(f"Auto Fix failed: {msg}")

    # ── T-Board Replacer (the open consist only) ─────────────────────────

    def _run_tboard(self) -> None:
        if not self._tboard_replacer or self._current is None:
            return
        if self._worker and self._worker.isRunning():
            return
        replacer, entries = self._tboard_replacer, self._content.entries()
        self._set_busy(True, "Checking which train boards are in your trainset…")
        self._worker = Worker(lambda progress=None: replacer.catalog(entries))
        self._worker.succeeded.connect(
            lambda catalog: (self._set_busy(False), self._ask_tboard(entries, catalog)))
        self._worker.error.connect(self._on_tboard_error)
        self._worker.start()

    def _ask_tboard(self, entries: list[StockEntry], catalog) -> None:
        if not catalog.makers:
            QMessageBox.information(self, "T-Board Replacer",
                                    "No LHB / ICF coach pack was found in your trainset.")
            return
        dialog = TBoardDialog(self._current.name if self._current else "this consist",
                              catalog.makers, self)
        if dialog.exec() != TBoardDialog.DialogCode.Accepted:
            return
        replacer, number, maker = self._tboard_replacer, dialog.train_number, dialog.maker
        self._set_busy(True, f"Finding train boards for {number}…")
        self._worker = Worker(lambda progress=None: replacer.find(entries, number, maker, catalog))
        self._worker.succeeded.connect(self._on_tboard_done)
        self._worker.error.connect(self._on_tboard_error)
        self._worker.start()

    def _on_tboard_done(self, result: TBoardResult) -> None:
        self._set_busy(False)
        train = " / ".join(result.numbers)
        if not result.swaps:
            text = (f"T-boards not found for train {train} in {result.maker} production.\n\n"
                    "The generic coaches were kept.")
            if result.other_makers:
                text += f"\n\nT-boards for this train are installed from: {', '.join(result.other_makers)}."
            if result.note:
                text += f"\n\n{result.note}."
            self._set_status(f"T-boards not found for train {train}", theme.WARNING)
            self.status_message.emit(f"T-boards not found for train {train}")
            QMessageBox.information(self, "T-boards not found", text)
            return

        self._content.replace_wagons(result.swaps)
        used = ", ".join(f"{count} with {number} boards" for number, count in result.used.items())
        kept = sum(result.kept.values())
        status = f"T-boards: replaced {len(result.swaps)} ({used})"
        if kept:
            status += f", {kept} kept generic"
        self._set_status(status + " — click Save Changes to keep it",
                         theme.WARNING if kept else theme.SUCCESS)
        self.status_message.emit(status)
        if kept:
            lines = "\n".join(f"  • {count} × {name}" for name, count in result.kept.items())
            QMessageBox.information(
                self, "Some T-boards not found",
                f"Replaced {len(result.swaps)} coaches ({used}).\n\n"
                f"T-boards not found for these, so the generic coaches were kept:\n{lines}")

    def _on_tboard_error(self, msg: str) -> None:
        self._set_busy(False)
        self._set_status(f"T-Board Replacer failed: {msg}", theme.ERROR)
        self.status_message.emit(f"T-Board Replacer failed: {msg}")

    # ── T-Board Replacer (every consist of the activity) ─────────────────

    def _run_activity_step(self, message: str, job, on_done) -> None:
        self._set_busy(True, message)
        self._worker = Worker(job)
        self._worker.progress.connect(
            lambda pct, text: self._overlay.set_progress(pct, f"{message}\n{text}"))
        self._worker.succeeded.connect(lambda result: (self._set_busy(False), on_done(result)))
        self._worker.error.connect(self._on_tboard_error)
        self._worker.start()

    def _start_activity_tboard(self, to_boards: bool) -> None:
        if not self._tboard_replacer or (self._worker and self._worker.isRunning()):
            return
        if self._dirty:                       # the files are read and rewritten
            QMessageBox.information(self, "T-Board Replacer",
                                    "Save your changes to the open consist first.")
            return
        replacer = self._tboard_replacer
        consists = [(h.con_path, u.used_by) for u, h in zip(self._usages, self._health)
                    if h.con_path is not None]
        self._run_activity_step("Reading consists…",
                                lambda progress=None: replacer.scan(consists, progress),
                                lambda scan: self._ask_activity_tboard(scan, to_boards))

    def _ask_activity_tboard(self, scan, to_boards: bool) -> None:
        consists = [c for c in scan.consists if to_boards or c.boarded or c.missing]
        if not consists:
            QMessageBox.information(
                self, "T-Board Replacer",
                "This activity has no consist with LHB / ICF coaches." if to_boards else
                "No consist in this activity has train boards or missing stock.")
            return
        dialog = ActivityTBoardDialog(
            scan, consists, to_boards,
            SettingsService.instance().get("auto_fix_lhb_maker", ""), self)
        if dialog.exec() != ActivityTBoardDialog.DialogCode.Accepted:
            return
        replacer, selection, makers = self._tboard_replacer, dialog.selection, dialog.makers

        settings = SettingsService.instance()
        freight = settings.get("auto_fix_freight_maker", "")
        near = settings.get("auto_fix_near_matches", True)

        def job(progress=None):
            plans = replacer.plan(selection, scan.catalog, makers, to_boards, progress,
                                  freight, near)
            return plans, *replacer.apply(plans, progress)

        self._run_activity_step("Replacing coaches…", job, self._on_activity_tboard_done)

    def _on_activity_tboard_done(self, result) -> None:
        plans, updated, errors = result
        saved = [p for p in plans if p.consist.path.name in updated]
        boards = sum(p.boards for p in saved)
        generic = sum(p.generic for p in saved)
        text = (f"Updated {len(updated)} consist(s): {boards} coach(es) with train boards, "
                f"{generic} generic.")
        fixed = sum(len(p.fixed) for p in saved)
        if fixed:
            text += f"\nFixed {fixed} missing unit(s)."
        if updated:
            text += "\n\nRestore the 'TBoard' backup in Backup Manager to undo."
        lines = []
        for plan in plans:
            trains = f" (searched {' / '.join(plan.numbers)})" if plan.numbers else ""
            lines.append(f"{plan.consist.name}{trains}: {plan.boards} train boards, "
                         f"{plan.generic} generic")
            if plan.note:
                lines.append(f"    {plan.note}")
            lines.extend(f"    fixed: {item}" for item in dict.fromkeys(plan.fixed))
            if plan.left:
                lines.append(f"    no replacement installed for: {', '.join(sorted(set(plan.left)))}")
        notes = sorted({p.note for p in plans if p.note})
        if notes:
            text += "\n\nOnly the number entered was searched:\n" + "\n".join(notes[:5])
        left = sum(len(p.left) for p in plans)
        if left:
            text += f"\n\n{left} coach(es) had no replacement and were left as they were."
        if errors:
            text += "\n\nCould not save:\n" + "\n".join(errors)
        box = QMessageBox(QMessageBox.Icon.Warning if errors or left else QMessageBox.Icon.Information,
                          "T-Board Replacer", text, QMessageBox.StandardButton.Ok, self)
        box.setDetailedText("\n".join(lines))
        box.exec()
        self.status_message.emit(f"T-Boards: updated {len(updated)} consist(s)")
        if updated:
            self._reload_lists()
            self.stock_refreshed.emit()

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
        self._refresh_btn.setEnabled(not busy)
        if not self._all_mode:
            self._back_btn.setEnabled(not busy)
        self._consist_list.setEnabled(not busy)
        self._search.setEnabled(not busy)
        if busy:
            self._save_btn.setEnabled(False)
            self._auto_fix_btn.setEnabled(False)
            self._tboard_btn.setEnabled(False)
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
