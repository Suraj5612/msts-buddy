from __future__ import annotations
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QGridLayout, QHBoxLayout, QLabel, QListWidget,
    QListWidgetItem, QPushButton, QVBoxLayout, QWidget,
)
from ui import theme
from ui.widgets import InfoBar, SectionTitle, Separator, StatCard


class DashboardPage(QWidget):
    refresh_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._build_ui()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(32, 28, 32, 28)
        root.setSpacing(20)

        # Header row with title + refresh button
        header_row = QHBoxLayout()
        header_row.addWidget(SectionTitle("Dashboard", "Overview of your MSTS installation"), 1)
        self._refresh_btn = QPushButton("Refresh")
        self._refresh_btn.setFixedWidth(90)
        self._refresh_btn.setToolTip("Reload routes, activities, and counts from disk")
        self._refresh_btn.clicked.connect(self.refresh_requested)
        header_row.addWidget(self._refresh_btn, 0, Qt.AlignmentFlag.AlignBottom)
        root.addLayout(header_row)

        root.addWidget(Separator())

        # Stats grid
        grid = QGridLayout()
        grid.setSpacing(16)
        self._stat_routes = StatCard("Routes")
        self._stat_activities = StatCard("Activities")
        self._stat_consists = StatCard("Consists")
        self._stat_backups = StatCard("Backups")
        grid.addWidget(self._stat_routes, 0, 0)
        grid.addWidget(self._stat_activities, 0, 1)
        grid.addWidget(self._stat_consists, 0, 2)
        grid.addWidget(self._stat_backups, 0, 3)
        root.addLayout(grid)

        # Route list
        sec = QLabel("ROUTES")
        sec.setObjectName("section")
        root.addWidget(sec)

        self._route_list = QListWidget()
        self._route_list.setMaximumHeight(220)
        self._route_list.setAlternatingRowColors(True)
        root.addWidget(self._route_list)

        root.addStretch()

        # Footer
        footer = QLabel("© 2026 Suraj Kumar Jena  ·  MSTS Activity Manager v1.0")
        footer.setAlignment(Qt.AlignmentFlag.AlignCenter)
        footer.setStyleSheet(f"color: {theme.TEXT_MUTED}; font-size: 11px;")
        root.addWidget(footer)

        self._not_configured_bar: InfoBar | None = None

    def refresh(self, file_service=None, backup_service=None, configured: bool = True) -> None:
        if self._not_configured_bar:
            self._not_configured_bar.setParent(None)  # type: ignore
            self._not_configured_bar = None

        if not configured:
            bar = InfoBar(
                "MSTS root not configured. Go to Settings to set your installation path.",
                "warning",
            )
            layout = self.layout()
            layout.insertWidget(2, bar)
            self._not_configured_bar = bar
            self._stat_routes.set_value("—")
            self._stat_activities.set_value("—")
            self._stat_consists.set_value("—")
            self._stat_backups.set_value("—")
            self._route_list.clear()
            return

        routes = file_service.get_routes() if file_service else []
        total_acts = sum(r.activity_count for r in routes)
        total_consists = len(file_service.list_consist_files()) if file_service else 0
        total_backups = len(backup_service.list_backups()) if backup_service else 0

        self._stat_routes.set_value(str(len(routes)))
        self._stat_activities.set_value(str(total_acts))
        self._stat_consists.set_value(str(total_consists))
        self._stat_backups.set_value(str(total_backups))

        self._route_list.clear()
        for r in routes:
            item = QListWidgetItem(
                f"  {r.name}   —   {r.activity_count} activities, "
                f"{r.service_count} services, {r.path_count} paths"
            )
            self._route_list.addItem(item)
