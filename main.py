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
        # Paid tool — require a valid, location-bound license key every launch.
        if LicenseDialog().exec() != QDialog.DialogCode.Accepted:
            sys.exit(0)

        window.show()
        # Navigate to settings on first run
        from services.settings_service import SettingsService
        if not SettingsService.instance().is_configured():
            window._navigate("settings")  # noqa: SLF001

    splash = SplashScreen()
    splash.finished.connect(_show_main_window)
    splash.start()

    sys.exit(app.exec())


if __name__ == "__main__":
    main()
