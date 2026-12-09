import multiprocessing
import sys
from pathlib import Path

# Make project root importable regardless of working directory
sys.path.insert(0, str(Path(__file__).parent))

from PySide6.QtWidgets import QApplication, QDialog
from PySide6.QtGui import QIcon
from PySide6.QtCore import Qt

from version import __version__

from ui.main_window import MainWindow
from ui.splash_screen import SplashScreen
from ui.license_dialog import LicenseDialog, RevocationCheck
from ui.theme import STYLESHEET
from services.license_service import LicenseService
from services.changelog_service import pending_whats_new
from services.update_service import updates_enabled
from ui.update_dialogs import UpdateCheck, WhatsNewDialog


def main() -> None:
    app = QApplication(sys.argv)
    app.setApplicationName("MSTS Activity Manager")
    app.setApplicationVersion(__version__)
    app.setOrganizationName("Suraj Kumar Jena")
    app.setStyle("Fusion")
    app.setStyleSheet(STYLESHEET)

    from services.settings_service import SettingsService

    # Show the splash first, then do the real startup work behind it so the
    # progress bar reflects actual steps.
    splash = SplashScreen(version=app.applicationVersion())
    splash.start()

    splash.set_progress(15, "Loading settings…")
    configured = SettingsService.instance().is_configured()

    splash.set_progress(35, "Building workspace…")
    window = MainWindow()

    # Paid tool — a license key activated for this PC is required (see
    # services/license_service.py). A stored activation is verified
    # locally, so the app opens without internet; only a PC with no valid
    # activation is asked for email and key.
    splash.set_progress(85, "Checking license…")
    activation = LicenseService.instance().load_activation()

    def _show_main_window() -> None:
        if activation is None and LicenseDialog().exec() != QDialog.DialogCode.Accepted:
            sys.exit(0)

        window.showMaximized()
        if activation is not None:
            # Catches revoked keys when internet is available.
            RevocationCheck(window, activation)
        # Navigate to settings on first run
        if not configured:
            window._navigate("settings")  # noqa: SLF001
        else:
            # MSTS under Program Files needs admin rights to write to.
            window.check_write_access()

        # First launch after an update: what was added and fixed.
        releases = pending_whats_new(__version__, SettingsService.instance())
        if releases:
            WhatsNewDialog(releases, window).exec()
        # Then look for a newer version (installed app only; silent offline).
        if updates_enabled():
            UpdateCheck(window)

    splash.finished.connect(_show_main_window)
    splash.finish()

    sys.exit(app.exec())


if __name__ == "__main__":
    multiprocessing.freeze_support()   # worker processes of the preview-cache build
    main()
