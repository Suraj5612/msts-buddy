from __future__ import annotations
from PySide6.QtCore import Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QComboBox, QHBoxLayout, QLabel, QPushButton,
    QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from ui import theme
from ui.widgets import LogPanel, ProgressPanel, SectionTitle, Separator, Worker


class ReplacePage(QWidget):
    status_message = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._replacer = None
        self._file_service = None
        self._worker: Worker | None = None
        self._broken_activities: list = []
        self._consist_names: list[str] = []
        self._build_ui()

    def set_replacer(self, replacer) -> None:
        self._replacer = replacer

    def set_file_service(self, fs) -> None:
        self._file_service = fs

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(32, 28, 32, 28)
        root.setSpacing(16)

        root.addWidget(SectionTitle("Replace Consists",
                                    "Scan for broken consists and replace them with working alternatives"))
        root.addWidget(Separator())

        # Scan row
        scan_row = QHBoxLayout()
        self._scan_btn = QPushButton("Scan All Routes")
        self._scan_btn.setObjectName("primary")
        self._scan_btn.clicked.connect(self._run_scan)
        self._apply_btn = QPushButton("Apply Replacements")
        self._apply_btn.setEnabled(False)
        self._apply_btn.clicked.connect(self._run_replace)
        scan_row.addWidget(self._scan_btn)
        scan_row.addStretch()
        scan_row.addWidget(self._apply_btn)
        root.addLayout(scan_row)

        # Progress
        self._progress = ProgressPanel()
        root.addWidget(self._progress)

        # Results table
        info = QLabel("Missing consists found. Select a replacement for each:")
        info.setStyleSheet(f"color: {theme.TEXT_MUTED};")
        root.addWidget(info)

        self._table = QTableWidget(0, 4)
        self._table.setHorizontalHeaderLabels(["Activity", "Route", "Missing Consist", "Replace With"])
        self._table.horizontalHeader().setStretchLastSection(True)
        self._table.setAlternatingRowColors(True)
        self._table.verticalHeader().setVisible(False)
        self._table.setColumnWidth(0, 220)
        self._table.setColumnWidth(1, 160)
        self._table.setColumnWidth(2, 200)
        root.addWidget(self._table)

        self._log = LogPanel()
        root.addWidget(self._log)

    def _run_scan(self) -> None:
        if not self._replacer:
            return
        self._scan_btn.setEnabled(False)
        self._apply_btn.setEnabled(False)
        self._table.setRowCount(0)
        self._progress.reset()

        if self._file_service:
            self._consist_names = self._file_service.get_consist_names()

        self._worker = Worker(self._replacer.find_broken_activities)
        self._worker.progress.connect(self._progress.update)
        self._worker.finished.connect(self._on_scan_done)
        self._worker.error.connect(self._on_error)
        self._worker.start()

    def _on_scan_done(self, broken: list) -> None:
        self._scan_btn.setEnabled(True)
        self._broken_activities = broken

        if not broken:
            self._progress.update(100, "No broken consists found")
            self.status_message.emit("All consists are valid")
            return

        # Build table rows — one row per missing consist per activity
        row = 0
        for ba in broken:
            for missing in ba.missing_consists:
                self._table.insertRow(row)

                act_item = QTableWidgetItem(ba.activity_name)
                act_item.setForeground(QColor(theme.TEXT))
                self._table.setItem(row, 0, act_item)

                route_item = QTableWidgetItem(ba.route_name)
                self._table.setItem(row, 1, route_item)

                miss_item = QTableWidgetItem(missing)
                miss_item.setForeground(QColor(theme.ERROR))
                self._table.setItem(row, 2, miss_item)

                combo = QComboBox()
                combo.addItem("(keep broken)")
                for cn in self._consist_names:
                    combo.addItem(cn)
                self._table.setCellWidget(row, 3, combo)
                row += 1

        self._apply_btn.setEnabled(True)
        self._progress.update(100, f"Found {row} missing consist(s)")
        self.status_message.emit(f"Found {row} missing consist(s)")
        self._log.append_entry("WARNING", f"Found {row} missing consist reference(s)")

    def _run_replace(self) -> None:
        if not self._replacer:
            return
        replacements: dict[str, str] = {}
        for row in range(self._table.rowCount()):
            missing = self._table.item(row, 2)
            combo = self._table.cellWidget(row, 3)
            if missing and combo:
                replacement = combo.currentText()
                if replacement != "(keep broken)":
                    replacements[missing.text()] = replacement

        if not replacements:
            self.status_message.emit("No replacements selected")
            return

        self._apply_btn.setEnabled(False)
        self._scan_btn.setEnabled(False)
        self._progress.reset()

        self._worker = Worker(self._replacer.replace, replacements)
        self._worker.progress.connect(self._progress.update)
        self._worker.finished.connect(self._on_replace_done)
        self._worker.error.connect(self._on_error)
        self._worker.start()

    def _on_replace_done(self, result) -> None:
        self._scan_btn.setEnabled(True)
        self._apply_btn.setEnabled(True)
        self._log.append_entry("INFO", result.message)
        self.status_message.emit(result.message)

    def _on_error(self, msg: str) -> None:
        self._scan_btn.setEnabled(True)
        self._log.append_entry("ERROR", msg)
        self.status_message.emit(f"Error: {msg}")
