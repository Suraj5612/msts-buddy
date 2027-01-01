from __future__ import annotations

from PySide6.QtWidgets import (
    QButtonGroup, QCheckBox, QDialog, QHBoxLayout, QHeaderView, QLabel, QPushButton, QRadioButton,
    QTableWidget, QTableWidgetItem, QTabWidget, QVBoxLayout, QWidget,
)

from core.auto_fixer import AutoFixItem, AutoFixResult
from core.stock_matcher import NEAR_MATCH, FreightMaker, LhbMaker
from ui import theme
from ui.widgets import InfoBar, ScreenFittedDialog, SectionTitle, make_table


def _fill(table: QTableWidget, rows: list[tuple[str, ...]], tooltips: list[str]) -> None:
    table.setRowCount(len(rows))
    for row, cells in enumerate(rows):
        for column, text in enumerate(cells):
            item = QTableWidgetItem(text)
            item.setToolTip(f"{text}\n\n{tooltips[row]}")
            table.setItem(row, column, item)


def _used_in(item: AutoFixItem) -> str:
    if not item.files:
        return f"{item.units:,} unit(s) in this consist" if item.units else ""
    names = [path.name for path in item.files]
    if len(names) > 15:
        names = names[:15] + [f"… and {len(item.files) - 15} more"]
    return "Used in:\n" + "\n".join(names)


class AutoFixConfirmDialog(QDialog):
    """Asks before Auto Fix runs. When LHB coaches are missing, it also asks
    whose LHB coaches should replace them, offering only the makers found
    installed (`makers`, from AutoFixer.available_lhb_makers). With a single
    maker there is nothing to choose, so it just says which is used."""

    def __init__(self, count: int, makers: list[LhbMaker] | None = None,
                 lhb_default: str = "", parent: QWidget | None = None, *,
                 freight_makers: list[FreightMaker] | None = None,
                 freight_default: str = "", text: str = "",
                 near_default: bool = True) -> None:
        """`freight_makers` is None when no freight wagon is missing; otherwise
        the user may pick whose freight wagons are used first. `text` replaces
        the opening question (used when fixing a single consist)."""
        super().__init__(parent)
        self.setWindowTitle("Auto Fix")
        self.setModal(True)
        self.setMinimumWidth(520)
        self._only_maker = ""

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(12)
        intro = QLabel(text or (
            f"Look for matching stock in your trainset for {count:,} missing "
            f"engine{'s' if count != 1 else ''} / wagons, and replace them in the "
            "consists this activity uses?<br><br>A backup is saved first."))
        intro.setWordWrap(True)
        layout.addWidget(intro)

        self._group = QButtonGroup(self)
        if makers is not None:
            if len(makers) >= 2:
                layout.addWidget(SectionTitle(
                    "Which LHB coaches should be used?",
                    "Found in your trainset. Missing LHB coaches are replaced with the "
                    "chosen maker's coaches; if it has no matching coach, another "
                    "maker's is used."))
                default = lhb_default if any(m.key == lhb_default for m in makers)                     else makers[0].key
                for maker in makers:
                    button = QRadioButton(
                        f"{maker.label} LHB coaches   ({maker.coaches:,} coaches, "
                        f"{maker.types} coach types)")
                    button.setProperty("maker", maker.key)
                    button.setChecked(maker.key == default)
                    self._group.addButton(button)
                    layout.addWidget(button)
            else:
                if makers:
                    self._only_maker = makers[0].key
                    note = (f"LHB coaches: only <b>{makers[0].label}</b> LHB coaches are "
                            "installed, so those will be used.")
                else:
                    note = ("LHB coaches: no LHB coach pack with a normal range of coaches "
                            "was found in your trainset, so missing LHB coaches may be "
                            "left for you to fix.")
                info = QLabel(note)
                info.setWordWrap(True)
                info.setStyleSheet(f"color: {theme.TEXT_MUTED};")
                layout.addWidget(info)

        self._freight_group = QButtonGroup(self)
        if freight_makers:
            layout.addWidget(SectionTitle(
                "Which freight wagons should be used?",
                "Missing freight wagons are replaced with a compatible wagon (same type, "
                "cargo and load). Pick a maker to use its wagons first; if it has no "
                "compatible one, another maker's is used."))
            choices = [("", "Best match from any maker")] + [
                (m.key, f"{m.label} freight wagons   ({m.wagons:,} wagons, "
                        f"{m.types} wagon types)") for m in freight_makers]
            keys = {key for key, _ in choices}
            default = freight_default if freight_default in keys else ""
            for key, label in choices:
                button = QRadioButton(label)
                button.setProperty("maker", key)
                button.setChecked(key == default)
                self._freight_group.addButton(button)
                layout.addWidget(button)

        self._near = QCheckBox("Allow near matches for freight wagons when no exact match is installed")
        self._near.setToolTip(
            "Tried only when no exact match exists, in this order:\n"
            "  1. same wagon and cargo, another load state (loaded / empty)\n"
            "  2. same wagon type with other or no cargo\n"
            "  3. a related wagon type (BOXNHL for BOXN, BCN for BCNA ...)\n\n"
            "Near matches are listed separately in the results so you can check them.\n"
            "Note: a loaded wagon is much heavier than an empty one in-game.")
        self._near.setChecked(near_default)
        self._near.setVisible(freight_makers is not None)
        layout.addWidget(self._near)

        buttons = QHBoxLayout()
        buttons.addStretch()
        cancel = QPushButton("Cancel")
        cancel.setMinimumSize(100, 36)
        cancel.clicked.connect(self.reject)
        run = QPushButton("Auto Fix")
        run.setObjectName("primary")
        run.setMinimumSize(120, 36)
        run.setDefault(True)
        run.clicked.connect(self.accept)
        buttons.addWidget(cancel)
        buttons.addWidget(run)
        layout.addLayout(buttons)

    @property
    def lhb_preference(self) -> str:
        """The chosen maker key ('bgpro', 'vg' ...), or '' if none applies."""
        button = self._group.checkedButton()
        return button.property("maker") if button else self._only_maker

    @property
    def near_matches(self) -> bool:
        return self._near.isChecked()

    @property
    def freight_preference(self) -> str:
        """The chosen freight maker key, or '' for the best match from any maker."""
        button = self._freight_group.checkedButton()
        return button.property("maker") if button else ""


class AutoFixResultDialog(ScreenFittedDialog):
    """What Auto Fix replaced, and what is left to fix by hand."""

    preferred_width = 1200

    def __init__(self, result: AutoFixResult, parent: QWidget | None = None, *,
                 pending: bool = False) -> None:
        """`pending`: the substitutes were put into the open consist but not
        saved yet (single-consist Auto Fix in the consist editor)."""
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
        if replaced and pending:
            units = sum(i.units for i in result.replaced)
            message = (f"Replaced {units:,} missing unit{'s' if units != 1 else ''} in this "
                       "consist. Nothing is saved yet: check it, then click Save Changes "
                       "to keep it (a backup is saved first).")
        elif replaced:
            message = (f"Replaced {replaced:,} missing item{'s' if replaced != 1 else ''} in "
                       f"{len(result.updated_files):,} file(s). The originals are backed up — "
                       "restore the 'Auto fix' backup in Backup Manager to undo.")
        else:
            message = "Nothing was changed: no suitable substitute was found."
        if left:
            message += (f"\n{left:,} item{'s' if left != 1 else ''} had no certain match and "
                        "were left for you to fix manually.")
        near = [i for i in result.replaced if i.near]
        exact = [i for i in result.replaced if not i.near]
        if near:
            message += (f"\n{len(near):,} of them {'are near matches' if len(near) != 1 else 'is a near match'}"
                        " (another livery, load state, cargo or wagon type) — check the Near matches tab.")
        level = "warning" if left or near or result.errors else "success"
        if result.errors:
            message += f"\n{len(result.errors)} problem(s) while updating files — see the Problems tab."
        layout.addWidget(InfoBar(message, level))

        self._tabs = QTabWidget()
        def replaced_table(items: list[AutoFixItem]) -> QTableWidget:
            table = make_table(
                ["Missing", "Replaced with", "Matched as", "Units" if pending else "Files"])
            _fill(table,
                  [(f"{i.name}   ({i.folder})", f"{i.new_name}   ({i.new_folder})",
                    i.note.removeprefix(NEAR_MATCH),
                    f"{i.units if pending else len(i.files):,}") for i in items],
                  [_used_in(i) for i in items])
            header = table.horizontalHeader()
            for column, width in ((2, 330), (3, 60)):
                header.setSectionResizeMode(column, QHeaderView.ResizeMode.Fixed)
                table.setColumnWidth(column, width)
            return table

        self.replaced_table = replaced_table(exact)
        self._tabs.addTab(self.replaced_table, f"Replaced ({len(exact):,})")
        self.near_table = None
        if near:
            self.near_table = replaced_table(near)
            self._tabs.addTab(self.near_table, f"Near matches ({len(near):,})")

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
