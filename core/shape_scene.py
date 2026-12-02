"""GPU-ready packing of a ShapeMesh for the interactive (OpenGL) preview.

Pure numpy, no Qt/GL: the heavy array work runs on a worker thread and the UI
thread only uploads the finished buffers.

Vertex layout (interleaved float32, 8 per vertex):
    x y z      shape-space position (MSTS: left-handed, +Z = front of the unit)
    u v        texture coords (v=0 is the TOP image row)
    nx ny nz   flat per-triangle normal (shape space)

Triangles are sorted so that each (texture slot, alpha-test) pair is one
contiguous `DrawBatch` → one draw call per batch."""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from models.shape import ShapeMesh, TextureImage

FLOATS_PER_VERTEX = 8


@dataclass
class DrawBatch:
    first: int          # first vertex
    count: int          # vertex count (3 per triangle)
    slot: int           # index into GpuScene.textures, -1 = untextured
    alpha_test: bool


@dataclass
class GpuScene:
    vertices: np.ndarray                      # (N*8,) float32, contiguous
    batches: list[DrawBatch]
    textures: list[TextureImage | None]
    center: tuple[float, float, float]        # bbox centre, shape space
    radius: float                             # half bbox diagonal
    triangles: int
    bbox_min: tuple[float, float, float] = (0.0, 0.0, 0.0)
    bbox_max: tuple[float, float, float] = (0.0, 0.0, 0.0)
    shape_file: str = ""
    missing_textures: list[str] = field(default_factory=list)


def build_gpu_scene(mesh: ShapeMesh, textures: list[TextureImage | None],
                    shape_file: str = "", missing: list[str] | None = None) -> GpuScene:
    P = mesh.positions.astype(np.float32)                 # (T,3,3)
    T = P.shape[0]

    n = np.cross(P[:, 1] - P[:, 0], P[:, 2] - P[:, 0])
    n /= np.maximum(np.linalg.norm(n, axis=1), 1e-12)[:, None]

    slot = mesh.tex_slot.astype(np.int64).copy()
    # a slot whose texture failed to load is drawn untextured
    for s, tex in enumerate(textures):
        if tex is None:
            slot[slot == s] = -1
    cut = mesh.alpha_test.astype(bool).copy()
    has_alpha = np.array([bool(t is not None and t.has_alpha) for t in textures] + [False], dtype=bool)
    cut &= has_alpha[slot]                                # slot -1 → last entry (False)

    key = (slot + 1) * 2 + cut.astype(np.int64)
    order = np.argsort(key, kind="stable")
    P, uv, n, key = P[order], mesh.uvs[order].astype(np.float32), n[order], key[order]

    verts = np.empty((T, 3, FLOATS_PER_VERTEX), dtype=np.float32)
    verts[:, :, 0:3] = P
    verts[:, :, 3:5] = uv
    verts[:, :, 5:8] = n[:, None, :]

    batches: list[DrawBatch] = []
    if T:
        edges = np.nonzero(np.diff(key))[0] + 1
        starts = np.concatenate([[0], edges])
        ends = np.concatenate([edges, [T]])
        for lo, hi in zip(starts, ends):
            k = int(key[lo])
            batches.append(DrawBatch(int(lo) * 3, int(hi - lo) * 3, k // 2 - 1, bool(k & 1)))

    flat = P.reshape(-1, 3)
    lo_b, hi_b = flat.min(axis=0), flat.max(axis=0)
    center = (lo_b + hi_b) / 2
    radius = float(np.linalg.norm(hi_b - lo_b) / 2) or 1.0
    return GpuScene(
        vertices=np.ascontiguousarray(verts.reshape(-1)),
        batches=batches,
        textures=textures,
        center=(float(center[0]), float(center[1]), float(center[2])),
        radius=radius,
        bbox_min=tuple(float(x) for x in lo_b),
        bbox_max=tuple(float(x) for x in hi_b),
        triangles=T,
        shape_file=shape_file,
        missing_textures=list(missing or []),
    )
