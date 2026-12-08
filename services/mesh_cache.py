"""On-disk cache of parsed shape meshes (uncompressed .npz).

Parsing a big .s file is the slow part of opening the 3D preview (a 347 MB
text shape takes ~8 s), while reading the parsed arrays back is a fraction
of a second. Meshes are keyed like the preview image cache: shape path +
mtime + size + LOD budget, so editing or replacing a shape invalidates it.

Only shapes that were actually slow to parse are stored (small ones parse
faster than they load), and the folder is trimmed oldest-first past a cap."""
from __future__ import annotations

import hashlib
import os
import threading
from pathlib import Path

import numpy as np

from models.shape import ShapeMesh
from services.app_paths import app_root

_VERSION = "m2"                              # bump when ShapeMesh content changes
_EXT = ".npz"
_MIN_PARSE_SECONDS = 0.5                     # don't bother caching quick shapes
_MAX_BYTES = int(1.5 * 1024 ** 3)
_TARGET_BYTES = int(1.2 * 1024 ** 3)


class MeshCache:
    def __init__(self, directory: Path | None = None) -> None:
        self._dir = directory or (app_root() / "cache" / "meshes")
        self._lock = threading.Lock()

    @staticmethod
    def worth_saving(parse_seconds: float) -> bool:
        return parse_seconds >= _MIN_PARSE_SECONDS

    def key(self, shape_path: Path, max_tris: int | None) -> str | None:
        try:
            st = shape_path.stat()
        except OSError:
            return None
        raw = "|".join([_VERSION, str(shape_path).casefold(), str(st.st_mtime_ns),
                        str(st.st_size), str(max_tris)])
        return hashlib.sha1(raw.encode("utf-8", "replace")).hexdigest()

    def load(self, key: str) -> ShapeMesh | None:
        path = self._dir / f"{key}{_EXT}"
        if not path.exists():
            return None
        try:
            with np.load(path, allow_pickle=False) as z:
                mesh = ShapeMesh(
                    positions=z["positions"],
                    uvs=z["uvs"],
                    tex_slot=z["tex_slot"],
                    alpha_test=z["alpha_test"],
                    texture_files=[str(s) for s in z["texture_files"]],
                )
            os.utime(path)                   # mark recently used for pruning
            return mesh
        except (OSError, ValueError, KeyError):
            try:
                path.unlink()                # corrupt / partial file — drop it
            except OSError:
                pass
            return None

    def save(self, key: str, mesh: ShapeMesh) -> None:
        try:
            self._dir.mkdir(parents=True, exist_ok=True)
            tmp = self._dir / f"{key}.tmp{threading.get_ident()}{_EXT}"
            np.savez(
                tmp,
                positions=mesh.positions,
                uvs=mesh.uvs,
                tex_slot=mesh.tex_slot,
                alpha_test=mesh.alpha_test,
                texture_files=np.array(mesh.texture_files, dtype=str),
            )
            os.replace(tmp, self._dir / f"{key}{_EXT}")
            self._prune()
        except OSError:
            pass                             # cache is best-effort

    def stats(self) -> tuple[int, int]:
        files = list(self._dir.glob(f"*{_EXT}")) if self._dir.exists() else []
        return len(files), sum(f.stat().st_size for f in files)

    def clear(self) -> int:
        removed = 0
        if self._dir.exists():
            for f in list(self._dir.iterdir()):
                try:
                    f.unlink()
                    removed += 1
                except OSError:
                    pass
        return removed

    def _prune(self) -> None:
        with self._lock:
            try:
                files = [(p.stat().st_mtime, p.stat().st_size, p) for p in self._dir.glob(f"*{_EXT}")]
            except OSError:
                return
            total = sum(s for _m, s, _p in files)
            if total <= _MAX_BYTES:
                return
            for _m, size, path in sorted(files):     # oldest first
                try:
                    path.unlink()
                except OSError:
                    continue
                total -= size
                if total <= _TARGET_BYTES:
                    break
