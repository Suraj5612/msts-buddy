from __future__ import annotations

import html

from PySide6.QtCore import QRegularExpression
from PySide6.QtGui import QRegularExpressionValidator
from PySide6.QtWidgets import (
    QButtonGroup, QDialog, QHBoxLayout, QLabel, QLineEdit, QPushButton, QRadioButton,
    QVBoxLayout, QWidget,
)

from core.tboard_replacer import TBoardMaker, pair_number
from ui import theme
from ui.widgets import SectionTitle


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
            f"Looks for {self.train_number} first, then its pair {pair_number(self.train_number)}."
            if ready else "Train boards made for either number of the pair are used (17015 / 17016).")

    @property
    def train_number(self) -> str:
        return self._train.text().strip()

    @property
    def maker(self) -> str:
        button = self._group.checkedButton()
        return button.property("maker") if button else ""
