from __future__ import annotations
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from services.file_service import FileService
from services.backup_service import BackupService
from services.logger_service import LoggerService


@dataclass
class BrokenActivity:
    route_name: str
    act_path: Path
    activity_name: str
    missing_consists: list[str] = field(default_factory=list)


@dataclass
class ReplaceResult:
    success: bool
    replaced_in: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    message: str = ""


ProgressCallback = Callable[[int, str], None]


class ConsistReplacer:
    def __init__(
        self,
        file_service: FileService,
        backup_service: BackupService,
        logger: LoggerService,
    ) -> None:
        self._fs = file_service
        self._backup = backup_service
        self._log = logger

    def find_broken_activities(self, progress: ProgressCallback | None = None) -> list[BrokenActivity]:
        """Scan all activities across all routes for missing consists."""
        def _p(pct: int, msg: str) -> None:
            if progress:
                progress(pct, msg)

        known_consists = self._fs.get_consist_names_lower()
        routes = self._fs.get_routes()
        broken: list[BrokenActivity] = []
        total_routes = len(routes)

        for ridx, route in enumerate(routes):
            pct = int(90 * ridx / max(total_routes, 1))
            _p(pct, f"Scanning route: {route.name}")
            act_files = self._fs.list_activity_files(route.name)
            for act_path in act_files:
                activity = self._fs.parse_activity(act_path)
                all_services = list(activity.traffic_service_names)
                if activity.player_service:
                    all_services.insert(0, activity.player_service)

                missing: list[str] = []
                for svc_name in all_services:
                    srv_path = self._find_service(route.name, svc_name)
                    if not srv_path:
                        continue
                    svc = self._fs.parse_service(srv_path)
                    consist_name = svc.get("consist", "")
                    if consist_name and consist_name.lower() not in known_consists:
                        if consist_name not in missing:
                            missing.append(consist_name)

                if missing:
                    broken.append(BrokenActivity(
                        route_name=route.name,
                        act_path=act_path,
                        activity_name=activity.name or act_path.stem,
                        missing_consists=missing,
                    ))

        _p(100, f"Found {len(broken)} broken activities")
        return broken

    def replace(
        self,
        replacements: dict[str, str],
        progress: ProgressCallback | None = None,
    ) -> ReplaceResult:
        """
        replacements: {missing_consist_name: replacement_consist_name}
        Updates all service files referencing missing consists.
        """
        def _p(pct: int, msg: str) -> None:
            if progress:
                progress(pct, msg)
            self._log.info(msg)

        result = ReplaceResult(success=False)
        if not replacements:
            result.message = "No replacements specified"
            return result

        # Collect all service files
        _p(5, "Collecting service files for replacement...")
        all_service_files: list[Path] = []
        for route in self._fs.get_routes():
            all_service_files.extend(self._fs.list_service_files(route.name))

        # Backup
        _p(15, "Creating backup...")
        files_to_backup = []
        for srv_path in all_service_files:
            svc = self._fs.parse_service(srv_path)
            consist = svc.get("consist", "")
            if consist and consist.lower() in {k.lower() for k in replacements}:
                files_to_backup.append(srv_path)

        if files_to_backup:
            self._backup.backup_files(files_to_backup, "Consist_Replace")

        # Perform replacement
        total = len(files_to_backup)
        for idx, srv_path in enumerate(files_to_backup):
            pct = 20 + int(75 * idx / max(total, 1))
            try:
                text = srv_path.read_text(encoding="utf-8-sig")
            except UnicodeDecodeError:
                try:
                    text = srv_path.read_text(encoding="windows-1252")
                except Exception as e:
                    result.errors.append(f"{srv_path.name}: {e}")
                    continue

            modified = text
            for missing, replacement in replacements.items():
                pattern = re.compile(
                    rf'(\bTrain_Config\s*\(\s*){re.escape(missing)}(\s*\))',
                    re.IGNORECASE,
                )
                modified = pattern.sub(rf'\g<1>{replacement}\g<2>', modified)

            if modified != text:
                try:
                    srv_path.write_text(modified, encoding="utf-8")
                    result.replaced_in.append(srv_path.name)
                    _p(pct, f"Updated: {srv_path.name}")
                except OSError as e:
                    result.errors.append(f"{srv_path.name}: {e}")

        result.success = len(result.replaced_in) > 0
        result.message = (
            f"Updated {len(result.replaced_in)} service files"
            if result.success else "No service files required changes"
        )
        _p(100, result.message)
        return result

    def _find_service(self, route_name: str, name: str) -> Path | None:
        lower = name.lower()
        for p in self._fs.list_service_files(route_name):
            if p.stem.lower() == lower:
                return p
        return None
