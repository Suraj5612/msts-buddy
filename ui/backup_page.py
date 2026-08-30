from __future__ import annotations
from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QHBoxLayout, QLabel, QListWidget, QListWidgetItem,
    QMessageBox, QPushButton, QTextEdit, QVBoxLayout, QWidget,
)

from ui import theme
from ui.widgets import LogPanel, SectionTitle, Separator


class BackupPage(QWidget):
    status_message = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._backup_service = None
        self._backups: list = []
        self._build_ui()

    def set_backup_service(self, bs) -> None:
        self._backup_service = bs

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(32, 28, 32, 28)
        root.setSpacing(16)

        root.addWidget(SectionTitle("Backup Manager", "View, restore, and delete automatic backups"))
        root.addWidget(Separator())

        # Toolbar
        toolbar = QHBoxLayout()
        self._refresh_btn = QPushButton("Refresh")
        self._refresh_btn.clicked.connect(self.refresh)
        self._restore_btn = QPushButton("Restore Selected")
        self._restore_btn.setObjectName("primary")
        self._restore_btn.setEnabled(False)
        self._restore_btn.clicked.connect(self._restore)
        self._delete_btn = QPushButton("Delete Selected")
        self._delete_btn.setObjectName("danger")
        self._delete_btn.setEnabled(False)
        self._delete_btn.clicked.connect(self._delete)
        self._delete_all_btn = QPushButton("Delete All")
        self._delete_all_btn.setObjectName("danger")
        self._delete_all_btn.setEnabled(False)
        self._delete_all_btn.clicked.connect(self._delete_all)
        toolbar.addWidget(self._refresh_btn)
        toolbar.addStretch()
        toolbar.addWidget(self._restore_btn)
        toolbar.addWidget(self._delete_btn)
        toolbar.addWidget(self._delete_all_btn)
        root.addLayout(toolbar)

        # Backup list
        list_lbl = QLabel("BACKUPS")
        list_lbl.setObjectName("section")
        root.addWidget(list_lbl)

        self._list = QListWidget()
        self._list.setAlternatingRowColors(True)
        self._list.currentRowChanged.connect(self._on_selection)
        root.addWidget(self._list)

        # Detail
        detail_lbl = QLabel("FILES IN SELECTED BACKUP")
        detail_lbl.setObjectName("section")
        root.addWidget(detail_lbl)

        self._detail = QTextEdit()
        self._detail.setReadOnly(True)
        self._detail.setMaximumHeight(180)
        root.addWidget(self._detail)

        self._log = LogPanel()
        root.addWidget(self._log)

    def refresh(self) -> None:
        self._list.clear()
        self._detail.clear()
        self._restore_btn.setEnabled(False)
        self._delete_btn.setEnabled(False)
        self._delete_all_btn.setEnabled(False)

        if not self._backup_service:
            return

        self._backups = self._backup_service.list_backups()
        for b in self._backups:
            item = QListWidgetItem(
                f"  {b.display_time}   {b.operation}   ({b.file_count} files, {b.size_str})"
            )
            self._list.addItem(item)

        self._delete_all_btn.setEnabled(len(self._backups) > 0)
        self.status_message.emit(f"{len(self._backups)} backup(s) found")

    def _on_selection(self, row: int) -> None:
        has = 0 <= row < len(self._backups)
        self._restore_btn.setEnabled(has)
        self._delete_btn.setEnabled(has)
        self._detail.clear()
        if has:
            b = self._backups[row]
            lines = [f"Backup: {b.backup_id}", f"Operation: {b.operation}", f"Time: {b.display_time}", ""]
            if b.files:
                lines.append("Original file paths:")
                lines.extend(f"  {f}" for f in b.files)
            self._detail.setPlainText("\n".join(lines))

    def _restore(self) -> None:
        row = self._list.currentRow()
        if row < 0 or row >= len(self._backups):
            return
        b = self._backups[row]
        reply = QMessageBox.question(
            self, "Confirm Restore",
            f"Restore backup '{b.operation}' from {b.display_time}?\n\nExisting files will be overwritten.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        success, msg = self._backup_service.restore_backup(b.backup_id)
        self._log.append_entry("INFO" if success else "ERROR", msg)
        self.status_message.emit(msg)

    def _delete(self) -> None:
        row = self._list.currentRow()
        if row < 0 or row >= len(self._backups):
            return
        b = self._backups[row]
        reply = QMessageBox.question(
            self, "Confirm Delete",
            f"Permanently delete backup '{b.operation}' from {b.display_time}?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        success, msg = self._backup_service.delete_backup(b.backup_id)
        if success:
            self._list.takeItem(row)
            self._backups.pop(row)
            self._detail.clear()
        self._log.append_entry("INFO" if success else "ERROR", msg)
        self.status_message.emit(msg)

    def _delete_all(self) -> None:
        if not self._backup_service or not self._backups:
            return
        reply = QMessageBox.question(
            self, "Confirm Delete All",
            f"Permanently delete ALL {len(self._backups)} backup(s)?\n\n"
            "This cannot be undone — these backups are your only safety net for past operations.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        success, msg = self._backup_service.delete_all_backups()
        self._log.append_entry("INFO" if success else "ERROR", msg)
        self.status_message.emit(msg)
        self.refresh()
