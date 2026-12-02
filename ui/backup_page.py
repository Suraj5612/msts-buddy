from __future__ import annotations
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMessageBox,
    QPushButton, QTableWidgetItem, QVBoxLayout, QWidget,
)

from ui import theme
from ui.widgets import (
    Card, InfoBar, LogPanel, SectionTitle, StatCard, make_table, set_danger_enabled,
)

# Start of a backup's operation name -> (label shown to the user, colour)
_ACTIONS = [
    ("Delete",          "Delete activity", theme.ERROR),
    ("Install",         "Install",         theme.ACCENT_HOVER),
    ("ConsistEdit",     "Consist edit",    theme.PURPLE),
    ("Consist Replace", "Consist replace", theme.WARNING),
    ("StockFix",        "Stock fix",       theme.SUCCESS),
    ("AutoFix",         "Auto fix",        theme.SUCCESS),
]


def _format_size(size: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024:
            return f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} TB"


def _folder_size(path: Path) -> int:
    return sum(f.stat().st_size for f in path.rglob("*") if f.is_file())


def _describe(backup) -> tuple[str, str, str]:
    """(action label, details, colour) for a backup. Install and delete backups
    are named after their subject; the others are described by their files."""
    label, subject, color = backup.operation, "", theme.TEXT
    for prefix, friendly, accent in _ACTIONS:
        if backup.operation.startswith(prefix):
            label, color = friendly, accent
            subject = backup.operation[len(prefix):].strip()
            break
    if not subject and backup.files:
        subject = Path(backup.files[0]).name
        if len(backup.files) > 1:
            subject += f"  + {len(backup.files) - 1} more"
    return label, subject, color


class BackupPage(QWidget):
    status_message = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._backup_service = None
        self._backups: list = []
        self._sizes: list[int] = []      # parallel to _backups
        self._build_ui()
        self._show_selection()

    def set_backup_service(self, bs) -> None:
        self._backup_service = bs

    # ── Layout ────────────────────────────────────────────────────────────

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(32, 24, 32, 24)
        root.setSpacing(12)

        header = QHBoxLayout()
        header.addWidget(SectionTitle(
            "Backup Manager", "View, restore, and delete automatic backups"), 1)
        self._refresh_btn = QPushButton("⟳  Refresh")
        self._refresh_btn.setObjectName("primary")
        self._refresh_btn.clicked.connect(self.refresh)
        header.addWidget(self._refresh_btn, 0, Qt.AlignmentFlag.AlignVCenter)
        root.addLayout(header)

        stats = QHBoxLayout()
        stats.setSpacing(14)
        self._stat_count = StatCard("Backups", "0", "⟳", theme.ACCENT_HOVER)
        self._stat_files = StatCard("Files saved", "0", "☰", theme.PURPLE)
        self._stat_size = StatCard("Disk space used", "—", "▤", theme.WARNING)
        self._stat_latest = StatCard("Latest backup", "—", "✓", theme.SUCCESS)
        for card in (self._stat_count, self._stat_files,
                     self._stat_size, self._stat_latest):
            stats.addWidget(card, 1)
        root.addLayout(stats)

        self._banner = InfoBar("")
        self._banner.hide()
        root.addWidget(self._banner)

        root.addWidget(self._build_list_card(), 3)
        root.addWidget(self._build_detail_card(), 2)

    def _build_list_card(self) -> Card:
        card = Card("Backups")
        self._search = QLineEdit()
        self._search.setPlaceholderText("Search backups or file names…")
        self._search.setClearButtonEnabled(True)
        self._search.setMaximumWidth(320)
        self._search.textChanged.connect(self._apply_filter)
        self._delete_all_btn = QPushButton("Delete All")
        self._delete_all_btn.clicked.connect(self._delete_all)
        card.header.addWidget(self._search, 1)
        card.header.addWidget(self._delete_all_btn)

        table = make_table(["Date and time", "Action", "Details", "Files", "Size"])
        table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        header = table.horizontalHeader()
        for column, width in ((0, 160), (1, 130), (3, 60), (4, 90)):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.Fixed)
            table.setColumnWidth(column, width)
        table.itemSelectionChanged.connect(self._show_selection)
        self._table = table
        card.body.addWidget(table, 1)

        self._empty_label = self._placeholder()
        card.body.addWidget(self._empty_label, 1)
        return card

    def _build_detail_card(self) -> Card:
        card = Card("Files in selected backup")
        self._restore_btn = QPushButton("Restore Selected")
        self._restore_btn.setObjectName("primary")
        self._restore_btn.clicked.connect(self._restore)
        self._delete_btn = QPushButton("Delete Selected")
        self._delete_btn.clicked.connect(self._delete)
        self._log_btn = QPushButton("Show log")
        self._log_btn.setCheckable(True)
        self._log_btn.toggled.connect(self._toggle_log)
        for button in (self._restore_btn, self._delete_btn, self._log_btn):
            card.header.addWidget(button)

        self._detail_summary = QLabel()
        self._detail_summary.setStyleSheet(f"color: {theme.TEXT_MUTED}; font-size: 12px;")
        card.body.addWidget(self._detail_summary)

        table = make_table(["File", "Original folder", "On restore"])
        header = table.horizontalHeader()
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Fixed)
        table.setColumnWidth(2, 130)
        self._files_table = table
        card.body.addWidget(table, 1)

        self._detail_empty = self._placeholder()
        card.body.addWidget(self._detail_empty, 1)

        # The log shares this space with the file list (see _update_detail_view),
        # so neither gets squeezed to nothing in a small window.
        self._log = LogPanel()
        self._log.setMaximumHeight(16777215)   # fill the card, unlike other pages
        self._log.hide()
        card.body.addWidget(self._log, 1)
        return card

    def _placeholder(self) -> QLabel:
        label = QLabel()
        label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        label.setWordWrap(True)
        label.setStyleSheet(f"color: {theme.TEXT_MUTED}; font-size: 13px;")
        return label

    def _toggle_log(self, visible: bool) -> None:
        self._log_btn.setText("Hide log" if visible else "Show log")
        self._update_detail_view()

    def _update_detail_view(self) -> None:
        """Show the log, the selected backup's files, or a placeholder."""
        show_log = self._log_btn.isChecked()
        backup = self._selected()
        has_files = self._files_table.rowCount() > 0
        self._log.setVisible(show_log)
        self._files_table.setVisible(not show_log and has_files)
        self._detail_empty.setVisible(not show_log and not has_files)
        self._detail_empty.setText(
            "This backup does not list any files." if backup
            else "Select a backup to see the files it contains.")
        self._detail_summary.setVisible(backup is not None)

    # ── Listing ───────────────────────────────────────────────────────────

    def showEvent(self, event) -> None:
        super().showEvent(event)
        # Other pages create backups, so re-read the folder every time this
        # page is opened. A result message from an earlier visit is stale.
        if not event.spontaneous():
            self._banner.hide()
            self._reload()

    def refresh(self) -> None:
        self._banner.hide()
        self._reload()
        if self._backup_service:
            self.status_message.emit(f"{len(self._backups)} backup(s) found")

    def _reload(self) -> None:
        """Re-read the backups from disk, keeping the selected one selected."""
        selected = self._selected()
        keep = selected.backup_id if selected else None

        self._backups = self._backup_service.list_backups() if self._backup_service else []
        self._sizes = [_folder_size(b.path) for b in self._backups]

        table = self._table
        table.blockSignals(True)
        table.clearSelection()
        table.setCurrentCell(-1, -1)
        table.setRowCount(len(self._backups))
        for row, (backup, size) in enumerate(zip(self._backups, self._sizes)):
            label, details, color = _describe(backup)
            cells = (backup.display_time, label, details,
                     f"{backup.file_count:,}", _format_size(size))
            for column, text in enumerate(cells):
                item = QTableWidgetItem(text)
                item.setToolTip(details if column == 2 else text)
                if column == 1:
                    item.setForeground(QColor(color))
                table.setItem(row, column, item)
            if backup.backup_id == keep:
                table.selectRow(row)
        table.blockSignals(False)

        self._stat_count.set_value(f"{len(self._backups):,}")
        self._stat_files.set_value(f"{sum(b.file_count for b in self._backups):,}")
        self._stat_size.set_value(_format_size(sum(self._sizes)) if self._backups else "—")
        # list_backups() returns newest first.
        self._stat_latest.set_value(
            self._backups[0].timestamp.strftime("%d %b, %H:%M") if self._backups else "—")
        set_danger_enabled(self._delete_all_btn, bool(self._backups))
        self._apply_filter()

    def _apply_filter(self, *_args) -> None:
        words = self._search.text().casefold().split()
        shown = 0
        for row, backup in enumerate(self._backups):
            label, details, _color = _describe(backup)
            names = " ".join(Path(f).name for f in backup.files)
            haystack = f"{backup.display_time} {label} {details} {names}".casefold()
            match = all(word in haystack for word in words)
            self._table.setRowHidden(row, not match)
            shown += match

        self._table.setVisible(shown > 0)
        self._empty_label.setVisible(shown == 0)
        self._empty_label.setText(
            "No backups match your search." if self._backups else
            "No backups yet.\nOne is created automatically before files are changed or deleted.")
        # Never leave a filtered-out backup selected behind the user's back.
        row = self._table.currentRow()
        if row >= 0 and self._table.isRowHidden(row):
            self._table.clearSelection()
        self._show_selection()

    def _selected(self):
        rows = self._table.selectionModel().selectedRows()
        if not rows:
            return None
        row = rows[0].row()
        return self._backups[row] if row < len(self._backups) else None

    def _show_selection(self) -> None:
        backup = self._selected()
        self._restore_btn.setEnabled(backup is not None)
        set_danger_enabled(self._delete_btn, backup is not None)

        files = backup.files if backup else []
        table = self._files_table
        table.setRowCount(len(files))
        for row, original in enumerate(files):
            path = Path(original)
            exists = path.exists()
            cells = (path.name, str(path.parent),
                     "Overwrites file" if exists else "Recreates file")
            for column, text in enumerate(cells):
                item = QTableWidgetItem(text)
                item.setToolTip(original if column < 2 else text)
                if column == 2:
                    item.setForeground(QColor(theme.WARNING if exists else theme.SUCCESS))
                table.setItem(row, column, item)

        if backup:
            label, _details, _color = _describe(backup)
            self._detail_summary.setText(
                f"{label}  ·  {backup.display_time}  ·  folder {backup.backup_id}")
            self._detail_summary.setToolTip(str(backup.path))
        self._update_detail_view()

    # ── Actions ───────────────────────────────────────────────────────────

    def _confirm(self, title: str, question: str) -> bool:
        reply = QMessageBox.question(
            self, title, question,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        return reply == QMessageBox.StandardButton.Yes

    def _report(self, success: bool, message: str) -> None:
        """Show an action's outcome after the list has been re-read."""
        self._reload()
        self._banner.set_message(message, "success" if success else "error")
        self._banner.show()
        self._log.append_entry("INFO" if success else "ERROR", message)
        self.status_message.emit(message)

    def _restore(self) -> None:
        b = self._selected()
        if not b:
            return
        overwritten = sum(Path(f).exists() for f in b.files)
        if not self._confirm(
            "Confirm Restore",
            f"Restore backup '{b.operation}' from {b.display_time}?\n\n"
            f"{len(b.files)} file(s) will be restored. "
            f"{overwritten} existing file(s) will be overwritten.",
        ):
            return
        self._report(*self._backup_service.restore_backup(b.backup_id))

    def _delete(self) -> None:
        b = self._selected()
        if not b:
            return
        if not self._confirm(
            "Confirm Delete",
            f"Permanently delete backup '{b.operation}' from {b.display_time}?",
        ):
            return
        self._report(*self._backup_service.delete_backup(b.backup_id))

    def _delete_all(self) -> None:
        if not self._backup_service or not self._backups:
            return
        if not self._confirm(
            "Confirm Delete All",
            f"Permanently delete ALL {len(self._backups)} backup(s)?\n\n"
            "This cannot be undone — these backups are your only safety net for past operations.",
        ):
            return
        self._report(*self._backup_service.delete_all_backups())
