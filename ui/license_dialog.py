from __future__ import annotations
import re

from PySide6.QtCore import QObject, Qt, QTimer, Slot
from PySide6.QtWidgets import (
    QApplication, QDialog, QHBoxLayout, QLabel, QLineEdit, QMessageBox,
    QProgressBar, QPushButton, QVBoxLayout,
)

from ui import theme
from ui.widgets import InfoBar, SectionTitle, Worker
from services.license_service import Activation, LicenseService
from services.logger_service import LoggerService

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class LicenseDialog(QDialog):
    """First-run activation: email + license key, tied to this PC (see
    services/license_service.py). main.py shows it only when there is no valid
    stored activation, and exits unless it returns Accepted."""

    def __init__(self, parent=None, service: LicenseService | None = None) -> None:
        super().__init__(parent)
        self._service = service or LicenseService.instance()
        self._worker: Worker | None = None
        self._busy = False

        self.setWindowTitle("MSTS Activity Manager — Activation")
        self.setModal(True)
        self.setMinimumWidth(460)
        self.setWindowFlag(Qt.WindowType.WindowContextHelpButtonHint, False)

        layout = QVBoxLayout(self)
        layout.setSpacing(8)
        layout.setContentsMargins(24, 22, 24, 20)
        layout.addWidget(SectionTitle(
            "Activate your copy",
            "Enter the email address and license key from your purchase."))

        self._email_edit = self._field(layout, "Email address", "you@example.com")
        self._key_edit = self._field(layout, "License key", "XXXX-XXXX-XXXX-XXXX")

        note = QLabel("The key is tied to this PC. Internet is needed to activate; "
                      "after that the app also works offline.")
        note.setWordWrap(True)
        note.setStyleSheet(f"color: {theme.TEXT_MUTED}; font-size: 11px;")
        layout.addWidget(note)

        self._progress = QProgressBar()
        self._progress.setRange(0, 0)  # indeterminate
        self._progress.setTextVisible(False)
        self._progress.hide()
        layout.addWidget(self._progress)

        self._banner = InfoBar("")
        self._banner.hide()
        layout.addWidget(self._banner)
        layout.addStretch()

        buttons = QHBoxLayout()
        self._quit_btn = QPushButton("Quit")
        self._activate_btn = QPushButton("Activate")
        self._activate_btn.setObjectName("primary")
        for button in (self._quit_btn, self._activate_btn):
            button.setMinimumSize(110, 36)
        self._quit_btn.setAutoDefault(False)
        self._activate_btn.setDefault(True)      # Enter in either field activates
        self._quit_btn.clicked.connect(self.reject)
        self._activate_btn.clicked.connect(self._on_activate)
        buttons.addWidget(self._quit_btn)
        buttons.addStretch()
        buttons.addWidget(self._activate_btn)
        layout.addLayout(buttons)

        if self._service.store_path.exists():
            self._show_message(
                "The saved activation is not valid for this PC. Please activate again.",
                "warning")

    def _field(self, layout: QVBoxLayout, caption: str, placeholder: str) -> QLineEdit:
        label = QLabel(caption)
        label.setStyleSheet(f"color: {theme.TEXT_MUTED}; font-size: 11px;")
        edit = QLineEdit()
        edit.setPlaceholderText(placeholder)
        edit.setMinimumHeight(34)
        layout.addWidget(label)
        layout.addWidget(edit)
        return edit

    def _show_message(self, message: str, level: str) -> None:
        self._banner.set_message(message, level)
        self._banner.show()

    def _on_activate(self) -> None:
        if self._busy:
            return
        email = self._email_edit.text().strip()
        key = self._key_edit.text().strip()
        if not _EMAIL_RE.match(email):
            self._show_message("Enter a valid email address.", "warning")
            return
        if not key:
            self._show_message("Enter your license key.", "warning")
            return

        self._set_busy(True)
        service = self._service
        self._worker = Worker(lambda progress=None: service.activate(email, key))
        self._worker.succeeded.connect(self._on_success)
        self._worker.error.connect(self._on_error)
        self._worker.start()

    def _on_success(self, _activation) -> None:
        self._set_busy(False)
        self.accept()

    def _on_error(self, message: str) -> None:
        self._set_busy(False)
        self._show_message(message, "error")

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        for widget in (self._email_edit, self._key_edit,
                       self._activate_btn, self._quit_btn):
            widget.setEnabled(not busy)
        self._activate_btn.setText("Activating…" if busy else "Activate")
        self._progress.setVisible(busy)
        if busy:
            self._banner.hide()

    def reject(self) -> None:
        if not self._busy:   # let a running activation finish and be saved
            super().reject()


class RevocationCheck(QObject):
    """Background check, after the app has opened, that this activation still
    stands. Silent unless the server has withdrawn it, in which case the app
    closes once no operation is in progress."""

    def __init__(self, window, activation: Activation,
                 service: LicenseService | None = None) -> None:
        super().__init__(window)
        self._window = window
        self._service = service or LicenseService.instance()
        self._reason = ""
        service_ = self._service
        self._worker = Worker(lambda progress=None: service_.check_online(activation))
        self._worker.succeeded.connect(self._on_checked)
        self._worker.start()

    @Slot(object)
    def _on_checked(self, reason: str) -> None:
        if reason:
            self._reason = reason
            LoggerService.instance().warning(f"License withdrawn: {reason}")
            self._close_when_idle()

    def _close_when_idle(self) -> None:
        # Never quit in the middle of an install, delete or save.
        if Worker.any_running():
            QTimer.singleShot(500, self._close_when_idle)
            return
        QMessageBox.warning(
            self._window, "License",
            f"{self._reason}\n\nThe application will now close.")
        QApplication.quit()
