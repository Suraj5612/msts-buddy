from __future__ import annotations
from pathlib import Path

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QGuiApplication
from PySide6.QtWidgets import (
    QFileDialog, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QPushButton,
    QTableWidgetItem, QVBoxLayout, QWidget,
)

from core.activity_packager import StockRequirement, parse_stock_report
from ui import theme
from ui.widgets import (
    ActivityPicker, Card, InfoBar, LogPanel, ProgressPanel, SectionTitle, Worker, make_table,
)


class PackagePage(QWidget):
    status_message = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._packager = None
        self._file_service = None
        self._worker: Worker | None = None
        self._busy = False
        self._zip_path: Path | None = None
        self._report_text = ""
        self._build_ui()
        self._reset_results()
        self._update_controls()

    def set_packager(self, packager) -> None:
        self._packager = packager
        self._update_controls()

    def set_file_service(self, fs) -> None:
        self._file_service = fs
        self._picker.set_file_service(fs)

    # ── Layout ────────────────────────────────────────────────────────────

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(32, 24, 32, 24)
        root.setSpacing(12)

        root.addWidget(SectionTitle(
            "Package Activity", "Bundle an activity with its dependencies into a ZIP"))

        columns = QHBoxLayout()
        columns.setSpacing(16)

        steps = QVBoxLayout()
        steps.setSpacing(14)
        self._picker = ActivityPicker("1.  Choose an activity")
        self._picker.changed.connect(self._on_selection_changed)
        steps.addWidget(self._picker)
        steps.addWidget(self._build_output_card())
        steps.addWidget(self._build_action_card())
        steps.addStretch()

        columns.addLayout(steps, 2)
        columns.addWidget(self._build_results_card(), 3)
        root.addLayout(columns, 1)

    def _build_output_card(self) -> Card:
        card = Card("2.  Choose where to save it")
        row = QHBoxLayout()
        row.setSpacing(8)
        self._out_edit = QLineEdit()
        self._out_edit.setPlaceholderText("Desktop (default)")
        self._out_edit.setToolTip(f"Leave empty to save to {Path.home() / 'Desktop'}")
        self._out_edit.setMinimumHeight(34)
        self._browse_btn = QPushButton("Browse…")
        self._browse_btn.setMinimumHeight(34)
        self._browse_btn.clicked.connect(self._browse_output)
        row.addWidget(self._out_edit, 1)
        row.addWidget(self._browse_btn)
        card.body.addLayout(row)
        return card

    def _build_action_card(self) -> Card:
        card = Card("3.  Create the package")
        self._package_btn = QPushButton("Create Package")
        self._package_btn.setObjectName("primary")
        self._package_btn.setMinimumHeight(42)
        self._package_btn.clicked.connect(self._run_package)
        card.body.addWidget(self._package_btn)
        self._progress = ProgressPanel()
        self._progress.hide()
        card.body.addWidget(self._progress)
        self._action_hint = QLabel()
        self._action_hint.setWordWrap(True)
        self._action_hint.setStyleSheet(f"color: {theme.TEXT_MUTED}; font-size: 11px;")
        card.body.addWidget(self._action_hint)
        return card

    def _build_results_card(self) -> Card:
        card = Card("Required rolling stock")

        self._copy_btn = QPushButton("Copy report")
        self._copy_btn.setToolTip("Copy the full stock report as text")
        self._copy_btn.clicked.connect(self._copy_report)
        self._open_btn = QPushButton("Open folder")
        self._open_btn.setToolTip("Show the folder containing the package")
        self._open_btn.clicked.connect(self._open_folder)
        self._log_btn = QPushButton("Show log")
        self._log_btn.setCheckable(True)
        self._log_btn.toggled.connect(self._toggle_log)
        for button in (self._copy_btn, self._open_btn, self._log_btn):
            card.header.addWidget(button)

        self._banner = InfoBar("")
        card.body.addWidget(self._banner)

        filter_row = QHBoxLayout()
        self._summary = QLabel()
        self._summary.setStyleSheet(f"color: {theme.TEXT_MUTED}; font-size: 12px;")
        self._search = QLineEdit()
        self._search.setPlaceholderText("Search stock…")
        self._search.setClearButtonEnabled(True)
        self._search.setMaximumWidth(260)
        self._search.textChanged.connect(self._apply_filter)
        filter_row.addWidget(self._summary, 1)
        filter_row.addWidget(self._search, 1)
        card.body.addLayout(filter_row)

        table = make_table(["Type", "Name", "Folder", "Status"])
        header = table.horizontalHeader()
        for column, width in ((0, 90), (3, 100)):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.Fixed)
            table.setColumnWidth(column, width)
        self._table = table
        card.body.addWidget(table, 1)

        self._empty_label = QLabel()
        self._empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._empty_label.setWordWrap(True)
        self._empty_label.setStyleSheet(f"color: {theme.TEXT_MUTED}; font-size: 13px;")
        card.body.addWidget(self._empty_label, 1)

        self._log = LogPanel()
        self._log.hide()
        card.body.addWidget(self._log)
        return card

    def _toggle_log(self, visible: bool) -> None:
        self._log.setVisible(visible)
        self._log_btn.setText("Hide log" if visible else "Show log")

    # ── State ─────────────────────────────────────────────────────────────

    def _update_controls(self) -> None:
        configured = self._packager is not None and self._file_service is not None
        ready = configured and not self._busy and self._picker.activity_path() is not None
        self._package_btn.setEnabled(ready)
        self._package_btn.setText("Packaging…" if self._busy else "Create Package")
        self._picker.set_busy(self._busy)
        self._out_edit.setEnabled(not self._busy)
        self._browse_btn.setEnabled(not self._busy)
        self._progress.setVisible(self._busy)

        if not configured:
            hint = "Set your MSTS folder in Settings before packaging."
        elif self._picker.activity_path() is None:
            hint = "Choose an activity to enable packaging."
        else:
            hint = ("The ZIP holds the activity, services, consists, paths and traffic. "
                    "Engines and wagons are listed in the report, not included.")
        self._action_hint.setText(hint)

    def _reset_results(self, message: str = "") -> None:
        self._zip_path = None
        self._report_text = ""
        self._table.setRowCount(0)
        for widget in (self._table, self._banner, self._search):
            widget.hide()
        self._summary.setText("")
        self._copy_btn.setEnabled(False)
        self._open_btn.setEnabled(False)
        self._empty_label.setText(
            message or "The engines and wagons this activity needs\n"
                       "will be listed here after packaging.")
        self._empty_label.show()

    def _on_selection_changed(self) -> None:
        self._reset_results()
        self._update_controls()

    # ── Actions ───────────────────────────────────────────────────────────

    def _browse_output(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "Select Output Folder")
        if d:
            self._out_edit.setText(d)

    def _get_output_dir(self) -> str:
        d = self._out_edit.text().strip()
        if d:
            return d
        return str(Path.home() / "Desktop")

    def _run_package(self) -> None:
        route = self._picker.route()
        act_path = self._picker.activity_path()
        if self._busy or not route or not act_path or not self._packager:
            return

        self._reset_results("Packaging…")
        self._log.clear()
        self._progress.reset()
        self._busy = True
        self._update_controls()

        out_dir = self._get_output_dir()

        def do_package(progress=None):
            return self._packager.package(route, act_path, out_dir, progress)

        self._worker = Worker(do_package)
        self._worker.progress.connect(self._on_progress)
        self._worker.succeeded.connect(self._on_done)
        self._worker.error.connect(self._on_error)
        self._worker.start()

    def _on_progress(self, pct: int, message: str) -> None:
        self._progress.update(pct, message)
        self._log.append_entry("INFO", message)

    def _on_done(self, result: tuple) -> None:
        self._busy = False
        self._update_controls()
        success, zip_path, stock_report = result
        if not success:
            self._on_error("Packaging failed")
            return

        self._zip_path = Path(zip_path)
        self._report_text = stock_report
        stock = parse_stock_report(stock_report)
        missing = sum(s.missing for s in stock)

        message = f"Package created: {self._zip_path.name}\nSaved in {self._zip_path.parent}"
        if missing:
            message += (f"\n{missing} required engine{'s' if missing != 1 else ''} / wagons "
                        "missing on this PC — they are marked below.")
        self._banner.set_message(message, "warning" if missing else "success")
        self._banner.show()
        self._fill_stock(stock)
        self._copy_btn.setEnabled(True)
        self._open_btn.setEnabled(True)
        self.status_message.emit(f"Package created: {self._zip_path.name}")

    def _on_error(self, msg: str) -> None:
        self._busy = False
        self._update_controls()
        self._reset_results("No package was created.\nOpen the log for details.")
        self._banner.set_message(f"Packaging failed: {msg}", "error")
        self._banner.show()
        self._log.append_entry("ERROR", msg)
        self.status_message.emit(f"Error: {msg}")

    def _fill_stock(self, stock: list[StockRequirement]) -> None:
        self._table.setRowCount(len(stock))
        for row, unit in enumerate(stock):
            status = "✗  Missing" if unit.missing else "✓  Found"
            for column, text in enumerate((unit.kind, unit.name, unit.folder, status)):
                item = QTableWidgetItem(text)
                item.setToolTip(text)
                if column == 3:
                    item.setForeground(QColor(theme.ERROR if unit.missing else theme.SUCCESS))
                self._table.setItem(row, column, item)
        self._search.setVisible(bool(stock))
        self._apply_filter()

    def _apply_filter(self, *_args) -> None:
        total = self._table.rowCount()
        words = self._search.text().casefold().split()
        shown = engines = missing = 0
        for row in range(total):
            cells = [self._table.item(row, c).text() for c in range(4)]
            haystack = " ".join(cells).casefold()
            match = all(word in haystack for word in words)
            self._table.setRowHidden(row, not match)
            shown += match
            engines += cells[0] == "Engine"
            missing += "Missing" in cells[3]

        if not self._report_text:
            return
        summary = f"{engines:,} engines · {total - engines:,} wagons · {missing:,} missing"
        if words:
            summary = f"Showing {shown:,} of {total:,}"
        self._summary.setText(summary)
        self._table.setVisible(shown > 0)
        self._empty_label.setVisible(shown == 0)
        self._empty_label.setText(
            "No stock matches your search." if total
            else "No rolling stock could be listed for this activity.\n"
                 "If its consists are missing, Check Activity will show them.")

    def _copy_report(self) -> None:
        if self._report_text:
            QGuiApplication.clipboard().setText(self._report_text)
            self.status_message.emit("Stock report copied to the clipboard")

    def _open_folder(self) -> None:
        if self._zip_path:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self._zip_path.parent)))
