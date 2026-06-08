from __future__ import annotations
import re
from pathlib import Path
from typing import Iterator

from models.activity import Activity
from models.consist import Consist, EngineRef, WagonRef
from models.route import Route


def _read_msts_file(path: Path) -> str:
    """Read MSTS file trying common encodings."""
    for enc in ("utf-8-sig", "windows-1252", "latin-1"):
        try:
            return path.read_text(encoding=enc)
        except (UnicodeDecodeError, OSError):
            continue
    return ""


def _extract_value(text: str, key: str) -> str:
    m = re.search(rf'\b{re.escape(key)}\s*\(\s*"?([^")\s]+)"?\s*\)', text, re.IGNORECASE)
    return m.group(1) if m else ""


def _extract_quoted(text: str, key: str) -> str:
    m = re.search(rf'\b{re.escape(key)}\s*\(\s*"([^"]+)"\s*\)', text, re.IGNORECASE)
    return m.group(1) if m else ""


def _extract_name(text: str) -> str:
    result = _extract_quoted(text, "Name")
    if not result:
        result = _extract_value(text, "Name")
    return result


class FileService:
    def __init__(self, msts_root: str) -> None:
        self.root = Path(msts_root)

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

    def list_activity_files(self, route_name: str) -> list[Path]:
        d = self.get_activities_dir(route_name)
        return sorted(d.glob("*.act")) if d.exists() else []

    def list_service_files(self, route_name: str) -> list[Path]:
        d = self.get_services_dir(route_name)
        return sorted(d.glob("*.srv")) if d.exists() else []

    def list_path_files(self, route_name: str) -> list[Path]:
        d = self.get_paths_dir(route_name)
        return sorted(d.glob("*.pat")) if d.exists() else []

    def list_traffic_files(self, route_name: str) -> list[Path]:
        d = self.get_traffic_dir(route_name)
        return sorted(d.glob("*.trf")) if d.exists() else []

    def list_consist_files(self) -> list[Path]:
        return sorted(self.consists_dir.glob("*.con")) if self.consists_dir.exists() else []

    def get_consist_names(self) -> list[str]:
        return [f.stem for f in self.list_consist_files()]

    def get_consist_names_lower(self) -> set[str]:
        return {f.stem.lower() for f in self.list_consist_files()}

    def find_consist_file(self, name: str) -> Path | None:
        target = self.consists_dir / f"{name}.con"
        if target.exists():
            return target
        # Case-insensitive fallback
        lower = name.lower()
        for f in self.list_consist_files():
            if f.stem.lower() == lower:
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
        text = _read_msts_file(file_path)
        name = _extract_name(text) or file_path.stem
        route_id = _extract_value(text, "RouteID")
        description = _extract_quoted(text, "Description")
        start_time = _extract_value(text, "StartTime")
        duration = ""
        dm = re.search(r'\bDuration\s*\(\s*(\d+)\s+(\d+)\s*\)', text, re.IGNORECASE)
        if dm:
            duration = f"{dm.group(1)}h {dm.group(2)}m"
        player_service = _extract_quoted(text, "Player_Service_Definition") or ""
        if not player_service:
            # Try extracting from Name inside Player_Service_Definition block
            ps_match = re.search(r'Player_Service_Definition\s*\((.*?)(?=\nAI_Activity|\nTr_Activity_Objects|$)',
                                  text, re.IGNORECASE | re.DOTALL)
            if ps_match:
                player_service = _extract_name(ps_match.group(1)) or ""
        traffic_services: list[str] = re.findall(
            r'\bService_Definition\s*\(\s*"?([^")\s]+)"?\s*\)', text, re.IGNORECASE
        )
        return Activity(
            name=name,
            route_id=route_id,
            file_path=file_path,
            player_service=player_service,
            traffic_service_names=list(set(traffic_services)),
            description=description,
            start_time=start_time,
            duration=duration,
        )

    def parse_service(self, file_path: Path) -> dict:
        text = _read_msts_file(file_path)
        name = _extract_name(text) or file_path.stem
        consist = _extract_value(text, "Train_Config")
        path_id = _extract_value(text, "PathID")
        return {"name": name, "consist": consist, "path_id": path_id, "file_path": file_path}

    def parse_consist(self, file_path: Path) -> Consist:
        text = _read_msts_file(file_path)
        name = _extract_name(text) or file_path.stem
        engines = [EngineRef(name=n, folder=f) for n, f in
                   re.findall(r'\bEngineData\s*\(\s*(\S+)\s+(\S+)\s*\)', text, re.IGNORECASE)]
        wagons = [WagonRef(name=n, folder=f) for n, f in
                  re.findall(r'\bWagonData\s*\(\s*(\S+)\s+(\S+)\s*\)', text, re.IGNORECASE)]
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
        route_id = _extract_value(text, "RouteID")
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
