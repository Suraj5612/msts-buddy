from __future__ import annotations
import re
from pathlib import Path
from typing import Iterator

from models.activity import Activity
from models.consist import Consist, EngineRef, WagonRef
from models.route import Route


_MSTS_ENCODINGS = ("utf-16", "utf-8-sig", "windows-1252", "latin-1")


def _read_msts_file_with_encoding(path: Path) -> tuple[str, str]:
    """Read an MSTS file, trying UTF-16 first (MSTS binary-text format uses UTF-16 LE
    with BOM). Returns (text, encoding_used) so a writer can round-trip the same
    encoding — most MSTS-aware tools (e.g. TSRE) require the original UTF-16 form and
    will show a file as blank/corrupt if it gets rewritten as UTF-8."""
    for enc in _MSTS_ENCODINGS:
        try:
            text = path.read_text(encoding=enc)
            # Sanity check: decoded text should not be mostly null/space padding
            if text and text.count("\x00") / max(len(text), 1) < 0.1:
                return text, enc
        except (UnicodeDecodeError, OSError, ValueError):
            continue
    return "", _MSTS_ENCODINGS[0]


def _read_msts_file(path: Path) -> str:
    """Read an MSTS file, trying UTF-16 first (MSTS binary-text format uses UTF-16 LE with BOM)."""
    return _read_msts_file_with_encoding(path)[0]


def _extract_value(text: str, key: str) -> str:
    """Extract a single-word (no spaces) value: key ( word )"""
    m = re.search(rf'\b{re.escape(key)}\s*\(\s*"?([^")\s]+)"?\s*\)', text, re.IGNORECASE)
    return m.group(1) if m else ""


def _extract_quoted(text: str, key: str) -> str:
    m = re.search(rf'\b{re.escape(key)}\s*\(\s*"([^"]+)"\s*\)', text, re.IGNORECASE)
    return m.group(1) if m else ""


def _extract_leading_quoted(text: str) -> str:
    m = re.match(r'\s*"([^"]+)"', text or "")
    return m.group(1).strip() if m else ""


def _extract_inner(text: str, key: str) -> str:
    """Extract the FULL trimmed content of key ( ... ), supporting multiword unquoted values.

    Examples handled:
        PathID ( 12901 Gujarat Mail )          → "12901 Gujarat Mail"
        Train_Config ( 12901_Gujarat_Mail )    → "12901_Gujarat_Mail"
        Name (\\n    Some Name\\n)             → "Some Name"
    """
    content = _extract_block(text, key)
    return content.strip() if content else ""


_STOCK_TOKEN = r'(?:"([^"]*)"|(\S+))'


def _parse_stock_refs(text: str, keyword: str) -> list[tuple[str, str]]:
    """Match `Keyword ( name folder )` where either token may be a quoted
    string with spaces (e.g. WagonData ( SomeWagon "BGPro - LHB Coaches" )),
    which a plain \\S+ match silently drops."""
    pattern = re.compile(
        rf'\b{keyword}\s*\(\s*{_STOCK_TOKEN}\s+{_STOCK_TOKEN}\s*\)',
        re.IGNORECASE,
    )
    refs: list[tuple[str, str]] = []
    for m in pattern.finditer(text):
        name = (m.group(1) if m.group(1) is not None else m.group(2)).strip()
        folder = (m.group(3) if m.group(3) is not None else m.group(4)).strip()
        refs.append((name, folder))
    return refs


def _clean_msts_value(value: str) -> str:
    """Normalize a scalar MSTS value while preserving the user's filename text."""
    v = (value or "").strip()
    while len(v) >= 2 and v[0] == '"' and v[-1] == '"':
        v = v[1:-1].strip()
    return v


_INVALID_FILENAME_CHARS_RE = re.compile(r'[\\/:*?"<>|]')


def _normalize_msts_name(value: str) -> str:
    """Case/quote/spacing/filename-char insensitive key for matching MSTS file stems.

    Route authors often reference paths/consists by their internal Name/PathID text,
    which can contain characters illegal in Windows filenames (e.g. '/'). When saved to
    disk, MSTS editors typically substitute '-' for the illegal character, so the actual
    file stem no longer matches the reference literally. Normalize both sides the same
    way so e.g. "17419/17021 ..." matches a file named "17419-17021 ....pat".
    """
    cleaned = _INVALID_FILENAME_CHARS_RE.sub("-", _clean_msts_value(value))
    return re.sub(r"\s+", " ", cleaned).casefold()


def _extract_name(text: str) -> str:
    """Try quoted Name, then multiword inner Name, then single-word Name."""
    return _clean_msts_value(
        _extract_quoted(text, "Name")
        or _extract_inner(text, "Name")
        or _extract_value(text, "Name")
    )


def _extract_block(text: str, keyword: str) -> str:
    """Return the inner content of the first `keyword ( ... )` block, tracking nested parens."""
    m = re.search(rf'\b{re.escape(keyword)}\s*\(', text, re.IGNORECASE)
    if not m:
        return ""
    start = m.end()
    depth = 1
    i = start
    while i < len(text) and depth > 0:
        if text[i] == "(":
            depth += 1
        elif text[i] == ")":
            depth -= 1
        i += 1
    return text[start : i - 1] if depth == 0 else ""


def _extract_all_blocks(text: str, keyword: str) -> list[str]:
    """Return inner contents of ALL `keyword ( ... )` blocks found in text."""
    blocks: list[str] = []
    search_from = 0
    while True:
        m = re.search(rf'\b{re.escape(keyword)}\s*\(', text[search_from:], re.IGNORECASE)
        if not m:
            break
        abs_start = search_from + m.end()
        depth = 1
        i = abs_start
        while i < len(text) and depth > 0:
            if text[i] == "(":
                depth += 1
            elif text[i] == ")":
                depth -= 1
            i += 1
        if depth == 0:
            blocks.append(text[abs_start : i - 1])
            search_from = i
        else:
            break
    return blocks


class FileService:
    def __init__(self, msts_root: str) -> None:
        self.root = Path(msts_root)
        # Directory listing cache: dir Path -> {casefolded filename: Path}. Lookups like
        # find_consist_file() used to re-scan the whole directory (iterdir) on every single
        # call, which is fine for a few hundred files but turns into a severe UI freeze once
        # a folder holds thousands of consists/stock — the same directory got rescanned once
        # per referenced consist/engine/wagon, every time a check/fix/delete ran. Build the
        # index once per directory and reuse it for the life of this FileService instance.
        self._dir_cache: dict[Path, dict[str, Path]] = {}
        self._stock_cache: dict[str, list[tuple[str, str]]] = {}

    def invalidate_cache(self) -> None:
        """Drop cached directory listings. Call after anything that adds/removes/renames
        files under the MSTS tree (install, delete) so subsequent lookups see the change."""
        self._dir_cache.clear()
        self._stock_cache.clear()

    def _dir_index(self, directory: Path) -> dict[str, Path]:
        index = self._dir_cache.get(directory)
        if index is None:
            index = {}
            if directory.exists():
                for f in directory.iterdir():
                    if f.is_file():
                        index[f.name.casefold()] = f
            self._dir_cache[directory] = index
        return index

    def _find_existing_file(self, directory: Path, filename: str) -> Path | None:
        """Return the real directory entry for a filename, preserving on-disk casing."""
        index = self._dir_index(directory)
        hit = index.get(filename.casefold())
        if hit is not None:
            return hit
        # Cache miss: the file may have appeared after the index was built (e.g. a backup
        # restore in the same session). Fall back to a single stat rather than a full rescan.
        target = directory / filename
        if target.exists():
            index[filename.casefold()] = target
            return target
        return None

    @property
    def routes_dir(self) -> Path:
        return self.root / "ROUTES"

    @property
    def consists_dir(self) -> Path:
        return self.root / "TRAINS" / "CONSISTS"

    @property
    def trainset_dir(self) -> Path:
        return self.root / "TRAINS" / "TRAINSET"

    # ── Route navigation ──────────────────────────────────────────────────

    def get_routes(self) -> list[Route]:
        if not self.routes_dir.exists():
            return []
        routes = []
        for d in sorted(self.routes_dir.iterdir()):
            if not d.is_dir():
                continue
            route = Route(
                name=d.name,
                path=d,
                activity_count=len(list((d / "ACTIVITIES").glob("*.act")) if (d / "ACTIVITIES").exists() else []),
                service_count=len(list((d / "SERVICES").glob("*.srv")) if (d / "SERVICES").exists() else []),
                path_count=len(list((d / "PATHS").glob("*.pat")) if (d / "PATHS").exists() else []),
                traffic_count=len(list((d / "TRAFFIC").glob("*.trf")) if (d / "TRAFFIC").exists() else []),
            )
            routes.append(route)
        return routes

    def get_route_path(self, route_name: str) -> Path:
        return self.routes_dir / route_name

    def get_activities_dir(self, route_name: str) -> Path:
        return self.routes_dir / route_name / "ACTIVITIES"

    def get_services_dir(self, route_name: str) -> Path:
        return self.routes_dir / route_name / "SERVICES"

    def get_paths_dir(self, route_name: str) -> Path:
        return self.routes_dir / route_name / "PATHS"

    def get_traffic_dir(self, route_name: str) -> Path:
        return self.routes_dir / route_name / "TRAFFIC"

    def _list_by_ext(self, directory: Path, ext: str) -> list[Path]:
        return sorted(p for p in self._dir_index(directory).values() if p.suffix.lower() == ext)

    def list_activity_files(self, route_name: str) -> list[Path]:
        return self._list_by_ext(self.get_activities_dir(route_name), ".act")

    def list_service_files(self, route_name: str) -> list[Path]:
        return self._list_by_ext(self.get_services_dir(route_name), ".srv")

    def list_path_files(self, route_name: str) -> list[Path]:
        return self._list_by_ext(self.get_paths_dir(route_name), ".pat")

    def list_traffic_files(self, route_name: str) -> list[Path]:
        return self._list_by_ext(self.get_traffic_dir(route_name), ".trf")

    def list_consist_files(self) -> list[Path]:
        return self._list_by_ext(self.consists_dir, ".con")

    def _list_all_stock(self, ext: str) -> list[tuple[str, str]]:
        """Return (name, folder) for every `ext` file in TRAINSET, sorted by name.
        Cached — TRAINSET can hold thousands of stock folders, and this is re-run
        every time the Fix Stock dialog is opened, which used to mean a full
        re-scan of the entire folder tree per dialog open."""
        cached = self._stock_cache.get(ext)
        if cached is not None:
            return cached
        result: list[tuple[str, str]] = []
        if self.trainset_dir.exists():
            for folder in sorted(self.trainset_dir.iterdir()):
                if folder.is_dir():
                    for f in sorted(folder.glob(f"*.{ext}")):
                        result.append((f.stem, folder.name))
        self._stock_cache[ext] = result
        return result

    def list_all_engines(self) -> list[tuple[str, str]]:
        """Return (name, folder) for every .eng file in TRAINSET, sorted by name."""
        return self._list_all_stock("eng")

    def list_all_wagons(self) -> list[tuple[str, str]]:
        """Return (name, folder) for every .wag file in TRAINSET, sorted by name."""
        return self._list_all_stock("wag")

    def get_consist_names(self) -> list[str]:
        return [f.stem for f in self.list_consist_files()]

    def get_consist_names_lower(self) -> set[str]:
        return {f.stem.lower() for f in self.list_consist_files()}

    def find_consist_file(self, name: str) -> Path | None:
        clean_name = _clean_msts_value(name)
        for candidate in dict.fromkeys((name, clean_name)):
            found = self._find_existing_file(self.consists_dir, f"{candidate}.con")
            if found:
                return found
        wanted = _normalize_msts_name(clean_name)
        for f in self.list_consist_files():
            if _normalize_msts_name(f.stem) == wanted:
                return f
        return None

    def find_path_file(self, route_name: str, path_id: str) -> Path | None:
        clean_path_id = _clean_msts_value(path_id)
        paths_dir = self.get_paths_dir(route_name)
        for candidate in dict.fromkeys((path_id, clean_path_id)):
            found = self._find_existing_file(paths_dir, f"{candidate}.pat")
            if found:
                return found
        wanted = _normalize_msts_name(clean_path_id)
        for f in self.list_path_files(route_name):
            if _normalize_msts_name(f.stem) == wanted:
                return f
        return None

    def find_service_file(self, route_name: str, name: str) -> Path | None:
        clean_name = _clean_msts_value(name)
        services_dir = self.get_services_dir(route_name)
        for candidate in dict.fromkeys((name, clean_name)):
            found = self._find_existing_file(services_dir, f"{candidate}.srv")
            if found:
                return found
        wanted = _normalize_msts_name(clean_name)
        for f in self.list_service_files(route_name):
            if _normalize_msts_name(f.stem) == wanted:
                return f
        return None

    def find_traffic_file(self, route_name: str, name: str) -> Path | None:
        clean_name = _clean_msts_value(name)
        traffic_dir = self.get_traffic_dir(route_name)
        for candidate in dict.fromkeys((name, clean_name)):
            found = self._find_existing_file(traffic_dir, f"{candidate}.trf")
            if found:
                return found
        wanted = _normalize_msts_name(clean_name)
        for f in self.list_traffic_files(route_name):
            if _normalize_msts_name(f.stem) == wanted:
                return f
        return None

    def engine_exists(self, name: str, folder: str) -> bool:
        eng = self.trainset_dir / folder / f"{name}.eng"
        return eng.exists()

    def wagon_exists(self, name: str, folder: str) -> bool:
        wag = self.trainset_dir / folder / f"{name}.wag"
        return wag.exists()

    # ── File parsers ──────────────────────────────────────────────────────

    def parse_activity(self, file_path: Path) -> Activity:
        from models.activity import ServiceRef
        text = _read_msts_file(file_path)

        # Header fields
        header_block = _extract_block(text, "Tr_Activity_Header")
        name = _extract_name(header_block or text) or file_path.stem
        src = header_block or text
        route_id = _clean_msts_value(_extract_quoted(src, "RouteID") or _extract_inner(src, "RouteID"))
        description = _extract_quoted(header_block or text, "Description")
        start_time = _extract_value(header_block or text, "StartTime")
        duration = ""
        dm = re.search(r'\bDuration\s*\(\s*(\d+)\s+(\d+)\s*\)', header_block or text, re.IGNORECASE)
        if dm:
            duration = f"{dm.group(1)}h {dm.group(2)}m"

        # Player service — Train_Config and PathID live INSIDE the Player_Service_Definition block
        ps_block = _extract_block(text, "Player_Service_Definition")
        player_service = (_extract_leading_quoted(ps_block) or _extract_name(ps_block)) if ps_block else ""
        player_consist = _clean_msts_value(_extract_quoted(ps_block, "Train_Config") or _extract_inner(ps_block, "Train_Config")) if ps_block else ""
        player_path = _clean_msts_value(_extract_quoted(ps_block, "PathID") or _extract_inner(ps_block, "PathID")) if ps_block else ""

        # AI services — each AI_Service_Definition block has its own Train_Config and PathID
        ai_services: list[ServiceRef] = []
        ai_block = _extract_block(text, "AI_Activity")
        if ai_block:
            for ai_svc_block in _extract_all_blocks(ai_block, "AI_Service_Definition"):
                ai_services.append(ServiceRef(
                    name=_extract_name(ai_svc_block) or "(unnamed AI)",
                    consist_name=_clean_msts_value(_extract_quoted(ai_svc_block, "Train_Config") or _extract_inner(ai_svc_block, "Train_Config")),
                    path_id=_clean_msts_value(_extract_quoted(ai_svc_block, "PathID") or _extract_inner(ai_svc_block, "PathID")),
                ))

        # Traffic service file references — Tr_Svc_Item ( "name" ) or Service_Definition ( "name" )
        traffic_names: list[str] = []
        traffic_block = _extract_block(text, "Traffic_Definition")
        if traffic_block:
            traffic_names = re.findall(r'\bTr_Svc_Item\s*\(\s*"([^"]+)"', traffic_block, re.IGNORECASE)
            if not traffic_names:
                traffic_names = [
                    quoted or unquoted
                    for quoted, unquoted in re.findall(
                        r'\bService_Definition\s*\(\s*(?:"([^"]+)"|([^\s()"]+))(?:\s+\d{4,5}\b)?',
                        traffic_block,
                        re.IGNORECASE,
                    )
                ]

        return Activity(
            name=name,
            route_id=route_id,
            file_path=file_path,
            player_service=player_service,
            player_consist=player_consist,
            player_path=player_path,
            ai_services=ai_services,
            traffic_service_names=list(dict.fromkeys(traffic_names)),  # deduplicated, order-preserving
            description=description,
            start_time=start_time,
            duration=duration,
        )

    def parse_service(self, file_path: Path) -> dict:
        text = _read_msts_file(file_path)
        # Try to get data from the Tr_Service_Definition block; fall back to full text
        svc_block = _extract_block(text, "Tr_Service_Definition") or _extract_block(text, "Service_Definition") or text
        name    = _extract_name(svc_block) or file_path.stem
        consist = _clean_msts_value(_extract_quoted(svc_block, "Train_Config") or _extract_inner(svc_block, "Train_Config"))
        path_id = _clean_msts_value(_extract_quoted(svc_block, "PathID") or _extract_inner(svc_block, "PathID"))
        return {"name": name, "consist": consist, "path_id": path_id, "file_path": file_path}

    def parse_consist(self, file_path: Path) -> Consist:
        text = _read_msts_file(file_path)
        name = _extract_name(text) or file_path.stem
        engines = [EngineRef(name=n, folder=f) for n, f in _parse_stock_refs(text, "EngineData")]
        wagons = [WagonRef(name=n, folder=f) for n, f in _parse_stock_refs(text, "WagonData")]
        return Consist(name=name, file_path=file_path, engines=engines, wagons=wagons)

    # ── File type detection (for installer) ──────────────────────────────

    def classify_msts_files(self, paths: list[Path]) -> dict[str, list[Path]]:
        """Group files by MSTS type."""
        groups: dict[str, list[Path]] = {
            "act": [], "srv": [], "pat": [], "trf": [], "con": [], "other": [],
        }
        for p in paths:
            ext = p.suffix.lower().lstrip(".")
            if ext in groups:
                groups[ext].append(p)
            else:
                groups["other"].append(p)
        return groups

    def get_install_target(self, file_path: Path, route_name: str | None = None) -> Path | None:
        """Return the MSTS target directory for a given file."""
        ext = file_path.suffix.lower()
        mapping = {
            ".act": lambda: self.get_activities_dir(route_name) if route_name else None,
            ".srv": lambda: self.get_services_dir(route_name) if route_name else None,
            ".pat": lambda: self.get_paths_dir(route_name) if route_name else None,
            ".trf": lambda: self.get_traffic_dir(route_name) if route_name else None,
            ".con": lambda: self.consists_dir,
        }
        fn = mapping.get(ext)
        return fn() if fn else None

    def detect_route_from_activity(self, act_path: Path) -> str:
        """Parse RouteID from an .act file to find its route folder."""
        text = _read_msts_file(act_path)
        route_id = _clean_msts_value(_extract_quoted(text, "RouteID") or _extract_inner(text, "RouteID"))
        if not route_id:
            return ""
        # Match against existing route folders (case-insensitive)
        if self.routes_dir.exists():
            for d in self.routes_dir.iterdir():
                if d.is_dir() and d.name.lower() == route_id.lower():
                    return d.name
        return route_id

    def iter_all_activity_files(self) -> Iterator[tuple[str, Path]]:
        """Yield (route_name, act_path) for every activity in every route."""
        for route in self.get_routes():
            for act in self.list_activity_files(route.name):
                yield route.name, act
