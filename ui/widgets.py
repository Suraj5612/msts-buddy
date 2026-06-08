from __future__ import annotations
"""Reusable widgets shared across pages."""
from PySide6.QtCore import Qt, Signal, QThread
from PySide6.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QProgressBar,
    QPushButton, QTextEdit, QVBoxLayout, QWidget,
)
from typing import Callable
from ui import theme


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
    def __init__(self, label: str, value: str = "0", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setStyleSheet(f"""
            QFrame {{
                background-color: {theme.SURFACE};
                border: 1px solid {theme.BORDER};
                border-radius: 10px;
                padding: 4px;
            }}
        """)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 16, 20, 16)
        lay.setSpacing(6)
        self._value_label = QLabel(value)
        self._value_label.setStyleSheet(f"font-size: 32px; font-weight: 700; color: {theme.TEXT};")
        self._desc_label = QLabel(label)
        self._desc_label.setStyleSheet(f"font-size: 12px; color: {theme.TEXT_MUTED};")
        lay.addWidget(self._value_label)
        lay.addWidget(self._desc_label)

    def set_value(self, value: str) -> None:
        self._value_label.setText(value)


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


class InfoBar(QWidget):
    """Inline notification banner."""
    def __init__(self, message: str, level: str = "info", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        colors = {
            "info": (theme.ACCENT, "#0d2340"),
            "success": (theme.SUCCESS, "#0d2b0d"),
            "warning": (theme.WARNING, "#2b1f00"),
            "error": (theme.ERROR, "#2b0d0d"),
        }
        fg, bg = colors.get(level, colors["info"])
        self.setStyleSheet(f"""
            QWidget {{
                background-color: {bg};
                border: 1px solid {fg};
                border-radius: 6px;
                padding: 2px;
            }}
        """)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(12, 8, 12, 8)
        lbl = QLabel(message)
        lbl.setStyleSheet(f"color: {fg}; border: none; background: transparent;")
        lbl.setWordWrap(True)
        lay.addWidget(lbl)


class Worker(QThread):
    """Generic thread worker for long operations."""
    progress = Signal(int, str)
    finished = Signal(object)
    error = Signal(str)

    def __init__(self, func: Callable, *args, **kwargs) -> None:
        super().__init__()
        self._func = func
        self._args = args
        self._kwargs = kwargs

    def run(self) -> None:
        try:
            result = self._func(*self._args, progress=self.progress.emit, **self._kwargs)
            self.finished.emit(result)
        except Exception as e:
            self.error.emit(str(e))
