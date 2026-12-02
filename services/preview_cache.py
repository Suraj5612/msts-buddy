"""On-disk cache of rendered preview images (PNG, RGBA).

Rendering a heavy shape takes seconds but the picture only changes if the
shape file does, so finished images are keyed by the shape's path, mtime and
size plus the view parameters and kept under <app root>/cache/previews. A
second visit — even in a later session — is a ~5 ms file read."""
from __future__ import annotations

import hashlib
import os
import threading
from pathlib import Path

import numpy as np
from PySide6.QtGui import QImage

from services.app_paths import app_root

_VERSION = "v8"                       # bump when rendering output changes
_MAX_BYTES = 3 * 1024 * 1024 * 1024        # a full TRAINSET is ~1 GB; trim only past this
_TARGET_BYTES = int(2.4 * 1024 * 1024 * 1024)
_EXT = ".webp"                              # keeps alpha at ~1/4 the size of PNG
_QUALITY = 90


class PreviewCache:
    def __init__(self, directory: Path | None = None) -> None:
        self._dir = directory or (app_root() / "cache" / "previews")
        self._lock = threading.Lock()
        self._pruned = False

    def key(self, shape_path: Path, *parts: object) -> str:
        try:
            st = shape_path.stat()
            stamp = f"{st.st_mtime_ns}:{st.st_size}"
        except OSError:
            stamp = "?"
        raw = "|".join([_VERSION, str(shape_path).casefold(), stamp, *map(str, parts)])
        return hashlib.sha1(raw.encode("utf-8", "replace")).hexdigest()

    def exists(self, key: str) -> bool:
        return (self._dir / f"{key}{_EXT}").exists()

    def stats(self) -> tuple[int, int]:
        """(image count, total bytes) currently on disk."""
        files = list(self._dir.glob(f"*{_EXT}")) if self._dir.exists() else []
        total = 0
        for f in files:
            try:
                total += f.stat().st_size
            except OSError:
                pass
        return len(files), total

    def clear(self) -> int:
        """Delete every cached image; returns how many were removed."""
        removed = 0
        if self._dir.exists():
            for f in list(self._dir.iterdir()):
                try:
                    f.unlink()
                    removed += 1
                except OSError:
                    pass
        return removed

    def load(self, key: str) -> np.ndarray | None:
        path = self._dir / f"{key}{_EXT}"
        if not path.exists():
            return None
        img = QImage(str(path))
        if img.isNull():
            return None
        img = img.convertToFormat(QImage.Format.Format_RGBA8888)
        h, w = img.height(), img.width()
        buf = np.frombuffer(img.constBits(), dtype=np.uint8, count=img.sizeInBytes())
        return buf.reshape(h, img.bytesPerLine())[:, : w * 4].reshape(h, w, 4).copy()

    def save(self, key: str, image: np.ndarray) -> None:
        try:
            self._dir.mkdir(parents=True, exist_ok=True)
            h, w = image.shape[:2]
            qimg = QImage(np.ascontiguousarray(image).data, w, h, w * 4, QImage.Format.Format_RGBA8888)
            tmp = self._dir / f"{key}.tmp{threading.get_ident()}"
            if qimg.save(str(tmp), "WEBP", _QUALITY):
                os.replace(tmp, self._dir / f"{key}{_EXT}")
            self._prune_once()
        except OSError:
            pass  # cache is best-effort

    def _prune_once(self) -> None:
        with self._lock:
            if self._pruned:
                return
            self._pruned = True
        files = [(p.stat().st_mtime, p.stat().st_size, p) for p in self._dir.glob(f"*{_EXT}")]
        total = sum(s for _m, s, _p in files)
        if total <= _MAX_BYTES:
            return
        for _m, size, path in sorted(files):          # oldest first
            try:
                path.unlink()
            except OSError:
                continue
            total -= size
            if total <= _TARGET_BYTES:
                break
