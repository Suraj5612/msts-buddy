from __future__ import annotations

import math

from PySide6.QtCore import (
    Qt, QTimer, QPropertyAnimation, QEasingCurve, Signal, QRectF, QPointF,
)
from PySide6.QtGui import (
    QGuiApplication, QPainter, QColor, QLinearGradient, QRadialGradient,
    QPainterPath, QPen, QFont,
)
from PySide6.QtWidgets import QWidget

from ui import theme
from version import __version__


def _c(hex_color: str, alpha: int = 255) -> QColor:
    color = QColor(hex_color)
    color.setAlpha(alpha)
    return color


def paint_emblem(p: QPainter, r: QRectF, lamp: float = 2.6) -> None:
    """App emblem: gradient badge with a locomotive front. Drawn in a 60x60
    design space and scaled to `r`, so the splash and the .ico generator
    (installer/make_icon.py) share one drawing."""
    p.save()
    p.translate(r.topLeft())
    p.scale(r.width() / 60.0, r.height() / 60.0)
    r = QRectF(0, 0, 60, 60)

    grad = QLinearGradient(r.topLeft(), r.bottomRight())
    grad.setColorAt(0.0, _c(theme.ACCENT_HOVER))
    grad.setColorAt(1.0, _c(theme.PURPLE))
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(grad)
    p.drawRoundedRect(r, 15, 15)

    cx = r.center().x()
    body = QRectF(cx - 15, r.top() + 13, 30, 28)
    p.setBrush(_c("#ffffff", 240))
    p.drawRoundedRect(body, 7, 7)

    p.setBrush(_c(theme.BG, 230))                     # windscreen
    p.drawRoundedRect(QRectF(cx - 10, body.top() + 5, 20, 9), 3, 3)

    p.setBrush(_c(theme.WARNING))                     # headlights
    for dx in (-8, 8):
        p.drawEllipse(QPointF(cx + dx, body.bottom() - 6), lamp, lamp)

    p.setBrush(_c("#ffffff", 200))                    # rail under the loco
    p.drawRoundedRect(QRectF(cx - 18, body.bottom() + 4, 36, 2.5), 1, 1)
    p.restore()


class SplashScreen(QWidget):
    """Frameless intro card drawn entirely with QPainter: an emblem, the app
    title, a perspective railway track with sleepers rolling toward the
    viewer, and a progress bar driven by real startup steps.

    Usage:
        splash.start()                      # fade in
        splash.set_progress(40, "Loading…") # any number of times
        splash.finish()                     # fill bar, fade out, emit finished

    Fading uses windowOpacity on the top-level window, so no
    QGraphicsOpacityEffect (which misbehaves when nested) is involved."""

    finished = Signal()

    WIDTH, HEIGHT = 620, 370
    MIN_VISIBLE_MS = 1400      # don't flash past on fast machines

    def __init__(self, version: str = __version__) -> None:
        super().__init__(
            None,
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool,
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setFixedSize(self.WIDTH, self.HEIGHT)
        self._center_on_screen()

        self._version = version
        self._status = "Starting…"
        self._progress = 0.0         # displayed (eased) value, 0..100
        self._target = 0.0           # value requested by set_progress
        self._phase = 0.0            # sleeper scroll phase, 0..1
        self._elapsed_ms = 0
        self._finishing = False

        self._tick = QTimer(self)
        self._tick.setInterval(16)
        self._tick.timeout.connect(self._on_tick)

        self._fade = QPropertyAnimation(self, b"windowOpacity", self)
        self._fade.setEasingCurve(QEasingCurve.Type.OutCubic)

    # ── Public API ──────────────────────────────────────────────
    def start(self) -> None:
        self.setWindowOpacity(0.0)
        self.show()
        self.raise_()
        self._tick.start()
        self._animate_opacity(0.0, 1.0, 320)
        # Paint the first frame now — the caller usually does blocking work next.
        QGuiApplication.processEvents()

    def set_progress(self, value: float, status: str | None = None) -> None:
        self._target = max(self._target, min(100.0, value))
        if status:
            self._status = status
        self.update()
        QGuiApplication.processEvents()

    def finish(self) -> None:
        """Complete the bar, wait out the minimum display time, then fade out."""
        self._finishing = True
        self.set_progress(100, "Ready")
        delay = max(0, self.MIN_VISIBLE_MS - self._elapsed_ms) + 250
        QTimer.singleShot(delay, self._fade_out)

    # ── Internals ───────────────────────────────────────────────
    def _center_on_screen(self) -> None:
        screen = QGuiApplication.primaryScreen()
        if not screen:
            return
        geo = screen.availableGeometry()
        self.move(geo.center().x() - self.width() // 2,
                  geo.center().y() - self.height() // 2)

    def _animate_opacity(self, start: float, end: float, ms: int) -> None:
        self._fade.stop()
        self._fade.setDuration(ms)
        self._fade.setStartValue(start)
        self._fade.setEndValue(end)
        self._fade.start()

    def _fade_out(self) -> None:
        try:
            self._fade.finished.disconnect()
        except (RuntimeError, TypeError):
            pass
        self._fade.setEasingCurve(QEasingCurve.Type.InCubic)
        self._fade.finished.connect(self._on_faded_out)
        self._animate_opacity(self.windowOpacity(), 0.0, 280)

    def _on_faded_out(self) -> None:
        self._tick.stop()
        self.close()
        self.finished.emit()

    def _on_tick(self) -> None:
        self._elapsed_ms += self._tick.interval()
        self._phase = (self._phase + 0.012) % 1.0
        self._progress += (self._target - self._progress) * 0.12
        if abs(self._target - self._progress) < 0.05:
            self._progress = self._target
        self.update()

    # ── Painting ────────────────────────────────────────────────
    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing)

        card = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        clip = QPainterPath()
        clip.addRoundedRect(card, 16, 16)

        self._paint_background(p, card, clip)
        p.save()
        p.setClipPath(clip)
        self._paint_track(p, card)
        p.restore()
        self._paint_emblem(p, QRectF(card.center().x() - 30, 34, 60, 60))
        self._paint_titles(p, card)
        self._paint_footer(p, card)

        # Border last so it sits over everything.
        p.setPen(QPen(_c(theme.BORDER), 1))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(clip)
        p.end()

    def _paint_background(self, p: QPainter, card: QRectF, clip: QPainterPath) -> None:
        bg = QLinearGradient(card.topLeft(), card.bottomLeft())
        bg.setColorAt(0.0, _c(theme.SURFACE))
        bg.setColorAt(1.0, _c(theme.BG))
        p.fillPath(clip, bg)

        p.save()
        p.setClipPath(clip)
        glow = QRadialGradient(QPointF(card.center().x(), 40), 300)
        glow.setColorAt(0.0, _c(theme.ACCENT, 55))
        glow.setColorAt(1.0, _c(theme.ACCENT, 0))
        p.fillRect(card, glow)
        p.restore()

    def _paint_track(self, p: QPainter, card: QRectF) -> None:
        cx = card.center().x()
        horizon = 205.0
        bottom = card.bottom() - 62
        near_half = 210.0      # half gauge at the bottom edge
        far_half = 10.0        # half gauge at the horizon
        depth = bottom - horizon

        def half_gauge(y: float) -> float:
            t = (y - horizon) / depth
            return far_half + (near_half - far_half) * t

        # Sleepers: evenly spaced in "world" distance, projected with a
        # perspective curve so they bunch up toward the horizon.
        count = 11
        for i in range(count):
            s = ((i + self._phase) / count)          # 0 = far, 1 = near
            y = horizon + depth * (s ** 2.2)
            hw = half_gauge(y) * 1.28
            thickness = 1.0 + 6.0 * (s ** 2.2)
            alpha = int(170 * min(1.0, s * 1.6))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(_c(theme.SURFACE2, alpha))
            p.drawRoundedRect(QRectF(cx - hw, y - thickness / 2, hw * 2, thickness), 1.5, 1.5)

        # Rails, fading out toward the horizon.
        for side in (-1, 1):
            grad = QLinearGradient(QPointF(0, horizon), QPointF(0, bottom))
            grad.setColorAt(0.0, _c(theme.ACCENT_HOVER, 0))
            grad.setColorAt(0.35, _c(theme.ACCENT_HOVER, 90))
            grad.setColorAt(1.0, _c(theme.ACCENT_HOVER, 220))
            pen = QPen(grad, 2.2)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            p.setPen(pen)
            p.drawLine(QPointF(cx + side * far_half, horizon),
                       QPointF(cx + side * near_half, bottom))

        # Soft fade where the track meets the footer.
        fade = QLinearGradient(QPointF(0, bottom - 30), QPointF(0, bottom + 2))
        fade.setColorAt(0.0, _c(theme.BG, 0))
        fade.setColorAt(1.0, _c(theme.BG, 255))
        p.fillRect(QRectF(card.left(), bottom - 30, card.width(), card.bottom() - bottom + 30), fade)

    def _paint_emblem(self, p: QPainter, r: QRectF) -> None:
        lamp = 2.6 + 0.5 * math.sin(self._elapsed_ms / 260)  # gentle headlight pulse
        paint_emblem(p, r, lamp)

    def _paint_titles(self, p: QPainter, card: QRectF) -> None:
        title_font = QFont("Segoe UI", 1)
        title_font.setPixelSize(25)
        title_font.setWeight(QFont.Weight.Bold)
        p.setFont(title_font)
        p.setPen(_c(theme.TEXT))
        p.drawText(QRectF(card.left(), 104, card.width(), 34),
                   Qt.AlignmentFlag.AlignCenter, "MSTS Activity Manager")

        sub_font = QFont("Segoe UI", 1)
        sub_font.setPixelSize(12)
        sub_font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 1.2)
        p.setFont(sub_font)
        p.setPen(_c(theme.TEXT_MUTED))
        p.drawText(QRectF(card.left(), 140, card.width(), 20),
                   Qt.AlignmentFlag.AlignCenter,
                   "INSTALL  ·  VALIDATE  ·  PACKAGE  ·  CLEAN UP")

        # Version pill
        pill_font = QFont("Segoe UI", 1)
        pill_font.setPixelSize(11)
        pill_font.setWeight(QFont.Weight.DemiBold)
        p.setFont(pill_font)
        text = f"v{self._version}"
        w = p.fontMetrics().horizontalAdvance(text) + 18
        pill = QRectF(card.center().x() - w / 2, 168, w, 20)
        p.setPen(QPen(_c(theme.ACCENT, 160), 1))
        p.setBrush(_c(theme.ACCENT, 40))
        p.drawRoundedRect(pill, 10, 10)
        p.setPen(_c(theme.ACCENT_HOVER))
        p.drawText(pill, Qt.AlignmentFlag.AlignCenter, text)

    def _paint_footer(self, p: QPainter, card: QRectF) -> None:
        margin = 28
        bar = QRectF(card.left() + margin, card.bottom() - 50, card.width() - margin * 2, 4)

        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(_c(theme.SURFACE2))
        p.drawRoundedRect(bar, 2, 2)

        if self._progress > 0:
            fill = QRectF(bar.left(), bar.top(), bar.width() * self._progress / 100, bar.height())
            grad = QLinearGradient(bar.topLeft(), bar.topRight())
            grad.setColorAt(0.0, _c(theme.ACCENT))
            grad.setColorAt(1.0, _c(theme.PURPLE))
            p.setBrush(grad)
            p.drawRoundedRect(fill, 2, 2)

        status_font = QFont("Segoe UI", 1)
        status_font.setPixelSize(12)
        p.setFont(status_font)
        p.setPen(_c(theme.SUCCESS if self._finishing else theme.TEXT_MUTED))
        row = QRectF(bar.left(), bar.bottom() + 10, bar.width(), 20)
        p.drawText(row, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, self._status)

        # Credit, right-aligned: "POWERED BY  Suraj Kumar Jena"
        name_font = QFont("Segoe UI", 1)
        name_font.setPixelSize(12)
        name_font.setWeight(QFont.Weight.Bold)
        label_font = QFont("Segoe UI", 1)
        label_font.setPixelSize(9)
        label_font.setWeight(QFont.Weight.DemiBold)
        label_font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 1.5)

        name = "Suraj Kumar Jena"
        p.setFont(name_font)
        name_w = p.fontMetrics().horizontalAdvance(name)
        p.setPen(_c(theme.ACCENT_HOVER))
        p.drawText(row, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, name)

        p.setFont(label_font)
        p.setPen(_c(theme.TEXT_MUTED))
        label_row = QRectF(row.left(), row.top(), row.width() - name_w - 8, row.height())
        p.drawText(label_row, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, "POWERED BY")
