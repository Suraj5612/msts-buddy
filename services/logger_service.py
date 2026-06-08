from __future__ import annotations
import logging
from pathlib import Path
from PySide6.QtCore import QObject, Signal


class _LogSignals(QObject):
    new_entry = Signal(str, str)  # (level, message)


class LoggerService:
    _instance: "LoggerService | None" = None

    LOG_DIR = Path(__file__).parent.parent / "logs"

    def __init__(self) -> None:
        self.signals = _LogSignals()
        self._entries: list[tuple[str, str]] = []
        self._setup()

    @classmethod
    def instance(cls) -> "LoggerService":
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    def _setup(self) -> None:
        self.LOG_DIR.mkdir(parents=True, exist_ok=True)
        self._logger = logging.getLogger("msts_manager")
        self._logger.setLevel(logging.DEBUG)
        if not self._logger.handlers:
            log_file = self.LOG_DIR / "msts_manager.log"
            fh = logging.FileHandler(log_file, encoding="utf-8")
            fh.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s"))
            self._logger.addHandler(fh)

    def _emit(self, level: str, message: str) -> None:
        self._entries.append((level, message))
        if len(self._entries) > 500:
            self._entries = self._entries[-500:]
        self.signals.new_entry.emit(level, message)

    def debug(self, message: str) -> None:
        self._logger.debug(message)
        self._emit("DEBUG", message)

    def info(self, message: str) -> None:
        self._logger.info(message)
        self._emit("INFO", message)

    def warning(self, message: str) -> None:
        self._logger.warning(message)
        self._emit("WARNING", message)

    def error(self, message: str) -> None:
        self._logger.error(message)
        self._emit("ERROR", message)

    def get_entries(self) -> list[tuple[str, str]]:
        return list(self._entries)
