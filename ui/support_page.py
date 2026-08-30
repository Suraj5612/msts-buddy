from __future__ import annotations
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from ui import theme
from ui.widgets import SectionTitle, Separator


class _ContactRow(QFrame):
    def __init__(self, icon: str, label: str, value: str, link: str | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setStyleSheet(f"""
            QFrame {{
                background-color: {theme.SURFACE};
                border: 1px solid {theme.BORDER};
                border-radius: 10px;
            }}
        """)
        row = QHBoxLayout(self)
        row.setContentsMargins(20, 16, 20, 16)
        row.setSpacing(16)

        icon_lbl = QLabel(icon)
        icon_lbl.setStyleSheet("font-size: 24px; border: none; background: transparent;")
        row.addWidget(icon_lbl)

        text_col = QVBoxLayout()
        text_col.setSpacing(2)
        label_lbl = QLabel(label)
        label_lbl.setStyleSheet(
            f"color: {theme.TEXT_MUTED}; font-size: 11px; font-weight: 600; "
            f"letter-spacing: 1px; border: none; background: transparent;"
        )
        text_col.addWidget(label_lbl)

        value_lbl = QLabel(f"<a href='{link}' style='color:{theme.ACCENT_HOVER}; text-decoration:none;'>{value}</a>" if link else value)
        value_lbl.setTextFormat(Qt.TextFormat.RichText)
        value_lbl.setOpenExternalLinks(bool(link))
        value_lbl.setStyleSheet(
            f"color: {theme.ACCENT_HOVER if link else theme.TEXT}; font-size: 16px; "
            f"font-weight: 700; border: none; background: transparent;"
        )
        text_col.addWidget(value_lbl)
        row.addLayout(text_col, 1)


class SupportPage(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._build_ui()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(32, 28, 32, 28)
        root.setSpacing(16)

        root.addWidget(SectionTitle(
            "Support",
            "Found a bug or running into an issue? Reach out directly — see below.",
        ))
        root.addWidget(Separator())

        note = QLabel(
            "In case of any bug or issue, contact me directly. "
            "WhatsApp is DM only — please do not call."
        )
        note.setWordWrap(True)
        note.setStyleSheet(f"color: {theme.TEXT_MUTED}; font-size: 13px;")
        root.addWidget(note)

        root.addWidget(_ContactRow("💬", "WHATSAPP (DM ONLY)", "8596050740"))
        root.addWidget(_ContactRow("✉", "EMAIL", "surajkumarjena.222@gmail.com", link="mailto:surajkumarjena.222@gmail.com"))

        root.addStretch(1)

        footer = QLabel("MSTS Activity Manager — Suraj Kumar Jena")
        footer.setAlignment(Qt.AlignmentFlag.AlignCenter)
        footer.setStyleSheet(f"color: {theme.TEXT_MUTED}; font-size: 11px;")
        root.addWidget(footer)
