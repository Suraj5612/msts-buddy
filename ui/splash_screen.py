from __future__ import annotations

from PySide6.QtCore import Qt, QTimer, QPropertyAnimation, QEasingCurve, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QWidget, QVBoxLayout, QLabel, QGraphicsOpacityEffect

from ui import theme


class SplashScreen(QWidget):
    """Frameless intro screen: shows the app name immediately, fades in the
    'Powered by Suraj Kumar Jena' credit line, holds briefly, fades it back
    out, then signals the caller to show the app.

    Only a single QGraphicsOpacityEffect exists in the widget tree at a
    time (on the credit line). Nesting a second effect on an ancestor
    widget is a documented Qt limitation — the outer effect's cached
    render doesn't pick up the inner one's animated frames, so the inner
    widget silently never appears to fade in."""

    finished = Signal()

    def __init__(self) -> None:
        super().__init__(
            None,
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool,
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setFixedSize(460, 280)
        self._center_on_screen()
        self._build_ui()

        self._credit_effect = QGraphicsOpacityEffect(self._credit)
        self._credit_effect.setOpacity(0.0)
        self._credit.setGraphicsEffect(self._credit_effect)

        self._fade_in = QPropertyAnimation(self._credit_effect, b"opacity", self)
        self._fade_in.setDuration(500)
        self._fade_in.setStartValue(0.0)
        self._fade_in.setEndValue(1.0)
        self._fade_in.setEasingCurve(QEasingCurve.Type.OutCubic)

        self._fade_out = QPropertyAnimation(self._credit_effect, b"opacity", self)
        self._fade_out.setDuration(350)
        self._fade_out.setStartValue(1.0)
        self._fade_out.setEndValue(0.0)
        self._fade_out.setEasingCurve(QEasingCurve.Type.InCubic)
        self._fade_out.finished.connect(self._on_fade_out_done)

    def _center_on_screen(self) -> None:
        screen = QGuiApplication.primaryScreen()
        if not screen:
            return
        geo = screen.availableGeometry()
        self.move(geo.center().x() - self.width() // 2, geo.center().y() - self.height() // 2)

    def _build_ui(self) -> None:
        card = QWidget(self)
        card.setGeometry(0, 0, self.width(), self.height())
        card.setStyleSheet(f"""
            QWidget {{
                background-color: {theme.SURFACE};
                border: 1px solid {theme.BORDER};
                border-radius: 14px;
            }}
        """)

        layout = QVBoxLayout(card)
        layout.setContentsMargins(40, 40, 40, 36)
        layout.setSpacing(6)
        layout.addStretch(1)

        title = QLabel("MSTS Activity Manager")
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        title.setStyleSheet(f"color:{theme.TEXT}; font-size:22px; font-weight:700; border:none;")
        layout.addWidget(title)

        version = QLabel("v1.0")
        version.setAlignment(Qt.AlignmentFlag.AlignCenter)
        version.setStyleSheet(f"color:{theme.TEXT_MUTED}; font-size:12px; border:none;")
        layout.addWidget(version)

        layout.addSpacing(24)

        self._credit = QWidget()
        credit_layout = QVBoxLayout(self._credit)
        credit_layout.setContentsMargins(0, 0, 0, 0)
        credit_layout.setSpacing(4)

        powered_lbl = QLabel("POWERED BY")
        powered_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        powered_lbl.setStyleSheet(
            f"color:{theme.TEXT_MUTED}; font-size:11px; font-weight:600; "
            f"letter-spacing:2px; border:none;"
        )
        credit_layout.addWidget(powered_lbl)

        author_lbl = QLabel("Suraj Kumar Jena")
        author_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        author_lbl.setStyleSheet(f"color:{theme.ACCENT_HOVER}; font-size:19px; font-weight:700; border:none;")
        credit_layout.addWidget(author_lbl)

        layout.addWidget(self._credit)
        layout.addStretch(1)

    def start(self, hold_ms: int = 1800) -> None:
        """Show, reveal the credit line, hold, fade it out, then emit `finished`."""
        self.show()
        self.raise_()
        self.activateWindow()
        QTimer.singleShot(200, self._fade_in.start)
        QTimer.singleShot(200 + 500 + hold_ms, self._fade_out.start)

    def _on_fade_out_done(self) -> None:
        self.close()
        self.finished.emit()
