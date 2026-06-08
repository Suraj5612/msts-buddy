from __future__ import annotations
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QDragEnterEvent, QDropEvent
from PySide6.QtWidgets import (
    QFileDialog, QHBoxLayout, QLabel, QListWidget,
    QListWidgetItem, QPushButton, QVBoxLayout, QWidget,
)

from ui import theme
from ui.widgets import LogPanel, ProgressPanel, SectionTitle, Separator, Worker


class DropZone(QLabel):
    files_dropped = Signal(list)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setAcceptDrops(True)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setText("⬇  Drop archive here\n.zip  .rar  .7z")
        self.setFixedHeight(120)
        self._set_idle_style()

    def _set_idle_style(self) -> None:
        self.setStyleSheet(f"""
            QLabel {{
                background-color: {theme.SURFACE};
                border: 2px dashed {theme.BORDER};
                border-radius: 10px;
                color: {theme.TEXT_MUTED};
                font-size: 14px;
            }}
        """)

    def _set_hover_style(self) -> None:
        self.setStyleSheet(f"""
            QLabel {{
                background-color: {theme.SURFACE2};
                border: 2px dashed {theme.ACCENT};
                border-radius: 10px;
                color: {theme.ACCENT_HOVER};
                font-size: 14px;
            }}
        """)

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
            self._set_hover_style()

    def dragLeaveEvent(self, event) -> None:
        self._set_idle_style()

    def dropEvent(self, event: QDropEvent) -> None:
        self._set_idle_style()
        paths = [u.toLocalFile() for u in event.mimeData().urls()]
        self.files_dropped.emit(paths)


class InstallPage(QWidget):
    status_message = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._installer = None
        self._worker: Worker | None = None
        self._build_ui()

    def set_installer(self, installer) -> None:
        self._installer = installer

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(32, 28, 32, 28)
        root.setSpacing(16)

        root.addWidget(SectionTitle("Install Activity", "Install an activity from a ZIP / RAR / 7Z archive"))
        root.addWidget(Separator())

        # Drop zone
        self._drop = DropZone()
        self._drop.files_dropped.connect(self._on_files_dropped)
        root.addWidget(self._drop)

        # Browse button row
        row = QHBoxLayout()
        self._browse_btn = QPushButton("Browse Archive...")
        self._browse_btn.clicked.connect(self._browse)
        self._install_btn = QPushButton("Install")
        self._install_btn.setObjectName("primary")
        self._install_btn.setEnabled(False)
        self._install_btn.clicked.connect(self._run_install)
        row.addWidget(self._browse_btn)
        row.addStretch()
        row.addWidget(self._install_btn)
        root.addLayout(row)

        # Selected file label
        self._file_label = QLabel("No archive selected")
        self._file_label.setStyleSheet(f"color: {theme.TEXT_MUTED}; font-size: 12px;")
        root.addWidget(self._file_label)

        # Progress
        self._progress = ProgressPanel()
        root.addWidget(self._progress)

        # Results
        results_lbl = QLabel("INSTALLATION RESULTS")
        results_lbl.setObjectName("section")
        root.addWidget(results_lbl)

        self._results = QListWidget()
        self._results.setAlternatingRowColors(True)
        root.addWidget(self._results)

        # Log
        log_lbl = QLabel("LOG")
        log_lbl.setObjectName("section")
        root.addWidget(log_lbl)
        self._log = LogPanel()
        root.addWidget(self._log)

        self._archive_path: str = ""

    def _browse(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "Select Archive", "",
            "Archives (*.zip *.rar *.7z);;All Files (*)"
        )
        if path:
            self._set_archive(path)

    def _on_files_dropped(self, paths: list[str]) -> None:
        for p in paths:
            if Path(p).suffix.lower() in (".zip", ".rar", ".7z"):
                self._set_archive(p)
                return

    def _set_archive(self, path: str) -> None:
        self._archive_path = path
        self._file_label.setText(f"Selected: {Path(path).name}")
        self._install_btn.setEnabled(True)
        self._progress.reset()
        self._results.clear()

    def _run_install(self) -> None:
        if not self._installer or not self._archive_path:
            return
        self._install_btn.setEnabled(False)
        self._browse_btn.setEnabled(False)
        self._results.clear()
        self._progress.reset()

        def do_install(progress=None):
            return self._installer.install(self._archive_path, progress)

        self._worker = Worker(do_install)
        self._worker.progress.connect(self._progress.update)
        self._worker.finished.connect(self._on_done)
        self._worker.error.connect(self._on_error)
        self._worker.start()

    def _on_done(self, result) -> None:
        self._install_btn.setEnabled(True)
        self._browse_btn.setEnabled(True)
        self._progress.update(100, result.message)

        if result.success:
            self._log.append_entry("INFO", result.message)
            for f in result.installed_files:
                item = QListWidgetItem(f"  ✓  {Path(f).name}")
                item.setForeground(__import__("PySide6.QtGui", fromlist=["QColor"]).QColor(theme.SUCCESS))
                self._results.addItem(item)
        else:
            self._log.append_entry("ERROR", result.message)

        for err in result.errors:
            item = QListWidgetItem(f"  ✗  {err}")
            item.setForeground(__import__("PySide6.QtGui", fromlist=["QColor"]).QColor(theme.ERROR))
            self._results.addItem(item)

        for skipped in result.skipped_files:
            item = QListWidgetItem(f"  ⚠  Skipped: {skipped}")
            item.setForeground(__import__("PySide6.QtGui", fromlist=["QColor"]).QColor(theme.WARNING))
            self._results.addItem(item)

        self.status_message.emit(result.message)

    def _on_error(self, msg: str) -> None:
        self._install_btn.setEnabled(True)
        self._browse_btn.setEnabled(True)
        self._log.append_entry("ERROR", msg)
        self._progress.update(0, f"Error: {msg}")
        self.status_message.emit(f"Error: {msg}")

    def append_log(self, level: str, message: str) -> None:
        self._log.append_entry(level, message)
