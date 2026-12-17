"""Decoders for the texture formats found beside MSTS shapes: .dds and .ace.

Everything is decoded to an RGBA uint8 array. Only one mip level is decoded —
the smallest one that is still at least `max_size` wide — because a preview
image is a few hundred pixels across and full 4096² textures are slow and
memory-hungry to expand."""
from __future__ import annotations

import struct
import zlib
from pathlib import Path

import numpy as np

from models.shape import TextureImage


class TextureError(Exception):
    pass


# ── DXT (S3TC) block decoding ────────────────────────────────────────────────

def _expand565(c: np.ndarray) -> np.ndarray:
    r = ((c >> 11) & 31) * 255 // 31
    g = ((c >> 5) & 63) * 255 // 63
    b = (c & 31) * 255 // 31
    return np.stack([r, g, b], axis=-1).astype(np.int32)


def _decode_colour_blocks(blocks: np.ndarray, dxt1: bool) -> np.ndarray:
    """blocks: (N, 8) uint8 colour sub-blocks → (N, 16, 4) uint8 RGBA."""
    c0 = blocks[:, 0].astype(np.uint16) | (blocks[:, 1].astype(np.uint16) << 8)
    c1 = blocks[:, 2].astype(np.uint16) | (blocks[:, 3].astype(np.uint16) << 8)
    bits = (
        blocks[:, 4].astype(np.uint32)
        | (blocks[:, 5].astype(np.uint32) << 8)
        | (blocks[:, 6].astype(np.uint32) << 16)
        | (blocks[:, 7].astype(np.uint32) << 24)
    )
    p0, p1 = _expand565(c0), _expand565(c1)
    palette = np.zeros((blocks.shape[0], 4, 4), dtype=np.int32)
    palette[:, 0, :3] = p0
    palette[:, 1, :3] = p1
    four = (c0 > c1) | (not dxt1)
    palette[:, 2, :3] = np.where(four[:, None], (2 * p0 + p1) // 3, (p0 + p1) // 2)
    palette[:, 3, :3] = np.where(four[:, None], (p0 + 2 * p1) // 3, 0)
    palette[:, :, 3] = 255
    if dxt1:
        palette[:, 3, 3] = np.where(four, 255, 0)  # 3-colour mode: index 3 is transparent
    shifts = (np.arange(16, dtype=np.uint32) * 2)[None, :]
    idx = ((bits[:, None] >> shifts) & 3).astype(np.intp)
    return np.take_along_axis(palette, idx[:, :, None], axis=1).astype(np.uint8)


def _decode_alpha_dxt3(blocks: np.ndarray) -> np.ndarray:
    lo = blocks.astype(np.uint16)
    nib = np.empty((blocks.shape[0], 16), dtype=np.uint8)
    nib[:, 0::2] = lo & 15
    nib[:, 1::2] = lo >> 4
    return nib * 17


def _decode_alpha_dxt5(blocks: np.ndarray) -> np.ndarray:
    a0 = blocks[:, 0].astype(np.int32)
    a1 = blocks[:, 1].astype(np.int32)
    bits = np.zeros(blocks.shape[0], dtype=np.uint64)
    for i in range(6):
        bits |= blocks[:, 2 + i].astype(np.uint64) << np.uint64(8 * i)
    pal = np.zeros((blocks.shape[0], 8), dtype=np.int32)
    pal[:, 0], pal[:, 1] = a0, a1
    gt = a0 > a1
    for k in range(1, 7):
        pal[:, k + 1] = np.where(gt, ((7 - k) * a0 + k * a1) // 7,
                                 np.where(k <= 4, ((5 - k) * a0 + k * a1) // 5, 0))
    pal[:, 7] = np.where(gt, pal[:, 7], 255)
    pal[:, 6] = np.where(gt, pal[:, 6], 0)
    shifts = (np.arange(16, dtype=np.uint64) * np.uint64(3))[None, :]
    idx = ((bits[:, None] >> shifts) & np.uint64(7)).astype(np.intp)
    return np.take_along_axis(pal, idx, axis=1).astype(np.uint8)


def _blocks_to_image(px: np.ndarray, w: int, h: int) -> np.ndarray:
    """px: (N,16,4) in 4x4-block raster order → (h, w, 4)."""
    bw, bh = max(1, (w + 3) // 4), max(1, (h + 3) // 4)
    img = px.reshape(bh, bw, 4, 4, 4).transpose(0, 2, 1, 3, 4).reshape(bh * 4, bw * 4, 4)
    return img[:h, :w]


def _decode_dxt(data: bytes, w: int, h: int, kind: int, block_step: int = 1) -> np.ndarray:
    """kind: 1, 3 or 5 (DXT1/3/5).

    block_step > 1 is a speed path for huge textures with no mip chain: only
    every block_step-th block (in both axes) is decoded and a single pixel is
    taken from each, giving a (w/4/step, h/4/step) image without expanding
    the whole 16-megapixel texture."""
    bw, bh = max(1, (w + 3) // 4), max(1, (h + 3) // 4)
    bsize = 8 if kind == 1 else 16
    need = bw * bh * bsize
    if len(data) < need:
        raise TextureError("truncated texture data")
    raw = np.frombuffer(data, dtype=np.uint8, count=need).reshape(-1, bsize)
    if block_step > 1:
        raw = np.ascontiguousarray(raw.reshape(bh, bw, bsize)[::block_step, ::block_step])
        sh, sw = raw.shape[:2]
        raw = raw.reshape(-1, bsize)
        if kind == 1:
            px = _decode_colour_blocks(raw, dxt1=True)
        else:
            px = _decode_colour_blocks(raw[:, 8:], dxt1=False)
            alpha = _decode_alpha_dxt3(raw[:, :8]) if kind == 3 else _decode_alpha_dxt5(raw[:, :8])
            px[:, :, 3] = alpha
        return px[:, 5].reshape(sh, sw, 4)
    if kind == 1:
        px = _decode_colour_blocks(raw, dxt1=True)
    else:
        px = _decode_colour_blocks(raw[:, 8:], dxt1=False)
        alpha = _decode_alpha_dxt3(raw[:, :8]) if kind == 3 else _decode_alpha_dxt5(raw[:, :8])
        px[:, :, 3] = alpha
    return _blocks_to_image(px, w, h)


def _finish(rgba: np.ndarray) -> TextureImage:
    rgba = np.ascontiguousarray(rgba)
    a = rgba[:, :, 3]
    usable = a.min() != a.max() and (a >= 128).mean() > 0.001
    return TextureImage(rgba.shape[1], rgba.shape[0], rgba, bool(usable))


# ── DDS ──────────────────────────────────────────────────────────────────────

def _decode_dds(data: bytes, max_size: int) -> TextureImage:
    if data[:4] != b"DDS " or len(data) < 128:
        raise TextureError("not a DDS file")
    height, width, _pitch, _depth, mips = struct.unpack_from("<5I", data, 12)
    mips = max(mips, 1)
    pf_flags, fourcc = struct.unpack_from("<I4s", data, 80)
    bpp, rmask, gmask, bmask, amask = struct.unpack_from("<5I", data, 88)
    pos, w, h = 128, width, height

    def level_size(lw: int, lh: int) -> int:
        if fourcc in (b"DXT1",):
            return max(1, (lw + 3) // 4) * max(1, (lh + 3) // 4) * 8
        if fourcc in (b"DXT3", b"DXT5"):
            return max(1, (lw + 3) // 4) * max(1, (lh + 3) // 4) * 16
        return lw * lh * (bpp // 8)

    # skip down the mip chain while the next level is still big enough
    level = 0
    while level + 1 < mips and w // 2 >= max_size:
        pos += level_size(w, h)
        w, h, level = max(1, w // 2), max(1, h // 2), level + 1

    if fourcc in (b"DXT1", b"DXT3", b"DXT5"):
        kind = int(fourcc[3:4])
        step = 1
        if w > max_size * 2:  # no (more) mips to skip to: sub-sample blocks instead
            step = max(1, (w // max_size) // 4)
        return _finish(_decode_dxt(data[pos:], w, h, kind, step))
    if pf_flags & 0x40 and bpp in (24, 32):  # uncompressed RGB(A)
        nbytes = bpp // 8
        raw = np.frombuffer(data, dtype=np.uint8, count=w * h * nbytes, offset=pos)
        raw = raw.reshape(h, w, nbytes)

        def chan(mask: int) -> np.ndarray:
            if mask == 0:
                return np.full((h, w), 255, np.uint8)
            return raw[:, :, (mask.bit_length() - 1) // 8]

        return _finish(np.stack([chan(rmask), chan(gmask), chan(bmask),
                                 chan(amask) if (pf_flags & 1 and amask) else chan(0)], axis=-1))
    raise TextureError(f"unsupported DDS format ({fourcc!r}, {bpp}bpp)")


# ── ACE ──────────────────────────────────────────────────────────────────────
# Layout verified against real MSTS files:
#   16-byte "SIMISA@@@@@@@@@@" wrapper (raw) or "SIMISA@F" + usize + "@@@@"
#   followed by a zlib stream. After unwrapping:
#   0   int32 signature (1)   4 options   8 width   12 height
#   16  surface format        20 channel count
#   24  128-byte comment region ("Unknown ... Wow!")
#   152 channel_count x (int64 bits, int64 type): type 2=mask(1 bit),
#       3=R, 4=G, 5=B, 6=A
#   Then, if options & 0x10 (DXT): one int32 offset per mip level; each mip is
#       an int32 byte-count followed by DXT blocks.
#   Otherwise: one int32 offset per pixel ROW across all mip levels; each row
#       holds the channel planes back to back (8-bit: width bytes, mask:
#       ceil(width/8) bytes, MSB first).

_ACE_OPT_MIPMAPS = 0x01
_ACE_OPT_DXT = 0x10
_ACE_RGBA_INDEX = {3: 0, 4: 1, 5: 2, 6: 3}


def _ace_unwrap(data: bytes) -> bytes:
    if data[:7] != b"SIMISA@":
        return data
    if data[7:8] == b"F":
        try:
            return zlib.decompress(data[16:])
        except zlib.error as exc:
            raise TextureError(f"bad compressed ACE: {exc}") from exc
    return data[16:]


def _decode_ace(data: bytes, max_size: int) -> TextureImage:
    data = _ace_unwrap(data)
    if len(data) < 152:
        raise TextureError("ACE file too small")
    sig, options, width, height, fmt, channels = struct.unpack_from("<6i", data, 0)
    if sig != 1 or not (1 <= width <= 16384 and 1 <= height <= 16384) or not (1 <= channels <= 8):
        raise TextureError("not a valid ACE file")
    ch_info = [struct.unpack_from("<qq", data, 152 + 16 * i) for i in range(channels)]
    table = 152 + 16 * channels

    mips = 1
    if options & _ACE_OPT_MIPMAPS:
        mips = max(width, height).bit_length()
    level, lw, lh = 0, width, height
    while level + 1 < mips and lw // 2 >= max_size:
        level, lw, lh = level + 1, max(1, lw // 2), max(1, lh // 2)

    if options & _ACE_OPT_DXT:
        offsets = struct.unpack_from(f"<{mips}i", data, table)
        start = offsets[level]
        nbytes = struct.unpack_from("<i", data, start)[0]
        blocks = max(1, (lw + 3) // 4) * max(1, (lh + 3) // 4)
        kind = 1 if nbytes <= blocks * 8 else (3 if fmt == 0x14 else 5)
        step = max(1, (lw // max_size) // 4) if lw > max_size * 2 else 1
        return _finish(_decode_dxt(data[start + 4:], lw, lh, kind, step))

    # per-row offset table covers every mip level's rows
    rows_before = sum(max(1, height >> i) for i in range(level))
    offs = np.array(
        struct.unpack_from(f"<{lh}i", data, table + 4 * rows_before), dtype=np.int64
    )
    widths = [(lw if bits != 1 else (lw + 7) // 8) for bits, _t in ch_info]
    rowlen = sum(widths)
    buf = np.frombuffer(data, dtype=np.uint8)
    if offs.max() + rowlen > len(buf):
        raise TextureError("truncated ACE data")
    rows = buf[offs[:, None] + np.arange(rowlen)[None, :]]  # (lh, rowlen)

    out = np.zeros((lh, lw, 4), dtype=np.uint8)
    out[:, :, 3] = 255
    mask = None
    pos = 0
    for (bits, ctype), n in zip(ch_info, widths):
        plane = rows[:, pos:pos + n]
        pos += n
        if bits == 1:
            mask = np.unpackbits(plane, axis=1)[:, :lw] * 255
        elif ctype in _ACE_RGBA_INDEX:
            out[:, :, _ACE_RGBA_INDEX[ctype]] = plane
    if mask is not None and not any(t == 6 for _b, t in ch_info):
        out[:, :, 3] = mask
    return _finish(out)


# ── public entry ─────────────────────────────────────────────────────────────

def load_texture(path: Path, max_size: int = 512) -> TextureImage:
    try:
        data = path.read_bytes()
    except OSError as exc:
        raise TextureError(str(exc)) from exc
    if path.suffix.lower() == ".dds" or data[:4] == b"DDS ":
        texture = _decode_dds(data, max_size)
    else:
        texture = _decode_ace(data, max_size)
    step = texture.width // max_size
    if step < 2 or texture.height < step:
        return texture
    # A big texture without mip levels (4096 px wide: 64 MB) comes back at full
    # size; keep only the pixels a preview can show.
    return _finish(texture.rgba[::step, ::step].copy())
