from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog, QHBoxLayout, QLabel, QLineEdit,
    QProgressBar, QPushButton, QVBoxLayout,
)

from ui import theme
from ui.widgets import Worker
from services.license_service import LicenseError, LicenseRejected, LicenseService
from services.settings_service import SettingsService
from services.logger_service import LoggerService


class LicenseDialog(QDialog):
    """Blocking startup gate — the app requires a valid, location-bound
    license key (see services/license_service.py) on every launch.

    With no saved key (first run, or after a previous rejection cleared
    it), this behaves as a plain entry form: Activate validates and, on
    success, saves the key.

    With a saved key (`saved_key`), it silently re-validates that key
    against the server before the dialog would ever be shown to the user:
      - valid -> accept() immediately, no UI interaction needed.
      - the server explicitly rejects it (LicenseRejected — revoked, or
        now used from a location too far from where it was first
        activated) -> the saved key is cleared from settings.json and the
        dialog falls back to the plain entry form, so a settings.json
        copied to another machine/location doesn't silently grant access.
      - the check itself fails (LicenseError — no internet, server
        unreachable, geolocation lookup down) -> fail open: we can't prove
        the key is bad, so don't punish an offline user for a previously
        valid key. Logged and accept()ed.

    Quitting or closing this dialog without activating exits the app;
    main.py checks exec() == Accepted before showing MainWindow."""

    def __init__(self, parent=None, saved_key: str = "") -> None:
        super().__init__(parent)
        self.setWindowTitle("MSTS Activity Manager — License")
        self.setModal(True)
        self.setMinimumWidth(420)
        self.setWindowFlag(Qt.WindowType.WindowContextHelpButtonHint, False)

        self._worker: Worker | None = None
        self._checking_saved_key = False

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

        saved_key = saved_key.strip()
        if saved_key:
            self._key_edit.setText(saved_key)
            self._start_saved_key_check(saved_key)

    def _start_saved_key_check(self, key: str) -> None:
        self._checking_saved_key = True
        self._set_busy(True)
        self._status_lbl.setText("Checking your license...")
        self._worker = Worker(lambda progress=None, k=key: self._check_saved_key(k))
        self._worker.succeeded.connect(self._on_saved_key_checked)
        self._worker.start()

    @staticmethod
    def _check_saved_key(key: str) -> tuple[str, str]:
        """Runs off the UI thread. Never raises — returns (outcome, message)
        so the result can travel through Worker.succeeded, which is the
        only signal that preserves the outcome type (Worker.error collapses
        every exception to a plain string)."""
        try:
            LicenseService.instance().validate(key)
            return "ok", ""
        except LicenseRejected as e:
            return "rejected", str(e)
        except LicenseError as e:
            return "unreachable", str(e)

    def _on_saved_key_checked(self, result) -> None:
        outcome, message = result
        self._checking_saved_key = False

        if outcome == "ok":
            self.accept()
            return

        if outcome == "unreachable":
            LoggerService.instance().warning(f"License re-check skipped (fail-open): {message}")
            self.accept()
            return

        # outcome == "rejected": server confirmed this key is no longer
        # good from here — drop it so settings.json alone can't grant
        # access on another machine, and let the user enter a fresh key.
        SettingsService.instance().set_license_key("")
        self._set_busy(False)
        self._key_edit.clear()
        self._status_lbl.setText(
            f"<span style='color:{theme.ERROR};'>{message} Enter a valid license key to continue.</span>"
        )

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
        SettingsService.instance().set_license_key(self._key_edit.text().strip())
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
