from __future__ import annotations
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import (
    QComboBox, QDialog, QFileDialog, QFrame, QHBoxLayout, QLabel,
    QPushButton, QTreeWidget, QTreeWidgetItem,
    QVBoxLayout, QWidget,
)

from ui import theme
from ui.widgets import LogPanel, ProgressPanel, SectionTitle, Separator, Worker
from core.activity_checker import CheckStatus, DependencyReport, TrainDependency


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


def _make_section(label: str) -> QTreeWidgetItem:
    """Bold top-level section header row."""
    row = QTreeWidgetItem([label, "", "", ""])
    font = QFont()
    font.setBold(True)
    row.setFont(0, font)
    row.setForeground(0, QColor(theme.TEXT))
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
            con_row.setExpanded(bool(con.missing_stock))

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

    # Expand train row if it has any failures
    train_row.setExpanded(t.status != CheckStatus.PASSED)
    return train_row


def _bold_font() -> QFont:
    f = QFont()
    f.setBold(True)
    return f


def build_dependency_tree(tree: QTreeWidget, report: DependencyReport, on_fix=None) -> None:
    tree.clear()

    # ── Player Train ──────────────────────────────────────────────────────
    if report.player:
        sec = _make_section("PLAYER TRAIN")
        tree.addTopLevelItem(sec)
        sec.setExpanded(True)
        _add_train_rows(sec, report.player)
        sec.child(0).setExpanded(True)

    # ── AI Trains ─────────────────────────────────────────────────────────
    if report.ai_trains:
        sec = _make_section(f"AI TRAINS  ({len(report.ai_trains)})")
        tree.addTopLevelItem(sec)
        has_fail = any(t.status != CheckStatus.PASSED for t in report.ai_trains)
        sec.setExpanded(has_fail)
        for t in report.ai_trains:
            _add_train_rows(sec, t)

    # ── Traffic ───────────────────────────────────────────────────────────
    if report.traffic:
        sec = _make_section(f"TRAFFIC  ({len(report.traffic)})")
        tree.addTopLevelItem(sec)
        has_fail = any(tr.status != CheckStatus.PASSED for tr in report.traffic)
        sec.setExpanded(has_fail)
        for tr in report.traffic:
            row = QTreeWidgetItem()
            _col(row, 0, f"  {tr.name}")
            _col(row, 1, _badge(tr.status), _COLOR[tr.status])
            _col(row, 2, tr.filename)
            _col(row, 3,
                 "" if tr.found else "Traffic file not found in ROUTES\\<route>\\TRAFFIC",
                 theme.WARNING if not tr.found else None)
            sec.addChild(row)

    # ── Missing summary ───────────────────────────────────────────────────
    if report.missing:
        sec = _make_section(f"MISSING DEPENDENCIES  ({len(report.missing)})")
        tree.addTopLevelItem(sec)
        sec.setExpanded(True)
        for m in report.missing:
            row = QTreeWidgetItem()
            _col(row, 0, f"  {m['name']}")
            _col(row, 1, "✗  Failed", theme.ERROR)
            _col(row, 2, m["type"].replace("_", " ").title())
            consist = m.get("consist", "")
            _col(row, 3, f"Consist: {consist}" if consist else "", theme.TEXT_MUTED)
            sec.addChild(row)
            # Fix button for missing engines and wagons only
            is_stock = m["type"] in ("missing_engine", "missing_wagon")
            if on_fix and is_stock and consist and m.get("stock_name"):
                btn = QPushButton("Fix")
                btn.setFixedSize(54, 22)
                btn.setObjectName("primary")
                btn.clicked.connect(lambda checked=False, _m=m: on_fix(_m))
                tree.setItemWidget(row, 4, btn)


# ── Fix Stock Dialog ──────────────────────────────────────────────────────────

class FixStockDialog(QDialog):
    """Popup to replace a missing engine or wagon reference in one or all consists."""

    def __init__(self, missing_item: dict, file_service, stock_fixer, parent=None) -> None:
        super().__init__(parent)
        self._item   = missing_item
        self._fs     = file_service
        self._fixer  = stock_fixer
        self._kind   = "engine" if missing_item["type"] == "missing_engine" else "wagon"

        self.setWindowTitle("Fix Missing Stock")
        self.setMinimumWidth(500)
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

        consist_lbl = QLabel(
            f"In consist: "
            f"<span style='color:{theme.TEXT_MUTED};'>{missing_item['consist']}.con</span>"
        )
        consist_lbl.setTextFormat(Qt.TextFormat.RichText)

        card_layout.addWidget(missing_lbl)
        card_layout.addWidget(consist_lbl)
        layout.addWidget(card)

        # ── Replacement dropdown ───────────────────────────────────────────
        layout.addWidget(QLabel(f"Select replacement {self._kind}:"))
        self._combo = QComboBox()
        self._combo.setMinimumWidth(460)

        available = (
            file_service.list_all_engines()
            if self._kind == "engine"
            else file_service.list_all_wagons()
        )
        for name, folder in available:
            self._combo.addItem(f"{name}  ({folder})", (name, folder))

        if not available:
            self._combo.addItem(f"No .{'eng' if self._kind == 'engine' else 'wag'} files found in TRAINSET")
            self._combo.setEnabled(False)

        layout.addWidget(self._combo)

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
        close_btn = QPushButton("Close")

        self._btn_one.clicked.connect(self._replace_one)
        self._btn_all.clicked.connect(self._replace_all)
        close_btn.clicked.connect(self.accept)

        btn_row.addWidget(self._btn_one)
        btn_row.addWidget(self._btn_all)
        btn_row.addStretch()
        btn_row.addWidget(close_btn)
        layout.addLayout(btn_row)

        if not available:
            self._btn_one.setEnabled(False)
            self._btn_all.setEnabled(False)

    def _selected(self) -> tuple[str, str]:
        data = self._combo.currentData()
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

    def _replace_one(self) -> None:
        new_name, new_folder = self._selected()
        if not new_name:
            return
        result = self._fixer.replace_in_consist(
            consist_name=self._item["consist"],
            old_name=self._item["stock_name"],
            old_folder=self._item["stock_folder"],
            new_name=new_name,
            new_folder=new_folder,
            kind=self._kind,
        )
        self._show_result(result.success, result.message)

    def _replace_all(self) -> None:
        new_name, new_folder = self._selected()
        if not new_name:
            return
        result = self._fixer.replace_in_all_consists(
            old_name=self._item["stock_name"],
            old_folder=self._item["stock_folder"],
            new_name=new_name,
            new_folder=new_folder,
            kind=self._kind,
        )
        detail = ""
        if result.updated:
            names = ", ".join(result.updated[:4])
            suffix = f" + {len(result.updated) - 4} more" if len(result.updated) > 4 else ""
            detail = f"({names}{suffix})"
        self._show_result(result.success, result.message, detail)


# ── Check page ────────────────────────────────────────────────────────────────

class CheckPage(QWidget):
    status_message = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._checker      = None
        self._file_service = None
        self._stock_fixer  = None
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

    def set_stock_fixer(self, fixer) -> None:
        self._stock_fixer = fixer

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

        sel.addWidget(QLabel("Route:"))
        sel.addWidget(self._route_cb)
        sel.addSpacing(8)
        sel.addWidget(QLabel("Activity:"))
        sel.addWidget(self._activity_cb)
        sel.addStretch()
        sel.addWidget(self._check_btn)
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
        self._worker.finished.connect(self._on_done)
        self._worker.error.connect(self._on_error)
        self._worker.start()

    def _on_done(self, report: DependencyReport) -> None:
        self._check_btn.setEnabled(True)
        self._export_btn.setEnabled(True)
        self._raw_btn.setEnabled(True)
        self._report = report

        self._summary.update_report(report)
        on_fix = self._open_fix_dialog if (self._stock_fixer and self._file_service) else None
        build_dependency_tree(self._tree, report, on_fix=on_fix)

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

    def _open_fix_dialog(self, missing_item: dict) -> None:
        dlg = FixStockDialog(missing_item, self._file_service, self._stock_fixer, parent=self)
        dlg.exec()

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
