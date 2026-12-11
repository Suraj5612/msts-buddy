"""Locates and parses MSTS .s shape files into a flat, render-ready ShapeMesh.

Two on-disk encodings exist and both are handled here:
  * text   — UTF-16 "SIMISA@@@@@@@@@@JINX0s1t" files (parenthesised blocks)
  * binary — "SIMISA@F" (zlib) / "SIMISA@@" wrapping a "JINX0s1b" tagged-block
             stream (see shape_binary.py)

Both are reduced to the same intermediate `RawShape`, then `build_mesh`
applies the matrix hierarchy and flattens the highest-detail LOD.

Shape files can be 20+ MB of text, so parsing deliberately avoids the generic
paren-walking helpers in file_service and instead slices known sections with
regexes and converts numeric runs in bulk with numpy."""
from __future__ import annotations

import re
import zlib
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from models.shape import ShapeMesh


class ShapeError(Exception):
    """Raised with a user-presentable message when a shape can't be previewed."""


# ── intermediate representation ─────────────────────────────────────────────

@dataclass
class RawPrimState:
    shader_idx: int
    tex_idxs: list[int]
    vtx_state_idx: int
    alpha_test: int


@dataclass
class RawSubObject:
    # (V, 2) int: [point index, first uv index or -1]
    vertices: np.ndarray
    # list of (prim_state_idx, flat int array of vertex indices, 3 per triangle)
    primitives: list[tuple[int, np.ndarray]]


@dataclass
class RawShape:
    points: np.ndarray                      # (P, 3)
    uvs: np.ndarray                         # (U, 2)
    matrices: list[np.ndarray]              # each (12,)
    images: list[str]
    textures: list[int]                     # texture slot → image index
    shader_names: list[str]
    vtx_state_matrix: list[int]             # vtx_state idx → matrix idx
    prim_states: list[RawPrimState]
    parents: list[int]                      # hierarchy: matrix idx → parent idx
    sub_objects: list[RawSubObject] = field(default_factory=list)


# ── file reading / unwrapping ───────────────────────────────────────────────

_MAX_SHAPE_BYTES = 600 * 1024 * 1024

def read_shape_payload(path: Path) -> tuple[str, object]:
    """Return ("text", str) or ("binary", bytes) for a .s file."""
    try:
        if path.stat().st_size > _MAX_SHAPE_BYTES:
            raise ShapeError(f"{path.name} is too large to preview "
                             f"({path.stat().st_size // (1024 * 1024)} MB)")
        data = path.read_bytes()
    except OSError as exc:
        raise ShapeError(f"Cannot read {path.name}: {exc}") from exc
    if data[:7] != b"SIMISA@" and data[2:16] != b"S\0I\0M\0I\0S\0A\0@\0":
        raise ShapeError(f"{path.name} is not a Simis shape file")

    if data[:2] == b"\xff\xfe":                       # UTF-16 text
        return "text", data[2:].decode("utf-16-le", errors="replace")
    if data[7:8] == b"F":                             # zlib container
        try:
            inner = zlib.decompress(data[16:])
        except zlib.error as exc:
            raise ShapeError(f"{path.name}: corrupt compressed shape ({exc})") from exc
    else:
        inner = data[16:]
    if inner[:4] == b"JINX":
        if inner[7:8] == b"b":
            return "binary", inner
        # compressed text (rare): header line then UTF-16 or ASCII text
        body = inner[16:]
        try:
            return "text", body.decode("utf-16-le") if body[1:2] == b"\0" else body.decode("latin-1")
        except UnicodeDecodeError as exc:
            raise ShapeError(f"{path.name}: unreadable text shape") from exc
    raise ShapeError(f"{path.name}: unrecognised shape encoding")


# ── text parsing ────────────────────────────────────────────────────────────

def _nums(text: str, dtype) -> np.ndarray:
    return np.fromstring(text, dtype=dtype, sep=" ")


def _section(text: str, name: str, start: int = 0) -> tuple[int, int] | None:
    """(inner_start, inner_end) of a top-level `name ( ... )` section found at
    or after `start`. Paren depth is tracked with str.find hops rather than a
    per-character loop, which matters for 20 MB inputs."""
    m = re.compile(rf"(?<![A-Za-z_]){re.escape(name)}\s*\(").search(text, start)
    if not m:
        return None
    depth, i = 1, m.end()
    find = text.find
    while depth:
        o, c = find("(", i), find(")", i)
        if c < 0:
            return None
        if 0 <= o < c:
            depth += 1
            i = o + 1
        else:
            depth -= 1
            i = c + 1
    return m.end(), i - 1


def _strip_words(s: str) -> str:
    return re.sub(r"[A-Za-z_]+(?=\s*\()", " ", s).replace("(", " ").replace(")", " ")


_STR = r'("[^"]*"|[^\s()]+)'


def parse_text_shape(text: str, max_tris: int | None = None) -> RawShape:
    lod_at = re.search(r"(?<![A-Za-z_])lod_controls\s*\(", text)
    if not lod_at:
        raise ShapeError("Shape has no geometry (no lod_controls)")
    head = text[:lod_at.start()]

    def numeric_section(name: str, width: int, dtype=np.float32) -> np.ndarray:
        span = _section(head, name)
        if not span:
            return np.zeros((0, width), dtype)
        arr = _nums(_strip_words(head[span[0]:span[1]]), dtype)
        if arr.size == 0:
            return np.zeros((0, width), dtype)
        arr = arr[1:]  # leading element count
        return arr[: (arr.size // width) * width].reshape(-1, width)

    points = numeric_section("points", 3)
    uvs = numeric_section("uv_points", 2)

    matrices: list[np.ndarray] = []
    msec = _section(head, "matrices")
    if msec:
        for m in re.finditer(r"\bmatrix\b[^()]*\(([^)]*)\)", head[msec[0]:msec[1]]):
            v = _nums(m.group(1), np.float64)
            matrices.append(v if v.size == 12 else np.array([1, 0, 0, 0, 1, 0, 0, 0, 1, 0, 0, 0], float))

    images: list[str] = []
    isec = _section(head, "images")
    if isec:
        images = [m.group(1).strip('"') for m in
                  re.finditer(rf"image\s*\(\s*{_STR}\s*\)", head[isec[0]:isec[1]])]

    textures: list[int] = []
    tsec = _section(head, "textures")
    if tsec:
        textures = [int(m.group(1)) for m in
                    re.finditer(r"texture\s*\(\s*(-?\d+)", head[tsec[0]:tsec[1]])]

    shader_names: list[str] = []
    ssec = _section(head, "shader_names")
    if ssec:
        shader_names = [m.group(1).strip('"') for m in
                        re.finditer(rf"named_shader\s*\(\s*{_STR}\s*\)", head[ssec[0]:ssec[1]])]

    vtx_state_matrix: list[int] = []
    vsec = _section(head, "vtx_states")
    if vsec:
        vtx_state_matrix = [int(m.group(1)) for m in
                            re.finditer(r"vtx_state\s*\(\s*\w+\s+(-?\d+)", head[vsec[0]:vsec[1]])]

    prim_states: list[RawPrimState] = []
    psec = _section(head, "prim_states")
    if psec:
        pat = re.compile(
            r"\bprim_state\b[^()]*\(\s*\w+\s+(\d+)\s+"  # names may contain spaces
            r"tex_idxs\s*\(\s*(\d+)((?:\s+-?\d+)*)\s*\)\s*"
            r"[-+\d.eE]+\s+(\d+)\s+(\d+)")
        for m in pat.finditer(head[psec[0]:psec[1]]):
            tex = [int(x) for x in m.group(3).split()][: int(m.group(2))]
            prim_states.append(RawPrimState(int(m.group(1)), tex, int(m.group(4)), int(m.group(5))))

    # ── LOD: highest-detail (first) distance level only ───────────────────
    lod = text[lod_at.end():]
    dl_starts = [m.start() for m in re.finditer(r"(?<![A-Za-z_])distance_level\s*\(", lod)]
    if not dl_starts:
        raise ShapeError("Shape has no distance levels")
    bounds = dl_starts + [len(lod)]
    level_texts = [lod[bounds[i]:bounds[i + 1]] for i in range(len(dl_starts))]
    level = level_texts[0]
    if max_tris is not None and len(level_texts) > 1:
        # first (most detailed) level that fits the triangle budget, else the lightest
        counts = [sum(int(m.group(1)) for m in re.finditer(r"vertex_idxs\s*\(\s*(\d+)", lv)) // 3
                  for lv in level_texts]
        level = next((lv for lv, c in zip(level_texts, counts) if c <= max_tris), level_texts[-1])

    parents: list[int] = []
    hm = re.search(r"hierarchy\s*\(\s*(\d+)([-\d\s]*)\)", level)
    if hm:
        parents = [int(x) for x in hm.group(2).split()][: int(hm.group(1))]

    sub_pos = [m.start() for m in re.finditer(r"(?<![A-Za-z_])sub_object\s*\(", level)]
    subs: list[RawSubObject] = []
    vert_pat = re.compile(
        r"vertex\s*\(\s*\w+\s+(\d+)\s+-?\d+\s+\w+\s+\w+\s*"
        r"(?:vertex_uvs\s*\(\s*(\d+)\s*(-?\d*))?")
    for i, sp in enumerate(sub_pos):
        sub = level[sp: sub_pos[i + 1] if i + 1 < len(sub_pos) else len(level)]
        vs = _section(sub, "vertices")
        ps = _section(sub, "primitives")
        if not vs or not ps:
            continue
        rows = []
        for m in vert_pat.finditer(sub[vs[0]:vs[1]]):
            uv = int(m.group(3)) if m.group(2) and int(m.group(2)) > 0 and m.group(3) else -1
            rows.append((int(m.group(1)), uv))
        verts = np.array(rows, dtype=np.int64).reshape(-1, 2)

        prims: list[tuple[int, np.ndarray]] = []
        body = sub[ps[0]:ps[1]]
        cuts = [(m.start(), int(m.group(1))) for m in re.finditer(r"prim_state_idx\s*\(\s*(\d+)\s*\)", body)]
        for j, (pos, psi) in enumerate(cuts):
            chunk = body[pos: cuts[j + 1][0] if j + 1 < len(cuts) else len(body)]
            # one prim_state_idx can govern SEVERAL indexed_trilists — take them all
            for vm in re.finditer(r"vertex_idxs\s*\(\s*(\d+)([\d\s]*)\)", chunk):
                idx = _nums(vm.group(2), np.int64)[: int(vm.group(1))]
                idx = idx[: (idx.size // 3) * 3]
                if idx.size:
                    prims.append((psi, idx))
        subs.append(RawSubObject(verts, prims))

    return RawShape(points, uvs, matrices, images, textures, shader_names,
                    vtx_state_matrix, prim_states, parents, subs)


# ── mesh construction (shared by text and binary) ───────────────────────────

def _matrix_world(raw: RawShape) -> list[np.ndarray]:
    """4x4 row-vector matrices composed up the hierarchy for every matrix idx."""
    local = []
    for m in raw.matrices:
        M = np.eye(4)
        M[:3, :3] = m[:9].reshape(3, 3)
        M[3, :3] = m[9:12]
        local.append(M)
    world: list[np.ndarray | None] = [None] * len(local)

    def solve(i: int, depth: int = 0) -> np.ndarray:
        if world[i] is not None:
            return world[i]
        p = raw.parents[i] if i < len(raw.parents) else -1
        M = local[i] if p < 0 or p >= len(local) or depth > 64 else local[i] @ solve(p, depth + 1)
        world[i] = M
        return M

    for i in range(len(local)):
        solve(i)
    return world  # type: ignore[return-value]


def build_mesh(raw: RawShape) -> ShapeMesh:
    world = _matrix_world(raw)
    pos_chunks, uv_chunks, slot_chunks, alpha_chunks = [], [], [], []
    texture_files: list[str] = []
    slot_of_image: dict[int, int] = {}

    def slot_for(ps: RawPrimState) -> int:
        if not ps.tex_idxs or not (0 <= ps.tex_idxs[0] < len(raw.textures)):
            return -1
        img = raw.textures[ps.tex_idxs[0]]
        if not (0 <= img < len(raw.images)):
            return -1
        if img not in slot_of_image:
            slot_of_image[img] = len(texture_files)
            texture_files.append(raw.images[img])
        return slot_of_image[img]

    for sub in raw.sub_objects:
        if sub.vertices.size == 0:
            continue
        pidx = np.clip(sub.vertices[:, 0], 0, max(len(raw.points) - 1, 0))
        vpos = raw.points[pidx].astype(np.float64) if len(raw.points) else np.zeros((len(pidx), 3))
        uvi = sub.vertices[:, 1]
        has_uv = (uvi >= 0) & (uvi < len(raw.uvs))
        vuv = np.zeros((len(uvi), 2), np.float32)
        if has_uv.any():
            vuv[has_uv] = raw.uvs[uvi[has_uv]]

        for psi, idx in sub.primitives:
            if not (0 <= psi < len(raw.prim_states)):
                continue
            ps = raw.prim_states[psi]
            if idx.max() >= len(vpos) or idx.min() < 0:
                continue
            m_i = raw.vtx_state_matrix[ps.vtx_state_idx] if 0 <= ps.vtx_state_idx < len(raw.vtx_state_matrix) else 0
            M = world[m_i] if 0 <= m_i < len(world) else np.eye(4)
            tp = vpos[idx]
            tp = tp @ M[:3, :3] + M[3, :3]
            n = idx.size // 3
            pos_chunks.append(tp.reshape(n, 3, 3).astype(np.float32))
            uv_chunks.append(vuv[idx].reshape(n, 3, 2))
            slot_chunks.append(np.full(n, slot_for(ps), np.int32))
            shader = raw.shader_names[ps.shader_idx] if 0 <= ps.shader_idx < len(raw.shader_names) else ""
            alpha_chunks.append(np.full(n, bool(ps.alpha_test) or "blend" in shader.lower(), bool))

    if not pos_chunks:
        raise ShapeError("Shape contains no drawable triangles")
    return ShapeMesh(
        positions=np.concatenate(pos_chunks),
        uvs=np.concatenate(uv_chunks),
        tex_slot=np.concatenate(slot_chunks),
        alpha_test=np.concatenate(alpha_chunks),
        texture_files=texture_files,
    )


def load_shape(path: Path, max_tris: int | None = None) -> ShapeMesh:
    """Parse a .s file. `max_tris` picks the most detailed LOD level that fits
    the budget (falling back to the lightest), which is a large speed-up for
    shapes that ship several levels."""
    kind, payload = read_shape_payload(path)
    if kind == "text":
        return build_mesh(parse_text_shape(payload, max_tris))  # type: ignore[arg-type]
    from services.shape_binary import parse_binary_shape
    return build_mesh(parse_binary_shape(payload, max_tris))  # type: ignore[arg-type]


# ── locating a stock item's shape + textures ────────────────────────────────

@dataclass(frozen=True)
class ShapeAttachment:
    """An extra shape drawn with the stock (Open Rails FreightAnimStatic)."""
    path: Path
    offset: tuple[float, float, float] = (0.0, 0.0, 0.0)
    flip: bool = False


def _numbers(text: str) -> list[float]:
    return [float(n) for n in re.findall(r"[-+]?\d*\.?\d+(?:[eE][-+]?\d+)?", text)]


def _blocks_named(text: str, keyword: str) -> list[str]:
    """Bodies of every `keyword ( ... )` block, matched by paren depth."""
    bodies = []
    for m in re.finditer(rf"\b{keyword}\s*\(", text, re.IGNORECASE):
        depth, i = 1, m.end()
        while i < len(text) and depth:
            c = text[i]
            if c == "(":
                depth += 1
            elif c == ")":
                depth -= 1
            i += 1
        bodies.append(text[m.end():i - 1])
    return bodies


class ShapeLocator:
    """Maps an engine/wagon reference to its .s file and texture files on disk.
    All filesystem lookups go through FileService so they share its cached,
    case-insensitive directory index."""

    def __init__(self, file_service) -> None:
        self._fs = file_service
        self._lengths: dict[tuple[str, str, str], float | None] = {}
        self._attachments: dict[tuple[str, str, str], list[ShapeAttachment]] = {}

    def clear_cache(self) -> None:
        """Forget remembered lengths and attachments (stock changed on disk)."""
        self._lengths.clear()
        self._attachments.clear()

    def stock_dir(self, folder: str) -> Path:
        return self._fs.trainset_dir / folder

    def _resolve(self, base_dir: Path, ref: str) -> Path | None:
        """Resolve a reference like "../other.folder/Shape.s" (any slash style, any
        letter case) against base_dir, using FileService's cached case-insensitive
        file lookup for the final component."""
        # Some packs pad the quoted path with spaces: Shape( " //Boards/x.s " )
        parts = [p.strip() for p in re.split(r"[\\/]+", ref.strip().strip('"'))]
        parts = [p for p in parts if p and p != "."]
        if not parts:
            return None
        current = base_dir
        for part in parts[:-1]:
            if part == "..":
                current = current.parent
                continue
            nxt = current / part
            if not nxt.is_dir():
                nxt = self._child_dir_ci(current, part)
                if nxt is None:
                    return None
            current = nxt
        return self._fs._find_existing_file(current, parts[-1])

    @staticmethod
    def _child_dir_ci(parent: Path, name: str) -> Path | None:
        if not parent.is_dir():
            return None
        wanted = name.casefold()
        try:
            return next((c for c in parent.iterdir() if c.is_dir() and c.name.casefold() == wanted), None)
        except OSError:      # unreadable folder: same as not found
            return None

    def _shape_ref_in(self, stock_file: Path, depth: int = 0) -> Path | None:
        """Find the WagonShape/EngineShape named by a stock file, following
        `include ( "..." )` files (BGPro-style packs keep physics, and sometimes
        the shape reference, in shared .inc files)."""
        from services.file_service import _read_msts_file
        text = _read_msts_file(stock_file)
        for key in ("WagonShape", "EngineShape"):
            m = re.search(rf"{key}\s*\(\s*{_STR}", text, re.IGNORECASE)
            if m:
                found = self._resolve(stock_file.parent, m.group(1))
                if found:
                    return found
        if depth < 3:
            for m in re.finditer(rf"\binclude\s*\(\s*{_STR}", text, re.IGNORECASE):
                inc = self._resolve(stock_file.parent, m.group(1))
                if inc and inc != stock_file:
                    found = self._shape_ref_in(inc, depth + 1)
                    if found:
                        return found
        return None

    def _stock_text(self, stock_file: Path, depth: int = 0) -> str:
        """The stock file's text followed by its (recursive) include files, so
        values defined in shared .inc physics files are found too."""
        from services.file_service import _read_msts_file
        text = _read_msts_file(stock_file)
        parts = [text]
        if depth < 3:
            for m in re.finditer(rf"\binclude\s*\(\s*{_STR}", text, re.IGNORECASE):
                inc = self._resolve(stock_file.parent, m.group(1))
                if inc and inc != stock_file:
                    parts.append(self._stock_text(inc, depth + 1))
        return "\n".join(parts)

    def stock_info(self, kind: str, name: str, folder: str) -> dict[str, str]:
        """Display facts for the preview info panel (all values are strings;
        anything not found is simply omitted)."""
        info: dict[str, str] = {"Dir Name": folder, "File Name": name + (".eng" if kind == "Engine" else ".wag")}
        directory = self.stock_dir(folder)
        stock = self._fs._find_existing_file(directory, info["File Name"])
        if stock is None:
            return info
        text = self._stock_text(stock)
        m = re.search(rf"\bName\s*\(\s*{_STR}", text)
        if m:
            info["Name"] = m.group(1).strip('"')
        shape = self._shape_ref_in(stock)
        if shape:
            info["Shape"] = shape.name
        types = [t for t in re.findall(r"\bType\s*\(\s*([A-Za-z]+)\s*\)", text)
                 if t.lower() in {"engine", "freight", "passenger", "carriage", "tender",
                                  "electric", "diesel", "steam"}]
        if types:
            first, *rest = dict.fromkeys(t.capitalize() for t in types)
            info["Type"] = first + (f" ({rest[0]})" if rest else "")
        m = re.search(r"\bSize\s*\(\s*([\d.]+)\s*m?\s+([\d.]+)\s*m?\s+([\d.]+)\s*m?", text)
        if m:
            info["Size"] = " x ".join(m.groups()) + " m"
        m = re.search(r"\bMass\s*\(\s*([\d.]+\s*[a-zA-Z]*)", text)
        if m:
            info["Mass"] = m.group(1).replace(" ", "")
        return info

    def stock_length(self, kind: str, name: str, folder: str) -> float | None:
        """Length in metres from the stock's `Size ( w h l )`, or None if the
        file or the value is missing. Cached per stock item."""
        key = (kind, name.casefold(), folder.casefold())
        if key not in self._lengths:
            self._lengths[key] = self._read_length(kind, name, folder)
        return self._lengths[key]

    def length_known(self, kind: str, name: str, folder: str) -> bool:
        """Whether stock_length() can answer without reading files."""
        return (kind, name.casefold(), folder.casefold()) in self._lengths

    def _read_length(self, kind: str, name: str, folder: str) -> float | None:
        ext = ".eng" if kind == "Engine" else ".wag"
        stock = self._fs._find_existing_file(self.stock_dir(folder), name + ext)
        if stock is None:
            return None
        try:
            text = self._stock_text(stock)
        except Exception:
            return None
        m = re.search(r"\bSize\s*\(([^)]*)\)", text, re.IGNORECASE)
        if not m:
            return None
        values = m.group(1).split()
        if len(values) < 3:
            return None
        unit_m = re.fullmatch(r"([\d.]+)\s*([a-zA-Z]*)", values[2])
        if not unit_m:
            return None
        to_metres = {"": 1.0, "m": 1.0, "cm": 0.01, "mm": 0.001,
                     "ft": 0.3048, "in": 0.0254, "inch": 0.0254}
        factor = to_metres.get(unit_m.group(2).lower())
        try:
            return float(unit_m.group(1)) * factor if factor else None
        except ValueError:
            return None

    def find_shape(self, kind: str, name: str, folder: str) -> Path | None:
        directory = self.stock_dir(folder)
        ext = ".eng" if kind == "Engine" else ".wag"
        stock = self._fs._find_existing_file(directory, name + ext)
        if stock is None:
            return None
        return self._shape_ref_in(stock) or self._fs._find_existing_file(directory, name + ".s")

    def find_attachments(self, kind: str, name: str, folder: str) -> list["ShapeAttachment"]:
        """Extra shapes drawn together with the stock's main shape. Cached.

        * Open Rails `ORTSFreightAnims ( FreightAnimStatic ( Shape(..) Offset(..)
          Flip() ) )` — trainboards, markings, zone logos, interiors, static loads.
        * Open Rails `FreightAnimContinuous ( Shape(..) MaxHeight(..)
          FullAtStart(1) )` — a load; shown full (raised to MaxHeight) only when
          the wagon starts loaded, since that's what the game shows.
        * Classic MSTS `FreightAnim ( shape.s max min [flag] )` — always drawn at
          its modelled position (packs use it for markings, zone logos, cabs,
          coal/tarp loads). One naming the main shape itself is skipped.

        Shape paths are relative to the stock file's folder ("//sub/x.s" and
        "../other/x.s" both work)."""
        key = (kind, name.casefold(), folder.casefold())
        cached = self._attachments.get(key)
        if cached is not None:
            return cached
        found: list[ShapeAttachment] = []
        ext = ".eng" if kind == "Engine" else ".wag"
        stock = self._fs._find_existing_file(self.stock_dir(folder), name + ext)
        if stock is not None:
            try:
                text = self._stock_text(stock)
            except Exception:
                text = ""
            main = self.find_shape(kind, name, folder)

            def add(ref: str, offset=(0.0, 0.0, 0.0), flip: bool = False) -> None:
                path = self._resolve(stock.parent, ref)
                if path is None or path == main:
                    return
                found.append(ShapeAttachment(path, offset, flip))

            for body in _blocks_named(text, "FreightAnimStatic"):
                m = re.search(rf"\bShape\s*\(\s*{_STR}", body, re.IGNORECASE)
                if not m:
                    continue
                offset = (0.0, 0.0, 0.0)
                om = re.search(r"\bOffset\s*\(([^)]*)\)", body, re.IGNORECASE)
                if om:
                    nums = _numbers(om.group(1))
                    if len(nums) >= 3:
                        offset = (nums[0], nums[1], nums[2])
                flip = re.search(r"\bFlip\s*\(\s*\)", body, re.IGNORECASE) is not None
                add(m.group(1), offset, flip)

            for body in _blocks_named(text, "FreightAnimContinuous"):
                m = re.search(rf"\bShape\s*\(\s*{_STR}", body, re.IGNORECASE)
                full = re.search(r"\bFullAtStart\s*\(\s*(1|true)\b", body, re.IGNORECASE)
                if not m or not full:
                    continue
                hm = re.search(r"\bMaxHeight\s*\(([^)]*)\)", body, re.IGNORECASE)
                height = (_numbers(hm.group(1)) or [0.0])[0] if hm else 0.0
                add(m.group(1), (0.0, height, 0.0))

            for m in re.finditer(rf"(?<![A-Za-z])FreightAnim\s*\(\s*{_STR}", text, re.IGNORECASE):
                add(m.group(1))
        self._attachments[key] = found
        return found

    def find_texture(self, shape_path: Path, image_name: str,
                     stock_dir: Path | None = None) -> Path | None:
        """Shapes name `.ace` files but packs often ship `.dds` instead (or the
        reverse), so try the stem with both extensions, then the shared TEXTURES
        folder next to the stock folders. `stock_dir` adds the owning stock's
        folder for attached (FreightAnimStatic) shapes, whose textures often
        live with the wagon rather than next to the attached .s."""
        # Some shapes name textures with a folder: "//Boards/board.ace". (Not left
        # to Path(), which reads a leading "//" as a network share.)
        folder, _, file_name = image_name.strip().strip('"').replace("\\", "/").rpartition("/")
        file_name = file_name.strip()
        stem = Path(file_name).stem
        wanted = [file_name, stem + ".ace", stem + ".dds"]
        _subdirs = ("TEXTURES", "TEXTURE", "NIGHT", "SNOW", "WINTER", "AUTUMN", "SPRING")
        bases = [shape_path.parent]
        if stock_dir is not None and stock_dir != shape_path.parent:
            bases.append(stock_dir)
        if folder:
            for base in bases:
                for fname in wanted:
                    hit = self._resolve(base, f"{folder}/{fname}")
                    if hit:
                        return hit
        local = [d for b in bases for d in (b, *(b / v for v in _subdirs))]
        for directory in (*local,
                          self._fs.trainset_dir / "TEXTURES", self._fs.root / "GLOBAL" / "TEXTURES"):
            if not directory.exists():
                continue
            for fname in wanted:
                hit = self._fs._find_existing_file(directory, fname)
                if hit:
                    return hit
        return None
