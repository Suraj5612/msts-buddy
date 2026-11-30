import multiprocessing
import sys
from pathlib import Path

# Make project root importable regardless of working directory
sys.path.insert(0, str(Path(__file__).parent))

from PySide6.QtWidgets import QApplication, QDialog
from PySide6.QtGui import QIcon
from PySide6.QtCore import Qt

from ui.main_window import MainWindow
from ui.splash_screen import SplashScreen
from ui.license_dialog import LicenseDialog
from ui.theme import STYLESHEET


def main() -> None:
    app = QApplication(sys.argv)
    app.setApplicationName("MSTS Activity Manager")
    app.setApplicationVersion("1.0")
    app.setOrganizationName("Suraj Kumar Jena")
    app.setStyle("Fusion")
    app.setStyleSheet(STYLESHEET)

    window = MainWindow()

    def _show_main_window() -> None:
        from services.settings_service import SettingsService

        # Paid tool — a valid, location-bound license key is required on
        # every launch. A saved key is re-checked against the license
        # server (see ui/license_dialog.py, services/license_service.py);
        # an explicit rejection (revoked, or now used from a different
        # location) clears it and re-prompts, so a settings.json copied to
        # another machine doesn't silently grant access.
        saved_key = SettingsService.instance().get_license_key()
        if LicenseDialog(saved_key=saved_key).exec() != QDialog.DialogCode.Accepted:
            sys.exit(0)

        window.showMaximized()
        # Navigate to settings on first run
        if not SettingsService.instance().is_configured():
            window._navigate("settings")  # noqa: SLF001

    splash = SplashScreen()
    splash.finished.connect(_show_main_window)
    splash.start()

    sys.exit(app.exec())


if __name__ == "__main__":
    multiprocessing.freeze_support()   # worker processes of the preview-cache build
    main()
