"""Pre-render every engine and wagon in TRAINSET into the on-disk preview cache.

Rendering is CPU-bound Python + numpy, so it runs in a pool of worker
*processes* (threads would fight over the GIL and make the UI stutter). The
build is resumable by design: a stock whose hero and side pictures are already
cached is skipped in milliseconds, so stopping and starting again just
continues where it left off. Many stock items share one .s shape, and the cache
is keyed by shape file, so those are rendered once."""
from __future__ import annotations

import os
import threading
from collections import Counter
from concurrent.futures import FIRST_COMPLETED, ProcessPoolExecutor, wait
from dataclasses import dataclass, field
from typing import Callable

from services.logger_service import LoggerService

_BATCH_MAX_SHAPE_MB = 150          # skip freak-size shapes in bulk (they need GBs of RAM)

Item = tuple[str, str, str]        # (kind, name, folder)


class _NullLogger:
    def debug(self, *_a) -> None: ...
    def info(self, *_a) -> None: ...
    def warning(self, *_a) -> None: ...
    def error(self, *_a) -> None: ...


# ── worker-process side ─────────────────────────────────────────────────────

_worker: dict = {}


def _init_worker(root: str) -> None:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    try:                                    # be polite: keep the machine responsive
        import ctypes
        ctypes.windll.kernel32.SetPriorityClass(ctypes.windll.kernel32.GetCurrentProcess(), 0x4000)
    except Exception:
        pass
    from core.shape_previewer import ShapePreviewer
    from services import shape_service
    from services.file_service import FileService
    shape_service._MAX_SHAPE_BYTES = _BATCH_MAX_SHAPE_MB * 1024 * 1024
    _worker["previewer"] = ShapePreviewer(FileService(root), _NullLogger(), persist_meshes=False)  # type: ignore[arg-type]


def _render_task(item: Item) -> tuple[Item, str, str]:
    """Render one stock item. Returns (item, status, detail); never raises."""
    from services.shape_service import ShapeError
    kind, name, folder = item
    prev = _worker["previewer"]
    try:
        if prev.is_cached(kind, name, folder):
            return item, "cached", ""
        prev.render(kind, name, folder)
        prev.render_side(kind, name, folder, False)
        return item, "rendered", ""
    except ShapeError as exc:
        text = str(exc)
        if "missing from your install" in text:
            return item, "no_shape", text
        if "Placeholder" in text:
            return item, "placeholder", text
        if "too large" in text:
            return item, "too_large", text
        return item, "error", text
    except Exception as exc:  # a bad file must never stop the whole build
        return item, "error", f"{type(exc).__name__}: {exc}"


# ── coordinator side ────────────────────────────────────────────────────────

@dataclass
class BuildSummary:
    total: int = 0
    done: int = 0
    counts: Counter = field(default_factory=Counter)
    errors: list[tuple[Item, str]] = field(default_factory=list)
    cancelled: bool = False


class PreviewCacheBuilder:
    def __init__(self, file_service, logger: LoggerService, workers: int | None = None) -> None:
        self._fs = file_service
        self._logger = logger
        cpus = os.cpu_count() or 2
        self._workers = workers or max(1, min(4, cpus - 1))

    @property
    def workers(self) -> int:
        return self._workers

    def list_work(self) -> list[Item]:
        items: list[Item] = [("Engine", n, f) for n, f in self._fs.list_all_engines()]
        items += [("Wagon", n, f) for n, f in self._fs.list_all_wagons()]
        return items

    def run(
        self,
        progress: Callable[[int, int, str], None] | None = None,
        cancel: threading.Event | None = None,
    ) -> BuildSummary:
        """Build the cache. `progress(done, total, label)` is called as items finish;
        set `cancel` to stop after the in-flight items complete."""
        cancel = cancel or threading.Event()
        items = self.list_work()
        summary = BuildSummary(total=len(items))
        if cancel.is_set():                              # stopped while scanning
            summary.cancelled = True
            return summary
        if progress:
            progress(0, summary.total, "Starting…")
        window = self._workers * 3                       # items in flight at once
        pending: set = set()
        feed = iter(items)
        exhausted = False
        with ProcessPoolExecutor(max_workers=self._workers, initializer=_init_worker,
                                 initargs=(str(self._fs.root),)) as pool:
            while True:
                while not exhausted and not cancel.is_set() and len(pending) < window:
                    try:
                        pending.add(pool.submit(_render_task, next(feed)))
                    except StopIteration:
                        exhausted = True
                if cancel.is_set():
                    # Drop everything still queued, give renders already running
                    # a moment, then end the workers: a big shape can take many
                    # seconds and the user asked to stop now. Cache files are
                    # written atomically, so nothing half-written is left.
                    for fut in pending:
                        fut.cancel()
                    pending = {fut for fut in pending if not fut.cancelled()}
                    if pending:
                        wait(pending, timeout=1.0)
                        _terminate_workers(pool)
                    break
                if not pending:
                    break
                finished, pending = wait(pending, timeout=0.5, return_when=FIRST_COMPLETED)
                for fut in finished:
                    try:
                        item, status, detail = fut.result()
                    except Exception as exc:             # worker process died
                        item, status, detail = ("?", "?", "?"), "error", str(exc)
                    summary.done += 1
                    summary.counts[status] += 1
                    if status == "error":
                        summary.errors.append((item, detail))
                        self._logger.warning(f"Preview cache: {item[1]} failed — {detail}")
                    if progress:
                        progress(summary.done, summary.total, item[1])
                if cancel.is_set() and not pending:
                    break
            if cancel.is_set():
                summary.cancelled = True
                pool.shutdown(wait=True, cancel_futures=True)
        return summary


def _terminate_workers(pool: ProcessPoolExecutor) -> None:
    """End the pool's worker processes (ProcessPoolExecutor has no public way
    to do this before Python 3.14's terminate_workers)."""
    terminate = getattr(pool, "terminate_workers", None)
    if terminate:
        terminate()
        return
    for process in list((getattr(pool, "_processes", None) or {}).values()):
        try:
            process.terminate()
        except Exception:
            pass
