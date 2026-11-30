from __future__ import annotations

from PySide6.QtWidgets import (
    QHBoxLayout, QHeaderView, QPushButton, QTableWidget, QTableWidgetItem,
    QTabWidget, QVBoxLayout, QWidget,
)

from core.auto_fixer import AutoFixItem, AutoFixResult
from ui.widgets import InfoBar, ScreenFittedDialog, SectionTitle, make_table


def _fill(table: QTableWidget, rows: list[tuple[str, ...]], tooltips: list[str]) -> None:
    table.setRowCount(len(rows))
    for row, cells in enumerate(rows):
        for column, text in enumerate(cells):
            item = QTableWidgetItem(text)
            item.setToolTip(f"{text}\n\n{tooltips[row]}")
            table.setItem(row, column, item)


def _used_in(item: AutoFixItem) -> str:
    names = [path.name for path in item.files]
    if len(names) > 15:
        names = names[:15] + [f"… and {len(item.files) - 15} more"]
    return "Used in:\n" + "\n".join(names)


class AutoFixResultDialog(ScreenFittedDialog):
    """What Auto Fix replaced, and what is left to fix by hand."""

    preferred_width = 1200

    def __init__(self, result: AutoFixResult, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Auto Fix results")
        self.setModal(True)
        self.setMinimumWidth(760)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(12)
        layout.addWidget(SectionTitle(
            "Auto Fix finished",
            "Check the substitutes below. Hover over a row to see which files use it."))

        replaced, left = len(result.replaced), len(result.left)
        if replaced:
            message = (f"Replaced {replaced:,} missing item{'s' if replaced != 1 else ''} in "
                       f"{len(result.updated_files):,} file(s). The originals are backed up — "
                       "restore the 'Auto fix' backup in Backup Manager to undo.")
        else:
            message = "Nothing was changed: no suitable substitute was found."
        if left:
            message += (f"\n{left:,} item{'s' if left != 1 else ''} had no certain match and "
                        "were left for you to fix manually.")
        level = "warning" if left or result.errors else "success"
        if result.errors:
            message += f"\n{len(result.errors)} problem(s) while updating files — see the Problems tab."
        layout.addWidget(InfoBar(message, level))

        self._tabs = QTabWidget()
        self.replaced_table = make_table(["Missing", "Replaced with", "Matched as", "Files"])
        _fill(self.replaced_table,
              [(f"{i.name}   ({i.folder})", f"{i.new_name}   ({i.new_folder})",
                i.note, f"{len(i.files):,}") for i in result.replaced],
              [_used_in(i) for i in result.replaced])
        header = self.replaced_table.horizontalHeader()
        for column, width in ((2, 330), (3, 60)):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.Fixed)
            self.replaced_table.setColumnWidth(column, width)
        self._tabs.addTab(self.replaced_table, f"Replaced ({replaced:,})")

        self.left_table = make_table(["Missing", "Folder", "Why it was left"])
        _fill(self.left_table,
              [(i.name, i.folder, i.note) for i in result.left],
              [_used_in(i) for i in result.left])
        self._tabs.addTab(self.left_table, f"Fix manually ({left:,})")

        if result.errors:
            problems = make_table(["Problem"])
            _fill(problems, [(e,) for e in result.errors], result.errors)
            self._tabs.addTab(problems, f"Problems ({len(result.errors):,})")
        if not replaced:
            self._tabs.setCurrentWidget(self.left_table)
        layout.addWidget(self._tabs, 1)

        buttons = QHBoxLayout()
        buttons.addStretch()
        close = QPushButton("Done")
        close.setObjectName("primary")
        close.setMinimumSize(120, 36)
        close.clicked.connect(self.accept)
        buttons.addWidget(close)
        layout.addLayout(buttons)
