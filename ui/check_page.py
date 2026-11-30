from __future__ import annotations
import re
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import (
    QComboBox, QDialog, QFileDialog, QFrame, QHBoxLayout, QLabel,
    QPushButton, QTreeWidget, QTreeWidgetItem,
    QVBoxLayout, QWidget,
)

from ui import theme
from ui.shape_preview_widget import ShapePreviewWidget
from ui.widgets import BusyOverlay, COMBO_SEARCH_ROLE, LogPanel, make_combo_searchable, ProgressPanel, SectionTitle, Separator, Worker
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


# ── Summary bar ───────────────────────────────────────────────────────────────

class SummaryBar(QFrame):
    """Three stat chips: passed / warnings / failed."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFrameShape(QFrame.Shape.StyledPanel)
        self.setStyleSheet(f"background:{theme.SURFACE}; border:1px solid {theme.BORDER}; border-radius:8px;")
        row = QHBoxLayout(self)
        row.setContentsMargins(20, 10, 20, 10)
        row.setSpacing(32)

        self._overall = self._make_chip("Overall", theme.TEXT_MUTED)
        self._passed  = self._make_chip("Passed",  theme.SUCCESS)
        self._warning = self._make_chip("Warnings", theme.WARNING)
        self._failed  = self._make_chip("Failed",  theme.ERROR)

        for chip in (self._overall, self._passed, self._warning, self._failed):
            row.addWidget(chip)
        row.addStretch()

    @staticmethod
    def _make_chip(label: str, color: str) -> QLabel:
        w = QLabel(f"<span style='color:{color};font-size:20px;font-weight:700;'>—</span>"
                   f"<br><span style='color:{theme.TEXT_MUTED};font-size:11px;"
                   f"text-transform:uppercase;letter-spacing:1px;'>{label}</span>")
        w.setAlignment(Qt.AlignmentFlag.AlignCenter)
        w.setTextFormat(Qt.TextFormat.RichText)
        return w

    def _set(self, widget: QLabel, value: str, color: str, label: str) -> None:
        widget.setText(
            f"<span style='color:{color};font-size:20px;font-weight:700;'>{value}</span>"
            f"<br><span style='color:{theme.TEXT_MUTED};font-size:11px;"
            f"text-transform:uppercase;letter-spacing:1px;'>{label}</span>"
        )

    def update_report(self, report: DependencyReport) -> None:
        c = report.counts()
        ov = report.overall
        self._set(self._overall, ov.value,     _COLOR[ov],             "Overall")
        self._set(self._passed,  str(c["Passed"]),  theme.SUCCESS,  "Passed")
        self._set(self._warning, str(c["Warning"]), theme.WARNING,  "Warnings")
        self._set(self._failed,  str(c["Failed"]),  theme.ERROR,    "Failed")

    def reset(self) -> None:
        for chip, lbl in (
            (self._overall, "Overall"),
            (self._passed,  "Passed"),
            (self._warning, "Warnings"),
            (self._failed,  "Failed"),
        ):
            self._set(chip, "—", theme.TEXT_MUTED, lbl)


# ── Tree builder ──────────────────────────────────────────────────────────────

def _col(item: QTreeWidgetItem, col: int, text: str, color: str | None = None) -> None:
    item.setText(col, text)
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


def _action_button(text: str, width: int) -> QPushButton:
    """Small in-row action button (Fix / Replace). The app-wide QPushButton
    style pads 7px/18px, which clips text this size — trim padding locally
    so the full label always fits."""
    btn = QPushButton(text)
    btn.setObjectName("primary")
    btn.setFixedSize(width, 30)
    btn.setStyleSheet("QPushButton#primary { padding: 4px 6px; font-size: 12px; }")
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
    """Two top-level groups — FAILED and PASSED — each collapsed by default.
    Every train (player + AI), traffic entry, and static consist is sorted
    into one group or the other by its own status, so every problem in the
    activity lands in one place instead of being scattered across
    Player/AI/Traffic sections. Leaving everything collapsed keeps a large
    tree scannable; the user expands whatever they want to look at."""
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
    ) -> None:
        total = len(trains) + len(traffic) + len(statics)
        if not total:
            return
        sec = _make_section(f"{label}  ({total})", color)
        tree.addTopLevelItem(sec)
        sec.setExpanded(False)
        for t in trains:
            _add_train_rows(sec, t)
        for tr in traffic:
            _add_traffic_row(sec, tr)
        for sc in statics:
            _add_static_consist_rows(sec, sc)

    _build_group("FAILED", theme.ERROR,   failed_trains, failed_traffic, failed_static)
    _build_group("PASSED", theme.SUCCESS, passed_trains, passed_traffic, passed_static)


# ── Fix Stock Dialog ──────────────────────────────────────────────────────────

class FixStockDialog(QDialog):
    """Popup to replace a missing engine or wagon reference in one or all consists."""

    def __init__(self, missing_item: dict, file_service, stock_fixer, parent=None, previewer=None) -> None:
        super().__init__(parent)
        self._item   = missing_item
        self._fs     = file_service
        self._fixer  = stock_fixer
        self._kind   = "engine" if missing_item["type"] == "missing_engine" else "wagon"
        self._worker: Worker | None = None
        # Traction type (Electric/Diesel/Other) of the missing loco, guessed from its
        # name/folder — shown so the user knows what kind of replacement to pick, and
        # used to pre-filter the replacement list below. Only meaningful for engines;
        # ordinary freight/passenger wagons aren't diesel/electric.
        self._traction = (
            _classify_traction(missing_item.get("stock_name", ""), missing_item.get("stock_folder", ""))
            if self._kind == "engine" else ""
        )
        self._loco_type_label = (
            _loco_type_label(missing_item.get("stock_name", ""), missing_item.get("stock_folder", ""))
            if self._kind == "engine" else ""
        )

        self.setWindowTitle("Fix Missing Stock")
        self.setMinimumWidth(780)
        self.setModal(True)

        layout = QVBoxLayout(self)
        layout.setSpacing(14)
        layout.setContentsMargins(20, 20, 20, 20)

        # ── Info card ─────────────────────────────────────────────────────
        card = QFrame()
        card.setStyleSheet(
            f"QFrame {{ background:{theme.SURFACE}; border:1px solid {theme.BORDER};"
            f" border-radius:6px; padding:10px; }}"
        )
        card_layout = QVBoxLayout(card)
        card_layout.setSpacing(4)

        missing_lbl = QLabel(
            f"Missing {self._kind}: "
            f"<span style='color:{theme.ERROR}; font-weight:600;'>{missing_item['name']}</span>"
        )
        missing_lbl.setTextFormat(Qt.TextFormat.RichText)

        self._act_path = Path(missing_item["act_path"]) if missing_item.get("act_path") else None
        consist_where = (
            f"{missing_item['consist']} (static, inline in {self._act_path.name})"
            if self._act_path else f"{missing_item['consist']}.con"
        )
        consist_lbl = QLabel(
            f"In consist: "
            f"<span style='color:{theme.TEXT_MUTED};'>{consist_where}</span>"
        )
        consist_lbl.setTextFormat(Qt.TextFormat.RichText)

        card_layout.addWidget(missing_lbl)
        if self._loco_type_label:
            type_lbl = QLabel(
                f"Type: <span style='color:{theme.TEXT};font-weight:600;'>{self._loco_type_label}</span>"
            )
            type_lbl.setTextFormat(Qt.TextFormat.RichText)
            card_layout.addWidget(type_lbl)
        card_layout.addWidget(consist_lbl)
        layout.addWidget(card)

        # ── Replacement dropdown ───────────────────────────────────────────
        layout.addWidget(QLabel(f"Select replacement {self._kind} (type to search):"))

        self._available = (
            file_service.list_all_engines()
            if self._kind == "engine"
            else file_service.list_all_wagons()
        )

        # Traction-type filter — only meaningful for engines (electric vs diesel)
        self._type_filter: QComboBox | None = None
        if self._kind == "engine":
            filter_row = QHBoxLayout()
            filter_row.addWidget(QLabel("Type:"))
            self._type_filter = QComboBox()
            self._type_filter.addItems(["All Types", "Electric", "Diesel", "Other"])
            if self._traction in ("Electric", "Diesel"):
                # Pre-filter to the missing loco's own type — the common case is
                # wanting a same-type replacement, and _repopulate_combo() below
                # will build the list against whatever this ends up set to.
                self._type_filter.blockSignals(True)
                self._type_filter.setCurrentText(self._traction)
                self._type_filter.blockSignals(False)
            self._type_filter.currentTextChanged.connect(self._repopulate_combo)
            filter_row.addWidget(self._type_filter)
            filter_row.addStretch()
            layout.addLayout(filter_row)

        self._combo = QComboBox()
        self._combo.setMinimumWidth(460)
        self._combo.setEditable(True)
        self._combo.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)

        self._repopulate_combo()
        make_combo_searchable(self._combo, search_role=COMBO_SEARCH_ROLE)
        layout.addWidget(self._combo)

        # Large preview of whichever replacement is highlighted, TSRE-style
        self._preview = ShapePreviewWidget()
        self._preview.set_previewer(previewer)
        layout.addWidget(self._preview)
        self._combo.currentIndexChanged.connect(self._on_combo_changed)

        # ── Status label ──────────────────────────────────────────────────
        self._status_lbl = QLabel("")
        self._status_lbl.setWordWrap(True)
        self._status_lbl.setTextFormat(Qt.TextFormat.RichText)
        layout.addWidget(self._status_lbl)

        # ── Buttons ───────────────────────────────────────────────────────
        btn_row = QHBoxLayout()
        self._btn_one = QPushButton("Replace in This Consist")
        self._btn_one.setObjectName("primary")
        self._btn_all = QPushButton("Replace in All Consists")
        self._close_btn = QPushButton("Close")

        self._btn_one.clicked.connect(self._replace_one)
        self._btn_all.clicked.connect(self._replace_all)
        self._close_btn.clicked.connect(self.accept)

        if self._act_path:
            # Static stock lives in the .act, not a shared .con — "all consists" doesn't apply
            self._btn_one.setText("Replace in This Activity")
            self._btn_all.setVisible(False)

        btn_row.addWidget(self._btn_one)
        btn_row.addWidget(self._btn_all)
        btn_row.addStretch()
        btn_row.addWidget(self._close_btn)
        layout.addLayout(btn_row)

        if not self._available:
            self._btn_one.setEnabled(False)
            self._btn_all.setEnabled(False)

        self._overlay = BusyOverlay(self)

    def _on_combo_changed(self, idx: int) -> None:
        data = self._combo.itemData(idx) if idx >= 0 else None
        if data:
            self._preview.show_stock(self._kind.capitalize(), data[0], data[1])
        else:
            self._preview.clear()

    def _repopulate_combo(self, *_args) -> None:
        type_filter = self._type_filter.currentText() if self._type_filter else "All Types"
        items = self._available
        if type_filter != "All Types":
            items = [
                (n, f) for n, f in self._available
                if _classify_traction(n, f) == type_filter
            ]

        self._combo.blockSignals(True)
        self._combo.clear()
        for name, folder in items:
            self._combo.addItem(f"{name}  ({folder})", (name, folder))
            self._combo.setItemData(self._combo.count() - 1, name, COMBO_SEARCH_ROLE)
        self._combo.setCurrentIndex(-1)
        self._combo.clearEditText()
        self._combo.blockSignals(False)
        if hasattr(self, "_preview"):
            self._preview.clear()

        if not items:
            placeholder = "No matching stock found" if self._available else (
                f"No .{'eng' if self._kind == 'engine' else 'wag'} files found in TRAINSET"
            )
            self._combo.addItem(placeholder)
            self._combo.setEnabled(False)
        else:
            self._combo.setEnabled(True)

    def _selected(self) -> tuple[str, str]:
        idx = self._combo.currentIndex()
        if idx < 0:
            idx = self._combo.findText(self._combo.currentText(), Qt.MatchFlag.MatchFixedString)
        if idx < 0:
            return ("", "")
        data = self._combo.itemData(idx)
        return data if data else ("", "")

    def _show_result(self, success: bool, message: str, detail: str = "") -> None:
        color = theme.SUCCESS if success else theme.ERROR
        text = f"<span style='color:{color};'>{message}</span>"
        if detail:
            text += f"<span style='color:{theme.TEXT_MUTED};'>  {detail}</span>"
        self._status_lbl.setText(text)
        if success:
            self._btn_one.setEnabled(False)
            self._btn_all.setEnabled(False)

    def _set_busy(self, busy: bool, message: str = "") -> None:
        for w in (self._btn_one, self._btn_all, self._close_btn, self._combo):
            w.setEnabled(not busy)
        if self._type_filter:
            self._type_filter.setEnabled(not busy)
        if busy:
            self._overlay.start(message)
        else:
            self._overlay.stop()
            # Re-disable controls that should stay off (e.g. no stock available).
            if not self._available:
                self._btn_one.setEnabled(False)
                self._btn_all.setEnabled(False)
                self._combo.setEnabled(False)

    def _run_async(self, work, on_done) -> None:
        self._set_busy(True, "Applying replacement, please wait…")
        self._worker = Worker(lambda progress=None: work())
        self._worker.succeeded.connect(on_done)
        self._worker.error.connect(self._on_worker_error)
        self._worker.start()

    def _on_worker_error(self, msg: str) -> None:
        self._set_busy(False)
        self._status_lbl.setText(f"<span style='color:{theme.ERROR};'>Error: {msg}</span>")

    def closeEvent(self, event) -> None:
        if self._worker and self._worker.isRunning():
            event.ignore()
            return
        super().closeEvent(event)

    def reject(self) -> None:
        if self._worker and self._worker.isRunning():
            return
        super().reject()

    def _replace_one(self) -> None:
        new_name, new_folder = self._selected()
        if not new_name:
            self._status_lbl.setText(
                f"<span style='color:{theme.WARNING};'>Select a replacement {self._kind} first</span>"
            )
            return
        if self._act_path:
            self._run_async(
                lambda: self._fixer.replace_in_activity(
                    act_path=self._act_path,
                    old_name=self._item["stock_name"],
                    old_folder=self._item["stock_folder"],
                    new_name=new_name,
                    new_folder=new_folder,
                    kind=self._kind,
                ),
                self._on_replace_one_done,
            )
            return
        self._run_async(
            lambda: self._fixer.replace_in_consist(
                consist_name=self._item["consist"],
                old_name=self._item["stock_name"],
                old_folder=self._item["stock_folder"],
                new_name=new_name,
                new_folder=new_folder,
                kind=self._kind,
            ),
            self._on_replace_one_done,
        )

    def _on_replace_one_done(self, result) -> None:
        self._set_busy(False)
        self._show_result(result.success, result.message)

    def _replace_all(self) -> None:
        new_name, new_folder = self._selected()
        if not new_name:
            self._status_lbl.setText(
                f"<span style='color:{theme.WARNING};'>Select a replacement {self._kind} first</span>"
            )
            return
        self._run_async(
            lambda: self._fixer.replace_in_all_consists(
                old_name=self._item["stock_name"],
                old_folder=self._item["stock_folder"],
                new_name=new_name,
                new_folder=new_folder,
                kind=self._kind,
            ),
            self._on_replace_all_done,
        )

    def _on_replace_all_done(self, result) -> None:
        self._set_busy(False)
        detail = ""
        if result.updated:
            names = ", ".join(result.updated[:4])
            suffix = f" + {len(result.updated) - 4} more" if len(result.updated) > 4 else ""
            detail = f"({names}{suffix})"
        self._show_result(result.success, result.message, detail)


# ── Replace Consist Dialog ────────────────────────────────────────────────────

class ReplaceConsistDialog(QDialog):
    """Popup to replace a missing consist reference with any other consist,
    scoped to the service(s) of the current activity that use it."""

    def __init__(self, missing_item: dict, srv_paths: list[Path], file_service, replacer, parent=None) -> None:
        super().__init__(parent)
        self._item      = missing_item
        self._srv_paths = srv_paths
        self._replacer  = replacer
        self._worker: Worker | None = None

        self.setWindowTitle("Replace Consist")
        self.setMinimumWidth(500)
        self.setModal(True)

        layout = QVBoxLayout(self)
        layout.setSpacing(14)
        layout.setContentsMargins(20, 20, 20, 20)

        card = QFrame()
        card.setStyleSheet(
            f"QFrame {{ background:{theme.SURFACE}; border:1px solid {theme.BORDER};"
            f" border-radius:6px; padding:10px; }}"
        )
        card_layout = QVBoxLayout(card)
        card_layout.setSpacing(4)

        missing_lbl = QLabel(
            f"Replace consist: "
            f"<span style='color:{theme.ERROR}; font-weight:600;'>{missing_item['name']}</span>"
        )
        missing_lbl.setTextFormat(Qt.TextFormat.RichText)
        card_layout.addWidget(missing_lbl)

        svc_names = ", ".join(p.stem for p in srv_paths) if srv_paths else "(no service in this activity uses it)"
        svc_lbl = QLabel(f"Used by service(s): <span style='color:{theme.TEXT_MUTED};'>{svc_names}</span>")
        svc_lbl.setTextFormat(Qt.TextFormat.RichText)
        svc_lbl.setWordWrap(True)
        card_layout.addWidget(svc_lbl)
        layout.addWidget(card)

        layout.addWidget(QLabel("Select replacement consist (type to search):"))

        self._available = file_service.get_consist_names() if file_service else []

        self._combo = QComboBox()
        self._combo.setMinimumWidth(460)
        self._combo.setEditable(True)
        self._combo.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)

        for name in self._available:
            self._combo.addItem(name)
        self._combo.setCurrentIndex(-1)
        self._combo.clearEditText()
        make_combo_searchable(self._combo)
        layout.addWidget(self._combo)

        self._status_lbl = QLabel("")
        self._status_lbl.setWordWrap(True)
        self._status_lbl.setTextFormat(Qt.TextFormat.RichText)
        layout.addWidget(self._status_lbl)

        btn_row = QHBoxLayout()
        self._btn_replace = QPushButton("Replace")
        self._btn_replace.setObjectName("primary")
        self._close_btn = QPushButton("Close")

        self._btn_replace.clicked.connect(self._replace)
        self._close_btn.clicked.connect(self.accept)

        btn_row.addWidget(self._btn_replace)
        btn_row.addStretch()
        btn_row.addWidget(self._close_btn)
        layout.addLayout(btn_row)

        if not self._available or not self._srv_paths:
            self._btn_replace.setEnabled(False)

        self._overlay = BusyOverlay(self)

    def _selected(self) -> str:
        idx = self._combo.currentIndex()
        if idx < 0:
            idx = self._combo.findText(self._combo.currentText(), Qt.MatchFlag.MatchFixedString)
        if idx < 0:
            return self._combo.currentText().strip()
        return self._combo.itemText(idx)

    def _set_busy(self, busy: bool, message: str = "") -> None:
        for w in (self._btn_replace, self._close_btn, self._combo):
            w.setEnabled(not busy)
        if busy:
            self._overlay.start(message)
        else:
            self._overlay.stop()
            if not self._available or not self._srv_paths:
                self._btn_replace.setEnabled(False)

    def closeEvent(self, event) -> None:
        if self._worker and self._worker.isRunning():
            event.ignore()
            return
        super().closeEvent(event)

    def reject(self) -> None:
        if self._worker and self._worker.isRunning():
            return
        super().reject()

    def _replace(self) -> None:
        new_name = self._selected()
        if not new_name:
            self._status_lbl.setText(
                f"<span style='color:{theme.WARNING};'>Select a replacement consist first</span>"
            )
            return
        self._set_busy(True, "Replacing consist reference, please wait…")
        self._worker = Worker(lambda progress=None: self._replacer.replace_in_services(
            self._srv_paths, self._item["name"], new_name,
        ))
        self._worker.succeeded.connect(self._on_replace_done)
        self._worker.error.connect(self._on_replace_error)
        self._worker.start()

    def _on_replace_done(self, result) -> None:
        self._set_busy(False)
        color = theme.SUCCESS if result.success else theme.ERROR
        self._status_lbl.setText(f"<span style='color:{color};'>{result.message}</span>")
        if result.success:
            self._btn_replace.setEnabled(False)

    def _on_replace_error(self, msg: str) -> None:
        self._set_busy(False)
        self._status_lbl.setText(f"<span style='color:{theme.ERROR};'>Error: {msg}</span>")


# ── Missing Dependencies page ───────────────────────────────────────────────────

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
        self._report: DependencyReport | None = None
        self._act_path: Path | None = None
        self._refresh_worker: Worker | None = None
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

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(32, 28, 32, 28)
        root.setSpacing(14)

        header_row = QHBoxLayout()
        self._title = SectionTitle("Missing Dependencies", "Every dependency the last check could not resolve")
        header_row.addWidget(self._title)
        header_row.addStretch()
        self._back_btn = QPushButton("← Back to Check")
        self._back_btn.setObjectName("primary")
        self._back_btn.clicked.connect(self.back_requested.emit)
        header_row.addWidget(self._back_btn)
        root.addLayout(header_row)
        root.addWidget(Separator())

        self._summary_lbl = QLabel("")
        self._summary_lbl.setTextFormat(Qt.TextFormat.RichText)
        root.addWidget(self._summary_lbl)

        self._tree = QTreeWidget()
        self._tree.setHeaderLabels(["Name", "Type", "Detail", ""])
        self._tree.setAlternatingRowColors(True)
        self._tree.setColumnWidth(0, 320)
        self._tree.setColumnWidth(1, 160)
        self._tree.setColumnWidth(2, 320)
        self._tree.setColumnWidth(3, 110)
        self._tree.setIndentation(18)
        self._tree.setUniformRowHeights(False)
        self._tree.setStyleSheet(
            "QTreeWidget::item { padding: 6px 8px; min-height: 34px; }"
        )
        root.addWidget(self._tree, 1)

    def show_report(self, report: DependencyReport, act_path: Path | None = None) -> None:
        self._report = report
        if act_path is not None:
            self._act_path = act_path
        self._summary_lbl.setText(
            f"<span style='font-size:15px;font-weight:700;'>{report.activity_name}</span>"
            f"<br><span style='color:{theme.TEXT_MUTED};'>"
            f"{len(report.missing)} missing dependenc{'y' if len(report.missing) == 1 else 'ies'}"
            f" in route '{report.route_name}'</span>"
        )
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

        def _add_fix_button(row: QTreeWidgetItem, m: dict) -> None:
            if on_fix and m.get("stock_name"):
                btn = _action_button("Fix", 64)
                btn.clicked.connect(lambda checked=False, _m=m: on_fix(_m))
                self._tree.setItemWidget(row, 3, btn)

        for group_key in sorted(by_consist):
            items = by_consist[group_key]
            consist_name = items[0]["consist"]
            is_static = bool(items[0].get("act_path"))
            group = QTreeWidgetItem()
            _col(group, 0, group_key)
            _col(group, 1, f"{len(items)} missing")
            group.setFont(0, _bold_font())
            group.setForeground(0, QColor(theme.TEXT))
            group.setBackground(0, QColor(theme.SURFACE2))
            group.setBackground(1, QColor(theme.SURFACE2))
            group.setBackground(2, QColor(theme.SURFACE2))
            group.setBackground(3, QColor(theme.SURFACE2))
            self._tree.addTopLevelItem(group)
            group.setExpanded(True)
            if on_replace and not is_static:   # Replace rewrites .srv refs; static consists have none
                btn = _action_button("Replace", 100)
                btn.clicked.connect(lambda checked=False, _n=consist_name: on_replace({"name": _n}))
                self._tree.setItemWidget(group, 3, btn)
            for m in items:
                row = QTreeWidgetItem()
                _col(row, 0, f"  {m['name']}")
                _col(row, 1, m["type"].replace("_", " ").title())
                if m["type"] == "missing_engine":
                    label = _loco_type_label(m.get("stock_name", ""), m.get("stock_folder", ""))
                    _col(row, 2, label, theme.TEXT_MUTED)
                row.setForeground(0, QColor(theme.ERROR))
                group.addChild(row)
                _add_fix_button(row, m)

        for m in other_items:
            row = QTreeWidgetItem()
            _col(row, 0, m["name"])
            _col(row, 1, m["type"].replace("_", " ").title())
            _col(row, 2, "", theme.TEXT_MUTED)
            row.setForeground(0, QColor(theme.ERROR))
            self._tree.addTopLevelItem(row)
            if on_replace and m["type"] == "missing_consist":
                btn = _action_button("Replace", 100)
                btn.clicked.connect(lambda checked=False, _m=m: on_replace(_m))
                self._tree.setItemWidget(row, 3, btn)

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
        self._build_ui()

    def set_checker(self, checker) -> None:
        self._checker = checker

    def set_file_service(self, fs) -> None:
        self._file_service = fs
        self._refresh_routes()

    def append_log(self, level: str, message: str) -> None:
        self._log_panel.append_entry(level, message)

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(32, 28, 32, 28)
        root.setSpacing(14)

        root.addWidget(SectionTitle(
            "Check Activity",
            "Full dependency validation: service → consist → engines/wagons + path"
        ))
        root.addWidget(Separator())

        # ── Selector row ──────────────────────────────────────────────────
        sel = QHBoxLayout()
        sel.setSpacing(10)

        self._route_cb = QComboBox()
        self._route_cb.setMinimumWidth(200)
        self._route_cb.setPlaceholderText("Select route…")
        self._route_cb.currentTextChanged.connect(self._on_route_changed)

        self._activity_cb = QComboBox()
        self._activity_cb.setMinimumWidth(280)
        self._activity_cb.setPlaceholderText("Select activity…")

        self._check_btn = QPushButton("Run Check")
        self._check_btn.setObjectName("primary")
        self._check_btn.setEnabled(False)
        self._check_btn.clicked.connect(self._run_check)

        self._export_btn = QPushButton("Export Report")
        self._export_btn.setEnabled(False)
        self._export_btn.clicked.connect(self._export_report)

        self._missing_btn = QPushButton("View Missing")
        self._missing_btn.setObjectName("danger")
        self._missing_btn.setEnabled(False)
        self._missing_btn.clicked.connect(self._show_missing_page)

        self._edit_consists_btn = QPushButton("Edit Consists")
        self._edit_consists_btn.setEnabled(False)
        self._edit_consists_btn.clicked.connect(self._edit_consists)

        sel.addWidget(QLabel("Route:"))
        sel.addWidget(self._route_cb)
        sel.addSpacing(8)
        sel.addWidget(QLabel("Activity:"))
        sel.addWidget(self._activity_cb)
        sel.addStretch()
        sel.addWidget(self._check_btn)
        sel.addWidget(self._missing_btn)
        sel.addWidget(self._edit_consists_btn)
        sel.addWidget(self._export_btn)
        root.addLayout(sel)

        # ── Progress ──────────────────────────────────────────────────────
        self._progress = ProgressPanel()
        root.addWidget(self._progress)

        # ── Summary bar ───────────────────────────────────────────────────
        self._summary = SummaryBar()
        root.addWidget(self._summary)

        # ── Dependency tree (table-style) ─────────────────────────────────
        tree_lbl = QLabel("DEPENDENCY TREE")
        tree_lbl.setObjectName("section")
        root.addWidget(tree_lbl)

        self._tree = QTreeWidget()
        self._tree.setHeaderLabels(["Dependency", "Status", "File", "Consist / Detail", ""])
        self._tree.setAlternatingRowColors(True)
        self._tree.setColumnWidth(0, 250)
        self._tree.setColumnWidth(1, 110)
        self._tree.setColumnWidth(2, 220)
        self._tree.setColumnWidth(3, 300)
        self._tree.setColumnWidth(4, 60)
        self._tree.setUniformRowHeights(False)
        self._tree.setIndentation(16)
        root.addWidget(self._tree, 1)

        # ── Parse log (shows what was extracted from .act) ────────────────
        log_row = QHBoxLayout()
        log_lbl = QLabel("PARSE LOG")
        log_lbl.setObjectName("section")
        log_row.addWidget(log_lbl)
        log_row.addStretch()
        self._raw_btn = QPushButton("Show Raw .act Block")
        self._raw_btn.setEnabled(False)
        self._raw_btn.setFixedWidth(160)
        self._raw_btn.clicked.connect(self._show_raw_block)
        log_row.addWidget(self._raw_btn)
        root.addLayout(log_row)

        self._log_panel = LogPanel()
        self._log_panel.setMaximumHeight(140)
        root.addWidget(self._log_panel)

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
        self._check_btn.setEnabled(self._activity_cb.count() > 0)

    # ── Run ───────────────────────────────────────────────────────────────

    def _run_check(self) -> None:
        route    = self._route_cb.currentText()
        act_stem = self._activity_cb.currentText()
        act_path = self._act_paths.get(act_stem)
        if not route or not act_path or not self._checker:
            return

        self._check_btn.setEnabled(False)
        self._export_btn.setEnabled(False)
        self._raw_btn.setEnabled(False)
        self._missing_btn.setEnabled(False)
        self._missing_btn.setText("View Missing")
        self._edit_consists_btn.setEnabled(False)
        self._tree.clear()
        self._log_panel.clear()
        self._summary.reset()
        self._progress.reset()
        self._report   = None
        self._act_path = act_path

        def do_check(progress=None):
            return self._checker.check(route, act_path, progress)

        self._worker = Worker(do_check)
        self._worker.progress.connect(self._progress.update)
        self._worker.succeeded.connect(self._on_done)
        self._worker.error.connect(self._on_error)
        self._worker.start()

    def _on_done(self, report: DependencyReport) -> None:
        self._check_btn.setEnabled(True)
        self._export_btn.setEnabled(True)
        self._raw_btn.setEnabled(True)
        self._report = report

        self._missing_btn.setEnabled(bool(report.missing))
        self._missing_btn.setText(
            f"View Missing ({len(report.missing)})" if report.missing else "View Missing"
        )
        self._edit_consists_btn.setEnabled(True)

        self._summary.update_report(report)
        build_dependency_tree(self._tree, report)

        c = report.counts()
        msg = (
            f"{report.overall.value} — "
            f"{c['Passed']} ok, {c['Warning']} warnings, {c['Failed']} failed"
        )
        self._progress.update(100, msg)
        self.status_message.emit(f"Check: {msg}")

    def _on_error(self, msg: str) -> None:
        self._check_btn.setEnabled(True)
        self._progress.update(0, f"Error: {msg}")
        self.status_message.emit(f"Error: {msg}")

    def _show_missing_page(self) -> None:
        if not self._report or not self._report.missing:
            return
        self.show_missing_requested.emit(self._report, self._act_path)

    def _edit_consists(self) -> None:
        if not self._report:
            return
        self.edit_consists_requested.emit(self._report, self._act_path)

    def _show_raw_block(self) -> None:
        """Dump the raw Player_Service_Definition and Traffic_Definition blocks into the log panel."""
        if not self._act_path:
            return
        from services.file_service import _read_msts_file, _extract_block, _extract_all_blocks
        text = _read_msts_file(self._act_path)
        ps = _extract_block(text, "Player_Service_Definition")
        td = _extract_block(text, "Traffic_Definition")
        self._log_panel.clear()
        self._log_panel.append_entry(
            "INFO",
            f"=== Player_Service_Definition (first 400 chars) ===\n"
            + (ps[:400] if ps else "BLOCK NOT FOUND"),
        )
        if td:
            svcs = _extract_all_blocks(td, "Service_Definition")
            self._log_panel.append_entry(
                "INFO",
                f"=== Traffic_Definition: {len(svcs)} Service_Definition blocks ===\n"
                + "\n".join(f"  [{i+1}] {blk.strip()[:120]}" for i, blk in enumerate(svcs[:10])),
            )
        else:
            self._log_panel.append_entry("WARNING", "Traffic_Definition block NOT FOUND")

    def _export_report(self) -> None:
        if not self._report:
            return
        path, _ = QFileDialog.getSaveFileName(
            self, "Save Report", "activity_report.txt", "Text Files (*.txt)"
        )
        if path:
            Path(path).write_text(self._report.to_text(), encoding="utf-8")
            self.status_message.emit(f"Report saved: {path}")
