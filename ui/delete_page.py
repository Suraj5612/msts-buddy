from __future__ import annotations
from pathlib import Path

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QHBoxLayout, QLabel, QListWidget,
    QListWidgetItem, QMessageBox, QPushButton, QVBoxLayout, QWidget,
)

from ui import theme
from ui.widgets import LogPanel, ProgressPanel, SectionTitle, Separator, Worker


class DeletePage(QWidget):
    status_message = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._deleter = None
        self._file_service = None
        self._worker: Worker | None = None
        self._preview_worker: Worker | None = None
        self._act_paths: dict[str, Path] = {}
        self._build_ui()

    def set_deleter(self, deleter) -> None:
        self._deleter = deleter

    def set_file_service(self, fs) -> None:
        self._file_service = fs
        self._refresh_routes()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(32, 28, 32, 28)
        root.setSpacing(16)

        root.addWidget(SectionTitle("Delete Items",
                                    "Remove an activity and its associated files"))
        root.addWidget(Separator())

        # Selectors
        sel = QHBoxLayout()
        self._route_cb = QComboBox()
        self._route_cb.setMinimumWidth(200)
        self._route_cb.currentTextChanged.connect(self._on_route_changed)
        self._activity_cb = QComboBox()
        self._activity_cb.setMinimumWidth(260)
        self._activity_cb.currentTextChanged.connect(self._on_activity_changed)
        sel.addWidget(QLabel("Route:"))
        sel.addWidget(self._route_cb)
        sel.addSpacing(8)
        sel.addWidget(QLabel("Activity:"))
        sel.addWidget(self._activity_cb)
        sel.addStretch()
        root.addLayout(sel)

        # Preview files
        preview_lbl = QLabel("FILES THAT WILL BE DELETED")
        preview_lbl.setObjectName("section")
        root.addWidget(preview_lbl)

        self._file_list = QListWidget()
        self._file_list.setMaximumHeight(180)
        self._file_list.setAlternatingRowColors(True)
        root.addWidget(self._file_list)

        # Options + delete button
        opts = QHBoxLayout()
        self._backup_cb = QCheckBox("Create backup before deleting")
        self._backup_cb.setChecked(True)
        opts.addWidget(self._backup_cb)
        opts.addStretch()
        self._delete_btn = QPushButton("Delete Activity")
        self._delete_btn.setObjectName("danger")
        self._delete_btn.setEnabled(False)
        self._delete_btn.clicked.connect(self._confirm_delete)
        opts.addWidget(self._delete_btn)
        root.addLayout(opts)

        # Progress
        self._progress = ProgressPanel()
        root.addWidget(self._progress)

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
        self._file_list.clear()
        if self._file_service and route_name:
            for act in self._file_service.list_activity_files(route_name):
                self._activity_cb.addItem(act.stem)
                self._act_paths[act.stem] = act

    def _on_activity_changed(self, act_stem: str) -> None:
        self._file_list.clear()
        self._delete_btn.setEnabled(False)
        route = self._route_cb.currentText()
        if not route or not act_stem or not self._deleter:
            return

        # Resolving the full dependency tree (consist -> engines/wagons, path, traffic)
        # used to run inline here on the UI thread. With a few thousand consists/stock
        # files that scan can take long enough that the window reads "Not Responding" —
        # run it in the background instead, same as Check/Fix already do.
        self._progress.reset()
        self._progress.update(0, "Scanning activity dependencies…")

        def do_scan(progress=None):
            return self._deleter.get_activity_files(route, act_stem)

        self._preview_worker = Worker(do_scan)
        self._preview_worker.succeeded.connect(
            lambda files, _stem=act_stem, _route=route: self._on_preview_done(_route, _stem, files)
        )
        self._preview_worker.error.connect(self._on_preview_error)
        self._preview_worker.start()

    def _on_preview_done(self, route: str, act_stem: str, files: list[Path]) -> None:
        # The user may have changed the route/activity selection while this was running —
        # discard a stale result rather than showing it against the current selection.
        if route != self._route_cb.currentText() or act_stem != self._activity_cb.currentText():
            return
        for f in files:
            self._file_list.addItem(QListWidgetItem(f"  {f.name}  ({f.suffix.upper()})"))
        self._delete_btn.setEnabled(len(files) > 0)
        self._progress.update(
            100 if files else 0,
            f"{len(files)} file(s) will be deleted" if files else "No files found for this activity",
        )

    def _on_preview_error(self, msg: str) -> None:
        self._log.append_entry("ERROR", f"Could not scan activity dependencies: {msg}")
        self._progress.update(0, "Ready")

    def _confirm_delete(self) -> None:
        route = self._route_cb.currentText()
        act_stem = self._activity_cb.currentText()
        if not route or not act_stem:
            return
        reply = QMessageBox.question(
            self,
            "Confirm Deletion",
            f"Delete activity '{act_stem}' and all associated files?\n\nThis cannot be undone (unless backup is enabled).",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply == QMessageBox.StandardButton.Yes:
            self._run_delete(route, act_stem)

    def _run_delete(self, route: str, act_stem: str) -> None:
        backup = self._backup_cb.isChecked()
        self._delete_btn.setEnabled(False)
        self._progress.reset()

        def do_delete(progress=None):
            return self._deleter.delete(route, act_stem, backup, progress)

        self._worker = Worker(do_delete)
        self._worker.progress.connect(self._progress.update)
        self._worker.succeeded.connect(self._on_done)
        self._worker.error.connect(self._on_error)
        self._worker.start()

    def _on_done(self, result) -> None:
        self._delete_btn.setEnabled(True)
        self._log.append_entry("INFO", result.message)
        self._file_list.clear()
        self._activity_cb.removeItem(self._activity_cb.currentIndex())
        self.status_message.emit(result.message)

    def _on_error(self, msg: str) -> None:
        self._delete_btn.setEnabled(True)
        self._log.append_entry("ERROR", msg)
        self.status_message.emit(f"Error: {msg}")
