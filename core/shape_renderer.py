"""Pure-numpy software rasterizer that turns a ShapeMesh into one static image.

Deliberately no OpenGL: the app has no GPU code and this has to behave the same
on old MSTS-era Windows machines. Orthographic camera, z-buffer, nearest-
neighbour texture sampling, simple two-sided Lambert light, optional 2x
supersampling for edge smoothing.

Two framing modes:
  * fit  — scale the model to fill a width x height canvas (hero preview)
  * side — fixed pixels-per-metre and a fixed vertical range, canvas width
           follows the model length (consist strip: units line up like TSRE)

Triangles are rasterized in bounding-box-size buckets (all triangles whose
boxes quantise to the same KxK window are one array operation), so the number
of Python-level iterations stays small even for 300k-triangle shapes."""
from __future__ import annotations

import math

import numpy as np

from models.shape import ShapeMesh, TextureImage

_MAX_FRAGS = 1_500_000        # per-chunk candidate pixel budget (memory cap)
_MIN_DOUBLE_AREA = 1.2        # skip triangles smaller than ~0.6 px² (invisible)
_HEAVY_TRIS = 80_000          # above this, supersampling is dropped for speed


def _camera_basis(yaw_deg: float, pitch_deg: float) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    yaw, pitch = math.radians(yaw_deg), math.radians(pitch_deg)
    to_cam = np.array([math.sin(yaw) * math.cos(pitch), math.sin(pitch), math.cos(yaw) * math.cos(pitch)])
    f = -to_cam                                     # view direction
    up = np.array([0.0, 1.0, 0.0])
    right = np.cross(up, f)
    right /= np.linalg.norm(right)
    cam_up = np.cross(f, right)
    return right, cam_up, f


def _quantise(v: np.ndarray) -> np.ndarray:
    """Round box sizes up to a small set of bucket sizes: powers of two up to
    16 px, then multiples of 16 (keeps wasted candidate pixels low)."""
    v = np.maximum(v, 1)
    p2 = np.left_shift(1, np.ceil(np.log2(v)).astype(np.int64))
    return np.where(v <= 16, p2, ((v + 15) // 16) * 16)


def render_mesh(
    mesh: ShapeMesh,
    textures: list[TextureImage | None],
    width: int = 640,
    height: int = 360,
    yaw_deg: float = 35.0,
    pitch_deg: float = 18.0,
    *,
    ss: int | None = None,
    ppm: float | None = None,
    y_range: tuple[float, float] | None = None,
) -> np.ndarray:
    """Return an (H, W, 4) uint8 RGBA image (transparent background).

    With `ppm` (pixels per metre) the canvas is sized from the model instead of
    `width`/`height`; `y_range` fixes the vertical span in metres so several
    models rendered separately share one baseline."""
    if ss is None:
        ss = 2 if mesh.triangle_count < _HEAVY_TRIS else 1
    right, cam_up, fwd = _camera_basis(yaw_deg, pitch_deg)

    P = mesh.positions.astype(np.float64)            # (T,3,3)
    sx = P @ right
    sy = P @ cam_up
    sz = P @ fwd                                     # larger = farther

    x0, x1 = float(sx.min()), float(sx.max())
    if ppm is not None:
        ylo, yhi = y_range if y_range else (float(sy.min()), float(sy.max()))
        width = max(1, int(math.ceil((x1 - x0) * ppm)))
        height = max(1, int(math.ceil((yhi - ylo) * ppm)))
        W, H = width * ss, height * ss
        scale = ppm * ss
        px = (sx - x0) * scale
        py = (yhi - sy) * scale
    else:
        W, H = width * ss, height * ss
        y0, y1 = float(sy.min()), float(sy.max())
        span_x, span_y = max(x1 - x0, 1e-6), max(y1 - y0, 1e-6)
        scale = 0.92 * min(W / span_x, H / span_y)
        px = (sx - (x0 + x1) / 2) * scale + W / 2
        py = H / 2 - (sy - (y0 + y1) / 2) * scale    # screen y grows downward

    # per-triangle lighting from the geometric normal (two-sided)
    e1, e2 = P[:, 1] - P[:, 0], P[:, 2] - P[:, 0]
    n = np.cross(e1, e2)
    ln = np.linalg.norm(n, axis=1)
    n = n / np.maximum(ln, 1e-12)[:, None]
    light_dir = -fwd * 0.9 + right * -0.3 + cam_up * 0.5
    light_dir /= np.linalg.norm(light_dir)
    lambert = np.abs(n @ light_dir)
    light = (0.55 + 0.45 * lambert).astype(np.float32)

    # ── bucketed fragment generation ─────────────────────────────────────
    ax, ay = px[:, 0], py[:, 0]
    area = (px[:, 1] - ax) * (py[:, 2] - ay) - (px[:, 2] - ax) * (py[:, 1] - ay)
    minx = np.clip(np.floor(px.min(axis=1)).astype(np.int64), 0, W)
    maxx = np.clip(np.ceil(px.max(axis=1)).astype(np.int64), 0, W)
    miny = np.clip(np.floor(py.min(axis=1)).astype(np.int64), 0, H)
    maxy = np.clip(np.ceil(py.max(axis=1)).astype(np.int64), 0, H)
    bw, bh = maxx - minx, maxy - miny
    valid = (np.abs(area) > _MIN_DOUBLE_AREA) & (bw > 0) & (bh > 0)

    frag_pix, frag_depth, frag_tri, frag_b1, frag_b2 = [], [], [], [], []

    def emit(t: np.ndarray, X: np.ndarray, Y: np.ndarray, inside: np.ndarray) -> None:
        cx, cy = X + 0.5, Y + 0.5
        x_a, y_a = px[t, 0][:, None], py[t, 0][:, None]
        d = area[t][:, None]
        w1 = ((cx - x_a) * (py[t, 2][:, None] - y_a) - (px[t, 2][:, None] - x_a) * (cy - y_a)) / d
        w2 = ((px[t, 1][:, None] - x_a) * (cy - y_a) - (cx - x_a) * (py[t, 1][:, None] - y_a)) / d
        w0 = 1.0 - w1 - w2
        eps = -1e-4
        hit = inside & (w0 >= eps) & (w1 >= eps) & (w2 >= eps)
        ti, ki = np.nonzero(hit)
        if ti.size == 0:
            return
        tt = t[ti]
        W0, W1, W2 = w0[ti, ki], w1[ti, ki], w2[ti, ki]
        frag_pix.append(Y[ti, ki] * W + X[ti, ki])
        frag_depth.append(W0 * sz[tt, 0] + W1 * sz[tt, 1] + W2 * sz[tt, 2])
        frag_tri.append(tt)
        frag_b1.append(W1)
        frag_b2.append(W2)

    ids = np.nonzero(valid)[0]
    if ids.size:
        kx, ky = _quantise(bw[ids]), _quantise(bh[ids])
        key = kx * 1_000_003 + ky
        order = np.argsort(key, kind="stable")
        ids, kx, ky, key = ids[order], kx[order], ky[order], key[order]
        edges = np.nonzero(np.diff(key))[0] + 1
        for lo, hi in zip(np.concatenate([[0], edges]), np.concatenate([edges, [len(ids)]])):
            KX, KY = int(kx[lo]), int(ky[lo])
            group = ids[lo:hi]
            gy, gx = np.meshgrid(np.arange(KY), np.arange(KX), indexing="ij")
            gx, gy = gx.ravel(), gy.ravel()
            step = max(1, _MAX_FRAGS // (KX * KY))
            for s0 in range(0, len(group), step):
                t = group[s0:s0 + step]
                X = minx[t][:, None] + gx[None, :]
                Y = miny[t][:, None] + gy[None, :]
                inside = (X < maxx[t][:, None]) & (Y < maxy[t][:, None])
                emit(t, X, Y, inside)

    out = np.zeros((H * W, 4), dtype=np.uint8)
    if frag_pix:
        pix = np.concatenate(frag_pix)
        depth = np.concatenate(frag_depth)
        tri = np.concatenate(frag_tri)
        b1 = np.concatenate(frag_b1)
        b2 = np.concatenate(frag_b2)
        b0 = 1.0 - b1 - b2

        uv = (mesh.uvs[tri, 0] * b0[:, None].astype(np.float32)
              + mesh.uvs[tri, 1] * b1[:, None].astype(np.float32)
              + mesh.uvs[tri, 2] * b2[:, None].astype(np.float32))
        slot = mesh.tex_slot[tri]
        rgb = np.full((pix.size, 3), 190, dtype=np.uint8)
        alpha_ok = np.ones(pix.size, dtype=bool)

        # sample textures (nearest, wrapped; v=0 is the top image row)
        for s, tex in enumerate(textures):
            if tex is None:
                continue
            sel = np.nonzero(slot == s)[0]
            if sel.size == 0:
                continue
            u = uv[sel, 0] % 1.0
            v = uv[sel, 1] % 1.0
            ix = np.minimum((u * tex.width).astype(np.int64), tex.width - 1)
            iy = np.minimum((v * tex.height).astype(np.int64), tex.height - 1)
            texel = tex.rgba[iy, ix]
            rgb[sel] = texel[:, :3]
            if tex.has_alpha:
                cut = mesh.alpha_test[tri[sel]]
                if cut.any():
                    alpha_ok[sel[cut]] = texel[cut, 3] >= 128

        live = np.nonzero(alpha_ok)[0]
        pix, depth, tri, rgb = pix[live], depth[live], tri[live], rgb[live]
        order = np.argsort(-depth, kind="stable")    # far → near; last write wins
        win = np.full(H * W, -1, dtype=np.int64)
        win[pix[order]] = order
        covered = np.nonzero(win >= 0)[0]
        wi = win[covered]
        lit = (rgb[wi].astype(np.float32) * light[tri[wi]][:, None]).clip(0, 255)
        out[covered, :3] = lit.astype(np.uint8)
        out[covered, 3] = 255

    img = out.reshape(H, W, 4)
    if ss == 1:
        return img
    # box-filter downsample, weighting colour by coverage so edges don't darken
    f = img.astype(np.float32)
    cov = f[:, :, 3:4] / 255.0
    prem = (f[:, :, :3] * cov).reshape(height, ss, width, ss, 3).mean(axis=(1, 3))
    covd = cov.reshape(height, ss, width, ss, 1).mean(axis=(1, 3))
    rgb_out = np.where(covd > 1e-3, prem / np.maximum(covd, 1e-3), 0)
    result = np.concatenate([rgb_out, covd * 255.0], axis=-1)
    return np.clip(result, 0, 255).astype(np.uint8)
