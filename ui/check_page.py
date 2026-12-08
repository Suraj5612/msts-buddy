from __future__ import annotations
import re
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QFileDialog, QFrame, QGridLayout, QHBoxLayout,
    QHeaderView, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMessageBox, QPushButton,
    QScrollArea, QTreeWidget, QTreeWidgetItem,
    QVBoxLayout, QWidget,
)

from ui import theme
from ui.auto_fix_dialog import AutoFixConfirmDialog, AutoFixResultDialog
from ui.shape_preview_widget import ShapePreviewWidget
from ui.widgets import (
    BusyOverlay, Card, InfoBar, ProgressPanel, ScreenFittedDialog, SectionTitle,
    StatCard, Worker,
)
from core.auto_fixer import AutoFixer
from services.settings_service import SettingsService
from core.activity_checker import CheckStatus, DependencyReport, StaticConsistDependency, TrainDependency


# ── Colour / mark helpers ─────────────────────────────────────────────────────

_COLOR = {
    CheckStatus.PASSED:  theme.SUCCESS,
    CheckStatus.WARNING: theme.WARNING,
    CheckStatus.FAILED:  theme.ERROR,
}
_MARK = {
    CheckStatus.PASSED:  "✓",
    CheckStatus.WARNING: "⚠",
    CheckStatus.FAILED:  "✗",
}


def _badge(status: CheckStatus) -> str:
    return f"{_MARK[status]}  {status.value}"


# ── Locomotive traction-type heuristic ────────────────────────────────────────
# Indian-Railways-style class codes: W{A,C}{P,G,M} = electric, WD{M,P,G,S,A} = diesel.
_DIESEL_TOKENS   = ("WDM", "WDP", "WDG", "WDS", "WDA")
_ELECTRIC_TOKENS = ("WAP", "WAG", "WAM", "WCG", "WCM", "WCAM")


def _classify_traction(name: str, folder: str) -> str:
    text = f"{name} {folder}".upper()
    if any(tok in text for tok in _DIESEL_TOKENS):
        return "Diesel"
    if any(tok in text for tok in _ELECTRIC_TOKENS):
        return "Electric"
    return "Other"


# Matches a specific class code, e.g. WAP7, WAG9, WDM3A, WCAM3 — the prefix
# tokens above followed by a number and optional trailing letters.
_LOCO_CLASS_RE = re.compile(
    r"\b(" + "|".join(sorted(_DIESEL_TOKENS + _ELECTRIC_TOKENS, key=len, reverse=True)) + r")-?(\d+[A-Z]*)\b"
)


def _extract_loco_class(name: str, folder: str) -> str:
    """Pull the specific class code (WAP7, WAG9, ...) out of the engine's
    name/folder text, when present. The folder is checked first since it's
    usually the more reliable of the two — modded/renamed content often
    keeps a sensible folder name even when the internal engine name is
    cryptic."""
    for text in (folder, name):
        # Underscores count as word characters, so "WAG9_HC" wouldn't match
        # the trailing \b boundary otherwise — normalize them to spaces first.
        normalized = (text or "").upper().replace("_", " ")
        match = _LOCO_CLASS_RE.search(normalized)
        if match:
            return f"{match.group(1)}{match.group(2)}"
    return ""


def _loco_type_label(name: str, folder: str) -> str:
    """User-facing loco type: the specific class if one can be found in the
    name/folder (WAP7, WAG9, ...), else just the broad Electric/Diesel/Other
    traction category."""
    loco_class = _extract_loco_class(name, folder)
    category = _classify_traction(name, folder)
    if loco_class:
        return f"{loco_class} ({category})" if category != "Other" else loco_class
    return category


# ── Tree builder ──────────────────────────────────────────────────────────────

def _col(item: QTreeWidgetItem, col: int, text: str, color: str | None = None) -> None:
    item.setText(col, text)
    item.setToolTip(col, text.strip())   # long names get elided in narrow windows
    if color:
        item.setForeground(col, QColor(color))


def _make_section(label: str, color: str | None = None) -> QTreeWidgetItem:
    """Bold top-level section header row."""
    row = QTreeWidgetItem([label, "", "", ""])
    font = QFont()
    font.setBold(True)
    row.setFont(0, font)
    row.setForeground(0, QColor(color or theme.TEXT))
    row.setBackground(0, QColor(theme.SURFACE2))
    row.setBackground(1, QColor(theme.SURFACE2))
    row.setBackground(2, QColor(theme.SURFACE2))
    row.setBackground(3, QColor(theme.SURFACE2))
    return row


def _add_train_rows(parent: QTreeWidget | QTreeWidgetItem, t: TrainDependency) -> QTreeWidgetItem:
    """Add one train's full dependency chain as tree rows. Returns the train root."""
    svc = t.service
    train_row = QTreeWidgetItem()
    _col(train_row, 0, t.label)
    _col(train_row, 1, _badge(t.status), _COLOR[t.status])
    train_row.setFont(0, _bold_font())

    if isinstance(parent, QTreeWidget):
        parent.addTopLevelItem(train_row)
    else:
        parent.addChild(train_row)

    # Service row
    svc_row = QTreeWidgetItem()
    _col(svc_row, 0, "  Service")
    _col(svc_row, 1, _badge(svc.status), _COLOR[svc.status])
    _col(svc_row, 2, svc.filename)
    _col(svc_row, 3,
         "" if svc.found else "Service file not found in SERVICES folder",
         theme.ERROR if not svc.found else None)
    train_row.addChild(svc_row)

    # Consist row
    if svc.consist:
        con = svc.consist
        con_row = QTreeWidgetItem()
        _col(con_row, 0, "  Consist")
        _col(con_row, 1, _badge(con.status), _COLOR[con.status])
        _col(con_row, 2, con.filename)
        _col(con_row, 3,
             "" if con.found else "Consist not found in TRAINS\\CONSISTS",
             theme.ERROR if not con.found else None)
        train_row.addChild(con_row)

        # Stock rows (engines + wagons)
        if con.found:
            for s in con.stock:
                s_row = QTreeWidgetItem()
                icon = "    ⚙ Engine" if s.kind == "Engine" else "    ▭ Wagon"
                _col(s_row, 0, icon)
                _col(s_row, 1, _badge(s.status), _COLOR[s.status])
                _col(s_row, 2, f"{s.name}  ({s.folder})")
                _col(s_row, 3,
                     "" if s.found else f"{s.filename} not found in TRAINSET\\{s.folder}",
                     theme.ERROR if not s.found else None)
                con_row.addChild(s_row)

    # Path row
    if svc.path:
        p = svc.path
        path_row = QTreeWidgetItem()
        _col(path_row, 0, "  Path")
        _col(path_row, 1, _badge(p.status), _COLOR[p.status])
        _col(path_row, 2, p.filename)
        _col(path_row, 3,
             "" if p.found else "Path not found in ROUTES\\<route>\\PATHS",
             theme.ERROR if not p.found else None)
        train_row.addChild(path_row)

    return train_row


def _bold_font() -> QFont:
    f = QFont()
    f.setBold(True)
    return f


def _action_button(text: str, primary: bool = False) -> QPushButton:
    """Small in-row action button (Fix / Replace). The app-wide QPushButton
    style pads 7px/18px, which clips text this size — trim padding locally
    so the full label always fits."""
    btn = QPushButton(text)
    if primary:
        btn.setObjectName("primary")
    btn.setFixedSize(100, 28)
    btn.setCursor(Qt.CursorShape.PointingHandCursor)
    btn.setStyleSheet("QPushButton { padding: 2px 6px; font-size: 12px; }")
    return btn


def _add_traffic_row(parent: QTreeWidgetItem, tr) -> None:
    row = QTreeWidgetItem()
    _col(row, 0, f"  {tr.name}")
    _col(row, 1, _badge(tr.status), _COLOR[tr.status])
    _col(row, 2, tr.filename)
    _col(row, 3,
         "" if tr.found else "Traffic file not found in ROUTES\\<route>\\TRAFFIC",
         theme.WARNING if not tr.found else None)
    parent.addChild(row)


def _add_static_consist_rows(parent: QTreeWidgetItem, sc: StaticConsistDependency) -> QTreeWidgetItem:
    """Add a static (idle, service-less) consist and its stock as tree rows."""
    con = sc.consist
    row = QTreeWidgetItem()
    _col(row, 0, sc.label)
    _col(row, 1, _badge(sc.status), _COLOR[sc.status])
    _col(row, 2, con.filename)
    _col(row, 3,
         f"{len(con.missing_stock)} stock item(s) missing from TRAINSET" if con.missing_stock else "",
         theme.ERROR if con.missing_stock else None)
    row.setFont(0, _bold_font())
    parent.addChild(row)

    if con.found:
        for s in con.stock:
            s_row = QTreeWidgetItem()
            icon = "  ⚙ Engine" if s.kind == "Engine" else "  ▭ Wagon"
            _col(s_row, 0, icon)
            _col(s_row, 1, _badge(s.status), _COLOR[s.status])
            _col(s_row, 2, f"{s.name}  ({s.folder})")
            _col(s_row, 3,
                 "" if s.found else f"{s.filename} not found in TRAINSET\\{s.folder}",
                 theme.ERROR if not s.found else None)
            row.addChild(s_row)
    return row


def build_dependency_tree(tree: QTreeWidget, report: DependencyReport) -> None:
    """Two top-level groups — FAILED (expanded) and PASSED (collapsed).
    Every train (player + AI), traffic entry, and static consist is sorted
    into one group or the other by its own status, so every problem in the
    activity lands in one place instead of being scattered across
    Player/AI/Traffic sections. The failed list is visible straight away;
    the entries inside it stay collapsed so a large tree remains scannable."""
    tree.clear()

    all_trains: list[TrainDependency] = ([report.player] if report.player else []) + list(report.ai_trains)
    failed_trains  = [t for t in all_trains if t.status != CheckStatus.PASSED]
    passed_trains  = [t for t in all_trains if t.status == CheckStatus.PASSED]
    failed_traffic = [tr for tr in report.traffic if tr.status != CheckStatus.PASSED]
    passed_traffic = [tr for tr in report.traffic if tr.status == CheckStatus.PASSED]
    failed_static  = [sc for sc in report.static_consists if sc.status != CheckStatus.PASSED]
    passed_static  = [sc for sc in report.static_consists if sc.status == CheckStatus.PASSED]

    def _build_group(
        label: str, color: str,
        trains: list[TrainDependency], traffic: list, statics: list[StaticConsistDependency],
        expanded: bool = False,
    ) -> None:
        total = len(trains) + len(traffic) + len(statics)
        if not total:
            return
        sec = _make_section(f"{label}  ({total})", color)
        tree.addTopLevelItem(sec)
        for t in trains:
            _add_train_rows(sec, t)
        for tr in traffic:
            _add_traffic_row(sec, tr)
        for sc in statics:
            _add_static_consist_rows(sec, sc)
        sec.setExpanded(expanded)

    _build_group("FAILED", theme.ERROR,   failed_trains, failed_traffic, failed_static, expanded=True)
    _build_group("PASSED", theme.SUCCESS, passed_trains, passed_traffic, passed_static)


# ── Shared pieces of the Fix / Replace dialogs ────────────────────────────────

class PickList(QWidget):
    """Search box over a full-height list; every word typed must match."""

    selection_changed = Signal(object)   # the item's data, or None

    def __init__(self, noun: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._noun = noun
        self._rows: list[tuple[QListWidgetItem, str]] = []   # (item, search text)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)

        self.search = QLineEdit()
        self.search.setPlaceholderText(f"Search {noun}s…")
        self.search.setClearButtonEnabled(True)
        self.search.setMinimumHeight(34)
        self.search.textChanged.connect(self._apply_filter)
        lay.addWidget(self.search)

        self._count = QLabel()
        self._count.setStyleSheet(f"color:{theme.TEXT_MUTED}; font-size:11px;")
        lay.addWidget(self._count)

        self._list = QListWidget()
        self._list.setUniformItemSizes(True)
        # Long names are elided (the tooltip has the full text), not scrolled.
        self._list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._list.setTextElideMode(Qt.TextElideMode.ElideRight)
        self._list.setStyleSheet("QListWidget::item { padding: 5px 8px; }")
        self._list.currentItemChanged.connect(self._on_current_changed)
        lay.addWidget(self._list, 1)

    def set_items(self, items: list[tuple[str, str, object]]) -> None:
        """Replace the contents with (label, search text, data) entries."""
        self._list.blockSignals(True)
        self._list.clear()
        self._rows.clear()
        for label, haystack, data in items:
            item = QListWidgetItem(label)
            item.setData(Qt.ItemDataRole.UserRole, data)
            item.setToolTip(label)
            self._list.addItem(item)
            self._rows.append((item, haystack.casefold()))
        self._list.setCurrentItem(None)
        self._list.blockSignals(False)
        self._apply_filter()
        self.selection_changed.emit(None)

    def selected(self):
        item = self._list.currentItem()
        if item is None or item.isHidden():
            return None
        return item.data(Qt.ItemDataRole.UserRole)

    def _apply_filter(self, *_args) -> None:
        words = self.search.text().casefold().split()
        shown = 0
        self._list.setUpdatesEnabled(False)
        for item, haystack in self._rows:
            match = all(word in haystack for word in words)
            item.setHidden(not match)
            shown += match
        self._list.setUpdatesEnabled(True)

        total = len(self._rows)
        plural = f"{self._noun}{'s' if total != 1 else ''}"
        if not total:
            self._count.setText(f"No {self._noun}s available")
        elif shown == total:
            self._count.setText(f"{total:,} {plural}")
        else:
            self._count.setText(f"{shown:,} of {total:,} {plural}")

        current = self._list.currentItem()
        if current is not None and current.isHidden():
            self._list.setCurrentItem(None)

    def _on_current_changed(self, current, _previous) -> None:
        self.selection_changed.emit(
            current.data(Qt.ItemDataRole.UserRole) if current is not None else None)


class _ReplaceDialog(ScreenFittedDialog):
    """Layout and busy handling shared by the two replacement dialogs:
    heading, summary card, body (filled by the subclass), result banner and a
    button row pinned to the bottom. Subclasses implement `_update_buttons`."""

    def __init__(self, window_title: str, heading: str, subtitle: str,
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._worker: Worker | None = None
        self._busy = False
        self._done = False          # a replacement succeeded; nothing left to do
        self.setWindowTitle(window_title)
        self.setModal(True)

        self._layout = QVBoxLayout(self)
        self._layout.setSpacing(12)
        self._layout.setContentsMargins(20, 18, 20, 18)
        self._layout.addWidget(SectionTitle(heading, subtitle))

        self._banner = InfoBar("")
        self._banner.hide()

        self._footer = QHBoxLayout()
        self._footer.setSpacing(8)
        self._close_btn = QPushButton("Close")
        self._close_btn.setMinimumSize(100, 36)
        # Enter in the search box must not press a button by accident.
        self._close_btn.setAutoDefault(False)
        self._close_btn.clicked.connect(self.accept)

    def _add_summary(self, rows: list[tuple[str, str, str]]) -> None:
        """A card of (caption, value, colour) lines describing what is replaced."""
        card = QFrame()
        card.setObjectName("dialogCard")
        # Scoped by object name: a bare `QFrame` rule would also box every label.
        card.setStyleSheet(
            f"QFrame#dialogCard {{ background:{theme.SURFACE};"
            f" border:1px solid {theme.BORDER}; border-radius:8px; }}"
            "QLabel { background: transparent; }"
        )
        grid = QGridLayout(card)
        grid.setContentsMargins(16, 12, 16, 12)
        grid.setHorizontalSpacing(16)
        grid.setVerticalSpacing(4)
        grid.setColumnStretch(1, 1)
        for row, (caption, value, color) in enumerate(rows):
            key = QLabel(caption)
            key.setStyleSheet(f"color:{theme.TEXT_MUTED};")
            val = QLabel(value)
            val.setTextFormat(Qt.TextFormat.PlainText)
            val.setWordWrap(True)
            val.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            val.setStyleSheet(f"color:{color}; font-weight:600;")
            grid.addWidget(key, row, 0, Qt.AlignmentFlag.AlignTop)
            grid.addWidget(val, row, 1)
        self._layout.addWidget(card)

    def _add_footer(self, buttons: list[QPushButton]) -> None:
        self._layout.addWidget(self._banner)
        for button in buttons:
            button.setMinimumHeight(36)
            button.setAutoDefault(False)
            self._footer.addWidget(button)
        self._footer.addStretch()
        self._footer.addWidget(self._close_btn)
        self._layout.addLayout(self._footer)
        self._overlay = BusyOverlay(self)

    def _show_message(self, message: str, level: str) -> None:
        self._banner.set_message(message, level)
        self._banner.show()

    def _update_buttons(self) -> None:
        raise NotImplementedError

    def _set_busy(self, busy: bool, message: str = "") -> None:
        self._busy = busy
        self._close_btn.setEnabled(not busy)
        if busy:
            self._overlay.start(message)
        else:
            self._overlay.stop()
        self._update_buttons()

    def _run_async(self, work, on_done, message: str) -> None:
        self._banner.hide()
        self._set_busy(True, message)
        self._worker = Worker(lambda progress=None: work())
        self._worker.succeeded.connect(on_done)
        self._worker.error.connect(self._on_worker_error)
        self._worker.start()

    def _finish(self, success: bool, message: str) -> None:
        self._done = success
        self._set_busy(False)
        self._show_message(message, "success" if success else "error")
        if success:
            self._close_btn.setText("Done")

    def _on_worker_error(self, msg: str) -> None:
        self._set_busy(False)
        self._show_message(f"Error: {msg}", "error")

    def closeEvent(self, event) -> None:
        if self._worker and self._worker.isRunning():
            event.ignore()
            return
        super().closeEvent(event)

    def reject(self) -> None:
        if self._worker and self._worker.isRunning():
            return
        super().reject()


# ── Fix Stock Dialog ──────────────────────────────────────────────────────────

class FixStockDialog(_ReplaceDialog):
    """Popup to replace a missing engine or wagon reference in one or all consists."""

    preferred_width = 1200

    def __init__(self, missing_item: dict, file_service, stock_fixer, parent=None, previewer=None) -> None:
        self._kind = "engine" if missing_item["type"] == "missing_engine" else "wagon"
        super().__init__(
            "Fix Missing Stock", f"Replace missing {self._kind}",
            f"Pick the {self._kind} to use instead, then choose where to apply it.", parent,
        )
        self.setMinimumWidth(780)
        self._item  = missing_item
        self._fs    = file_service
        self._fixer = stock_fixer
        self._act_path = Path(missing_item["act_path"]) if missing_item.get("act_path") else None

        stock_name = missing_item.get("stock_name", "")
        stock_folder = missing_item.get("stock_folder", "")
        # Traction type (Electric/Diesel/Other) of the missing loco, guessed from its
        # name/folder — shown so the user knows what kind of replacement to pick, and
        # used to pre-filter the replacement list below. Only meaningful for engines;
        # ordinary freight/passenger wagons aren't diesel/electric.
        traction = _classify_traction(stock_name, stock_folder) if self._kind == "engine" else ""

        consist_where = (
            f"{missing_item['consist']} (static, inline in {self._act_path.name})"
            if self._act_path else f"{missing_item['consist']}.con"
        )
        summary = [(f"Missing {self._kind}", missing_item["name"], theme.ERROR)]
        if stock_folder:
            summary.append(("Expected folder", f"TRAINSET\\{stock_folder}", theme.TEXT))
        if self._kind == "engine":
            summary.append(("Type", _loco_type_label(stock_name, stock_folder), theme.TEXT))
        summary.append(("In consist", consist_where, theme.TEXT))
        self._add_summary(summary)

        self._available = (
            file_service.list_all_engines()
            if self._kind == "engine"
            else file_service.list_all_wagons()
        )

        # ── Picker (left) and preview (right) ─────────────────────────────
        body = QHBoxLayout()
        body.setSpacing(16)

        left = QVBoxLayout()
        left.setSpacing(8)
        # Traction-type filter — only meaningful for engines (electric vs diesel)
        self._type_filter: QComboBox | None = None
        if self._kind == "engine":
            self._type_filter = QComboBox()
            self._type_filter.addItems(["All Types", "Electric", "Diesel", "Other"])
            self._type_filter.setMinimumHeight(34)
            if traction in ("Electric", "Diesel"):
                # Pre-filter to the missing loco's own type — the common case is
                # wanting a same-type replacement.
                self._type_filter.setCurrentText(traction)
            self._type_filter.currentTextChanged.connect(self._repopulate)
            left.addWidget(self._type_filter)
        self._picker = PickList(self._kind)
        self._picker.selection_changed.connect(self._on_selection)
        left.addWidget(self._picker, 1)
        left_host = QWidget()
        left_host.setLayout(left)
        left.setContentsMargins(0, 0, 0, 0)
        left_host.setFixedWidth(360)
        body.addWidget(left_host)

        # Large preview of whichever replacement is highlighted, TSRE-style
        self._preview = ShapePreviewWidget()
        self._preview.set_previewer(previewer)
        # The preview grows with the dialog's width. It sits in a scroll area
        # so that on a short screen it scrolls instead of pushing the buttons
        # out of view.
        preview_host = QWidget()
        host_layout = QVBoxLayout(preview_host)
        host_layout.setContentsMargins(0, 0, 0, 0)
        host_layout.addWidget(self._preview)
        host_layout.addStretch()
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(preview_host)
        body.addWidget(scroll, 1)
        self._layout.addLayout(body, 1)

        # ── Buttons ───────────────────────────────────────────────────────
        self._btn_one = QPushButton("Replace in This Consist")
        self._btn_one.setObjectName("primary")
        self._btn_all = QPushButton("Replace in All Consists")
        self._btn_one.clicked.connect(self._replace_one)
        self._btn_all.clicked.connect(self._replace_all)
        self._add_footer([self._btn_one, self._btn_all])

        if self._act_path:
            # Static stock lives in the .act, not a shared .con — "all consists" doesn't apply
            self._btn_one.setText("Replace in This Activity")
            self._btn_all.setVisible(False)

        self._repopulate()
        if not self._available:
            ext = "eng" if self._kind == "engine" else "wag"
            self._show_message(f"No .{ext} files found in TRAINSET.", "warning")
        self._picker.search.setFocus()

    def _repopulate(self, *_args) -> None:
        type_filter = self._type_filter.currentText() if self._type_filter else "All Types"
        items = self._available
        if type_filter != "All Types":
            items = [
                (n, f) for n, f in self._available
                if _classify_traction(n, f) == type_filter
            ]
        # Search matches the stock name only, not the folder in parentheses.
        self._picker.set_items([(f"{n}   ({f})", n, (n, f)) for n, f in items])

    def _on_selection(self, data) -> None:
        if data:
            self._preview.show_stock(self._kind.capitalize(), data[0], data[1])
        else:
            self._preview.clear()
        self._update_buttons()

    def _update_buttons(self) -> None:
        if not hasattr(self, "_btn_all"):    # still being built
            return
        ready = not self._busy and not self._done and self._picker.selected() is not None
        self._btn_one.setEnabled(ready)
        self._btn_all.setEnabled(ready)
        self._picker.setEnabled(not self._busy)
        if self._type_filter:
            self._type_filter.setEnabled(not self._busy)

    def _replace_one(self) -> None:
        selected = self._picker.selected()
        if not selected:
            return
        new_name, new_folder = selected
        if self._act_path:
            work = lambda: self._fixer.replace_in_activity(
                act_path=self._act_path,
                old_name=self._item["stock_name"],
                old_folder=self._item["stock_folder"],
                new_name=new_name,
                new_folder=new_folder,
                kind=self._kind,
            )
        else:
            work = lambda: self._fixer.replace_in_consist(
                consist_name=self._item["consist"],
                old_name=self._item["stock_name"],
                old_folder=self._item["stock_folder"],
                new_name=new_name,
                new_folder=new_folder,
                kind=self._kind,
            )
        self._run_async(work, self._on_replace_one_done, "Applying replacement, please wait…")

    def _on_replace_one_done(self, result) -> None:
        self._finish(result.success, result.message)

    def _replace_all(self) -> None:
        selected = self._picker.selected()
        if not selected:
            return
        new_name, new_folder = selected
        self._run_async(
            lambda: self._fixer.replace_in_all_consists(
                old_name=self._item["stock_name"],
                old_folder=self._item["stock_folder"],
                new_name=new_name,
                new_folder=new_folder,
                kind=self._kind,
            ),
            self._on_replace_all_done,
            "Applying replacement, please wait…",
        )

    def _on_replace_all_done(self, result) -> None:
        message = result.message
        if result.updated:
            names = ", ".join(result.updated[:4])
            suffix = f" + {len(result.updated) - 4} more" if len(result.updated) > 4 else ""
            message += f"  ({names}{suffix})"
        self._finish(result.success, message)


# ── Replace Consist Dialog ────────────────────────────────────────────────────

class ReplaceConsistDialog(_ReplaceDialog):
    """Popup to replace a missing consist reference with any other consist,
    scoped to the service(s) of the current activity that use it."""

    preferred_width = 760

    def __init__(self, missing_item: dict, srv_paths: list[Path], file_service, replacer, parent=None) -> None:
        super().__init__(
            "Replace Consist", "Replace consist",
            "Pick another consist for the services of this activity that use it.", parent,
        )
        self.setMinimumWidth(500)
        self._item      = missing_item
        self._srv_paths = srv_paths
        self._replacer  = replacer

        svc_names = ", ".join(p.stem for p in srv_paths[:8])
        if len(srv_paths) > 8:
            svc_names += f" + {len(srv_paths) - 8} more"
        self._add_summary([
            ("Replace consist", missing_item["name"], theme.ERROR),
            ("Used by service(s)",
             svc_names or "(no service in this activity uses it)", theme.TEXT),
        ])

        self._available = file_service.get_consist_names() if file_service else []
        self._picker = PickList("consist")
        self._layout.addWidget(self._picker, 1)

        self._btn_replace = QPushButton("Replace")
        self._btn_replace.setObjectName("primary")
        self._btn_replace.setMinimumWidth(130)
        self._btn_replace.clicked.connect(self._replace)
        self._add_footer([self._btn_replace])

        self._picker.selection_changed.connect(lambda _data: self._update_buttons())
        self._picker.set_items([(name, name, name) for name in self._available])
        if not self._srv_paths:
            self._show_message(
                "No service in this activity uses this consist, so there is nothing to replace.",
                "warning")
        elif not self._available:
            self._show_message("No consists found in TRAINS\\CONSISTS.", "warning")
        self._picker.search.setFocus()

    def _update_buttons(self) -> None:
        if not hasattr(self, "_btn_replace"):    # still being built
            return
        self._btn_replace.setEnabled(
            not self._busy and not self._done and bool(self._srv_paths)
            and self._picker.selected() is not None
        )
        self._picker.setEnabled(not self._busy)

    def _replace(self) -> None:
        new_name = self._picker.selected()
        if not new_name:
            return
        self._run_async(
            lambda: self._replacer.replace_in_services(
                self._srv_paths, self._item["name"], new_name,
            ),
            self._on_replace_done,
            "Replacing consist reference, please wait…",
        )

    def _on_replace_done(self, result) -> None:
        self._finish(result.success, result.message)


# ── Missing Dependencies page ───────────────────────────────────────────────────

# (filter label, missing-item types it shows)
_MISSING_FILTERS = [
    ("All items",        None),
    ("Engines",          ("missing_engine",)),
    ("Wagons",           ("missing_wagon",)),
    ("Consists",         ("missing_consist",)),
    ("Services & paths", ("missing_service", "missing_path")),
]
_TYPE_ROLE = Qt.ItemDataRole.UserRole


class MissingDependenciesPage(QWidget):
    """Full page listing every missing dependency for the last-checked activity,
    so long lists don't require scrolling to the bottom of the main dependency
    tree and there's room to work through fixes one by one."""

    status_message = Signal(str)
    back_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._file_service = None
        self._stock_fixer  = None
        self._previewer    = None
        self._replacer     = None
        self._checker      = None
        self._auto_fixer   = None
        self._report: DependencyReport | None = None
        self._act_path: Path | None = None
        self._refresh_worker: Worker | None = None
        self._fix_worker: Worker | None = None
        self._build_ui()
        self._overlay = BusyOverlay(self)

    def set_file_service(self, fs) -> None:
        self._file_service = fs

    def set_stock_fixer(self, fixer) -> None:
        self._stock_fixer = fixer

    def set_shape_previewer(self, previewer) -> None:
        self._previewer = previewer

    def set_replacer(self, replacer) -> None:
        self._replacer = replacer

    def set_checker(self, checker) -> None:
        self._checker = checker

    def set_auto_fixer(self, auto_fixer) -> None:
        self._auto_fixer = auto_fixer
        self._update_auto_fix_button()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(32, 24, 32, 24)
        root.setSpacing(12)

        header_row = QHBoxLayout()
        header_row.addWidget(SectionTitle(
            "Missing Dependencies", "Every dependency the last check could not resolve"), 1)
        self._auto_fix_btn = QPushButton("⚡  Auto Fix")
        self._auto_fix_btn.setObjectName("primary")
        self._auto_fix_btn.setToolTip(
            "Replace missing engines and wagons with matching stock from your trainset")
        self._auto_fix_btn.setEnabled(False)
        self._auto_fix_btn.clicked.connect(self._run_auto_fix)
        header_row.addWidget(self._auto_fix_btn, 0, Qt.AlignmentFlag.AlignVCenter)
        self._back_btn = QPushButton("← Back to Check")
        self._back_btn.clicked.connect(self.back_requested.emit)
        header_row.addWidget(self._back_btn, 0, Qt.AlignmentFlag.AlignVCenter)
        root.addLayout(header_row)

        stats = QHBoxLayout()
        stats.setSpacing(14)
        self._stat_consists = StatCard("Missing consists", "—", "☰", theme.PURPLE)
        self._stat_engines  = StatCard("Missing engines",  "—", "⚙", theme.ERROR)
        self._stat_wagons   = StatCard("Missing wagons",   "—", "▭", theme.WARNING)
        self._stat_other    = StatCard("Services & paths", "—", "⇄", theme.ACCENT_HOVER)
        for card in (self._stat_consists, self._stat_engines,
                     self._stat_wagons, self._stat_other):
            stats.addWidget(card, 1)
        root.addLayout(stats)

        card = Card("Missing items")
        self._search = QLineEdit()
        self._search.setPlaceholderText("Search name or consist…")
        self._search.setClearButtonEnabled(True)
        self._search.setMinimumWidth(180)
        self._search.setMaximumWidth(300)
        self._search.textChanged.connect(self._apply_filter)
        self._filter_cb = QComboBox()
        for label, types in _MISSING_FILTERS:
            self._filter_cb.addItem(label, types)
        self._filter_cb.currentIndexChanged.connect(self._apply_filter)
        self._expand_btn = QPushButton("Collapse all")
        self._expand_btn.setMinimumWidth(110)
        self._expand_btn.clicked.connect(self._toggle_expand)
        card.header.addWidget(self._search, 1)
        card.header.addWidget(self._filter_cb)
        card.header.addWidget(self._expand_btn)

        self._banner = InfoBar("")
        self._banner.hide()
        card.body.addWidget(self._banner)

        tree = QTreeWidget()
        tree.setHeaderLabels(["Name", "Type", "Detail", "Action"])
        tree.setAlternatingRowColors(True)
        tree.setIndentation(18)
        tree.setUniformRowHeights(True)
        tree.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        tree.setStyleSheet("QTreeWidget::item { padding: 4px 6px; min-height: 32px; }")
        header = tree.header()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.Fixed)
        tree.setColumnWidth(1, 140)
        tree.setColumnWidth(3, 120)
        tree.itemExpanded.connect(self._sync_expand_button)
        tree.itemCollapsed.connect(self._sync_expand_button)
        self._tree = tree
        card.body.addWidget(tree, 1)

        self._empty_label = QLabel()
        self._empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._empty_label.setWordWrap(True)
        self._empty_label.setStyleSheet(f"color: {theme.TEXT_MUTED}; font-size: 13px;")
        self._empty_label.hide()
        card.body.addWidget(self._empty_label, 1)
        root.addWidget(card, 1)

    def show_report(self, report: DependencyReport, act_path: Path | None = None) -> None:
        # A different activity starts unfiltered; a refresh keeps the filters.
        if act_path is not None:
            if act_path != self._act_path:
                self._search.clear()
                self._filter_cb.setCurrentIndex(0)
            self._act_path = act_path
        self._report = report
        self._tree.clear()
        on_fix = self._open_fix_dialog if (self._stock_fixer and self._file_service) else None
        on_replace = self._open_replace_dialog if (self._replacer and self._file_service) else None

        # Group missing engines/wagons under their consist (the same consist is usually
        # shared by many AI trains, which otherwise repeats the identical missing stock
        # entry once per train). Everything else (services, consists, paths) stays flat.
        by_consist: dict[str, list[dict]] = {}
        other_items: list[dict] = []
        seen: set[tuple] = set()
        for m in report.missing:
            consist = m.get("consist", "")
            is_stock = m["type"] in ("missing_engine", "missing_wagon") and consist
            key = (m["type"], m["name"], consist)
            if key in seen:
                continue
            seen.add(key)
            if is_stock:
                group_key = f"Static Consist: {consist}  (inline in .act)" if m.get("act_path") else f"Consist: {consist}"
                by_consist.setdefault(group_key, []).append(m)
            else:
                other_items.append(m)

        self._update_stats([m for items in by_consist.values() for m in items] + other_items)

        def _add_button(row: QTreeWidgetItem, button: QPushButton) -> None:
            self._tree.setItemWidget(row, 3, button)

        def _add_fix_button(row: QTreeWidgetItem, m: dict) -> None:
            if on_fix and m.get("stock_name"):
                btn = _action_button("Fix", primary=True)
                btn.clicked.connect(lambda checked=False, _m=m: on_fix(_m))
                _add_button(row, btn)

        for group_key in sorted(by_consist):
            items = by_consist[group_key]
            consist_name = items[0]["consist"]
            is_static = bool(items[0].get("act_path"))
            group = QTreeWidgetItem()
            _col(group, 0, group_key)
            _col(group, 1, f"{len(items)} missing", theme.ERROR)
            group.setFont(0, _bold_font())
            for column in range(4):
                group.setBackground(column, QColor(theme.SURFACE2))
            self._tree.addTopLevelItem(group)
            group.setExpanded(True)
            if on_replace and not is_static:   # Replace rewrites .srv refs; static consists have none
                btn = _action_button("Replace")
                btn.setToolTip("Use a different consist instead")
                btn.clicked.connect(lambda checked=False, _n=consist_name: on_replace({"name": _n}))
                _add_button(group, btn)
            for m in items:
                row = QTreeWidgetItem()
                row.setData(0, _TYPE_ROLE, m["type"])
                _col(row, 0, m["name"], theme.ERROR)
                _col(row, 1, m["type"].replace("missing_", "").title())
                folder = m.get("stock_folder", "")
                detail = f"TRAINSET\\{folder}" if folder else ""
                if m["type"] == "missing_engine":
                    label = _loco_type_label(m.get("stock_name", ""), folder)
                    detail = f"{label}  ·  {detail}" if detail else label
                _col(row, 2, detail, theme.TEXT_MUTED)
                group.addChild(row)
                _add_fix_button(row, m)

        for m in other_items:
            row = QTreeWidgetItem()
            row.setData(0, _TYPE_ROLE, m["type"])
            _col(row, 0, m["name"], theme.ERROR)
            _col(row, 1, m["type"].replace("missing_", "").title())
            _col(row, 2, "", theme.TEXT_MUTED)
            self._tree.addTopLevelItem(row)
            if on_replace and m["type"] == "missing_consist":
                btn = _action_button("Replace")
                btn.setToolTip("Use a different consist instead")
                btn.clicked.connect(lambda checked=False, _m=m: on_replace(_m))
                _add_button(row, btn)

        subject = f"'{report.activity_name}' in route '{report.route_name}'"
        count = len(seen)
        if count:
            self._banner.set_message(
                f"{count:,} missing item{'s' if count != 1 else ''} in {subject}. "
                "Click Fix to replace an engine or wagon, or Replace to swap a whole consist.",
                "warning")
        else:
            self._banner.set_message(f"Nothing is missing any more in {subject}.", "success")
        self._banner.show()
        self._apply_filter()
        self._sync_expand_button()
        self._update_auto_fix_button()

    def _missing_stock_count(self) -> int:
        """Distinct missing engines and wagons — what Auto Fix works on."""
        if not self._report:
            return 0
        return len({(m["type"], m["stock_name"], m["stock_folder"])
                    for m in self._report.missing
                    if m["type"] in ("missing_engine", "missing_wagon")})

    def _update_auto_fix_button(self) -> None:
        self._auto_fix_btn.setEnabled(
            self._auto_fixer is not None and self._missing_stock_count() > 0)

    # ── Auto Fix ──────────────────────────────────────────────────────────

    def _run_auto_fix(self) -> None:
        count = self._missing_stock_count()
        if not self._auto_fixer or not count:
            return
        if self._fix_worker and self._fix_worker.isRunning():
            return
        need_lhb = AutoFixer.has_missing_lhb(self._report)
        need_freight = AutoFixer.has_missing_freight(self._report)
        if not need_lhb and not need_freight:
            self._confirm_auto_fix(count, (None, None))
            return
        # Find out whose LHB coaches / freight wagons are installed before
        # asking which to use.
        fixer = self._auto_fixer
        self._back_btn.setEnabled(False)
        self._auto_fix_btn.setEnabled(False)
        self._overlay.start("Checking which coaches and wagons are in your trainset…")
        self._fix_worker = Worker(lambda progress=None: (
            fixer.available_lhb_makers() if need_lhb else None,
            fixer.available_freight_makers() if need_freight else None))
        self._fix_worker.succeeded.connect(lambda makers: self._on_lhb_scanned(count, makers))
        self._fix_worker.error.connect(self._on_lhb_scan_error)
        self._fix_worker.start()

    def _on_lhb_scan_error(self, msg: str) -> None:
        self._overlay.stop()
        self._back_btn.setEnabled(True)
        self._update_auto_fix_button()
        self.status_message.emit(f"Could not scan TRAINSET: {msg}")
        QMessageBox.warning(self, "Auto Fix", f"Could not scan your TRAINSET folder:\n\n{msg}")

    def _on_lhb_scanned(self, count: int, makers) -> None:
        self._overlay.stop()
        self._back_btn.setEnabled(True)
        self._update_auto_fix_button()
        self._confirm_auto_fix(count, makers)

    def _confirm_auto_fix(self, count: int, makers) -> None:
        """Ask, then run Auto Fix. `makers` is (LHB makers, freight makers);
        each is None when no stock of that kind is missing."""
        lhb_makers, freight_makers = makers
        settings = SettingsService.instance()
        dialog = AutoFixConfirmDialog(
            count, lhb_makers, settings.get("auto_fix_lhb_maker", ""), parent=self,
            freight_makers=freight_makers,
            freight_default=settings.get("auto_fix_freight_maker", ""),
            near_default=settings.get("auto_fix_near_matches", True))
        if dialog.exec() != AutoFixConfirmDialog.DialogCode.Accepted:
            return
        lhb_preference = dialog.lhb_preference
        if lhb_preference:
            settings.set("auto_fix_lhb_maker", lhb_preference)
        freight_preference = dialog.freight_preference
        near_matches = dialog.near_matches if freight_makers is not None else False
        if freight_makers is not None:
            settings.set("auto_fix_near_matches", near_matches)
        if freight_makers:
            settings.set("auto_fix_freight_maker", freight_preference)

        report = self._report
        fixer = self._auto_fixer
        self._back_btn.setEnabled(False)
        self._auto_fix_btn.setEnabled(False)
        self._overlay.start("Fixing consists, please wait…")
        self._fix_worker = Worker(lambda progress=None: fixer.fix(
            report, progress, lhb_preference, freight_preference, near_matches))
        self._fix_worker.progress.connect(self._on_auto_fix_progress)
        self._fix_worker.succeeded.connect(self._on_auto_fix_done)
        self._fix_worker.error.connect(self._on_auto_fix_error)
        self._fix_worker.start()

    def _on_auto_fix_progress(self, percent: int, message: str) -> None:
        self._overlay.set_progress(percent, f"Fixing consists, please wait…\n{message}")

    def _on_auto_fix_done(self, result) -> None:
        self._overlay.stop()
        self._back_btn.setEnabled(True)
        self.status_message.emit(
            f"Auto Fix: {len(result.replaced)} replaced, "
            f"{len(result.left)} left to fix manually")
        AutoFixResultDialog(result, parent=self).exec()
        self._update_auto_fix_button()
        self._refresh_after_fix()

    def _on_auto_fix_error(self, msg: str) -> None:
        self._overlay.stop()
        self._back_btn.setEnabled(True)
        self.status_message.emit(f"Auto Fix failed: {msg}")
        QMessageBox.warning(
            self, "Auto Fix failed",
            f"{msg}\n\nIf any files were changed, their originals are in Backup Manager.")
        self._refresh_after_fix()

    def _update_stats(self, items: list[dict]) -> None:
        def count(*types: str) -> str:
            return f"{sum(m['type'] in types for m in items):,}"

        self._stat_consists.set_value(count("missing_consist"))
        self._stat_engines.set_value(count("missing_engine"))
        self._stat_wagons.set_value(count("missing_wagon"))
        self._stat_other.set_value(count("missing_service", "missing_path"))

    # ── Filtering / expanding ─────────────────────────────────────────────

    def _apply_filter(self, *_args) -> None:
        types = self._filter_cb.currentData()
        words = self._search.text().casefold().split()

        def matches(row: QTreeWidgetItem, context: str) -> bool:
            if types is not None and row.data(0, _TYPE_ROLE) not in types:
                return False
            haystack = f"{context} {row.text(0)} {row.text(2)}".casefold()
            return all(word in haystack for word in words)

        any_shown = False
        for index in range(self._tree.topLevelItemCount()):
            top = self._tree.topLevelItem(index)
            if top.childCount():           # a consist group
                shown = False
                for c in range(top.childCount()):
                    child = top.child(c)
                    visible = matches(child, top.text(0))
                    child.setHidden(not visible)
                    shown = shown or visible
            else:
                shown = matches(top, "")
            top.setHidden(not shown)
            any_shown = any_shown or shown

        self._tree.setVisible(any_shown)
        self._empty_label.setVisible(not any_shown)
        self._empty_label.setText(
            "No items match your search or filter."
            if self._tree.topLevelItemCount() else "All dependencies are resolved.")

    def _groups(self) -> list[QTreeWidgetItem]:
        tops = (self._tree.topLevelItem(i) for i in range(self._tree.topLevelItemCount()))
        return [item for item in tops if item.childCount()]

    def _sync_expand_button(self, *_args) -> None:
        groups = self._groups()
        self._expand_btn.setEnabled(bool(groups))
        any_open = any(g.isExpanded() for g in groups)
        self._expand_btn.setText("Collapse all" if any_open else "Expand all")

    def _toggle_expand(self) -> None:
        expand = self._expand_btn.text() == "Expand all"
        self._tree.blockSignals(True)   # one button update, not one per group
        try:
            for group in self._groups():
                group.setExpanded(expand)
        finally:
            self._tree.blockSignals(False)
        self._sync_expand_button()

    # ── Fixing ────────────────────────────────────────────────────────────

    def _open_fix_dialog(self, missing_item: dict) -> None:
        dlg = FixStockDialog(missing_item, self._file_service, self._stock_fixer, parent=self,
                             previewer=self._previewer)
        dlg.exec()
        self._refresh_after_fix()

    def _service_paths_for_consist(self, consist_name: str) -> list[Path]:
        """Every service .srv path in the current activity whose consist matches
        (case-insensitively) the given missing consist name."""
        if not self._report:
            return []
        trains = ([self._report.player] if self._report.player else []) + self._report.ai_trains
        paths: list[Path] = []
        seen: set[Path] = set()
        for t in trains:
            svc = t.service
            if (svc.consist and svc.srv_path
                    and svc.consist.name.lower() == consist_name.lower()
                    and svc.srv_path not in seen):
                seen.add(svc.srv_path)
                paths.append(svc.srv_path)
        return paths

    def _open_replace_dialog(self, missing_item: dict) -> None:
        srv_paths = self._service_paths_for_consist(missing_item["name"])
        dlg = ReplaceConsistDialog(missing_item, srv_paths, self._file_service, self._replacer, parent=self)
        dlg.exec()
        self._refresh_after_fix()

    def _refresh_after_fix(self) -> None:
        """Re-run the dependency check so items that were just fixed disappear
        from the list instead of the page showing a stale snapshot. Runs on a
        background thread — a full re-check can take a few seconds and was
        previously freezing the UI ("Not Responding") while it ran inline."""
        if not self._checker or not self._report or not self._act_path:
            return
        if self._refresh_worker and self._refresh_worker.isRunning():
            return

        route_name = self._report.route_name
        act_path = self._act_path
        self._back_btn.setEnabled(False)
        self._overlay.start("Refreshing dependency check, please wait…")

        self._refresh_worker = Worker(
            lambda progress=None: self._checker.check(route_name, act_path)
        )
        self._refresh_worker.succeeded.connect(self._on_refresh_done)
        self._refresh_worker.error.connect(self._on_refresh_error)
        self._refresh_worker.start()

    def _on_refresh_done(self, new_report: DependencyReport) -> None:
        self._back_btn.setEnabled(True)
        self._overlay.stop()
        self.show_report(new_report)
        self.status_message.emit(
            f"Refreshed — {len(new_report.missing)} missing dependenc"
            f"{'y' if len(new_report.missing) == 1 else 'ies'} remaining"
        )

    def _on_refresh_error(self, msg: str) -> None:
        self._back_btn.setEnabled(True)
        self._overlay.stop()
        self.status_message.emit(f"Could not refresh after fix: {msg}")


# ── Check page ────────────────────────────────────────────────────────────────

class DependencyTree(QTreeWidget):
    """Dependency tree whose columns share the available width, so nothing is
    pushed off-screen in a small window and no space is wasted when maximized."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setHeaderLabels(["Dependency", "Status", "File", "Consist / Detail"])
        self.setAlternatingRowColors(True)
        self.setUniformRowHeights(True)   # keeps large reports (10k+ rows) fast
        self.setIndentation(18)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setStyleSheet("QTreeWidget::item { padding: 5px 6px; min-height: 22px; }")

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        status_width = 120
        flexible = max(self.viewport().width() - status_width, 300)
        self.setColumnWidth(0, int(flexible * 0.36))
        self.setColumnWidth(1, status_width)
        self.setColumnWidth(2, int(flexible * 0.34))
        # The last column stretches over whatever is left.


class CheckPage(QWidget):
    status_message = Signal(str)
    show_missing_requested = Signal(object, object)  # DependencyReport, act_path
    edit_consists_requested = Signal(object, object)  # DependencyReport, act_path

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._checker      = None
        self._file_service = None
        self._worker: Worker | None = None
        self._report: DependencyReport | None = None
        self._act_path: Path | None = None
        self._act_paths: dict[str, Path] = {}
        self._busy = False
        self._build_ui()
        self._reset_results()

    def set_checker(self, checker) -> None:
        self._checker = checker
        self._update_check_button()

    def set_file_service(self, fs) -> None:
        self._file_service = fs
        self._refresh_routes()

    # ── Layout ────────────────────────────────────────────────────────────

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(32, 24, 32, 24)
        root.setSpacing(12)

        root.addWidget(SectionTitle(
            "Check Activity",
            "Full dependency validation: service → consist → engines/wagons + path"
        ))
        root.addWidget(self._build_selector_card())

        stats = QHBoxLayout()
        stats.setSpacing(14)
        self._stat_overall = StatCard("Overall", "—", "●", theme.TEXT_MUTED)
        self._stat_passed  = StatCard("Passed",   "—", _MARK[CheckStatus.PASSED],  theme.SUCCESS)
        self._stat_warning = StatCard("Warnings", "—", _MARK[CheckStatus.WARNING], theme.WARNING)
        self._stat_failed  = StatCard("Failed",   "—", _MARK[CheckStatus.FAILED],  theme.ERROR)
        for card in (self._stat_overall, self._stat_passed,
                     self._stat_warning, self._stat_failed):
            stats.addWidget(card, 1)
        root.addLayout(stats)

        root.addWidget(self._build_results_card(), 1)

    def _build_selector_card(self) -> Card:
        card = Card("Choose an activity")

        row = QHBoxLayout()
        row.setSpacing(12)

        self._route_cb = QComboBox()
        self._route_cb.setPlaceholderText("Select route…")
        self._route_cb.currentTextChanged.connect(self._on_route_changed)

        self._activity_cb = QComboBox()
        self._activity_cb.setPlaceholderText("Select activity…")

        for label, combo, stretch in (("Route", self._route_cb, 2),
                                      ("Activity", self._activity_cb, 3)):
            combo.setMinimumHeight(34)
            column = QVBoxLayout()
            column.setSpacing(4)
            caption = QLabel(label)
            caption.setStyleSheet(f"color: {theme.TEXT_MUTED}; font-size: 11px;")
            column.addWidget(caption)
            column.addWidget(combo)
            row.addLayout(column, stretch)

        self._check_btn = QPushButton("▶  Run Check")
        self._check_btn.setObjectName("primary")
        self._check_btn.setMinimumSize(140, 34)
        self._check_btn.setEnabled(False)
        self._check_btn.clicked.connect(self._run_check)
        row.addWidget(self._check_btn, 0, Qt.AlignmentFlag.AlignBottom)
        card.body.addLayout(row)

        self._progress = ProgressPanel()
        self._progress.hide()
        card.body.addWidget(self._progress)
        return card

    def _build_results_card(self) -> Card:
        card = Card("Dependency tree")

        self._expand_btn = QPushButton("Expand all")
        self._expand_btn.clicked.connect(self._toggle_expand)

        self._export_btn = QPushButton("Export Report")
        self._export_btn.setToolTip("Save the check result as a text file")
        self._export_btn.clicked.connect(self._export_report)

        self._edit_consists_btn = QPushButton("Edit Consists")
        self._edit_consists_btn.setToolTip("Edit the consists used by this activity")
        self._edit_consists_btn.clicked.connect(self._edit_consists)

        self._missing_btn = QPushButton("View Missing")
        self._missing_btn.setObjectName("danger")
        self._missing_btn.setToolTip("List missing dependencies and fix them")
        self._missing_btn.clicked.connect(self._show_missing_page)

        for button in (self._expand_btn, self._export_btn,
                       self._edit_consists_btn, self._missing_btn):
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            card.header.addWidget(button)

        self._banner = InfoBar("")
        card.body.addWidget(self._banner)

        self._tree = DependencyTree()
        self._tree.itemExpanded.connect(self._sync_expand_button)
        self._tree.itemCollapsed.connect(self._sync_expand_button)
        card.body.addWidget(self._tree, 1)

        self._empty_label = QLabel()
        self._empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._empty_label.setWordWrap(True)
        self._empty_label.setStyleSheet(f"color: {theme.TEXT_MUTED}; font-size: 13px;")
        card.body.addWidget(self._empty_label, 1)
        return card

    # ── View state ────────────────────────────────────────────────────────

    def _reset_results(self, message: str = "") -> None:
        """Clear the previous result and show a placeholder instead of the tree."""
        self._report = None
        self._tree.clear()
        self._tree.hide()
        self._banner.hide()
        self._empty_label.setText(
            message or "Pick a route and an activity, then click Run Check."
        )
        self._empty_label.show()

        self._stat_overall.set_value("—")
        self._stat_overall.set_icon("●", theme.TEXT_MUTED)
        for card in (self._stat_passed, self._stat_warning, self._stat_failed):
            card.set_value("—")

        for button in (self._expand_btn, self._export_btn, self._edit_consists_btn):
            button.setEnabled(False)
        # The red "danger" style looks enabled even when disabled, so hide it.
        self._missing_btn.hide()
        self._sync_expand_button()

    def _expandable_items(self) -> list[QTreeWidgetItem]:
        found: list[QTreeWidgetItem] = []
        stack = [self._tree.topLevelItem(i) for i in range(self._tree.topLevelItemCount())]
        while stack:
            item = stack.pop()
            if item.childCount():
                found.append(item)
                stack.extend(item.child(i) for i in range(item.childCount()))
        return found

    def _sync_expand_button(self, *_) -> None:
        items = self._expandable_items()
        all_open = bool(items) and all(i.isExpanded() for i in items)
        self._expand_btn.setText("Collapse all" if all_open else "Expand all")

    def _toggle_expand(self) -> None:
        # expandAll/collapseAll emit a signal per row, and each one would re-walk
        # the whole tree — minutes on a large report. Sync once afterwards.
        self._tree.blockSignals(True)
        try:
            if self._expand_btn.text() == "Expand all":
                self._tree.expandAll()
            else:
                self._tree.collapseAll()
        finally:
            self._tree.blockSignals(False)
        self._sync_expand_button()

    def _update_check_button(self) -> None:
        self._check_btn.setEnabled(
            not self._busy and self._checker is not None and self._activity_cb.count() > 0
        )
        self._check_btn.setText("Checking…" if self._busy else "▶  Run Check")

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        self._route_cb.setEnabled(not busy)
        self._activity_cb.setEnabled(not busy)
        self._progress.setVisible(busy)
        self._update_check_button()

    # ── Data wiring ───────────────────────────────────────────────────────

    def _refresh_routes(self) -> None:
        self._route_cb.clear()
        if self._file_service:
            for r in self._file_service.get_routes():
                self._route_cb.addItem(r.name)

    def _on_route_changed(self, route_name: str) -> None:
        self._activity_cb.clear()
        self._act_paths.clear()
        if self._file_service and route_name:
            for act in self._file_service.list_activity_files(route_name):
                self._activity_cb.addItem(act.stem)
                self._act_paths[act.stem] = act
        self._activity_cb.setPlaceholderText(
            "Select activity…" if self._act_paths else "No activities in this route"
        )
        self._update_check_button()

    # ── Run ───────────────────────────────────────────────────────────────

    def _run_check(self) -> None:
        route    = self._route_cb.currentText()
        act_stem = self._activity_cb.currentText()
        act_path = self._act_paths.get(act_stem)
        if not route or not act_path or not self._checker or self._busy:
            return

        self._reset_results(f"Checking '{act_stem}'…")
        self._progress.reset()
        self._set_busy(True)
        self._act_path = act_path

        def do_check(progress=None):
            return self._checker.check(route, act_path, progress)

        self._worker = Worker(do_check)
        self._worker.progress.connect(self._progress.update)
        self._worker.succeeded.connect(self._on_done)
        self._worker.error.connect(self._on_error)
        self._worker.start()

    def _on_done(self, report: DependencyReport) -> None:
        self._set_busy(False)
        self._report = report

        c = report.counts()
        overall = report.overall
        self._stat_overall.set_value(overall.value)
        self._stat_overall.set_icon(_MARK[overall], _COLOR[overall])
        self._stat_passed.set_value(f"{c['Passed']:,}")
        self._stat_warning.set_value(f"{c['Warning']:,}")
        self._stat_failed.set_value(f"{c['Failed']:,}")

        subject = f"'{report.activity_name}' in route '{report.route_name}'"
        if overall == CheckStatus.FAILED:
            hint = " Click View Missing to review and fix them." if report.missing else ""
            self._banner.set_message(f"Problems found in {subject}.{hint}", "error")
        elif c["Warning"]:
            self._banner.set_message(f"{subject} passed with warnings.", "warning")
        else:
            self._banner.set_message(f"All dependencies found for {subject}.", "success")
        self._banner.show()

        build_dependency_tree(self._tree, report)
        has_rows = self._tree.topLevelItemCount() > 0
        self._tree.setVisible(has_rows)
        self._empty_label.setText("This activity has no dependencies to list.")
        self._empty_label.setVisible(not has_rows)

        self._expand_btn.setEnabled(has_rows)
        self._export_btn.setEnabled(True)
        self._edit_consists_btn.setEnabled(True)
        self._missing_btn.setVisible(bool(report.missing))
        self._missing_btn.setText(f"View Missing ({len(report.missing)})")
        self._sync_expand_button()

        self.status_message.emit(
            f"Check: {overall.value} — "
            f"{c['Passed']} ok, {c['Warning']} warnings, {c['Failed']} failed"
        )

    def _on_error(self, msg: str) -> None:
        self._set_busy(False)
        self._reset_results("The check could not be completed.")
        self._banner.set_message(f"Error: {msg}", "error")
        self._banner.show()
        self.status_message.emit(f"Error: {msg}")

    def _show_missing_page(self) -> None:
        if not self._report or not self._report.missing:
            return
        self.show_missing_requested.emit(self._report, self._act_path)

    def _edit_consists(self) -> None:
        if not self._report:
            return
        self.edit_consists_requested.emit(self._report, self._act_path)

    def _export_report(self) -> None:
        if not self._report:
            return
        path, _ = QFileDialog.getSaveFileName(
            self, "Save Report", "activity_report.txt", "Text Files (*.txt)"
        )
        if path:
            Path(path).write_text(self._report.to_text(), encoding="utf-8")
            self.status_message.emit(f"Report saved: {path}")
