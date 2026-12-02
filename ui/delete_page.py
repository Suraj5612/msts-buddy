from __future__ import annotations
from collections import Counter
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox, QHBoxLayout, QHeaderView, QLabel, QMessageBox, QPushButton,
    QTableWidgetItem, QVBoxLayout, QWidget,
)

from ui import theme
from ui.widgets import (
    ActivityPicker, Card, InfoBar, LogPanel, ProgressPanel, SectionTitle, Worker, make_table,
    set_danger_enabled,
)

# suffix -> (singular, plural)
_FILE_TYPES = {
    ".act": ("Activity", "activities"),
    ".srv": ("Service", "services"),
    ".con": ("Consist", "consists"),
    ".pat": ("Path", "paths"),
    ".trf": ("Traffic", "traffic files"),
}


class DeletePage(QWidget):
    status_message = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._deleter = None
        self._file_service = None
        self._worker: Worker | None = None
        self._preview_worker: Worker | None = None
        self._files: list[Path] = []
        self._scanning = False
        self._deleting = False
        self._build_ui()
        self._show_empty()
        self._update_controls()

    def set_deleter(self, deleter) -> None:
        self._deleter = deleter
        self._update_controls()

    def set_file_service(self, fs) -> None:
        self._file_service = fs
        self._picker.set_file_service(fs)

    # ── Layout ────────────────────────────────────────────────────────────

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(32, 24, 32, 24)
        root.setSpacing(12)

        root.addWidget(SectionTitle("Delete Items",
                                    "Remove an activity and its associated files"))

        columns = QHBoxLayout()
        columns.setSpacing(16)

        steps = QVBoxLayout()
        steps.setSpacing(14)
        self._picker = ActivityPicker("1.  Choose an activity", auto_select=False)
        self._picker.changed.connect(self._on_selection_changed)
        steps.addWidget(self._picker)
        steps.addWidget(self._build_action_card())
        steps.addStretch()

        columns.addLayout(steps, 2)
        columns.addWidget(self._build_files_card(), 3)
        root.addLayout(columns, 1)

    def _build_action_card(self) -> Card:
        card = Card("2.  Delete it")
        self._backup_cb = QCheckBox("Create backup before deleting")
        self._backup_cb.setChecked(True)
        self._backup_cb.toggled.connect(lambda _on: self._update_controls())
        card.body.addWidget(self._backup_cb)

        self._delete_btn = QPushButton("Delete Activity")
        self._delete_btn.setMinimumHeight(42)
        self._delete_btn.clicked.connect(self._confirm_delete)
        card.body.addWidget(self._delete_btn)

        self._progress = ProgressPanel()
        self._progress.hide()
        card.body.addWidget(self._progress)

        self._action_hint = QLabel()
        self._action_hint.setWordWrap(True)
        card.body.addWidget(self._action_hint)
        return card

    def _build_files_card(self) -> Card:
        card = Card("Files that will be deleted")
        self._log_btn = QPushButton("Show log")
        self._log_btn.setCheckable(True)
        self._log_btn.toggled.connect(self._toggle_log)
        card.header.addWidget(self._log_btn)

        self._banner = InfoBar("")
        card.body.addWidget(self._banner)

        self._summary = QLabel()
        self._summary.setWordWrap(True)
        self._summary.setStyleSheet(f"color: {theme.TEXT_MUTED}; font-size: 12px;")
        card.body.addWidget(self._summary)

        table = make_table(["Type", "File", "Folder"])
        table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        table.setColumnWidth(0, 100)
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
        configured = self._deleter is not None and self._file_service is not None
        busy = self._deleting
        ready = configured and not busy and not self._scanning and bool(self._files)
        set_danger_enabled(self._delete_btn, ready)
        if busy:
            self._delete_btn.setText("Deleting…")
        elif ready:
            count = len(self._files)
            self._delete_btn.setText(f"Delete Activity ({count} file{'s' if count != 1 else ''})")
        else:
            self._delete_btn.setText("Delete Activity")
        self._picker.set_busy(busy)
        self._backup_cb.setEnabled(not busy)
        self._progress.setVisible(busy or self._scanning)

        color = theme.TEXT_MUTED
        if not configured:
            hint = "Set your MSTS folder in Settings before deleting."
        elif not self._picker.activity():
            hint = "Choose an activity to see which files would be removed."
        elif not self._backup_cb.isChecked():
            hint, color = "Without a backup, deleted files cannot be recovered.", theme.ERROR
        else:
            hint = "A backup is saved first, so the files can be restored from Backup Manager."
        self._action_hint.setText(hint)
        self._action_hint.setStyleSheet(f"color: {color}; font-size: 11px;")

    def _show_empty(self, message: str = "") -> None:
        self._files = []
        self._table.setRowCount(0)
        for widget in (self._table, self._summary, self._banner):
            widget.hide()
        self._empty_label.setText(
            message or "Select an activity to preview the files that would be deleted.")
        self._empty_label.show()

    def _show_banner(self, message: str, level: str) -> None:
        self._banner.set_message(message, level)
        self._banner.show()

    # ── Preview ───────────────────────────────────────────────────────────

    def _on_selection_changed(self) -> None:
        self._show_empty()
        self._scanning = False
        route, act_stem = self._picker.route(), self._picker.activity()
        if not route or not act_stem or not self._deleter:
            self._update_controls()
            return

        # Resolving the full dependency tree (consist -> engines/wagons, path, traffic)
        # used to run inline here on the UI thread. With a few thousand consists/stock
        # files that scan can take long enough that the window reads "Not Responding" —
        # run it in the background instead, same as Check/Fix already do.
        self._scanning = True
        self._show_empty("Scanning activity dependencies…")
        self._progress.reset()
        self._progress.update(0, "Scanning activity dependencies…")
        self._update_controls()

        def do_scan(progress=None):
            return self._deleter.get_activity_files(route, act_stem)

        self._preview_worker = Worker(do_scan)
        self._preview_worker.succeeded.connect(
            lambda files, _stem=act_stem, _route=route: self._on_preview_done(_route, _stem, files)
        )
        self._preview_worker.error.connect(
            lambda msg, _stem=act_stem, _route=route: self._on_preview_error(_route, _stem, msg)
        )
        self._preview_worker.start()

    def _is_stale(self, route: str, act_stem: str) -> bool:
        # The user may have changed the route/activity selection while a scan was
        # running — discard a stale result rather than showing it against the
        # current selection.
        return (self._deleting or route != self._picker.route()
                or act_stem != self._picker.activity())

    def _on_preview_done(self, route: str, act_stem: str, files: list[Path]) -> None:
        if self._is_stale(route, act_stem):
            return
        self._scanning = False
        if files:
            self._fill_files(files)
        else:
            self._show_empty("No files found for this activity.")
        self._update_controls()

    def _on_preview_error(self, route: str, act_stem: str, msg: str) -> None:
        if self._is_stale(route, act_stem):
            return
        self._scanning = False
        self._show_empty("The files could not be listed.")
        self._show_banner(f"Could not scan activity dependencies: {msg}", "error")
        self._log.append_entry("ERROR", f"Could not scan activity dependencies: {msg}")
        self._update_controls()

    def _fill_files(self, files: list[Path]) -> None:
        order = list(_FILE_TYPES)
        self._files = sorted(files, key=lambda f: (
            order.index(f.suffix.lower()) if f.suffix.lower() in order else len(order),
            f.name.casefold()))

        self._table.setRowCount(len(self._files))
        for row, path in enumerate(self._files):
            kind = _FILE_TYPES.get(path.suffix.lower(), (path.suffix.upper(), ""))[0]
            folder = self._relative_folder(path)
            for column, text in enumerate((kind, path.name, folder)):
                item = QTableWidgetItem(text)
                item.setToolTip(str(path) if column else kind)
                self._table.setItem(row, column, item)

        counts = Counter(f.suffix.lower() for f in self._files)
        parts = []
        for suffix, (single, plural) in _FILE_TYPES.items():
            if counts[suffix]:
                word = single.lower() if counts[suffix] == 1 else plural
                parts.append(f"{counts[suffix]:,} {word}")
        self._summary.setText(" · ".join(parts))

        self._show_banner(
            "Check this list before deleting. Services, consists and paths can be shared "
            "with other activities, and every file listed here will be removed.", "warning")
        self._summary.show()
        self._table.show()
        self._empty_label.hide()

    def _relative_folder(self, path: Path) -> str:
        try:
            return str(path.parent.relative_to(self._file_service.root))
        except (AttributeError, ValueError):
            return str(path.parent)

    # ── Delete ────────────────────────────────────────────────────────────

    def _confirm_delete(self) -> None:
        route, act_stem = self._picker.route(), self._picker.activity()
        if not route or not act_stem or not self._files:
            return
        safety = ("A backup will be created first."
                  if self._backup_cb.isChecked()
                  else "No backup will be made. This cannot be undone.")
        reply = QMessageBox.question(
            self,
            "Confirm Deletion",
            f"Delete activity '{act_stem}' and all associated files "
            f"({len(self._files)} in total)?\n\n{safety}",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply == QMessageBox.StandardButton.Yes:
            self._run_delete(route, act_stem)

    def _run_delete(self, route: str, act_stem: str) -> None:
        backup = self._backup_cb.isChecked()
        self._deleting = True
        self._log.clear()
        self._progress.reset()
        self._update_controls()

        def do_delete(progress=None):
            return self._deleter.delete(route, act_stem, backup, progress)

        self._worker = Worker(do_delete)
        self._worker.progress.connect(self._on_progress)
        self._worker.succeeded.connect(lambda result, _backup=backup: self._on_done(result, _backup))
        self._worker.error.connect(self._on_error)
        self._worker.start()

    def _on_progress(self, pct: int, message: str) -> None:
        self._progress.update(pct, message)
        self._log.append_entry("INFO", message)

    def _on_done(self, result, backup: bool) -> None:
        self._deleting = False
        # Re-list from disk, leaving no activity selected so nothing is armed.
        self._picker.clear_activity()
        self._picker.reload()

        for error in result.errors:
            self._log.append_entry("ERROR", error)
        message = result.message
        if result.success and backup:
            message += ". A backup was saved — restore it from Backup Manager if needed."
        if result.errors:
            message += f"\n{len(result.errors)} file(s) could not be deleted. Open the log for details."
        level = "error" if not result.success else "warning" if result.errors else "success"
        self._show_banner(message, level)
        self._update_controls()
        self.status_message.emit(result.message)

    def _on_error(self, msg: str) -> None:
        self._deleting = False
        self._show_banner(f"Deletion failed: {msg}", "error")
        self._log.append_entry("ERROR", msg)
        self._update_controls()
        self.status_message.emit(f"Error: {msg}")
