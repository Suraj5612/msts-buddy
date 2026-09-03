from __future__ import annotations
from pathlib import Path

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QComboBox, QFileDialog, QHBoxLayout, QLabel,
    QLineEdit, QPushButton, QTextEdit, QVBoxLayout, QWidget,
)

from ui import theme
from ui.widgets import LogPanel, ProgressPanel, SectionTitle, Separator, Worker


class PackagePage(QWidget):
    status_message = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._packager = None
        self._file_service = None
        self._worker: Worker | None = None
        self._act_paths: dict[str, Path] = {}
        self._build_ui()

    def set_packager(self, packager) -> None:
        self._packager = packager

    def set_file_service(self, fs) -> None:
        self._file_service = fs
        self._refresh_routes()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(32, 28, 32, 28)
        root.setSpacing(16)

        root.addWidget(SectionTitle("Package Activity", "Bundle an activity with all its dependencies into a ZIP"))
        root.addWidget(Separator())

        # Selectors
        selectors = QHBoxLayout()
        self._route_cb = QComboBox()
        self._route_cb.setMinimumWidth(200)
        self._route_cb.currentTextChanged.connect(self._on_route_changed)
        self._activity_cb = QComboBox()
        self._activity_cb.setMinimumWidth(260)
        selectors.addWidget(QLabel("Route:"))
        selectors.addWidget(self._route_cb)
        selectors.addSpacing(8)
        selectors.addWidget(QLabel("Activity:"))
        selectors.addWidget(self._activity_cb)
        selectors.addStretch()
        root.addLayout(selectors)

        # Output directory
        out_row = QHBoxLayout()
        self._out_edit = QLineEdit()
        self._out_edit.setPlaceholderText("Output folder (defaults to Desktop)")
        browse = QPushButton("Browse...")
        browse.clicked.connect(self._browse_output)
        out_row.addWidget(QLabel("Output:"))
        out_row.addWidget(self._out_edit, 1)
        out_row.addWidget(browse)
        root.addLayout(out_row)

        # Package button
        btn_row = QHBoxLayout()
        self._package_btn = QPushButton("Create Package")
        self._package_btn.setObjectName("primary")
        self._package_btn.setEnabled(False)
        self._package_btn.clicked.connect(self._run_package)
        btn_row.addStretch()
        btn_row.addWidget(self._package_btn)
        root.addLayout(btn_row)

        # Progress
        self._progress = ProgressPanel()
        root.addWidget(self._progress)

        # Stock report
        stock_lbl = QLabel("REQUIRED ROLLING STOCK")
        stock_lbl.setObjectName("section")
        root.addWidget(stock_lbl)

        self._stock_text = QTextEdit()
        self._stock_text.setReadOnly(True)
        self._stock_text.setPlaceholderText("Stock report will appear here after packaging...")
        self._stock_text.setMaximumHeight(200)
        root.addWidget(self._stock_text)

        self._log = LogPanel()
        root.addWidget(self._log)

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
        self._package_btn.setEnabled(self._activity_cb.count() > 0)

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
        route = self._route_cb.currentText()
        act_stem = self._activity_cb.currentText()
        if not route or not act_stem or not self._packager:
            return
        act_path = self._act_paths.get(act_stem)
        if not act_path:
            return

        self._package_btn.setEnabled(False)
        self._stock_text.clear()
        self._progress.reset()

        out_dir = self._get_output_dir()

        def do_package(progress=None):
            return self._packager.package(route, act_path, out_dir, progress)

        self._worker = Worker(do_package)
        self._worker.progress.connect(self._progress.update)
        self._worker.succeeded.connect(self._on_done)
        self._worker.error.connect(self._on_error)
        self._worker.start()

    def _on_done(self, result: tuple) -> None:
        self._package_btn.setEnabled(True)
        success, zip_path, stock_report = result
        if success:
            self._log.append_entry("INFO", f"Package created: {zip_path}")
            self._stock_text.setPlainText(stock_report)
            self.status_message.emit(f"Package created: {Path(zip_path).name}")
        else:
            self._log.append_entry("ERROR", "Packaging failed")
            self.status_message.emit("Packaging failed")

    def _on_error(self, msg: str) -> None:
        self._package_btn.setEnabled(True)
        self._log.append_entry("ERROR", msg)
        self.status_message.emit(f"Error: {msg}")
