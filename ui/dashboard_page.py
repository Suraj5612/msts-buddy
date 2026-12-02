from __future__ import annotations
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView, QFrame, QHBoxLayout, QHeaderView, QLabel, QLineEdit,
    QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)
from ui import theme
from ui.widgets import InfoBar, SectionTitle, StatCard

# (page_id, icon, title, description, accent colour)
QUICK_ACTIONS = [
    ("install",     "⬇",  "Install Activity", "Add from zip, rar or 7z",   theme.ACCENT_HOVER),
    ("check",       "✓",  "Check Activity",   "Find what's missing",       theme.SUCCESS),
    ("new_consist", "➕", "New Consist",      "Build a train consist",     theme.PURPLE),
    ("package",     "📦", "Package Activity", "Bundle it for sharing",     theme.WARNING),
]

ROUTE_COLUMNS = ["Route", "Activities", "Services", "Paths", "Traffic"]


class ActionCard(QPushButton):
    """Large clickable shortcut: icon, title and a one-line description.
    A QPushButton (not a QFrame) so it stays keyboard-focusable."""

    def __init__(self, icon: str, title: str, description: str, accent: str) -> None:
        super().__init__()
        self.setObjectName("actionCard")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMinimumHeight(68)
        self.setAccessibleName(title)
        self.setToolTip(description)
        self.setStyleSheet(f"""
            QPushButton#actionCard {{
                background-color: {theme.SURFACE};
                border: 1px solid {theme.BORDER};
                border-radius: 10px;
                padding: 0;
            }}
            QPushButton#actionCard:hover, QPushButton#actionCard:focus {{
                background-color: {theme.SURFACE2};
                border-color: {accent};
            }}
            QPushButton#actionCard:pressed {{ background-color: {theme.BORDER}; }}
            QLabel {{ background: transparent; border: none; }}
        """)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(16, 10, 16, 10)
        lay.setSpacing(12)

        icon_lbl = QLabel(icon)
        icon_lbl.setStyleSheet(f"font-size: 20px; color: {accent};")
        icon_lbl.setFixedWidth(28)
        icon_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)

        text = QVBoxLayout()
        text.setSpacing(2)
        title_lbl = QLabel(title)
        title_lbl.setStyleSheet(f"font-size: 14px; font-weight: 600; color: {theme.TEXT};")
        desc_lbl = QLabel(description)
        desc_lbl.setStyleSheet(f"font-size: 11px; color: {theme.TEXT_MUTED};")
        text.addStretch()
        text.addWidget(title_lbl)
        text.addWidget(desc_lbl)
        text.addStretch()

        lay.addWidget(icon_lbl)
        lay.addLayout(text, 1)
        # Clicks anywhere on the card must reach the button itself.
        for child in (icon_lbl, title_lbl, desc_lbl):
            child.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)


class DashboardPage(QWidget):
    refresh_requested = Signal()
    navigate_requested = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._not_configured_bar: InfoBar | None = None
        self._build_ui()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(32, 24, 32, 24)
        root.setSpacing(16)

        # Header row with title + refresh button
        header_row = QHBoxLayout()
        header_row.addWidget(SectionTitle("Dashboard", "Overview of your MSTS installation"), 1)
        self._refresh_btn = QPushButton("⟳  Refresh")
        self._refresh_btn.setObjectName("primary")
        self._refresh_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._refresh_btn.setToolTip("Reload routes, activities, and counts from disk")
        self._refresh_btn.clicked.connect(self.refresh_requested)
        header_row.addWidget(self._refresh_btn, 0, Qt.AlignmentFlag.AlignVCenter)
        root.addLayout(header_row)

        # Stat cards
        stats = QHBoxLayout()
        stats.setSpacing(14)
        self._stat_routes = StatCard("Routes", "—", "⇄", theme.ACCENT_HOVER)
        self._stat_activities = StatCard("Activities", "—", "▶", theme.SUCCESS)
        self._stat_consists = StatCard("Consists", "—", "☰", theme.PURPLE)
        self._stat_backups = StatCard("Backups", "—", "⟳", theme.WARNING)
        for card in (self._stat_routes, self._stat_activities,
                     self._stat_consists, self._stat_backups):
            stats.addWidget(card, 1)
        root.addLayout(stats)

        # Quick actions
        root.addWidget(self._section_label("QUICK ACTIONS"))
        actions = QHBoxLayout()
        actions.setSpacing(14)
        for page_id, icon, title, description, accent in QUICK_ACTIONS:
            card = ActionCard(icon, title, description, accent)
            card.clicked.connect(lambda checked=False, pid=page_id: self.navigate_requested.emit(pid))
            actions.addWidget(card, 1)
        root.addLayout(actions)

        # Routes panel — takes all remaining vertical space
        root.addWidget(self._build_routes_panel(), 1)

    def _section_label(self, text: str) -> QLabel:
        lbl = QLabel(text)
        lbl.setObjectName("section")
        return lbl

    def _build_routes_panel(self) -> QFrame:
        panel = QFrame()
        panel.setObjectName("routesPanel")
        panel.setStyleSheet(f"""
            QFrame#routesPanel {{
                background-color: {theme.SURFACE};
                border: 1px solid {theme.BORDER};
                border-radius: 10px;
            }}
            QLabel {{ background: transparent; }}
            QLineEdit {{ background-color: {theme.BG}; }}
            QTableWidget {{ border: none; border-radius: 0; }}
            QTableWidget::item {{
                border-bottom: 1px solid {theme.SURFACE2};
                padding: 0 12px;
            }}
            QTableWidget::item:selected {{ background-color: {theme.SELECTION}; color: {theme.TEXT}; }}
            QHeaderView {{ background-color: {theme.SURFACE}; }}
            QHeaderView::section {{
                background-color: {theme.SURFACE};
                border-top: 1px solid {theme.BORDER};
                padding: 8px 12px;
            }}
        """)

        lay = QVBoxLayout(panel)
        lay.setContentsMargins(1, 1, 1, 8)
        lay.setSpacing(0)

        top = QHBoxLayout()
        top.setContentsMargins(16, 12, 12, 12)
        top.setSpacing(10)
        title = QLabel("Routes")
        title.setStyleSheet("font-size: 15px; font-weight: 600;")
        self._route_count = QLabel()
        self._route_count.setStyleSheet(f"color: {theme.TEXT_MUTED}; font-size: 12px;")
        self._search = QLineEdit()
        self._search.setPlaceholderText("Search routes…")
        self._search.setClearButtonEnabled(True)
        self._search.setFixedWidth(260)
        self._search.textChanged.connect(self._apply_filter)
        top.addWidget(title)
        top.addWidget(self._route_count)
        top.addStretch()
        top.addWidget(self._search)
        lay.addLayout(top)

        table = QTableWidget(0, len(ROUTE_COLUMNS))
        table.setHorizontalHeaderLabels(ROUTE_COLUMNS)
        table.verticalHeader().setVisible(False)
        table.verticalHeader().setDefaultSectionSize(36)
        table.setShowGrid(False)
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        table.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)

        header = table.horizontalHeader()
        header.setHighlightSections(False)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        table.horizontalHeaderItem(0).setTextAlignment(
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        for col in range(1, len(ROUTE_COLUMNS)):
            header.setSectionResizeMode(col, QHeaderView.ResizeMode.Fixed)
            table.setColumnWidth(col, 120)
        table.setSortingEnabled(True)
        table.sortByColumn(0, Qt.SortOrder.AscendingOrder)
        header.sortIndicatorChanged.connect(lambda *_: self._apply_filter())
        self._route_table = table
        lay.addWidget(table, 1)

        self._empty_label = QLabel()
        self._empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._empty_label.setStyleSheet(f"color: {theme.TEXT_MUTED}; font-size: 13px;")
        self._empty_label.hide()
        lay.addWidget(self._empty_label, 1)

        return panel

    def _populate_routes(self, routes: list) -> None:
        table = self._route_table
        # Sorting must be off while filling, or rows move between setItem calls.
        table.setSortingEnabled(False)
        table.setRowCount(len(routes))
        for row, route in enumerate(routes):
            name = QTableWidgetItem(route.name)
            name.setToolTip(str(route.path))
            table.setItem(row, 0, name)
            counts = (route.activity_count, route.service_count,
                      route.path_count, route.traffic_count)
            for col, count in enumerate(counts, start=1):
                item = QTableWidgetItem()
                # An int (not a string) so the column sorts numerically.
                item.setData(Qt.ItemDataRole.DisplayRole, count)
                item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                table.setItem(row, col, item)
        table.setSortingEnabled(True)
        self._apply_filter()

    def _apply_filter(self, *_) -> None:
        table = self._route_table
        needle = self._search.text().strip().casefold()
        total = table.rowCount()
        shown = 0
        for row in range(total):
            item = table.item(row, 0)
            match = item is not None and needle in item.text().casefold()
            table.setRowHidden(row, not match)
            shown += match

        if needle:
            self._route_count.setText(f"{shown} of {total}")
        else:
            self._route_count.setText(f"{total} installed" if total else "")

        if shown:
            self._empty_label.hide()
            table.show()
        else:
            self._empty_label.setText(
                "No routes match your search." if total else "No routes found."
            )
            table.hide()
            self._empty_label.show()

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
            layout.insertWidget(1, bar)
            self._not_configured_bar = bar
            self._stat_routes.set_value("—")
            self._stat_activities.set_value("—")
            self._stat_consists.set_value("—")
            self._stat_backups.set_value("—")
            self._populate_routes([])
            return

        routes = file_service.get_routes() if file_service else []
        total_acts = sum(r.activity_count for r in routes)
        total_consists = len(file_service.list_consist_files()) if file_service else 0
        total_backups = len(backup_service.list_backups()) if backup_service else 0

        self._stat_routes.set_value(f"{len(routes):,}")
        self._stat_activities.set_value(f"{total_acts:,}")
        self._stat_consists.set_value(f"{total_consists:,}")
        self._stat_backups.set_value(f"{total_backups:,}")

        self._populate_routes(routes)
