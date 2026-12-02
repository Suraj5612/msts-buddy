"""Dark theme stylesheet and color palette."""

BG = "#0d1117"
SURFACE = "#161b22"
SURFACE2 = "#21262d"
BORDER = "#30363d"
TEXT = "#e6edf3"
TEXT_MUTED = "#8b949e"
ACCENT = "#1f6feb"
ACCENT_HOVER = "#388bfd"
SUCCESS = "#3fb950"
WARNING = "#d29922"
ERROR = "#f85149"
PURPLE = "#a371f7"
SELECTION = "#1c3a5e"
SIDEBAR_BG = "#010409"
SIDEBAR_TEXT = "#cdd9e5"
SIDEBAR_ACTIVE = "#1f6feb"
SIDEBAR_HOVER = "#1c2128"


STYLESHEET = f"""
/* ── Global ───────────────────────────────────────────────── */
QMainWindow, QDialog, QWidget {{
    background-color: {BG};
    color: {TEXT};
    font-family: "Segoe UI", "Arial", sans-serif;
    font-size: 13px;
}}

QFrame#sidebar {{
    background-color: {SIDEBAR_BG};
    border-right: 1px solid {BORDER};
}}

/* ── Scroll bars ──────────────────────────────────────────── */
QScrollBar:vertical {{
    background: {SURFACE};
    width: 8px;
    margin: 0;
    border-radius: 4px;
}}
QScrollBar::handle:vertical {{
    background: {BORDER};
    border-radius: 4px;
    min-height: 20px;
}}
QScrollBar::handle:vertical:hover {{ background: {TEXT_MUTED}; }}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
QScrollBar:horizontal {{
    background: {SURFACE};
    height: 8px;
    margin: 0;
    border-radius: 4px;
}}
QScrollBar::handle:horizontal {{
    background: {BORDER};
    border-radius: 4px;
    min-width: 20px;
}}
QScrollBar::handle:horizontal:hover {{ background: {TEXT_MUTED}; }}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{ width: 0; }}

/* ── Buttons ──────────────────────────────────────────────── */
QPushButton {{
    background-color: {SURFACE2};
    color: {TEXT};
    border: 1px solid {BORDER};
    border-radius: 6px;
    padding: 7px 18px;
    font-size: 13px;
}}
QPushButton:hover {{
    background-color: {BORDER};
    border-color: {TEXT_MUTED};
}}
QPushButton:pressed {{
    background-color: {ACCENT};
    border-color: {ACCENT};
}}
QPushButton:disabled {{
    color: {TEXT_MUTED};
    background-color: {SURFACE};
    border-color: {BORDER};
}}
QPushButton#primary {{
    background-color: {ACCENT};
    border-color: {ACCENT};
    color: white;
    font-weight: 600;
}}
QPushButton#primary:hover {{
    background-color: {ACCENT_HOVER};
    border-color: {ACCENT_HOVER};
}}
QPushButton#primary:disabled {{
    background-color: {SURFACE2};
    border-color: {BORDER};
    color: {TEXT_MUTED};
}}
QPushButton#danger {{
    background-color: {ERROR};
    border-color: {ERROR};
    color: white;
    font-weight: 600;
}}
QPushButton#danger:hover {{
    background-color: #ff6b60;
    border-color: #ff6b60;
}}

/* ── Inputs ───────────────────────────────────────────────── */
QLineEdit, QTextEdit, QPlainTextEdit {{
    background-color: {SURFACE};
    color: {TEXT};
    border: 1px solid {BORDER};
    border-radius: 6px;
    padding: 6px 10px;
    selection-background-color: {ACCENT};
}}
QLineEdit:focus, QTextEdit:focus, QPlainTextEdit:focus {{
    border-color: {ACCENT};
}}

/* ── ComboBox ─────────────────────────────────────────────── */
QComboBox {{
    background-color: {SURFACE};
    color: {TEXT};
    border: 1px solid {BORDER};
    border-radius: 6px;
    padding: 6px 10px;
    min-width: 120px;
}}
QComboBox:hover {{ border-color: {TEXT_MUTED}; }}
QComboBox:focus {{ border-color: {ACCENT}; }}
QComboBox QAbstractItemView {{
    background-color: {SURFACE2};
    color: {TEXT};
    border: 1px solid {BORDER};
    selection-background-color: {ACCENT};
    outline: none;
}}

/* ── List / Tree ──────────────────────────────────────────── */
QListWidget, QTreeWidget, QTableWidget {{
    background-color: {SURFACE};
    color: {TEXT};
    border: 1px solid {BORDER};
    border-radius: 6px;
    outline: none;
    alternate-background-color: {SURFACE2};
}}
QListWidget::item, QTreeWidget::item, QTableWidget::item {{
    padding: 4px 8px;
    border: none;
}}
QListWidget::item:selected, QTreeWidget::item:selected, QTableWidget::item:selected {{
    background-color: {ACCENT};
    color: white;
}}
QListWidget::item:hover, QTreeWidget::item:hover {{
    background-color: {SURFACE2};
}}
QHeaderView::section {{
    background-color: {SURFACE2};
    color: {TEXT_MUTED};
    border: none;
    border-bottom: 1px solid {BORDER};
    padding: 6px 10px;
    font-weight: 600;
    font-size: 11px;
    text-transform: uppercase;
    letter-spacing: 0.5px;
}}

/* ── Tab widget ───────────────────────────────────────────── */
QTabWidget::pane {{
    border: 1px solid {BORDER};
    border-radius: 6px;
    background: {SURFACE};
    top: -1px;
}}
QTabBar::tab {{
    background: transparent;
    color: {TEXT_MUTED};
    border: 1px solid transparent;
    border-bottom: none;
    padding: 8px 16px;
    border-top-left-radius: 6px;
    border-top-right-radius: 6px;
}}
QTabBar::tab:selected {{
    background: {SURFACE};
    color: {TEXT};
    border-color: {BORDER};
}}
QTabBar::tab:hover:!selected {{ color: {TEXT}; }}

/* ── Progress bar ─────────────────────────────────────────── */
QProgressBar {{
    background-color: {SURFACE2};
    border: 1px solid {BORDER};
    border-radius: 4px;
    height: 8px;
    text-align: center;
    color: transparent;
}}
QProgressBar::chunk {{
    background-color: {ACCENT};
    border-radius: 4px;
}}

/* ── Status bar ───────────────────────────────────────────── */
QStatusBar {{
    background-color: {SURFACE2};
    color: {TEXT_MUTED};
    border-top: 1px solid {BORDER};
    font-size: 12px;
    padding: 0 8px;
}}
QStatusBar::item {{ border: none; }}
QStatusBar QLabel {{ background: transparent; }}

QFrame#sidebar QLabel {{ background: transparent; }}

/* ── Label ────────────────────────────────────────────────── */
QLabel#title {{
    font-size: 20px;
    font-weight: 700;
    color: {TEXT};
}}
QLabel#subtitle {{
    font-size: 13px;
    color: {TEXT_MUTED};
}}
QLabel#section {{
    font-size: 11px;
    font-weight: 600;
    color: {TEXT_MUTED};
    text-transform: uppercase;
    letter-spacing: 1px;
}}
QLabel#badge_success {{
    background-color: #1a3a1a;
    color: {SUCCESS};
    border: 1px solid {SUCCESS};
    border-radius: 10px;
    padding: 2px 8px;
    font-size: 11px;
    font-weight: 600;
}}
QLabel#badge_warning {{
    background-color: #3a2d00;
    color: {WARNING};
    border: 1px solid {WARNING};
    border-radius: 10px;
    padding: 2px 8px;
    font-size: 11px;
    font-weight: 600;
}}
QLabel#badge_error {{
    background-color: #3a0d0d;
    color: {ERROR};
    border: 1px solid {ERROR};
    border-radius: 10px;
    padding: 2px 8px;
    font-size: 11px;
    font-weight: 600;
}}

/* ── Group box ────────────────────────────────────────────── */
QGroupBox {{
    border: 1px solid {BORDER};
    border-radius: 8px;
    margin-top: 12px;
    padding-top: 8px;
    color: {TEXT_MUTED};
    font-size: 11px;
    font-weight: 600;
    text-transform: uppercase;
    letter-spacing: 0.5px;
}}
QGroupBox::title {{
    subcontrol-origin: margin;
    left: 12px;
    padding: 0 4px;
}}

/* ── Splitter ─────────────────────────────────────────────── */
QSplitter::handle {{ background: {BORDER}; }}
QSplitter::handle:horizontal {{ width: 1px; }}
QSplitter::handle:vertical {{ height: 1px; }}

/* ── Tooltip ──────────────────────────────────────────────── */
QToolTip {{
    background-color: {SURFACE2};
    color: {TEXT};
    border: 1px solid {BORDER};
    border-radius: 4px;
    padding: 4px 8px;
}}

/* ── CheckBox ─────────────────────────────────────────────── */
QCheckBox {{
    spacing: 8px;
    color: {TEXT};
}}
QCheckBox::indicator {{
    width: 16px;
    height: 16px;
    border: 1px solid {BORDER};
    border-radius: 3px;
    background: {SURFACE};
}}
QCheckBox::indicator:checked {{
    background-color: {ACCENT};
    border-color: {ACCENT};
}}
QMenu {{
    background: {SURFACE};
    border: 1px solid {BORDER};
    border-radius: 6px;
    padding: 4px;
}}
QMenu::item {{
    color: {TEXT};
    padding: 7px 18px;
    border-radius: 4px;
}}
QMenu::item:selected {{
    background: {SELECTION};
}}
QMenu::item:disabled {{
    color: {TEXT_MUTED};
}}
QRadioButton {{
    spacing: 8px;
}}
QRadioButton::indicator {{
    width: 14px;
    height: 14px;
    border: 2px solid {BORDER};
    border-radius: 9px;
    background: {SURFACE};
}}
QRadioButton::indicator:checked {{
    border-color: {ACCENT};
    background: qradialgradient(cx:0.5, cy:0.5, radius:0.5, fx:0.5, fy:0.5,
                                stop:0 {ACCENT}, stop:0.55 {ACCENT}, stop:0.6 {SURFACE});
}}
"""
