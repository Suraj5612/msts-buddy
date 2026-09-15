from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog, QHBoxLayout, QLabel, QLineEdit,
    QProgressBar, QPushButton, QVBoxLayout,
)

from ui import theme
from ui.widgets import Worker
from services.license_service import LicenseService


class LicenseDialog(QDialog):
    """Blocking startup gate — the app requires a valid, location-bound
    license key on every launch (see services/license_service.py). Quitting
    or closing this dialog without activating exits the app; main.py checks
    exec() == Accepted before showing MainWindow."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("MSTS Activity Manager — License")
        self.setModal(True)
        self.setMinimumWidth(420)
        self.setWindowFlag(Qt.WindowType.WindowContextHelpButtonHint, False)

        self._worker: Worker | None = None

        layout = QVBoxLayout(self)
        layout.setSpacing(14)
        layout.setContentsMargins(24, 24, 24, 24)

        layout.addWidget(QLabel("Enter your license key to continue:"))

        self._key_edit = QLineEdit()
        self._key_edit.setPlaceholderText("XXXX-XXXX-XXXX-XXXX")
        self._key_edit.returnPressed.connect(self._on_activate)
        layout.addWidget(self._key_edit)

        self._progress = QProgressBar()
        self._progress.setRange(0, 0)  # indeterminate
        self._progress.setTextVisible(False)
        self._progress.hide()
        layout.addWidget(self._progress)

        self._status_lbl = QLabel("")
        self._status_lbl.setWordWrap(True)
        self._status_lbl.setTextFormat(Qt.TextFormat.RichText)
        layout.addWidget(self._status_lbl)

        btn_row = QHBoxLayout()
        self._quit_btn = QPushButton("Quit")
        self._activate_btn = QPushButton("Activate")
        self._activate_btn.setObjectName("primary")
        self._quit_btn.clicked.connect(self.reject)
        self._activate_btn.clicked.connect(self._on_activate)
        btn_row.addWidget(self._quit_btn)
        btn_row.addStretch()
        btn_row.addWidget(self._activate_btn)
        layout.addLayout(btn_row)

    def _on_activate(self) -> None:
        key = self._key_edit.text().strip()
        if not key:
            self._status_lbl.setText(f"<span style='color:{theme.WARNING};'>Enter your license key.</span>")
            return

        self._set_busy(True)
        self._worker = Worker(lambda progress=None: LicenseService.instance().validate(key))
        self._worker.succeeded.connect(self._on_success)
        self._worker.error.connect(self._on_error)
        self._worker.start()

    def _on_success(self, _result) -> None:
        self.accept()

    def _on_error(self, msg: str) -> None:
        self._set_busy(False)
        self._status_lbl.setText(f"<span style='color:{theme.ERROR};'>{msg}</span>")

    def _set_busy(self, busy: bool) -> None:
        self._key_edit.setEnabled(not busy)
        self._activate_btn.setEnabled(not busy)
        self._quit_btn.setEnabled(not busy)
        self._progress.setVisible(busy)
        if busy:
            self._status_lbl.setText("")
