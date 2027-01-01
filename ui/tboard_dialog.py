from __future__ import annotations

import html

from PySide6.QtCore import QRegularExpression, Qt
from PySide6.QtGui import QRegularExpressionValidator
from PySide6.QtWidgets import (
    QButtonGroup, QComboBox, QDialog, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QPushButton,
    QRadioButton, QTableWidgetItem, QVBoxLayout, QWidget,
)

from core.tboard_replacer import (
    FAMILIES, TBoardConsist, TBoardMaker, TBoardScan, parse_train_numbers,
)
from ui import theme
from ui.widgets import ScreenFittedDialog, SectionTitle, make_table


class TBoardDialog(QDialog):
    """Asks which train's boards to use, and whose coaches (production)."""

    def __init__(self, consist_name: str, makers: list[TBoardMaker],
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("T-Board Replacer")
        self.setModal(True)
        self.setMinimumWidth(520)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(12)
        layout.addWidget(SectionTitle("T-Board Replacer", "Put a train's own boards on this consist"))
        intro = QLabel(f"Replace the generic coaches in <b>{html.escape(consist_name)}</b> with "
                       "coaches carrying the train's boards.")
        intro.setWordWrap(True)
        layout.addWidget(intro)

        row = QHBoxLayout()
        row.addWidget(QLabel("Train number:"))
        self._train = QLineEdit()
        self._train.setPlaceholderText("e.g. 17015")
        self._train.setMaxLength(5)
        self._train.setValidator(
            QRegularExpressionValidator(QRegularExpression("[0-9]{0,5}"), self))
        self._train.textChanged.connect(self._update)
        row.addWidget(self._train, 1)
        layout.addLayout(row)
        self._pair = QLabel()
        self._pair.setWordWrap(True)
        self._pair.setStyleSheet(f"color:{theme.TEXT_MUTED};")
        layout.addWidget(self._pair)

        layout.addWidget(SectionTitle("Which production should be used?", "Found in your trainset"))
        self._group = QButtonGroup(self)
        for index, maker in enumerate(makers):
            count = f"{maker.boards:,} train-board coaches" if maker.boards else "no train-board coaches"
            button = QRadioButton(f"{maker.label}   ({count})")
            button.setProperty("maker", maker.key)
            button.setChecked(index == 0)
            self._group.addButton(button)
            layout.addWidget(button)

        note = QLabel("Coaches with no matching train board stay as they are. "
                      "Nothing is saved until you click Save Changes.")
        note.setWordWrap(True)
        note.setStyleSheet(f"color:{theme.TEXT_MUTED};")
        layout.addWidget(note)

        buttons = QHBoxLayout()
        buttons.addStretch()
        cancel = QPushButton("Cancel")
        cancel.setMinimumSize(100, 36)
        cancel.clicked.connect(self.reject)
        self._ok = QPushButton("Replace")
        self._ok.setObjectName("primary")
        self._ok.setMinimumSize(120, 36)
        self._ok.setDefault(True)
        self._ok.clicked.connect(self.accept)
        buttons.addWidget(cancel)
        buttons.addWidget(self._ok)
        layout.addLayout(buttons)
        self._update()
        self._train.setFocus()

    def _update(self, *_args) -> None:
        ready = len(self.train_number) == 5
        self._ok.setEnabled(ready)
        self._pair.setText(
            f"Looks for {self.train_number} first, then its return train, checked on etrain.info."
            if ready else "Train boards made for either number of the pair are used (17015 / 17016).")

    @property
    def train_number(self) -> str:
        return self._train.text().strip()

    @property
    def maker(self) -> str:
        button = self._group.checkedButton()
        return button.property("maker") if button else ""


class ActivityTBoardDialog(ScreenFittedDialog):
    """Before changing an activity's consists: whose LHB / ICF coaches to use,
    which consists, and (going to train boards) each one's train number."""

    preferred_width = 900

    def __init__(self, scan: TBoardScan, consists: list[TBoardConsist], to_boards: bool,
                 lhb_default: str = "", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._to_boards = to_boards
        self._consists = consists
        title = "Generic → T-Boards" if to_boards else "T-Boards → Generic"
        self.setWindowTitle(title)
        self.setModal(True)
        self.setMinimumWidth(720)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(12)
        layout.addWidget(SectionTitle(
            title,
            "Coaches get the train's own boards; where there is none, a generic coach"
            if to_boards else "Coaches with train boards are replaced with generic ones"))

        families = [f for f in FAMILIES if any(f in c.families for c in consists)]
        self._makers: dict[str, QComboBox] = {}
        for family in families:
            row = QHBoxLayout()
            label = QLabel(f"{family} coaches from:")
            label.setMinimumWidth(130)
            row.addWidget(label)
            combo = QComboBox()
            combo.setMinimumHeight(32)
            for item in scan.catalog.productions(family, to_boards):
                counts = f"{item.generic:,} generic"
                if to_boards:
                    counts = f"{item.boards:,} with train boards, {counts}"
                combo.addItem(f"{item.label}   ({counts})", item.key)
            if family == "LHB" and combo.findData(lhb_default) >= 0:
                combo.setCurrentIndex(combo.findData(lhb_default))
            if not combo.count():
                combo.addItem(f"No {family} coaches installed: left unchanged", "")
                combo.setEnabled(False)
            self._makers[family] = combo
            row.addWidget(combo, 1)
            layout.addLayout(row)

        headers = ["Consist", "Coaches", "With boards", "Missing"]
        if to_boards:
            headers.append("Train number")
        self._table = make_table(headers)
        self._table.setRowCount(len(consists))
        self._numbers: list[QLineEdit] = []
        for row, consist in enumerate(consists):
            name = QTableWidgetItem(consist.name)
            name.setToolTip("Used by:\n" + "\n".join(consist.used_by))
            name.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsUserCheckable)
            name.setCheckState(Qt.CheckState.Unchecked if to_boards and not (consist.numbers or consist.missing)
                               else Qt.CheckState.Checked)
            self._table.setItem(row, 0, name)
            self._table.setItem(row, 1, QTableWidgetItem(str(consist.coaches)))
            self._table.setItem(row, 2, QTableWidgetItem(str(consist.boarded)))
            self._table.setItem(row, 3, QTableWidgetItem(str(len(consist.missing))))
            if to_boards:
                edit = QLineEdit(consist.numbers)
                edit.setPlaceholderText("e.g. 17015")
                edit.textChanged.connect(self._update)
                # Typing a number into a blank row also selects that consist.
                edit.textEdited.connect(
                    lambda text, item=name: parse_train_numbers(text)
                    and item.setCheckState(Qt.CheckState.Checked))
                self._table.setCellWidget(row, 4, edit)
                self._numbers.append(edit)
        header = self._table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for column, width in ((1, 80), (2, 100), (3, 80), (4, 180)):
            if column < len(headers):
                header.setSectionResizeMode(column, QHeaderView.ResizeMode.Fixed)
                self._table.setColumnWidth(column, width)
        self._table.verticalHeader().setDefaultSectionSize(36)
        self._table.itemChanged.connect(self._update)
        layout.addWidget(self._table, 1)

        note = ("Missing engines and wagons in the ticked consists are fixed too, as Auto Fix "
                "does.\nConsists are shared: other activities using them change too. "
                "A backup is saved first.")
        if to_boards:
            note = ("For a single number the return train is checked on etrain.info (internet "
                    "needed). For a shared rake or another number, enter them all: "
                    "17015/10716.\n" + note)
        label = QLabel(note)
        label.setWordWrap(True)
        label.setStyleSheet(f"color:{theme.TEXT_MUTED};")
        layout.addWidget(label)

        buttons = QHBoxLayout()
        buttons.addStretch()
        cancel = QPushButton("Cancel")
        cancel.setMinimumSize(100, 36)
        cancel.clicked.connect(self.reject)
        self._ok = QPushButton("Replace")
        self._ok.setObjectName("primary")
        self._ok.setMinimumSize(120, 36)
        self._ok.setDefault(True)
        self._ok.clicked.connect(self.accept)
        buttons.addWidget(cancel)
        buttons.addWidget(self._ok)
        layout.addLayout(buttons)
        self._update()

    def _checked(self) -> list[int]:
        return [row for row in range(len(self._consists))
                if (item := self._table.item(row, 0)) is not None
                and item.checkState() == Qt.CheckState.Checked]

    def _update(self, *_args) -> None:
        if not hasattr(self, "_ok"):
            return
        rows = self._checked()
        ready = bool(rows) and (any(self.makers.values())
                                or any(self._consists[r].missing for r in rows))
        if self._to_boards:
            # A broken consist may be left without a number: it is only fixed.
            ready = ready and all(parse_train_numbers(self._numbers[r].text())
                                  or self._consists[r].missing for r in rows)
        self._ok.setEnabled(ready)

    @property
    def makers(self) -> dict[str, str]:
        """LHB / ICF -> chosen maker key ('' if none is installed)."""
        return {family: combo.currentData() for family, combo in self._makers.items()}

    @property
    def selection(self) -> list[tuple[TBoardConsist, str]]:
        """(consist, train number text) for each ticked consist."""
        return [(self._consists[r], self._numbers[r].text() if self._to_boards else "")
                for r in self._checked()]
