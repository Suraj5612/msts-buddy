from __future__ import annotations

from typing import Any, Callable

from PySide6.QtCore import QCoreApplication, QObject, QRunnable, QThreadPool, Signal

from services import shape_loader


class _Signals(QObject):
    partial = Signal(object, object)         # token, payload
    done = Signal(object, object, object)    # token, result, error message


class _Job(QRunnable):
    def __init__(self, token: Any, fn: Callable[[Callable[[Any], None]], Any], signals: _Signals,
                 wanted: Callable[[], bool] | None = None) -> None:
        super().__init__()
        self._wanted = wanted
        self._token, self._fn, self._signals = token, fn, signals

    def _emit(self, signal, *args) -> None:
        try:
            signal.emit(*args)
        except RuntimeError:
            pass        # the app is shutting down and the receiver is already gone

    def run(self) -> None:
        if self._wanted is not None and not self._wanted():
            return
        try:
            result = self._fn(lambda payload: self._emit(self._signals.partial, self._token, payload))
        except Exception as exc:  # surfaced to the UI as a message, never raised
            self._emit(self._signals.done, self._token, None, str(exc) or exc.__class__.__name__)
            return
        self._emit(self._signals.done, self._token, result, None)


class PreviewJobs(QObject):
    """Small thread pool for preview rendering.

    `submit(token, fn, priority)` runs `fn(emit_partial)` on a pool thread;
    `partial` / `done` are delivered on the GUI thread, tagged with the token so
    receivers can drop results that a newer request has superseded. A job whose
    `wanted()` is False by the time its turn comes is skipped (no `done`). Higher
    priority jobs (the preview the user is looking at) jump ahead of queued
    strip renders."""

    partial = Signal(object, object)
    done = Signal(object, object, object)

    def __init__(self, threads: int = 4, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(threads)
        self._signals = _Signals()
        self._signals.partial.connect(self.partial)
        self._signals.done.connect(self.done)
        app = QCoreApplication.instance()
        if app is not None:                      # drain in-flight renders before teardown
            app.aboutToQuit.connect(self._shutdown)

    def _shutdown(self) -> None:
        self._pool.clear()                       # drop queued jobs
        if self is PreviewJobs._shared:
            shape_loader.shutdown()              # don't wait for a big shape
        self._pool.waitForDone(15000)

    def submit(self, token: Any, fn: Callable[[Callable[[Any], None]], Any], priority: int = 0,
               wanted: Callable[[], bool] | None = None) -> None:
        job = _Job(token, fn, self._signals, wanted)
        job.setAutoDelete(True)
        self._pool.start(job, priority)

    _shared: "PreviewJobs | None" = None

    @classmethod
    def shared(cls) -> "PreviewJobs":
        """One app-wide pool, so several preview widgets don't each spin up threads."""
        if cls._shared is None:
            cls._shared = cls()
        return cls._shared
