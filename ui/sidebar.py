from __future__ import annotations
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QButtonGroup, QFrame, QLabel,
    QPushButton, QSizePolicy, QVBoxLayout, QWidget,
)
from ui import theme
from version import __version__

NAV_ITEMS = [
    ("dashboard",    "⊞",  "Dashboard"),
    ("install",      "⬇",  "Install Activity"),
    ("check",        "✓",  "Check Activity"),
    ("new_consist",  "➕", "New Consist"),
    ("all_consists", "☰",  "All Consists"),
    ("package",      "📦", "Package Activity"),
    ("delete",       "✕",  "Delete Items"),
    ("backup",       "⟳",  "Backup Manager"),
    ("support",      "❓", "Support"),
    ("settings",     "⚙",  "Settings"),
]


class NavButton(QPushButton):
    def __init__(self, page_id: str, icon_text: str, label: str) -> None:
        super().__init__()
        self.page_id = page_id
        self.setText(f"  {icon_text}   {label}")
        self.setCheckable(True)
        self.setFixedHeight(44)
        self.setFlat(True)
        self._apply_style(False)
        # `toggled` also fires when the exclusive button group unchecks the
        # previous button — that happens in C++ and bypasses any Python
        # setChecked override, which left old items highlighted.
        self.toggled.connect(self._apply_style)

    def _apply_style(self, active: bool) -> None:
        if active:
            self.setStyleSheet(f"""
                QPushButton {{
                    background-color: #22{theme.SIDEBAR_ACTIVE.lstrip('#')};
                    color: {theme.ACCENT_HOVER};
                    border: none;
                    border-left: 3px solid {theme.ACCENT_HOVER};
                    border-radius: 0;
                    text-align: left;
                    padding-left: 16px;
                    font-size: 13px;
                    font-weight: 600;
                }}
            """)
        else:
            self.setStyleSheet(f"""
                QPushButton {{
                    background-color: transparent;
                    color: {theme.SIDEBAR_TEXT};
                    border: none;
                    border-left: 3px solid transparent;
                    border-radius: 0;
                    text-align: left;
                    padding-left: 16px;
                    font-size: 13px;
                }}
                QPushButton:hover {{
                    background-color: {theme.SIDEBAR_HOVER};
                    color: {theme.TEXT};
                }}
            """)


class Sidebar(QFrame):
    page_requested = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("sidebar")
        self.setFixedWidth(230)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        # App header
        header = QWidget()
        header.setFixedHeight(70)
        header.setObjectName("sidebarHeader")
        # A plain QWidget ignores stylesheet backgrounds/borders without this.
        header.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        header.setStyleSheet(
            f"QWidget#sidebarHeader {{ border-bottom: 1px solid {theme.BORDER}; }}"
            f"QWidget {{ background-color: {theme.SIDEBAR_BG}; }}"
        )
        h_lay = QVBoxLayout(header)
        h_lay.setContentsMargins(20, 0, 20, 0)
        title_lbl = QLabel("MSTS Manager")
        title_lbl.setStyleSheet(f"font-size: 15px; font-weight: 700; color: {theme.TEXT}; border: none;")
        version_lbl = QLabel(f"v{__version__}")
        version_lbl.setStyleSheet(f"font-size: 11px; color: {theme.TEXT_MUTED}; border: none;")
        h_lay.addWidget(title_lbl)
        h_lay.addWidget(version_lbl)
        layout.addWidget(header)

        # Spacer
        layout.addSpacing(8)

        # Nav label
        nav_label = QLabel("NAVIGATION")
        nav_label.setObjectName("section")
        nav_label.setStyleSheet(f"color: {theme.TEXT_MUTED}; font-size: 10px; font-weight: 700; "
                                 f"letter-spacing: 1px; padding: 4px 20px; border: none;")
        layout.addWidget(nav_label)
        layout.addSpacing(4)

        # Nav buttons
        self._group = QButtonGroup(self)
        self._group.setExclusive(True)
        self._buttons: dict[str, NavButton] = {}

        for page_id, icon, label in NAV_ITEMS:
            btn = NavButton(page_id, icon, label)
            self._group.addButton(btn)
            self._buttons[page_id] = btn
            btn.clicked.connect(lambda checked, pid=page_id: self._on_nav(pid))
            layout.addWidget(btn)

        layout.addStretch()

        # Footer
        footer = QLabel("© 2026 Suraj Kumar Jena")
        footer.setAlignment(Qt.AlignmentFlag.AlignCenter)
        footer.setStyleSheet(f"color: {theme.TEXT_MUTED}; font-size: 10px; padding: 12px; border: none;")
        layout.addWidget(footer)

        # Select first page by default
        self._buttons["dashboard"].setChecked(True)

    def _on_nav(self, page_id: str) -> None:
        self.page_requested.emit(page_id)

    def set_active(self, page_id: str) -> None:
        if page_id in self._buttons:
            self._buttons[page_id].setChecked(True)
