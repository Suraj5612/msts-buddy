from __future__ import annotations

import threading
from dataclasses import dataclass

from PySide6.QtCore import QPoint, QRect, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QMouseEvent, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QFrame, QListWidget, QScrollArea, QWidget

from core.shape_previewer import SIDE_PPM, ShapePreviewer
from ui import theme
from ui.preview_jobs import PreviewJobs
from ui.shape_preview_widget import PREVIEW_BG, array_to_pixmap

_LABEL_H = 26             # "E 1" / "C 2" row above each unit
_IMAGE_H = 140            # side render height (SIDE_Y_RANGE span * SIDE_PPM, rounded up)
_NAME_H = 24              # stock name row below each unit
_GAP = 8
NATURAL_H = _LABEL_H + _IMAGE_H + _NAME_H   # full-size strip content height
_MIN_SCALE = 0.4
_DEFAULT_LEN_M = 18.0     # placeholder width until a unit's real length is known
_YELLOW = "#e6d34a"
_ENGINE_RED = "#ff5a3c"


@dataclass
class _Unit:
    kind: str
    name: str
    folder: str
    flip: bool
    pixmap: QPixmap | None = None
    failed: bool = False
    x: int = 0
    w: int = 0

    @property
    def key(self) -> tuple:
        return (self.kind, self.name.casefold(), self.folder.casefold(), self.flip)


class _Canvas(QWidget):
    unit_clicked = Signal(int)
    unit_menu_requested = Signal(int, QPoint)    # index, global position

    def __init__(self) -> None:
        super().__init__()
        self.units: list[_Unit] = []
        self.selected = -1
        self.scale = 1.0          # < 1 when the strip has been dragged shorter
        self.natural_w = 10       # full-size width of all units
        self.setMinimumHeight(int(NATURAL_H * _MIN_SCALE))
        self._label_font = QFont()
        self._label_font.setPixelSize(15)
        self._label_font.setBold(True)
        self._name_font = QFont()
        self._name_font.setPixelSize(12)

    def place_units(self) -> None:
        """Work out every unit's place and the full-size width."""
        x = _GAP
        for u in self.units:
            u.w = u.pixmap.width() if u.pixmap else int(_DEFAULT_LEN_M * SIDE_PPM)
            u.x = x
            x += u.w + _GAP
        self.natural_w = max(x, 10)

    def apply_scale(self, scale: float) -> None:
        self.scale = scale
        self.setFixedSize(max(int(self.natural_w * scale), 10), int(NATURAL_H * scale))
        self.update()

    def sizeHint(self) -> QSize:
        return QSize(self.width(), int(NATURAL_H * self.scale))

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(PREVIEW_BG))
        # Lay out and draw at natural size; the painter shrinks it to fit.
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        p.scale(self.scale, self.scale)
        r = event.rect()
        clip = QRect(int(r.left() / self.scale), 0, int(r.width() / self.scale) + 2, NATURAL_H)
        fm = QFontMetrics(self._name_font)
        for i, u in enumerate(self.units):
            if u.x + u.w < clip.left() or u.x > clip.right():
                continue
            if i == self.selected:
                p.fillRect(QRect(u.x - 4, 2, u.w + 8, NATURAL_H - 4), QColor(31, 111, 235, 60))
                p.setPen(QPen(QColor(theme.ACCENT), 1))
                p.drawRect(QRect(u.x - 4, 2, u.w + 8, NATURAL_H - 5))

            # "E 1" / "C 2" above the unit
            p.setFont(self._label_font)
            letter = "E" if u.kind == "Engine" else "C"
            p.setPen(QColor(_ENGINE_RED if u.kind == "Engine" else _YELLOW))
            p.drawText(QRect(u.x, 0, u.w, _LABEL_H), Qt.AlignmentFlag.AlignCenter, f"{letter} {i + 1}")

            img_rect = QRect(u.x, _LABEL_H, u.w, _IMAGE_H)
            if u.pixmap is not None:
                p.drawPixmap(u.x, _LABEL_H + _IMAGE_H - u.pixmap.height(), u.pixmap)
            else:
                p.setPen(QPen(QColor(theme.BORDER), 1, Qt.PenStyle.DashLine))
                p.drawRect(img_rect.adjusted(0, 40, -1, -20))
                p.setPen(QColor(theme.ERROR if u.failed else theme.TEXT_MUTED))
                p.setFont(self._name_font)
                p.drawText(img_rect, Qt.AlignmentFlag.AlignCenter,
                           "no preview" if u.failed else "rendering…")

            # stock name under the unit
            p.setFont(self._name_font)
            p.setPen(QColor(theme.ERROR if u.failed else _YELLOW))
            p.drawText(QRect(u.x, _LABEL_H + _IMAGE_H + 2, u.w, _NAME_H - 2),
                       Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop,
                       fm.elidedText(u.name, Qt.TextElideMode.ElideMiddle, u.w))
        p.end()

    def _unit_at(self, x: float) -> int:
        x /= self.scale
        for i, u in enumerate(self.units):
            if u.x - _GAP / 2 <= x <= u.x + u.w + _GAP / 2:
                return i
        return -1

    def mousePressEvent(self, e: QMouseEvent) -> None:  # noqa: N802
        i = self._unit_at(e.position().x())
        if i >= 0:
            self.unit_clicked.emit(i)

    def contextMenuEvent(self, e) -> None:  # noqa: N802
        i = self._unit_at(e.pos().x())
        if i >= 0:
            self.unit_menu_requested.emit(i, e.globalPos())


class ConsistStrip(QScrollArea):
    """The whole consist, side-on and to scale, in a horizontal scroller — the
    TSRE-style strip along the bottom of the consist editor.

    `set_units([(kind, name, folder, flip), ...])` (re)builds it; each distinct
    stock is rendered once on the shared pool and every unit appears as soon as
    its picture is ready. Clicking a unit emits `unit_clicked(index)`;
    right-clicking one emits `unit_menu_requested(index, global_pos)`."""

    unit_clicked = Signal(int)
    unit_menu_requested = Signal(int, QPoint)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._previewer: ShapePreviewer | None = None
        self._gen = 0
        self._pix: dict[tuple, QPixmap | None] = {}     # None = failed
        self._pending: dict[tuple, threading.Event] = {}   # queued renders; set = cancelled
        self._canvas = _Canvas()
        self._canvas.unit_clicked.connect(self.unit_clicked)
        self._canvas.unit_menu_requested.connect(self.unit_menu_requested)
        self.setWidget(self._canvas)
        self.setWidgetResizable(False)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setFixedHeight(NATURAL_H + 18)
        self.setStyleSheet(f"QScrollArea {{ background:{PREVIEW_BG}; border:1px solid {theme.BORDER}; }}")
        self._jobs = PreviewJobs.shared()
        self._jobs.done.connect(self._on_done)

    def make_resizable(self) -> None:
        """Let a splitter set the strip's height: its content then scales down
        to fit (down to _MIN_SCALE) instead of being cropped."""
        self.setMinimumHeight(int(NATURAL_H * _MIN_SCALE) + 18)
        self.setMaximumHeight(NATURAL_H + 18)

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._fit()

    def _relayout(self) -> None:
        """The units or their pictures changed."""
        self._canvas.place_units()
        self._fit()

    def _fit(self) -> None:
        self._canvas.apply_scale(self._scale_for(self._canvas.natural_w))

    def _scale_for(self, natural_w: int) -> float:
        """The scale that fills the strip's height. Must depend only on the
        strip's outer size and the consist's full-size width, never on the
        current scale or on whether the scroll bar is showing: each of those
        changes the other, and a consist about as wide as the strip (4-5
        locos) then flips between two sizes forever, freezing the app."""
        def clamp(room: int) -> float:
            return min(1.0, max(_MIN_SCALE, room / NATURAL_H))

        room = self.height() - 2
        scale = clamp(room)
        if natural_w * scale > self.width() - 2:         # needs the scroll bar
            scale = clamp(room - self.horizontalScrollBar().sizeHint().height())
        return scale

    def set_previewer(self, previewer: ShapePreviewer | None) -> None:
        self._previewer = previewer
        self._pix.clear()
        self.set_units([])

    def forget_pictures(self) -> None:
        """Drop remembered pictures, so stock that had none is tried again the
        next time the strip is rebuilt."""
        self._pix.clear()

    def set_units(self, units: list[tuple[str, str, str, bool]]) -> None:
        self._gen += 1
        prev_sel = self._canvas.selected
        self._canvas.units = [_Unit(k, n, f, fl) for k, n, f, fl in units]
        self._canvas.selected = prev_sel if 0 <= prev_sel < len(units) else -1
        wanted: dict[tuple, _Unit] = {}
        if not self._previewer:
            self._cancel_except(wanted)
            self._relayout()
            return
        for u in self._canvas.units:
            if u.key in self._pix:
                self._apply(u, self._pix[u.key])
                continue
            mem = self._previewer.peek_side_memory(u.kind, u.name, u.folder, u.flip)
            if mem is not None:
                self._pix[u.key] = array_to_pixmap(mem.image, background=None)
                self._apply(u, self._pix[u.key])
            else:
                wanted.setdefault(u.key, u)
        self._relayout()
        # Renders queued for the consist shown before would hold this one up.
        self._cancel_except(wanted)
        previewer = self._previewer
        for key, u in wanted.items():
            if key in self._pending:
                continue
            cancelled = self._pending[key] = threading.Event()
            kind, name, folder, flip = u.kind, u.name, u.folder, u.flip
            self._jobs.submit(("strip", id(self), key),
                              lambda emit, k=kind, n=name, f=folder, fl=flip: previewer.render_side(k, n, f, fl),
                              priority=0, wanted=lambda c=cancelled: not c.is_set())

    def _cancel_except(self, keep) -> None:
        for key in [k for k in self._pending if k not in keep]:
            self._pending.pop(key).set()

    def bind_list(self, stock_list: QListWidget) -> None:
        """Keep the strip in sync with a QListWidget whose items carry a StockEntry
        in Qt.UserRole: any insert / remove / reorder / flip edit rebuilds it
        (debounced), and selection follows the list's current row both ways."""
        self._list = stock_list
        self._sync = QTimer(self)
        self._sync.setSingleShot(True)
        self._sync.setInterval(150)
        self._sync.timeout.connect(self._refresh_from_list)
        model = stock_list.model()
        for sig in (model.rowsInserted, model.rowsRemoved, model.rowsMoved,
                    model.dataChanged, model.modelReset):
            sig.connect(lambda *_a: self._schedule_sync())
        stock_list.currentRowChanged.connect(self.set_selected)
        self.unit_clicked.connect(stock_list.setCurrentRow)

    def _schedule_sync(self) -> None:
        try:
            self._sync.start()
        except RuntimeError:     # list emptied while the window is being torn down
            pass

    def _refresh_from_list(self) -> None:
        lst = self._list
        units = []
        for i in range(lst.count()):
            entry = lst.item(i).data(Qt.ItemDataRole.UserRole)
            if entry is not None:
                units.append((entry.kind, entry.name, entry.folder, bool(entry.flip)))
        self.set_units(units)
        self.set_selected(lst.currentRow())

    def set_selected(self, index: int) -> None:
        self._canvas.selected = index
        self._canvas.update()
        if 0 <= index < len(self._canvas.units):
            u = self._canvas.units[index]
            sc = self._canvas.scale
            self.ensureVisible(int((u.x + u.w // 2) * sc), 0, int((u.w // 2 + _GAP + 20) * sc), 0)

    # ── internals ────────────────────────────────────────────────────────

    @staticmethod
    def _apply(unit: _Unit, pix: QPixmap | None) -> None:
        unit.pixmap, unit.failed = pix, pix is None

    def _on_done(self, token, result, error) -> None:
        if not (isinstance(token, tuple) and len(token) == 3 and token[0] == "strip" and token[1] == id(self)):
            return
        key = token[2]
        self._pending.pop(key, None)
        pix = None if error else array_to_pixmap(result.image, background=None)
        self._pix[key] = pix
        if len(self._pix) > 400:
            self._pix = {k: v for k, v in self._pix.items() if any(u.key == k for u in self._canvas.units)}
        changed = False
        for u in self._canvas.units:
            if u.key == key:
                self._apply(u, pix)
                changed = True
        if changed:
            self._relayout()
