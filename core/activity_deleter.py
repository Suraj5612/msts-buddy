from __future__ import annotations
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from services.file_service import FileService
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
        """Return all files associated with an activity (act + related srv/pat/trf)."""
        activity_path = self._fs.get_activities_dir(route_name) / f"{act_stem}.act"
        files: list[Path] = []
        if activity_path.exists():
            files.append(activity_path)

        # Parse the activity to find associated services
        if activity_path.exists():
            try:
                activity = self._fs.parse_activity(activity_path)
                all_services = list(activity.traffic_service_names)
                if activity.player_service:
                    all_services.insert(0, activity.player_service)

                for svc_name in all_services:
                    lower = svc_name.lower()
                    for srv_path in self._fs.list_service_files(route_name):
                        if srv_path.stem.lower() == lower:
                            files.append(srv_path)
                            svc = self._fs.parse_service(srv_path)
                            path_id = svc.get("path_id", "")
                            if path_id:
                                for pat in self._fs.list_path_files(route_name):
                                    if pat.stem.lower() == path_id.lower():
                                        files.append(pat)
            except Exception as e:
                self._log.warning(f"Could not parse activity for full dependency list: {e}")

        return list({p.resolve(): p for p in files}.values())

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
