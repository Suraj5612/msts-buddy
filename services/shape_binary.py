"""Reader for the binary ("JINX0s1b") Simis shape encoding.

After the optional zlib layer, the stream is a tree of tagged blocks:

    u32 token | u32 length | u8 label-chars (+ UTF-16 label) | payload

`length` counts everything after the 8-byte header, label included. Whether a
block's payload is raw data or child blocks, and whether children follow a
leading u32 count, depends on the token — so this reader is token-directed.
Token numbers and field layouts below were established by walking real files
in the order the text format documents (shape_header, volumes, …, points,
uv_points, …, lod_controls) and checking counts/sizes against the text grammar.

Output is the same `RawShape` the text parser produces."""
from __future__ import annotations

import struct

import numpy as np

from services.shape_service import (
    RawPrimState, RawShape, RawSubObject, ShapeError,
)

# top-level shape children
T_SHAPE, T_POINTS, T_UV_POINTS = 71, 7, 9
T_SHADER_NAMES, T_MATRICES, T_IMAGES, T_TEXTURES = 72, 66, 14, 16
T_VTX_STATES, T_PRIM_STATES, T_LOD_CONTROLS = 47, 55, 31
# lod tree
T_DISTANCE_LEVELS, T_DISTANCE_LEVEL, T_DL_HEADER, T_HIERARCHY = 36, 37, 34, 67
T_SUB_OBJECTS, T_SUB_OBJECT, T_VERTICES, T_PRIMITIVES = 38, 39, 50, 53
T_PRIM_STATE_IDX, T_INDEXED_TRILIST, T_VERTEX_IDXS = 56, 60, 63
T_TEX_IDXS = 61


class _Reader:
    def __init__(self, buf: bytes) -> None:
        self.buf = buf

    def data_start(self, payload_start: int) -> int:
        """Skip the label (u8 char count + UTF-16 chars) at the start of a payload."""
        return payload_start + 1 + 2 * self.buf[payload_start]

    def blocks(self, start: int, end: int):
        """Yield (token, payload_start, end) for each block in [start, end)."""
        buf, p = self.buf, start
        while p < end:
            if p + 9 > end:
                raise ShapeError("Corrupt shape (truncated block header)")
            tok, ln = struct.unpack_from("<II", buf, p)
            if ln < 1 or p + 8 + ln > end:
                raise ShapeError("Corrupt shape (bad block length)")
            yield tok, p + 8, p + 8 + ln
            p += 8 + ln

    def children(self, payload_start: int, end: int, has_count: bool) -> list[tuple[int, int, int]]:
        s = self.data_start(payload_start) + (4 if has_count else 0)
        return list(self.blocks(s, end))

    def string(self, payload_start: int) -> str:
        s = self.data_start(payload_start)
        n = struct.unpack_from("<H", self.buf, s)[0]
        return self.buf[s + 2: s + 2 + 2 * n].decode("utf-16-le", errors="replace")


def _float_blocks(r: _Reader, kids: list[tuple[int, int, int]], n: int) -> np.ndarray:
    """Gather the first n floats of each block's data into an (N, n) array."""
    if not kids:
        return np.zeros((0, n), np.float32)
    raw = np.frombuffer(r.buf, dtype=np.uint8)
    starts = np.array([r.data_start(ps) for _t, ps, _e in kids], dtype=np.int64)
    idx = starts[:, None] + np.arange(4 * n)[None, :]
    return np.ascontiguousarray(raw[idx]).view("<f4").reshape(len(kids), n)


def _level_tri_count(r: _Reader, dl_ps: int, dl_e: int) -> int:
    """Triangle count of one distance level, read from index-list headers only."""
    total = 0
    for t, ps, e in r.children(dl_ps, dl_e, False):
        if t != T_SUB_OBJECTS:
            continue
        for _t, so_ps, so_e in r.children(ps, e, True):
            for t2, ps2, e2 in r.children(so_ps, so_e, False):
                if t2 != T_PRIMITIVES:
                    continue
                for pt, pps, pe in r.children(ps2, e2, True):
                    if pt != T_INDEXED_TRILIST:
                        continue
                    for it, ips, _ie in r.children(pps, pe, False):
                        if it == T_VERTEX_IDXS:
                            total += struct.unpack_from("<I", r.buf, r.data_start(ips))[0] // 3
    return total


def parse_binary_shape(inner: bytes, max_tris: int | None = None) -> RawShape:
    r = _Reader(inner)
    body_start = 16  # "JINX0s1b______\r\n"
    top = list(r.blocks(body_start, len(inner)))
    shape = next((b for b in top if b[0] == T_SHAPE), None)
    if not shape:
        raise ShapeError("Binary shape has no shape block")
    sections = {t: (ps, e) for t, ps, e in r.children(shape[1], shape[2], False)}

    def kids(token: int, has_count: bool = True):
        if token not in sections:
            return []
        return r.children(*sections[token], has_count)

    points = _float_blocks(r, kids(T_POINTS), 3)
    uvs = _float_blocks(r, kids(T_UV_POINTS), 2)

    matrices = []
    for _t, ps, e in kids(T_MATRICES):
        d = r.data_start(ps)
        matrices.append(np.array(struct.unpack_from("<12f", r.buf, d), dtype=np.float64))
    images = [r.string(ps) for _t, ps, _e in kids(T_IMAGES)]
    textures = [struct.unpack_from("<I", r.buf, r.data_start(ps))[0] for _t, ps, _e in kids(T_TEXTURES)]
    shader_names = [r.string(ps) for _t, ps, _e in kids(T_SHADER_NAMES)]
    vtx_state_matrix = [struct.unpack_from("<2I", r.buf, r.data_start(ps))[1]
                        for _t, ps, _e in kids(T_VTX_STATES)]

    prim_states: list[RawPrimState] = []
    for _t, ps, e in kids(T_PRIM_STATES):
        d = r.data_start(ps)
        _flags, shader = struct.unpack_from("<2I", r.buf, d)
        tok, ln = struct.unpack_from("<II", r.buf, d + 8)
        tex_ds = r.data_start(d + 16)
        count = struct.unpack_from("<I", r.buf, tex_ds)[0]
        tex = list(struct.unpack_from(f"<{count}I", r.buf, tex_ds + 4)) if tok == T_TEX_IDXS else []
        after = d + 16 + ln
        _zbias, vtx_state, alpha = struct.unpack_from("<fII", r.buf, after)
        prim_states.append(RawPrimState(shader, tex, vtx_state, alpha))

    # ── LOD: first control, first (highest-detail) distance level ──────────
    lod_controls = kids(T_LOD_CONTROLS)
    if not lod_controls:
        raise ShapeError("Shape has no geometry (no lod_controls)")
    _t, lc_ps, lc_e = lod_controls[0]
    dls = next((b for b in r.children(lc_ps, lc_e, False) if b[0] == T_DISTANCE_LEVELS), None)
    if not dls:
        raise ShapeError("Shape has no distance levels")
    levels = r.children(dls[1], dls[2], True)
    if not levels:
        raise ShapeError("Shape has no distance levels")
    chosen = levels[0]
    if max_tris is not None and len(levels) > 1:
        chosen = next((lv for lv in levels if _level_tri_count(r, lv[1], lv[2]) <= max_tris), levels[-1])
    _t, dl_ps, dl_e = chosen
    dl_kids = r.children(dl_ps, dl_e, False)

    parents: list[int] = []
    for t, ps, e in dl_kids:
        if t == T_DL_HEADER:
            for t2, ps2, _e2 in r.children(ps, e, False):
                if t2 == T_HIERARCHY:
                    d = r.data_start(ps2)
                    n = struct.unpack_from("<I", r.buf, d)[0]
                    parents = list(struct.unpack_from(f"<{n}i", r.buf, d + 4))

    subs: list[RawSubObject] = []
    sub_objects = next((b for b in dl_kids if b[0] == T_SUB_OBJECTS), None)
    if sub_objects:
        for _t, so_ps, so_e in r.children(sub_objects[1], sub_objects[2], True):
            vertices = np.zeros((0, 2), np.int64)
            prims: list[tuple[int, np.ndarray]] = []
            for t, ps, e in r.children(so_ps, so_e, False):
                if t == T_VERTICES:
                    rows = []
                    for _vt, vps, _ve in r.children(ps, e, True):
                        d = r.data_start(vps)
                        _f, pidx, _n, _c1, _c2 = struct.unpack_from("<5I", r.buf, d)
                        uv = -1
                        if _ve - d > 20 + 8:
                            cd = r.data_start(d + 28)
                            if struct.unpack_from("<I", r.buf, cd)[0] > 0:
                                uv = struct.unpack_from("<I", r.buf, cd + 4)[0]
                        rows.append((pidx, uv))
                    vertices = np.array(rows, dtype=np.int64).reshape(-1, 2)
                elif t == T_PRIMITIVES:
                    cur_state = -1
                    for pt, pps, pe in r.children(ps, e, True):
                        if pt == T_PRIM_STATE_IDX:
                            cur_state = struct.unpack_from("<I", r.buf, r.data_start(pps))[0]
                        elif pt == T_INDEXED_TRILIST:
                            for it, ips, ie in r.children(pps, pe, False):
                                if it == T_VERTEX_IDXS:
                                    d = r.data_start(ips)
                                    n = struct.unpack_from("<I", r.buf, d)[0]
                                    idx = np.frombuffer(r.buf, dtype="<u4", count=n, offset=d + 4)
                                    idx = idx[: (n // 3) * 3].astype(np.int64)
                                    if idx.size and cur_state >= 0:
                                        prims.append((cur_state, idx))
            subs.append(RawSubObject(vertices, prims))

    return RawShape(points, uvs, matrices, images, textures, shader_names,
                    vtx_state_matrix, prim_states, parents, subs)
