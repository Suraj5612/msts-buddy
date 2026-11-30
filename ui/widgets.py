from __future__ import annotations
"""Reusable widgets shared across pages."""
from PySide6.QtCore import Qt, Signal, QThread, QTimer, QEvent, QMargins, QSortFilterProxyModel
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QComboBox, QCompleter, QDialog, QFrame, QHBoxLayout,
    QLabel, QProgressBar, QPushButton, QStyle, QTextEdit, QVBoxLayout, QWidget,
)
from typing import Callable
from ui import theme


# Role used to hold the plain searchable text for a combo item, when it
# differs from the item's display text (e.g. display shows "NAME  (folder)"
# but search should only match NAME, not the folder in parentheses).
COMBO_SEARCH_ROLE = Qt.ItemDataRole.UserRole + 100


def make_combo_searchable(combo: QComboBox, visible_rows: int = 12, search_role: int | None = None) -> QCompleter:
    """Wire an editable QComboBox so typing filters items by substring
    anywhere in the text (not just from the start), with a taller popup
    that scrolls normally with the mouse wheel instead of needing the
    cursor dragged to the bottom edge to auto-scroll.

    QComboBox's own built-in completer only honours setFilterMode()
    reliably for prefix matches, so we swap in an explicit
    QSortFilterProxyModel + UnfilteredPopupCompletion, the standard
    Qt pattern for "contains" search-as-you-type on a combo box.

    Pass `search_role=COMBO_SEARCH_ROLE` when items were populated with a
    COMBO_SEARCH_ROLE data value (via combo.setItemData) to filter against
    that instead of the item's visible display text.
    """
    proxy = QSortFilterProxyModel(combo)
    proxy.setSourceModel(combo.model())
    proxy.setFilterCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
    if search_role is not None:
        proxy.setFilterRole(search_role)

    completer = QCompleter(proxy, combo)
    completer.setCompletionMode(QCompleter.CompletionMode.UnfilteredPopupCompletion)
    completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
    combo.setCompleter(completer)

    popup = completer.popup()
    row_height = popup.fontMetrics().height() + 10
    popup.setMinimumHeight(row_height * visible_rows)
    popup.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)

    if combo.lineEdit() is not None:
        combo.lineEdit().textEdited.connect(proxy.setFilterFixedString)

    combo.setMaxVisibleItems(visible_rows)
    return completer


class SectionTitle(QWidget):
    def __init__(self, title: str, subtitle: str = "", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 12)
        lay.setSpacing(4)
        t = QLabel(title)
        t.setObjectName("title")
        lay.addWidget(t)
        if subtitle:
            s = QLabel(subtitle)
            s.setObjectName("subtitle")
            lay.addWidget(s)


class Separator(QFrame):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFrameShape(QFrame.Shape.HLine)
        self.setStyleSheet(f"background-color: {theme.BORDER}; max-height: 1px;")


class StatCard(QFrame):
    def __init__(self, label: str, value: str = "0", icon: str = "",
                 accent: str = theme.ACCENT_HOVER, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("statCard")
        # Selectors are scoped by object name: a bare `QFrame` rule would also
        # match the child QLabels (QLabel subclasses QFrame) and box each one.
        self.setStyleSheet(f"""
            QFrame#statCard {{
                background-color: {theme.SURFACE};
                border: 1px solid {theme.BORDER};
                border-radius: 10px;
            }}
            QLabel {{ background: transparent; border: none; }}
        """)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(18, 14, 18, 14)
        lay.setSpacing(14)

        self._chip: QLabel | None = None
        if icon:
            self._chip = QLabel()
            self._chip.setFixedSize(46, 46)
            self._chip.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.set_icon(icon, accent)
            lay.addWidget(self._chip)

        text = QVBoxLayout()
        text.setSpacing(0)
        self._value_label = QLabel(value)
        self._value_label.setStyleSheet(f"font-size: 28px; font-weight: 700; color: {theme.TEXT};")
        self._desc_label = QLabel(label)
        self._desc_label.setStyleSheet(f"font-size: 12px; color: {theme.TEXT_MUTED};")
        text.addWidget(self._value_label)
        text.addWidget(self._desc_label)
        lay.addLayout(text, 1)

    def set_value(self, value: str) -> None:
        self._value_label.setText(value)

    def set_icon(self, icon: str, accent: str) -> None:
        if self._chip is None:
            return
        self._chip.setText(icon)
        # 8-digit hex is #AARRGGBB in Qt: "22" is the alpha of the tint.
        self._chip.setStyleSheet(
            f"font-size: 20px; color: {accent}; border-radius: 10px; "
            f"background-color: #22{accent.lstrip('#')};"
        )


class ProgressPanel(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        self._status = QLabel("Ready")
        self._status.setStyleSheet(f"color: {theme.TEXT_MUTED}; font-size: 12px;")
        self._bar = QProgressBar()
        self._bar.setRange(0, 100)
        self._bar.setValue(0)
        lay.addWidget(self._status)
        lay.addWidget(self._bar)

    def update(self, pct: int, msg: str) -> None:
        self._bar.setValue(pct)
        self._status.setText(msg)

    def reset(self) -> None:
        self._bar.setValue(0)
        self._status.setText("Ready")


class LogPanel(QTextEdit):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setReadOnly(True)
        self.setStyleSheet(f"""
            QTextEdit {{
                background-color: {theme.SIDEBAR_BG};
                color: {theme.TEXT};
                font-family: "Consolas", "Courier New", monospace;
                font-size: 12px;
                border: 1px solid {theme.BORDER};
                border-radius: 6px;
            }}
        """)
        self.setMaximumHeight(160)

    def append_entry(self, level: str, message: str) -> None:
        colors = {
            "DEBUG": theme.TEXT_MUTED,
            "INFO": theme.TEXT,
            "WARNING": theme.WARNING,
            "ERROR": theme.ERROR,
        }
        color = colors.get(level, theme.TEXT)
        self.append(f'<span style="color:{color};">[{level}] {message}</span>')
        sb = self.verticalScrollBar()
        sb.setValue(sb.maximum())


class InfoBar(QFrame):
    """Inline notification banner."""
    _COLORS = {
        "info": (theme.ACCENT_HOVER, "#0d2340"),
        "success": (theme.SUCCESS, "#0d2b0d"),
        "warning": (theme.WARNING, "#2b1f00"),
        "error": (theme.ERROR, "#2b0d0d"),
    }

    def __init__(self, message: str, level: str = "info", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("infoBar")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(12, 8, 12, 8)
        self._label = QLabel()
        self._label.setWordWrap(True)
        lay.addWidget(self._label)
        self.set_message(message, level)

    def set_message(self, message: str, level: str = "info") -> None:
        fg, bg = self._COLORS.get(level, self._COLORS["info"])
        self.setStyleSheet(f"""
            QFrame#infoBar {{
                background-color: {bg};
                border: 1px solid {fg};
                border-radius: 6px;
            }}
            QLabel {{ color: {fg}; border: none; background: transparent; }}
        """)
        self._label.setText(message)


class Card(QFrame):
    """Rounded panel with a heading. Add content to `body`; optional
    right-aligned header controls go in `header`."""

    def __init__(self, title: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("card")
        self.setStyleSheet(f"""
            QFrame#card {{
                background-color: {theme.SURFACE};
                border: 1px solid {theme.BORDER};
                border-radius: 10px;
            }}
            QLabel, ProgressPanel {{ background: transparent; }}
        """)
        self.body = QVBoxLayout(self)
        self.body.setContentsMargins(16, 14, 16, 14)
        self.body.setSpacing(10)

        self.header = QHBoxLayout()
        heading = QLabel(title)
        heading.setStyleSheet("font-size: 14px; font-weight: 600;")
        self.header.addWidget(heading)
        self.header.addStretch()
        self.body.addLayout(self.header)


class ScreenFittedDialog(QDialog):
    """Dialog that opens horizontally centred on its owner's screen and uses
    the full available height (above the taskbar), so its bottom buttons can
    never end up off-screen. Set `preferred_width` to choose the width."""

    preferred_width = 640

    def showEvent(self, event) -> None:
        super().showEvent(event)   # QDialog positions itself here; override after
        if event.spontaneous():    # e.g. restored from minimized — leave it alone
            return
        parent = self.parentWidget()
        area = (parent.window() if parent else self).screen().availableGeometry()
        handle = self.windowHandle()
        frame = handle.frameMargins() if handle else QMargins()
        # setGeometry() places the content area, so leave room for the frame.
        top = frame.top() or self.style().pixelMetric(QStyle.PixelMetric.PM_TitleBarHeight)
        width = min(self.preferred_width, area.width() - frame.left() - frame.right())
        height = area.height() - top - frame.bottom()
        self.setGeometry(area.x() + (area.width() - width) // 2, area.y() + top, width, height)


class Worker(QThread):
    """Generic thread worker for long operations.

    NOTE: the result signal is deliberately named `succeeded`, not `finished`
    — QThread already defines a no-args `finished` signal that its own C++
    internals rely on to track thread completion/teardown. Redefining
    `finished` with a different signature shadows that signal, which is a
    known source of crashes when multiple Worker instances are created in
    quick succession (e.g. one operation kicking off another right after).

    Lifecycle note: every page stores its Worker in a single `self._worker`
    attribute, which gets overwritten (or dropped when the owning dialog
    closes) as soon as the next operation starts. If that was the *only*
    reference, Python's refcounting can destroy the QThread wrapper the
    instant it drops to zero — and if that happens in the brief window
    between the worker thread's `run()` returning and Qt fully marking the
    native thread as stopped, PySide aborts the process with "QThread:
    Destroyed while thread is running". That is the most likely cause of the
    app crashing after a few Fix/Replace actions in a row, and it gets more
    likely the longer each operation takes (e.g. scanning thousands of
    consists), since there's more chance of two Workers overlapping in
    memory. `_active` keeps every Worker alive — independent of whatever the
    caller does with its own reference — until its `finished` signal proves
    the underlying thread has actually stopped, which is the safe point to
    let it go."""
    progress = Signal(int, str)
    succeeded = Signal(object)
    error = Signal(str)

    _active: set["Worker"] = set()

    def __init__(self, func: Callable, *args, **kwargs) -> None:
        super().__init__()
        self._func = func
        self._args = args
        self._kwargs = kwargs

    def start(self, *args, **kwargs) -> None:
        Worker._active.add(self)
        self.finished.connect(lambda: Worker._active.discard(self))
        # Deferred by one event-loop tick rather than started immediately: callers
        # invariably show a BusyOverlay right before calling this, and starting the
        # thread in the same call stack lets the (CPU-heavy, GIL-holding) background
        # work begin before Qt has processed the overlay's own show/paint event —
        # the overlay then appears to "freeze" for however long the work takes,
        # instead of appearing immediately. Yielding to the event loop once first
        # guarantees the overlay is actually on screen before the thread starts.
        QTimer.singleShot(0, lambda: super(Worker, self).start(*args, **kwargs))

    def run(self) -> None:
        try:
            result = self._func(*self._args, progress=self.progress.emit, **self._kwargs)
            self.succeeded.emit(result)
        except Exception as e:
            self.error.emit(str(e))


class BusyOverlay(QWidget):
    """Translucent 'please wait' overlay covering its parent widget while a
    background operation runs. The spinner and message live inside an
    opaque card rather than floating directly on the dimmed backdrop, so
    they read as a clean loading indicator instead of visually overlapping
    the (still-visible-through-the-tint) content behind them. Also swaps in
    the app-wide wait cursor so the whole window reads as busy, not just
    this widget."""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setStyleSheet("background-color: rgba(8, 9, 12, 150);")

        outer = QVBoxLayout(self)
        outer.setAlignment(Qt.AlignmentFlag.AlignCenter)

        card = QFrame()
        card.setFixedWidth(260)
        card.setStyleSheet(
            f"QFrame {{ background-color: {theme.SURFACE2}; "
            f"border: 1px solid {theme.BORDER}; border-radius: 10px; }}"
        )
        card_lay = QVBoxLayout(card)
        card_lay.setContentsMargins(24, 22, 24, 22)
        card_lay.setSpacing(12)

        self._label = QLabel("Please wait…")
        self._label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._label.setWordWrap(True)
        self._label.setStyleSheet(
            f"color: {theme.TEXT}; font-size: 13px; font-weight: 600; "
            "background: transparent; border: none;"
        )
        bar = QProgressBar()
        bar.setRange(0, 0)  # indeterminate
        bar.setTextVisible(False)
        bar.setFixedHeight(8)

        card_lay.addWidget(self._label)
        card_lay.addWidget(bar)
        outer.addWidget(card)

        parent.installEventFilter(self)
        self._cursor_set = False
        self.hide()

    def eventFilter(self, obj, event) -> bool:
        if obj is self.parent() and event.type() == QEvent.Type.Resize:
            self.setGeometry(self.parent().rect())
        return super().eventFilter(obj, event)

    def start(self, message: str = "Please wait…") -> None:
        self._label.setText(message)
        self.setGeometry(self.parent().rect())
        self.raise_()
        self.show()
        # Force an immediate synchronous paint instead of waiting for the event
        # loop to get around to it — otherwise, since the caller starts the
        # background Worker right after this returns, the overlay can still be
        # unpainted (or only half-drawn) for the entire duration of that work,
        # which is exactly what read as "loader stuck / app frozen" before.
        self.repaint()
        if not self._cursor_set:
            QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
            self._cursor_set = True

    def stop(self) -> None:
        self.hide()
        if self._cursor_set:
            QApplication.restoreOverrideCursor()
            self._cursor_set = False
