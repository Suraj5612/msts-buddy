from __future__ import annotations
import zipfile
from pathlib import Path
from typing import Callable

from services.file_service import (
    FileService,
    _clean_msts_value,
    _extract_block,
    _extract_leading_quoted,
    _normalize_msts_name,
    _read_msts_file,
)
from services.logger_service import LoggerService


ProgressCallback = Callable[[int, str], None]


_PACKAGE_FOLDERS = {
    ".act": ("ACTIVITIES",),
    ".srv": ("SERVICES",),
    ".pat": ("PATHS",),
    ".trf": ("TRAFFIC",),
    ".con": ("TRAINS", "CONSISTS"),
}


class ActivityPackager:
    def __init__(self, file_service: FileService, logger: LoggerService) -> None:
        self._fs = file_service
        self._log = logger

    def package(
        self,
        route_name: str,
        act_path: Path,
        output_dir: str,
        progress: ProgressCallback | None = None,
    ) -> tuple[bool, str, str]:
        """
        Returns (success, zip_path, stock_report_text).
        """
        def _p(pct: int, msg: str) -> None:
            if progress:
                progress(pct, msg)
            self._log.info(msg)

        _p(5, f"Packaging: {act_path.name}")
        route_name = self._route_from_activity_path(act_path, route_name)
        activity = self._fs.parse_activity(act_path)
        collected: list[Path] = [act_path]
        stock_lines: list[str] = ["Required Rolling Stock", "=" * 40]
        seen_consists: set[str] = set()
        services_to_check = list(activity.traffic_service_names)
        if activity.player_service:
            services_to_check.insert(0, activity.player_service)

        _p(12, "Collecting traffic file...")
        traffic_names = self._traffic_names_from_activity(act_path)
        for traffic_name in traffic_names:
            trf_path = self._find_traffic(route_name, act_path, traffic_name)
            if trf_path:
                collected.append(trf_path)
                break
            else:
                self._log.warning(f"Traffic file not found: {traffic_name}.trf")

        _p(15, "Collecting service files...")
        for svc_name in services_to_check:
            srv_path = self._find_service(route_name, act_path, svc_name)
            if srv_path:
                collected.append(srv_path)
                svc = self._fs.parse_service(srv_path)
                # Collect path
                path_id = svc.get("path_id", "")
                if path_id:
                    pat = self._find_path(route_name, act_path, path_id)
                    if pat:
                        collected.append(pat)
                # Collect consist
                consist_name = svc.get("consist", "")
                if consist_name and consist_name.lower() not in seen_consists:
                    seen_consists.add(consist_name.lower())
                    con_path = self._fs.find_consist_file(consist_name)
                    if con_path:
                        collected.append(con_path)
                        consist = self._fs.parse_consist(con_path)
                        for eng in consist.engines:
                            stock_lines.append(f"  [ENG] {eng.name}  ({eng.folder})")
                        for wag in consist.wagons:
                            stock_lines.append(f"  [WAG] {wag.name}  ({wag.folder})")

        # Deduplicate
        unique = list({p.resolve(): p for p in collected}.values())
        _p(50, f"Collected {len(unique)} files")

        # Build ZIP
        out_dir = Path(output_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        zip_name = f"{act_path.stem}_package.zip"
        zip_path = out_dir / zip_name

        _p(60, "Creating ZIP archive...")
        package_root = self._safe_package_root(act_path.stem)
        with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
            for idx, fp in enumerate(unique):
                arcname = self._archive_name(package_root, fp)
                zf.write(fp, arcname)
                pct = 60 + int(35 * idx / len(unique))
                _p(pct, f"Added: {arcname}")

        stock_report = "\n".join(stock_lines)
        _p(100, f"Package created: {zip_name}")
        return True, str(zip_path), stock_report

    def _find_service(self, route_name: str, act_path: Path, name: str) -> Path | None:
        return (
            self._find_route_sibling_file(act_path, ("SERVICES", "services"), name, ".srv")
            or self._fs.find_service_file(route_name, name)
        )

    def _find_path(self, route_name: str, act_path: Path, name: str) -> Path | None:
        return (
            self._find_route_sibling_file(act_path, ("PATHS", "paths"), name, ".pat")
            or self._fs.find_path_file(route_name, name)
        )

    def _find_traffic(self, route_name: str, act_path: Path, name: str) -> Path | None:
        return (
            self._find_route_sibling_file(act_path, ("TRAFFIC", "traffic"), name, ".trf")
            or self._fs.find_traffic_file(route_name, name)
        )

    @staticmethod
    def _find_route_sibling_file(
        act_path: Path,
        folder_names: tuple[str, ...],
        name: str,
        suffix: str,
    ) -> Path | None:
        route_root = ActivityPackager._activity_route_root(act_path)
        if not route_root:
            return None

        folder = None
        wanted_folders = {n.casefold() for n in folder_names}
        for child in route_root.iterdir() if route_root.exists() else []:
            if child.is_dir() and child.name.casefold() in wanted_folders:
                folder = child
                break
        if not folder:
            return None

        clean_name = _clean_msts_value(name)
        for candidate in dict.fromkeys((name, clean_name)):
            direct = folder / f"{candidate}{suffix}"
            if direct.exists():
                return direct

        wanted = _normalize_msts_name(clean_name)
        for fp in folder.glob(f"*{suffix}"):
            if _normalize_msts_name(fp.stem) == wanted:
                return fp
        return None

    @staticmethod
    def _traffic_names_from_activity(act_path: Path) -> list[str]:
        text = _read_msts_file(act_path)
        traffic_block = _extract_block(text, "Traffic_Definition")
        names: list[str] = []

        explicit_name = _extract_leading_quoted(traffic_block)
        if explicit_name:
            names.append(explicit_name)
        else:
            raw = traffic_block.strip()
            if raw:
                service_pos = raw.casefold().find("service_definition")
                candidate = raw[:service_pos] if service_pos >= 0 else raw.splitlines()[0]
                candidate = candidate.strip(' " \t\r\n()')
                if candidate:
                    names.append(candidate)

        names.append(act_path.stem)
        return list(dict.fromkeys(n for n in names if n))

    @staticmethod
    def _route_from_activity_path(act_path: Path, fallback: str) -> str:
        route_root = ActivityPackager._activity_route_root(act_path)
        if route_root and route_root.name:
            return route_root.name
        return fallback

    @staticmethod
    def _activity_route_root(act_path: Path) -> Path | None:
        parent = act_path.parent
        if parent.name.casefold() == "activities" and parent.parent.name:
            return parent.parent
        return None

    @staticmethod
    def _safe_package_root(name: str) -> str:
        safe = "".join(c if c not in '<>:"/\\|?*' else "_" for c in name).strip()
        return safe or "Activity_Package"

    @staticmethod
    def _archive_name(package_root: str, file_path: Path) -> str:
        folder = _PACKAGE_FOLDERS.get(file_path.suffix.lower(), ("OTHER",))
        return str(Path(package_root, *folder, file_path.name)).replace("\\", "/")
