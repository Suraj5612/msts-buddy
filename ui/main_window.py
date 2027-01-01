from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QApplication, QHBoxLayout, QLabel, QMainWindow, QMessageBox, QStackedWidget,
    QStatusBar, QWidget,
)

from services.settings_service import SettingsService
from services.logger_service import LoggerService
from services.file_service import FileService
from services.backup_service import BackupService
from services.etrain_service import ETrainService
from services.app_paths import app_root
from services.elevation import is_admin, msts_folder_writable, relaunch_as_admin
from version import __version__
from core.activity_installer import ActivityInstaller
from core.activity_checker import ActivityChecker
from core.activity_packager import ActivityPackager
from core.consist_replacer import ConsistReplacer
from core.activity_deleter import ActivityDeleter
from core.stock_fixer import StockFixer
from core.auto_fixer import AutoFixer
from core.tboard_replacer import TBoardReplacer
from core.support_desk import SupportDesk
from services.license_service import LicenseService
from core.consist_editor import ConsistEditor
from core.shape_previewer import ShapePreviewer
from core.preview_cache_builder import PreviewCacheBuilder

from ui.sidebar import Sidebar
from ui.dashboard_page import DashboardPage
from ui.install_page import InstallPage
from ui.check_page import CheckPage, MissingDependenciesPage
from ui.consist_editor_page import ConsistEditorPage
from ui.new_consist_page import NewConsistPage
from ui.package_page import PackagePage
from ui.delete_page import DeletePage
from ui.backup_page import BackupPage
from ui.support_page import SupportPage
from ui.settings_page import SettingsPage
from ui import theme


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self._settings = SettingsService.instance()
        self._logger = LoggerService.instance()
        self._fs: FileService | None = None
        self._backup_svc: BackupService | None = None

        self.setWindowTitle(f"MSTS Activity Manager v{__version__}")
        self.setMinimumSize(1100, 720)
        self.resize(1280, 800)

        self._build_ui()
        self._wire_services()
        self._refresh_all()

        # Listen for new log entries — warnings and errors show in the status bar
        self._logger.signals.new_entry.connect(self._on_log_entry)

    def _build_ui(self) -> None:
        central = QWidget()
        self.setCentralWidget(central)
        root = QHBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # Sidebar
        self._sidebar = Sidebar()
        self._sidebar.page_requested.connect(self._navigate)
        root.addWidget(self._sidebar)

        # Pages
        self._stack = QStackedWidget()
        root.addWidget(self._stack, 1)

        self._pages: dict[str, QWidget] = {}
        for page_id, PageClass in [
            ("dashboard", DashboardPage),
            ("install", InstallPage),
            ("check", CheckPage),
            ("missing", MissingDependenciesPage),
            ("consist_editor", ConsistEditorPage),
            ("all_consists", lambda: ConsistEditorPage(all_consists=True)),
            ("new_consist", NewConsistPage),
            ("package", PackagePage),
            ("delete", DeletePage),
            ("backup", BackupPage),
            ("support", SupportPage),
            ("settings", SettingsPage),
        ]:
            page = PageClass()
            self._stack.addWidget(page)
            self._pages[page_id] = page

        # Status bar
        sb = QStatusBar()
        self.setStatusBar(sb)
        self._status_lbl = QLabel("Ready")
        sb.addWidget(self._status_lbl)
        sb.addPermanentWidget(QLabel(f"MSTS Activity Manager v{__version__}  |  © 2026 Suraj Kumar Jena"))

    def _wire_services(self) -> None:
        self._rebuild_services()

        # Connect dashboard refresh button
        dashboard: DashboardPage = self._pages["dashboard"]  # type: ignore
        dashboard.refresh_requested.connect(self._refresh_all)
        dashboard.navigate_requested.connect(self._navigate)

        # Connect settings signals
        settings_page: SettingsPage = self._pages["settings"]  # type: ignore
        settings_page.set_settings_service(self._settings)
        settings_page.settings_saved.connect(self._on_settings_saved)
        settings_page.status_message.connect(self._show_status)

        # Support tickets need only the activation, not a configured MSTS folder
        support_page: SupportPage = self._pages["support"]  # type: ignore
        support_page.set_support_desk(SupportDesk(LicenseService.instance()))

        # Wire status signals for all pages that have them
        for pid, page in self._pages.items():
            if hasattr(page, "status_message"):
                page.status_message.connect(self._show_status)

        # Check Activity → Missing Dependencies page navigation
        check_page: CheckPage = self._pages["check"]  # type: ignore
        missing_page: MissingDependenciesPage = self._pages["missing"]  # type: ignore
        check_page.show_missing_requested.connect(self._on_show_missing)
        missing_page.back_requested.connect(lambda: self._navigate("check"))

        # Check Activity → Edit Consists page navigation
        consist_editor_page: ConsistEditorPage = self._pages["consist_editor"]  # type: ignore
        check_page.edit_consists_requested.connect(self._on_edit_consists)
        consist_editor_page.back_requested.connect(lambda: self._navigate("check"))

        # New Consist page navigation
        new_consist_page: NewConsistPage = self._pages["new_consist"]  # type: ignore
        new_consist_page.back_requested.connect(lambda: self._navigate("dashboard"))

        # Refresh on one consist page: the other two re-read when next shown
        consist_pages = [consist_editor_page, self._pages["all_consists"], new_consist_page]
        for page in consist_pages:
            for other in consist_pages:
                if other is not page:
                    page.stock_refreshed.connect(other.mark_stale)

    def _rebuild_services(self) -> None:
        if self._settings.is_configured():
            root = self._settings.get_msts_root()
            self._fs = FileService(root)
            backups_dir = app_root() / "backups"
            self._backup_svc = BackupService(backups_dir)
            self._wire_core()
        else:
            self._fs = None
            self._backup_svc = None

    def _wire_core(self) -> None:
        if not self._fs or not self._backup_svc:
            return

        install_page: InstallPage = self._pages["install"]  # type: ignore
        installer = ActivityInstaller(self._fs, self._backup_svc, self._logger)
        install_page.set_installer(installer)
        install_page.set_file_service(self._fs)

        check_page: CheckPage = self._pages["check"]  # type: ignore
        checker = ActivityChecker(self._fs, self._logger)
        stock_fixer = StockFixer(self._fs, self._backup_svc, self._logger)
        check_page.set_checker(checker)
        check_page.set_file_service(self._fs)

        replacer = ConsistReplacer(self._fs, self._backup_svc, self._logger)

        missing_page: MissingDependenciesPage = self._pages["missing"]  # type: ignore
        missing_page.set_file_service(self._fs)
        missing_page.set_stock_fixer(stock_fixer)
        missing_page.set_replacer(replacer)
        missing_page.set_checker(checker)
        missing_page.set_auto_fixer(AutoFixer(self._fs, stock_fixer, self._logger))

        consist_editor_page: ConsistEditorPage = self._pages["consist_editor"]  # type: ignore
        consist_editor = ConsistEditor(self._fs, self._backup_svc, self._logger)
        consist_editor_page.set_file_service(self._fs)
        consist_editor_page.set_consist_editor(consist_editor)
        consist_editor_page.set_stock_fixer(stock_fixer)
        consist_editor_page.set_auto_fixer(AutoFixer(self._fs, stock_fixer, self._logger))
        tboard_replacer = TBoardReplacer(self._fs, self._logger, self._backup_svc, ETrainService(),
                                          AutoFixer(self._fs, stock_fixer, self._logger))
        consist_editor_page.set_tboard_replacer(tboard_replacer)
        shape_previewer = ShapePreviewer(self._fs, self._logger)
        consist_editor_page.set_shape_previewer(shape_previewer)

        all_consists_page: ConsistEditorPage = self._pages["all_consists"]  # type: ignore
        all_consists_page.set_file_service(self._fs)
        all_consists_page.set_stock_fixer(stock_fixer)
        all_consists_page.set_auto_fixer(AutoFixer(self._fs, stock_fixer, self._logger))
        all_consists_page.set_tboard_replacer(tboard_replacer)
        all_consists_page.set_shape_previewer(shape_previewer)
        all_consists_page.set_consist_editor(consist_editor)   # last: may start loading

        new_consist_page: NewConsistPage = self._pages["new_consist"]  # type: ignore
        new_consist_page.set_file_service(self._fs)
        new_consist_page.set_consist_editor(consist_editor)
        new_consist_page.set_shape_previewer(shape_previewer)
        missing_page.set_shape_previewer(shape_previewer)
        settings_page: SettingsPage = self._pages["settings"]  # type: ignore
        settings_page.set_cache_builder(PreviewCacheBuilder(self._fs, self._logger), shape_previewer.disk_cache,
                                        shape_previewer.mesh_cache)

        package_page: PackagePage = self._pages["package"]  # type: ignore
        packager = ActivityPackager(self._fs, self._logger)
        package_page.set_packager(packager)
        package_page.set_file_service(self._fs)

        delete_page: DeletePage = self._pages["delete"]  # type: ignore
        deleter = ActivityDeleter(self._fs, self._backup_svc, self._logger)
        delete_page.set_deleter(deleter)
        delete_page.set_file_service(self._fs)

        backup_page: BackupPage = self._pages["backup"]  # type: ignore
        backup_page.set_backup_service(self._backup_svc)

    def _refresh_all(self) -> None:
        configured = self._settings.is_configured()
        dashboard: DashboardPage = self._pages["dashboard"]  # type: ignore
        dashboard.refresh(self._fs, self._backup_svc, configured)
        backup_page: BackupPage = self._pages["backup"]  # type: ignore
        backup_page.refresh()
        # Re-populate route list in install page
        install_page: InstallPage = self._pages["install"]  # type: ignore
        install_page.set_file_service(self._fs)

    def _navigate(self, page_id: str) -> None:
        page = self._pages.get(page_id)
        if page:
            self._stack.setCurrentWidget(page)
        self._sidebar.set_active(page_id)

    def _on_show_missing(self, report, act_path) -> None:
        missing_page: MissingDependenciesPage = self._pages["missing"]  # type: ignore
        missing_page.show_report(report, act_path)
        self._navigate("missing")

    def _on_edit_consists(self, report, act_path) -> None:
        consist_editor_page: ConsistEditorPage = self._pages["consist_editor"]  # type: ignore
        consist_editor_page.show_report(report, act_path)
        self._navigate("consist_editor")

    def _on_settings_saved(self) -> None:
        self._rebuild_services()
        self._refresh_all()
        self.check_write_access()

    def check_write_access(self) -> None:
        """MSTS under C:\\Program Files (x86) can only be written by a program
        running as administrator: saving consists, installing activities and
        fixing stock would all fail with "Permission denied". Offer to restart
        elevated before the user runs into that."""
        if not self._settings.is_configured() or is_admin():
            return
        root = self._settings.get_msts_root()
        if msts_folder_writable(root):
            return
        self._logger.warning(f"No write access to the MSTS folder: {root}")
        answer = QMessageBox.warning(
            self,
            "Administrator rights needed",
            "Windows does not allow this app to change files in your MSTS folder:\n\n"
            f"{root}\n\n"
            "This happens when MSTS is installed under C:\\Program Files (x86). "
            "Saving or creating consists, installing activities and fixing stock "
            "will fail with \"Permission denied\" until the app runs as administrator.\n\n"
            "Restart the app as administrator now?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.Yes,
        )
        if answer != QMessageBox.StandardButton.Yes:
            self._show_status("MSTS folder is read-only: run the app as administrator to save changes.")
            return
        if relaunch_as_admin():
            QApplication.quit()
        else:
            self._show_status("Could not restart as administrator. Right-click the app and choose "
                              "\"Run as administrator\".")

    def _show_status(self, message: str) -> None:
        self._status_lbl.setText(message)

    def _on_log_entry(self, level: str, message: str) -> None:
        if level in ("WARNING", "ERROR"):
            self._show_status(f"[{level}] {message}")
