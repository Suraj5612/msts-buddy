"""Update available / downloading / What's new dialogs, and the startup
check that drives them (see services/update_service.py)."""
from __future__ import annotations

from PySide6.QtCore import QObject, Qt, QTimer, Slot
from PySide6.QtWidgets import (
    QApplication, QDialog, QHBoxLayout, QLabel, QMessageBox, QProgressBar, QPushButton,
    QTextBrowser, QVBoxLayout, QWidget,
)

from services import update_service
from services.changelog_service import Release
from services.logger_service import LoggerService
from ui import theme
from ui.widgets import SectionTitle, Worker
from version import __version__


def _notes_view(markdown: str) -> QTextBrowser:
    view = QTextBrowser()
    view.setOpenExternalLinks(True)
    view.setMarkdown(markdown or "_No release notes._")
    view.setStyleSheet(
        f"QTextBrowser {{ background:{theme.SURFACE}; border:1px solid {theme.BORDER};"
        f" border-radius:6px; padding:8px; color:{theme.TEXT}; }}")
    return view


def _button(text: str, primary: bool = False) -> QPushButton:
    button = QPushButton(text)
    button.setMinimumSize(130, 36)
    if primary:
        button.setObjectName("primary")
    return button


class WhatsNewDialog(QDialog):
    """Shown once after the app has been updated: what was added and fixed."""

    def __init__(self, releases: list[Release], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("What's new")
        self.setModal(True)
        self.resize(640, 520)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(12)
        layout.addWidget(SectionTitle(
            f"Updated to version {__version__}",
            "Here's what was added and fixed since your last version."))
        markdown = "\n\n".join(f"## Version {r.title}\n\n{r.body}" for r in releases)
        layout.addWidget(_notes_view(markdown), 1)
        buttons = QHBoxLayout()
        buttons.addStretch()
        ok = _button("Got it", primary=True)
        ok.setDefault(True)
        ok.clicked.connect(self.accept)
        buttons.addWidget(ok)
        layout.addLayout(buttons)


class UpdateAvailableDialog(QDialog):
    """A newer version is out. Update now downloads and installs it; Cancel
    (or closing the dialog) closes the application."""

    def __init__(self, info: update_service.UpdateInfo, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Update available")
        self.setModal(True)
        self.resize(640, 520)
        self.setWindowFlag(Qt.WindowType.WindowContextHelpButtonHint, False)
        self._info = info
        self._installer = None
        self._worker: Worker | None = None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(12)
        size = f"  ·  {info.size / 1048576:.0f} MB" if info.size else ""
        layout.addWidget(SectionTitle(
            f"Version {info.version} is available",
            f"You have version {__version__}. This update is required to keep using "
            f"the tool{size}."))
        layout.addWidget(QLabel("What's new:"))
        layout.addWidget(_notes_view(info.notes), 1)

        self._status = QLabel("")
        self._status.setWordWrap(True)
        self._status.setStyleSheet(f"color:{theme.TEXT_MUTED};")
        layout.addWidget(self._status)
        self._bar = QProgressBar()
        self._bar.setRange(0, 100)
        self._bar.hide()
        layout.addWidget(self._bar)

        buttons = QHBoxLayout()
        self._cancel = _button("Cancel && Close Tool")
        self._cancel.setToolTip("The tool can't be used without this update.")
        self._cancel.clicked.connect(self.reject)
        self._update = _button("Update Now", primary=True)
        self._update.setDefault(True)
        self._update.clicked.connect(self._start_download)
        buttons.addWidget(self._cancel)
        buttons.addStretch()
        buttons.addWidget(self._update)
        layout.addLayout(buttons)

    def _start_download(self) -> None:
        self._update.setEnabled(False)
        self._cancel.setEnabled(False)
        self._bar.setValue(0)
        self._bar.show()
        self._set_status("Downloading the update…", theme.TEXT_MUTED)
        info = self._info
        self._worker = Worker(lambda progress=None: update_service.download_update(info, progress))
        self._worker.progress.connect(self._on_progress)
        self._worker.succeeded.connect(self._on_downloaded)
        self._worker.error.connect(self._on_failed)
        self._worker.start()

    @Slot(int, str)
    def _on_progress(self, percent: int, text: str) -> None:
        self._bar.setValue(percent)
        self._set_status(f"Downloading the update…  {text}", theme.TEXT_MUTED)

    @Slot(object)
    def _on_downloaded(self, path) -> None:
        self._bar.setValue(100)
        self._set_status("Installing… the tool will restart by itself.", theme.SUCCESS)
        try:
            update_service.launch_installer(path)
        except OSError as e:
            self._on_failed(f"Could not start the installer: {e}")
            return
        LoggerService.instance().info(f"Update: installing {self._info.version} from {path}")
        self._installer = path
        QTimer.singleShot(400, self.accept)

    @Slot(str)
    def _on_failed(self, message: str) -> None:
        LoggerService.instance().warning(f"Update failed: {message}")
        self._bar.hide()
        self._set_status(message, theme.ERROR)
        self._update.setText("Try Again")
        self._update.setEnabled(True)
        self._cancel.setEnabled(True)

    def _set_status(self, text: str, color: str) -> None:
        self._status.setStyleSheet(f"color:{color};")
        self._status.setText(text)

    @property
    def installing(self) -> bool:
        return self._installer is not None

    def reject(self) -> None:
        if self._worker is not None and self._worker.isRunning():
            return                    # can't cancel mid-download
        super().reject()

    def closeEvent(self, event) -> None:  # noqa: N802
        if self._worker is not None and self._worker.isRunning():
            event.ignore()
            return
        super().closeEvent(event)


class UpdateCheck(QObject):
    """Checks for a newer version in the background after the main window
    opens. Silent when up to date or offline; otherwise shows the
    UpdateAvailableDialog, and the app quits either to install the update or
    because the user declined it."""

    def __init__(self, window: QWidget) -> None:
        super().__init__(window)
        self._window = window
        self._worker = Worker(lambda progress=None: update_service.check_for_update(__version__))
        self._worker.succeeded.connect(self._on_checked)
        self._worker.error.connect(self._on_error)
        self._worker.start()

    @Slot(str)
    def _on_error(self, message: str) -> None:
        # Offline, GitHub down... never block the user for that.
        LoggerService.instance().warning(f"Update check skipped: {message}")

    @Slot(object)
    def _on_checked(self, info) -> None:
        if info is None:
            LoggerService.instance().info(f"Update check: {__version__} is the latest")
            return
        LoggerService.instance().info(f"Update check: version {info.version} available")
        self._prompt(info)

    def _prompt(self, info) -> None:
        # Don't interrupt an install / save that started in the meantime.
        if Worker.any_running():
            QTimer.singleShot(500, lambda: self._prompt(info))
            return
        dialog = UpdateAvailableDialog(info, self._window)
        dialog.exec()
        if not dialog.installing:
            QMessageBox.information(
                self._window, "Update required",
                f"MSTS Activity Manager needs to be updated to version {info.version} "
                "to continue.\n\nThe tool will now close. Open it again to update.")
        QApplication.quit()
