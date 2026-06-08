from __future__ import annotations
from pathlib import Path

from PySide6.QtCore import Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QComboBox, QFileDialog, QHBoxLayout, QLabel,
    QPushButton, QTextEdit, QTreeWidget, QTreeWidgetItem,
    QVBoxLayout, QWidget,
)

from ui import theme
from ui.widgets import ProgressPanel, SectionTitle, Separator, Worker


class CheckPage(QWidget):
    status_message = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._checker = None
        self._file_service = None
        self._worker: Worker | None = None
        self._build_ui()

    def set_checker(self, checker) -> None:
        self._checker = checker

    def set_file_service(self, fs) -> None:
        self._file_service = fs
        self._refresh_routes()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(32, 28, 32, 28)
        root.setSpacing(16)

        root.addWidget(SectionTitle("Check Activity", "Validate activity dependencies and generate a report"))
        root.addWidget(Separator())

        # Route + Activity selectors
        selectors = QHBoxLayout()
        selectors.setSpacing(12)

        self._route_cb = QComboBox()
        self._route_cb.setMinimumWidth(200)
        self._route_cb.setPlaceholderText("Select route...")
        self._route_cb.currentTextChanged.connect(self._on_route_changed)

        self._activity_cb = QComboBox()
        self._activity_cb.setMinimumWidth(260)
        self._activity_cb.setPlaceholderText("Select activity...")

        self._check_btn = QPushButton("Run Check")
        self._check_btn.setObjectName("primary")
        self._check_btn.setEnabled(False)
        self._check_btn.clicked.connect(self._run_check)

        self._export_btn = QPushButton("Export Report")
        self._export_btn.setEnabled(False)
        self._export_btn.clicked.connect(self._export_report)

        selectors.addWidget(QLabel("Route:"))
        selectors.addWidget(self._route_cb)
        selectors.addSpacing(8)
        selectors.addWidget(QLabel("Activity:"))
        selectors.addWidget(self._activity_cb)
        selectors.addStretch()
        selectors.addWidget(self._check_btn)
        selectors.addWidget(self._export_btn)
        root.addLayout(selectors)

        # Progress
        self._progress = ProgressPanel()
        root.addWidget(self._progress)

        # Results tree
        self._tree = QTreeWidget()
        self._tree.setHeaderLabels(["Item", "Status", "Detail"])
        self._tree.setAlternatingRowColors(True)
        self._tree.setColumnWidth(0, 280)
        self._tree.setColumnWidth(1, 90)
        root.addWidget(self._tree)

        self._report_text: str = ""
        self._act_paths: dict[str, Path] = {}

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
        has = self._activity_cb.count() > 0
        self._check_btn.setEnabled(has)

    def _run_check(self) -> None:
        route = self._route_cb.currentText()
        act_stem = self._activity_cb.currentText()
        if not route or not act_stem or not self._checker:
            return
        act_path = self._act_paths.get(act_stem)
        if not act_path:
            return

        self._check_btn.setEnabled(False)
        self._export_btn.setEnabled(False)
        self._tree.clear()
        self._progress.reset()

        def do_check(progress=None):
            if progress:
                progress(10, f"Checking {act_stem}...")
            report = self._checker.check(route, act_path)
            if progress:
                progress(100, f"Check complete: {report.overall.value}")
            return report

        self._worker = Worker(do_check)
        self._worker.progress.connect(self._progress.update)
        self._worker.finished.connect(self._on_done)
        self._worker.error.connect(self._on_error)
        self._worker.start()

    def _on_done(self, report) -> None:
        self._check_btn.setEnabled(True)
        self._export_btn.setEnabled(True)
        self._report_text = report.to_text()

        status_color = {
            "Passed": theme.SUCCESS,
            "Warning": theme.WARNING,
            "Failed": theme.ERROR,
        }
        status_mark = {"Passed": "✓", "Warning": "⚠", "Failed": "✗"}

        # Group by category preserving insertion order
        categories: dict[str, list] = {}
        for item in report.items:
            categories.setdefault(item.category, []).append(item)

        for cat, items in categories.items():
            # Category header — show worst status badge
            worst = max(
                (i.status for i in items),
                key=lambda s: {"Passed": 0, "Warning": 1, "Failed": 2}[s.value],
            )
            cat_color = status_color[worst.value]
            cat_label = f"{cat}  ({len(items)} items)"
            cat_item = QTreeWidgetItem([cat_label, f"{status_mark[worst.value]} {worst.value}", ""])
            cat_item.setForeground(0, QColor(theme.TEXT))
            cat_item.setForeground(1, QColor(cat_color))
            self._tree.addTopLevelItem(cat_item)

            for ci in items:
                color = status_color.get(ci.status.value, theme.TEXT)
                mark = status_mark.get(ci.status.value, "?")
                child = QTreeWidgetItem([ci.name, f"{mark} {ci.status.value}", ci.detail])
                child.setForeground(1, QColor(color))
                cat_item.addChild(child)

            # Auto-expand categories that have failures or warnings
            cat_item.setExpanded(worst.value != "Passed")

        c = report.counts
        overall = report.overall.value
        summary = (
            f"Overall: {overall}  —  "
            f"{c['Passed']} passed, {c['Warning']} warnings, {c['Failed']} failed"
        )
        self._progress.update(100, summary)
        self.status_message.emit(f"Check: {overall} ({c['Failed']} failed, {c['Warning']} warnings)")

    def _on_error(self, msg: str) -> None:
        self._check_btn.setEnabled(True)
        self._progress.update(0, f"Error: {msg}")
        self.status_message.emit(f"Error: {msg}")

    def _export_report(self) -> None:
        if not self._report_text:
            return
        path, _ = QFileDialog.getSaveFileName(self, "Save Report", "activity_report.txt", "Text (*.txt)")
        if path:
            Path(path).write_text(self._report_text, encoding="utf-8")
            self.status_message.emit(f"Report saved to {path}")
