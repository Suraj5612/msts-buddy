from __future__ import annotations
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from services.file_service import FileService, _read_msts_file
from services.backup_service import BackupService
from services.logger_service import LoggerService


@dataclass
class DeleteResult:
    success: bool
    deleted_files: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    message: str = ""


ProgressCallback = Callable[[int, str], None]


class ActivityDeleter:
    def __init__(
        self,
        file_service: FileService,
        backup_service: BackupService,
        logger: LoggerService,
    ) -> None:
        self._fs = file_service
        self._backup = backup_service
        self._log = logger

    def get_activity_files(self, route_name: str, act_stem: str) -> list[Path]:
        """Return all files associated with an activity (act + srv/pat/trf)."""
        activity_path = self._fs.get_activities_dir(route_name) / f"{act_stem}.act"
        if not activity_path.exists():
            return []

        files: list[Path] = [activity_path]
        seen: set[Path] = {activity_path.resolve()}

        def _add(p: Path | None) -> None:
            if p and p.resolve() not in seen:
                seen.add(p.resolve())
                files.append(p)

        try:
            activity = self._fs.parse_activity(activity_path)

            # Collect all service names: player + AI services + traffic services
            all_service_names: list[str] = []
            if activity.player_service:
                all_service_names.append(activity.player_service)
            all_service_names.extend(svc.name for svc in activity.ai_services)
            all_service_names.extend(activity.traffic_service_names)

            for svc_name in dict.fromkeys(all_service_names):
                srv_path = self._fs.find_service_file(route_name, svc_name)
                if srv_path:
                    _add(srv_path)
                    svc = self._fs.parse_service(srv_path)
                    path_id = svc.get("path_id", "")
                    if path_id:
                        _add(self._fs.find_path_file(route_name, path_id))

            # Player path (directly from Activity — covers cases where service parse differs)
            if activity.player_path:
                _add(self._fs.find_path_file(route_name, activity.player_path))

            # Paths referenced directly in AI_Service_Definition blocks
            for ai_svc in activity.ai_services:
                if ai_svc.path_id:
                    _add(self._fs.find_path_file(route_name, ai_svc.path_id))

            # Traffic file (.trf): leading quoted name in Traffic_Definition ( "name" ... )
            text = _read_msts_file(activity_path)
            trf_match = re.search(r'\bTraffic_Definition\s*\(\s*"([^"]+)"', text, re.IGNORECASE)
            if trf_match:
                _add(self._fs.find_traffic_file(route_name, trf_match.group(1).strip()))

        except Exception as e:
            self._log.warning(f"Could not parse activity for full dependency list: {e}")

        return files

    def delete(
        self,
        route_name: str,
        act_stem: str,
        backup: bool = True,
        progress: ProgressCallback | None = None,
    ) -> DeleteResult:
        def _p(pct: int, msg: str) -> None:
            if progress:
                progress(pct, msg)
            self._log.info(msg)

        result = DeleteResult(success=False)
        files = self.get_activity_files(route_name, act_stem)

        if not files:
            result.message = "No files found for this activity"
            return result

        _p(10, f"Found {len(files)} files to delete")

        if backup:
            _p(20, "Creating backup...")
            self._backup.backup_files(files, f"Delete_{act_stem}")

        total = len(files)
        for idx, fp in enumerate(files):
            pct = 30 + int(65 * idx / max(total, 1))
            try:
                fp.unlink()
                result.deleted_files.append(fp.name)
                _p(pct, f"Deleted: {fp.name}")
            except OSError as e:
                result.errors.append(f"{fp.name}: {e}")
                self._log.error(f"Could not delete {fp}: {e}")

        result.success = len(result.deleted_files) > 0
        result.message = f"Deleted {len(result.deleted_files)} files"
        _p(100, result.message)
        return result
