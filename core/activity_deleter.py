from __future__ import annotations
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from services.file_service import (
    FileService,
    _read_msts_file,
    _extract_block,
    _extract_all_blocks,
    _extract_quoted,
    _extract_inner,
    _clean_msts_value,
)
from services.backup_service import BackupService
from services.logger_service import LoggerService
from core.activity_checker import DependencyResolver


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
        """Return all files associated with an activity using the full dependency tree."""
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
            # Use the same dependency resolver as the checker to get the full tree
            resolver = DependencyResolver(self._fs, route_name, self._log)
            report = resolver.build_dependency_tree(activity_path)

            all_trains = ([report.player] if report.player else []) + report.ai_trains
            for train in all_trains:
                svc = train.service
                _add(svc.srv_path)
                if svc.consist:
                    _add(svc.consist.con_path)
                if svc.path:
                    _add(svc.path.pat_path)

            # Traffic file (.trf): DependencyResolver folds traffic services into ai_trains
            # but doesn't store the .trf path itself — extract it from the .act directly.
            # The name after "Traffic_Definition (" is often an unquoted bareword, not "quoted".
            text = _read_msts_file(activity_path)
            trf_match = re.search(
                r'\bTraffic_Definition\s*\(\s*(?:"([^"]+)"|([^\s()"]+))',
                text, re.IGNORECASE,
            )
            if trf_match:
                trf_name = (trf_match.group(1) or trf_match.group(2)).strip()
                _add(self._fs.find_traffic_file(route_name, trf_name))

            # Header-level PathID: MSTS uses this for the "trails" path followed by
            # loose/free-roaming background traffic, separate from any service's own PathID.
            header_block = _extract_block(text, "Tr_Activity_Header")
            if header_block:
                trails_path = _clean_msts_value(
                    _extract_quoted(header_block, "PathID") or _extract_inner(header_block, "PathID")
                )
                if trails_path:
                    _add(self._fs.find_path_file(route_name, trails_path))

            # Static rolling stock placed directly in the world (ActivityObject / WagonsList)
            # references a consist by name but has no Service_Definition of its own, so the
            # dependency tree above never sees it.
            for obj_block in _extract_all_blocks(text, "ActivityObject"):
                if not re.search(r'\bObjectType\s*\(\s*WagonsList\s*\)', obj_block, re.IGNORECASE):
                    continue
                m = re.search(r'\bTrainCfg\s*\(\s*"([^"]+)"', obj_block, re.IGNORECASE)
                if m:
                    _add(self._fs.find_consist_file(m.group(1).strip()))

        except Exception as e:
            self._log.warning(f"Could not resolve full dependency tree: {e}")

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
        if result.deleted_files:
            self._fs.invalidate_cache()
        _p(100, result.message)
        return result
