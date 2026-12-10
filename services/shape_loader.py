"""Parses big .s shapes in helper processes.

A text shape can be hundreds of MB. Parsing one inside the app holds Python's
global lock for seconds, so the window stops responding however many threads
are used, and a few at once can exhaust the memory and take the app down."""
from __future__ import annotations

import multiprocessing
import os
import threading
from concurrent.futures import CancelledError, ProcessPoolExecutor
from concurrent.futures.process import BrokenProcessPool
from pathlib import Path

from models.shape import ShapeMesh
from services.shape_service import ShapeError, load_shape

_BIG_BYTES = 8 * 1024 * 1024       # smaller shapes parse in a fraction of a second
_WORKERS = 2                       # also limits how many big shapes are in memory

_lock = threading.Lock()
_pool: ProcessPoolExecutor | None = None
_closed = False


def _exit_with_parent() -> None:
    parent = multiprocessing.parent_process()
    if parent is not None:
        parent.join()
        os._exit(1)


def _init_worker() -> None:
    # If the app dies, don't linger (and keep its files locked).
    threading.Thread(target=_exit_with_parent, daemon=True).start()
    try:                           # below-normal priority: the app comes first
        import ctypes
        ctypes.windll.kernel32.SetPriorityClass(ctypes.windll.kernel32.GetCurrentProcess(), 0x4000)
    except Exception:
        pass


def _load(path: str, max_tris: int | None) -> ShapeMesh:
    return load_shape(Path(path), max_tris)


def load_shape_isolated(path: Path, max_tris: int | None = None) -> ShapeMesh:
    """Like load_shape(), but a big file is parsed in a helper process. Blocks
    until it is done, so call it from a worker thread."""
    global _pool
    try:
        big = path.stat().st_size >= _BIG_BYTES
    except OSError:
        big = False                # load_shape reports it properly
    if not big:
        return load_shape(path, max_tris)
    pool = None
    try:
        with _lock:
            if _closed:
                raise ShapeError("The app is closing")
            if _pool is None:
                _pool = ProcessPoolExecutor(max_workers=_WORKERS, initializer=_init_worker)
            pool = _pool
            future = pool.submit(_load, str(path), max_tris)
        return future.result()
    except (BrokenProcessPool, CancelledError) as exc:
        # Not retried here: a shape that killed a helper could kill the app.
        with _lock:
            if _pool is pool:
                _pool = None       # the next shape gets fresh helpers
        raise ShapeError(f"{path.name} could not be loaded") from exc


def shutdown() -> None:
    """End the helpers at once (the app is closing)."""
    global _pool, _closed
    with _lock:
        _closed = True
        pool, _pool = _pool, None
    if pool is None:
        return
    for process in list((getattr(pool, "_processes", None) or {}).values()):
        try:
            process.terminate()
        except Exception:
            pass
    pool.shutdown(wait=False, cancel_futures=True)
