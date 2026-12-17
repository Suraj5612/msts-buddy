from __future__ import annotations

import threading
import time
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import numpy as np

from core.shape_renderer import render_mesh
from core.shape_scene import GpuScene, build_gpu_scene
from models.shape import ShapeMesh, TextureImage
from services.logger_service import LoggerService
from services.mesh_cache import MeshCache
from services.preview_cache import PreviewCache
from services.shape_service import ShapeError, ShapeLocator, load_shape
from services.shape_loader import load_shape_isolated
from services.texture_decoder import TextureError, load_texture

# Hero view: TSRE-style low 3/4 view, nose toward the viewer on the left.
HERO_W, HERO_H = 800, 450
HERO_YAW, HERO_PITCH = -35.0, 12.0
MAX_TRIS = 150_000                    # LOD budget shared by every view of a shape
TEXTURE_PX = 512
GPU_TEXTURE_PX = 1024                 # sharper textures for the zoomable 3D view

# Side view for the consist strip: fixed scale and baseline so every unit lines up.
SIDE_PPM = 26.0                       # pixels per metre
SIDE_Y_RANGE = (-0.45, 4.9)           # metres above rail

# Drawing a detailed loco needs hundreds of MB for a moment, so only this many
# pictures are drawn at once: a consist full of them must not use up the memory.
_RENDERS_AT_ONCE = 2

_TEXTURE_CACHE_BYTES = 256 * 1024 * 1024    # decoded textures kept for the next stock

_MEM_CACHE = 48
_MESH_CACHE = 16                      # parsed meshes (main + attached shapes) shared by hero/side/flip


@dataclass
class ShapePreview:
    """One rendered stock picture: (H, W, 4) uint8 RGBA, transparent background."""
    image: np.ndarray
    triangles: int
    shape_file: str
    missing_textures: list[str] = field(default_factory=list)
    length_m: float = 0.0
    draft: bool = False        # True for the quick low-quality first pass


class ShapePreviewer:
    """Renders static textured pictures of engines/wagons from their .s shapes.

    Safe to call from worker threads. Three cache layers keep it quick:
    an in-memory LRU, a persistent on-disk PNG cache (survives restarts), and a
    texture cache; textures for one shape decode in parallel."""

    def __init__(self, file_service, logger: LoggerService, persist_meshes: bool = True) -> None:
        self._locator = ShapeLocator(file_service)
        self._logger = logger
        self._disk = PreviewCache()
        # parsed meshes on disk make re-opening a heavy shape near-instant; the
        # bulk image-cache builder turns this off so it doesn't fill the disk
        self._mesh_disk = MeshCache() if persist_meshes else None
        self._lock = threading.Lock()
        self._mem: OrderedDict[tuple, ShapePreview] = OrderedDict()
        self._textures: OrderedDict[tuple[str, int], TextureImage | None] = OrderedDict()
        self._texture_bytes = 0
        self._info: dict[tuple, dict[str, str]] = {}
        self._meshes: OrderedDict[str, ShapeMesh] = OrderedDict()
        self._mesh_locks: dict[str, threading.Lock] = {}   # shape -> held while it loads
        # The bulk builder already runs in worker processes of its own.
        self._load_shape = load_shape_isolated if persist_meshes else load_shape
        self._render_slots = threading.Semaphore(_RENDERS_AT_ONCE)
        self._pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="tex")

    # ── keys / memory cache ──────────────────────────────────────────────

    @staticmethod
    def _key(view: str, kind: str, name: str, folder: str, flip: bool = False) -> tuple:
        return view, kind, name.casefold(), folder.casefold(), flip

    def _mem_get(self, key: tuple) -> ShapePreview | None:
        with self._lock:
            hit = self._mem.get(key)
            if hit is not None:
                self._mem.move_to_end(key)
            return hit

    def _mem_put(self, key: tuple, preview: ShapePreview) -> None:
        with self._lock:
            self._mem[key] = preview
            while len(self._mem) > _MEM_CACHE:
                self._mem.popitem(last=False)

    # ── public API ───────────────────────────────────────────────────────

    def info(self, kind: str, name: str, folder: str) -> dict[str, str]:
        key = (kind, name.casefold(), folder.casefold())
        with self._lock:
            cached = self._info.get(key)
        if cached is not None:
            return cached
        try:
            info = self._locator.stock_info(kind, name, folder)
        except Exception as exc:  # info is cosmetic — never let it break a preview
            self._logger.warning(f"Preview info for {name}: {exc}")
            info = {"Dir Name": folder}
        with self._lock:
            self._info[key] = info
        return info

    def peek(self, kind: str, name: str, folder: str) -> ShapePreview | None:
        """Hero preview from memory or disk if one exists (cheap enough for the UI thread)."""
        return self._peek("hero", kind, name, folder, False)

    def peek_side(self, kind: str, name: str, folder: str, flip: bool = False) -> ShapePreview | None:
        return self._peek("side", kind, name, folder, flip)

    def peek_memory(self, kind: str, name: str, folder: str) -> ShapePreview | None:
        """Like peek() but only the in-memory cache — never touches the disk, so it
        is safe to call from the UI thread on every selection change."""
        return self._mem_get(self._key("hero", kind, name, folder, False))

    def peek_side_memory(self, kind: str, name: str, folder: str, flip: bool = False) -> ShapePreview | None:
        return self._mem_get(self._key("side", kind, name, folder, flip))

    def render(
        self, kind: str, name: str, folder: str,
        on_draft: Callable[[ShapePreview], None] | None = None,
    ) -> ShapePreview:
        """Hero (3/4 view) preview. `on_draft` receives a fast low-quality first
        pass, when one is worthwhile, before the final image is returned."""
        hit = self._peek("hero", kind, name, folder, False)
        if hit is not None:
            return hit
        shape_path, mesh, textures, missing = self._prepare(kind, name, folder)
        kwargs = dict(width=HERO_W, height=HERO_H, yaw_deg=HERO_YAW, pitch_deg=HERO_PITCH)
        if on_draft is not None and mesh.triangle_count < 80_000:
            draft = self._draw(mesh, textures, ss=1, **kwargs)
            on_draft(ShapePreview(draft, mesh.triangle_count, shape_path.name, missing, draft=True))
        image = self._draw(mesh, textures, **kwargs)
        preview = ShapePreview(image, mesh.triangle_count, shape_path.name, missing)
        self._store("hero", kind, name, folder, False, shape_path, preview)
        return preview

    def render_side(self, kind: str, name: str, folder: str, flip: bool = False) -> ShapePreview:
        """Side-on picture at a fixed pixels-per-metre scale for the consist strip.
        Front (+Z) faces left; `flip` shows the unit reversed, from the other side."""
        hit = self._peek("side", kind, name, folder, flip)
        if hit is not None:
            return hit
        shape_path, mesh, textures, missing = self._prepare(kind, name, folder)
        image = self._draw(mesh, textures, yaw_deg=90.0 if flip else -90.0, pitch_deg=0.0,
                           ppm=SIDE_PPM, y_range=SIDE_Y_RANGE)
        preview = ShapePreview(image, mesh.triangle_count, shape_path.name, missing,
                               length_m=image.shape[1] / SIDE_PPM)
        self._store("side", kind, name, folder, flip, shape_path, preview)
        return preview

    def load_scene(self, kind: str, name: str, folder: str) -> GpuScene:
        """Mesh + textures packed for the interactive OpenGL view (worker thread)."""
        shape_path, mesh, textures, missing = self._prepare(kind, name, folder, GPU_TEXTURE_PX)
        return build_gpu_scene(mesh, textures, shape_path.name, missing)

    def is_cached(self, kind: str, name: str, folder: str) -> bool:
        """True if both the hero and the (unflipped) side picture are already on disk.
        Never decodes an image, so a bulk build can skip finished stock cheaply."""
        shape_path = self._locator.find_shape(kind, name, folder)
        if shape_path is None:
            return False
        extra = self._attachment_sig(kind, name, folder)
        return all(self._disk.exists(self._disk.key(shape_path, view, *self._view_params(view, False), extra))
                   for view in ("hero", "side"))

    @property
    def disk_cache(self) -> PreviewCache:
        return self._disk

    def clear_cache(self) -> None:
        with self._lock:
            self._mem.clear()
            self._textures.clear()
            self._texture_bytes = 0
            self._info.clear()
            self._meshes.clear()
        self._locator.clear_cache()

    @property
    def mesh_cache(self) -> MeshCache | None:
        return self._mesh_disk

    # ── internals ────────────────────────────────────────────────────────

    def _draw(self, mesh: ShapeMesh, textures: list[TextureImage | None], **kwargs) -> np.ndarray:
        with self._render_slots:
            return render_mesh(mesh, textures, **kwargs)

    def _view_params(self, view: str, flip: bool) -> tuple:
        if view == "hero":
            return (HERO_W, HERO_H, HERO_YAW, HERO_PITCH)
        return (SIDE_PPM, SIDE_Y_RANGE, flip)

    def _peek(self, view: str, kind: str, name: str, folder: str, flip: bool) -> ShapePreview | None:
        key = self._key(view, kind, name, folder, flip)
        hit = self._mem_get(key)
        if hit is not None:
            return hit
        shape_path = self._locator.find_shape(kind, name, folder)
        if shape_path is None:
            return None
        image = self._disk.load(self._disk.key(shape_path, view, *self._view_params(view, flip),
                                               self._attachment_sig(kind, name, folder)))
        if image is None:
            return None
        length = image.shape[1] / SIDE_PPM if view == "side" else 0.0
        preview = ShapePreview(image, 0, shape_path.name, [], length)
        self._mem_put(key, preview)
        return preview

    def _store(self, view: str, kind: str, name: str, folder: str, flip: bool,
               shape_path: Path, preview: ShapePreview) -> None:
        self._mem_put(self._key(view, kind, name, folder, flip), preview)
        self._disk.save(self._disk.key(shape_path, view, *self._view_params(view, flip),
                                       self._attachment_sig(kind, name, folder)), preview.image)
        if preview.missing_textures and view == "hero":
            self._logger.warning(f"Preview of {name}: missing texture(s) {', '.join(preview.missing_textures)}")

    def _mesh(self, shape_path: Path) -> ShapeMesh:
        key = str(shape_path).casefold()
        with self._lock:
            loading = self._mesh_locks.setdefault(key, threading.Lock())
        with loading:        # several views of one shape: load it only once
            return self._load_mesh(key, shape_path)

    def _load_mesh(self, key: str, shape_path: Path) -> ShapeMesh:
        with self._lock:
            mesh = self._meshes.get(key)
            if mesh is not None:
                self._meshes.move_to_end(key)
                return mesh
        disk_key = self._mesh_disk.key(shape_path, MAX_TRIS) if self._mesh_disk else None
        mesh = self._mesh_disk.load(disk_key) if disk_key else None
        if mesh is None:
            t0 = time.perf_counter()
            mesh = self._load_shape(shape_path, MAX_TRIS)
            if disk_key and MeshCache.worth_saving(time.perf_counter() - t0):
                self._mesh_disk.save(disk_key, mesh)
        with self._lock:
            self._meshes[key] = mesh
            while len(self._meshes) > _MESH_CACHE:
                self._meshes.popitem(last=False)
        return mesh

    def _attachment_sig(self, kind: str, name: str, folder: str) -> str:
        """Identifies the attached shapes (and their file versions) for cache keys."""
        parts = []
        stock_dir = self._locator.stock_dir(folder)
        for a in self._locator.find_attachments(kind, name, folder):
            if a.path.parent != stock_dir:
                # Pictures saved before "//Boards/x.ace" textures were found show
                # grey boards; the tag makes just those stock render again.
                parts.append("subfolder-textures")
            try:
                st = a.path.stat()
                stamp = f"{st.st_mtime_ns}:{st.st_size}"
            except OSError:
                stamp = "?"
            parts.append(f"{str(a.path).casefold()}@{stamp}@{a.offset}@{a.flip}")
        return ";".join(parts)

    def _prepare(self, kind: str, name: str, folder: str, tex_px: int = TEXTURE_PX):
        """Main shape plus every FreightAnimStatic attachment, merged into one
        mesh. Each part's textures are resolved against its own folder."""
        shape_path = self._locator.find_shape(kind, name, folder)
        if shape_path is None:
            raise ShapeError(
                f"The shape (.s) file for {name} is missing from your install, "
                f"so it can't be previewed (the stock itself may be broken in-game too)"
            )
        mesh = self._mesh(shape_path)
        if mesh.triangle_count < 8:
            raise ShapeError("Placeholder shape (AI-only stock with no visible model)")
        textures, missing = self._load_textures(shape_path, mesh, tex_px)

        parts = [mesh]
        for att in self._locator.find_attachments(kind, name, folder):
            try:
                sub = self._mesh(att.path)
            except Exception as exc:          # a broken add-on must not kill the preview
                self._logger.warning(f"Preview of {name}: cannot load attached shape {att.path.name}: {exc}")
                continue
            if sub.triangle_count == 0:
                continue
            pos = sub.positions
            if att.flip:                      # Open Rails Flip(): 180 deg about Y
                pos = pos * np.array([-1.0, 1.0, -1.0], dtype=pos.dtype)
            if any(att.offset):
                pos = pos + np.array(att.offset, dtype=pos.dtype)
            sub_tex, sub_missing = self._load_textures(att.path, sub, tex_px, shape_path.parent)
            slot = np.where(sub.tex_slot >= 0, sub.tex_slot + len(textures), -1).astype(sub.tex_slot.dtype)
            parts.append(ShapeMesh(pos, sub.uvs, slot, sub.alpha_test, list(sub.texture_files)))
            textures = textures + sub_tex
            missing = missing + [m for m in sub_missing if m not in missing]

        if len(parts) > 1:
            mesh = ShapeMesh(
                positions=np.concatenate([p.positions for p in parts]),
                uvs=np.concatenate([p.uvs for p in parts]),
                tex_slot=np.concatenate([p.tex_slot for p in parts]),
                alpha_test=np.concatenate([p.alpha_test for p in parts]),
                texture_files=[f for p in parts for f in p.texture_files],
            )
        return shape_path, mesh, textures, missing

    def _load_textures(self, shape_path: Path, mesh: ShapeMesh, tex_px: int,
                       stock_dir: Path | None = None) -> tuple[list[TextureImage | None], list[str]]:
        missing: list[str] = []
        futures = []
        for image_name in mesh.texture_files:
            tex_path = self._locator.find_texture(shape_path, image_name, stock_dir)
            if tex_path is None:
                futures.append((image_name, None))
            else:
                futures.append((image_name, self._pool.submit(self._load_texture, tex_path, tex_px)))
        textures: list[TextureImage | None] = []
        for image_name, fut in futures:
            tex = fut.result() if fut is not None else None
            if tex is None:
                missing.append(image_name)
            textures.append(tex)
        return textures, missing

    def _load_texture(self, path: Path, tex_px: int) -> TextureImage | None:
        key = (str(path).casefold(), tex_px)
        with self._lock:
            if key in self._textures:
                self._textures.move_to_end(key)
                return self._textures[key]
        try:
            tex = load_texture(path, tex_px)
        except (TextureError, OSError, ValueError, IndexError) as exc:
            self._logger.warning(f"Preview: cannot decode texture {path.name}: {exc}")
            tex = None
        with self._lock:
            if key not in self._textures:        # another thread may have loaded it too
                self._textures[key] = tex
                self._texture_bytes += tex.rgba.nbytes if tex is not None else 0
            while self._texture_bytes > _TEXTURE_CACHE_BYTES:
                _key, old = self._textures.popitem(last=False)     # least recently used
                self._texture_bytes -= old.rgba.nbytes if old is not None else 0
        return tex
