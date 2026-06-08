from __future__ import annotations
import shutil
import tempfile
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import py7zr
import rarfile

from services.file_service import FileService
from services.backup_service import BackupService
from services.logger_service import LoggerService


@dataclass
class InstallResult:
    success: bool
    installed_files: list[str] = field(default_factory=list)
    skipped_files: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    route_name: str = ""
    message: str = ""


ProgressCallback = Callable[[int, str], None]


class ActivityInstaller:
    MSTS_EXTENSIONS = {".act", ".srv", ".pat", ".trf", ".con"}

    def __init__(
        self,
        file_service: FileService,
        backup_service: BackupService,
        logger: LoggerService,
    ) -> None:
        self._fs = file_service
        self._backup = backup_service
        self._log = logger

    def install(self, archive_path: str, progress: ProgressCallback | None = None) -> InstallResult:
        path = Path(archive_path)
        result = InstallResult(success=False)

        def _progress(pct: int, msg: str) -> None:
            if progress:
                progress(pct, msg)
            self._log.info(msg)

        _progress(5, f"Opening archive: {path.name}")
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp = Path(tmp_dir)
            try:
                self._extract(path, tmp)
            except Exception as e:
                result.errors.append(f"Extraction failed: {e}")
                result.message = str(e)
                return result

            _progress(20, "Scanning extracted files...")
            all_files = [f for f in tmp.rglob("*") if f.is_file()]
            msts_files = [f for f in all_files if f.suffix.lower() in self.MSTS_EXTENSIONS]

            if not msts_files:
                result.errors.append("No MSTS files found in archive")
                result.message = "Archive contains no recognised MSTS files (.act .srv .pat .trf .con)"
                return result

            _progress(30, f"Found {len(msts_files)} MSTS files")

            # Detect route from any .act file
            act_files = [f for f in msts_files if f.suffix.lower() == ".act"]
            route_name = ""
            if act_files:
                route_name = self._fs.detect_route_from_activity(act_files[0])
                if route_name:
                    _progress(40, f"Detected route: {route_name}")
                else:
                    result.errors.append("Could not detect target route from activity file")
                    result.message = "Could not determine route. Ensure the archive contains a valid .act file."
                    return result

            # Backup existing files that will be overwritten
            _progress(50, "Backing up existing files...")
            files_to_backup: list[Path] = []
            for src in msts_files:
                target = self._get_target(src, route_name)
                if target and target.exists():
                    files_to_backup.append(target)
            if files_to_backup:
                self._backup.backup_files(files_to_backup, f"Install_{path.stem}")

            # Copy files
            total = len(msts_files)
            for idx, src in enumerate(msts_files):
                pct = 60 + int(40 * idx / total)
                target = self._get_target(src, route_name)
                if target is None:
                    result.skipped_files.append(src.name)
                    _progress(pct, f"Skipped (unknown target): {src.name}")
                    continue
                try:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(src, target)
                    result.installed_files.append(str(target))
                    _progress(pct, f"Installed: {src.name}")
                except OSError as e:
                    result.errors.append(f"{src.name}: {e}")

        result.success = len(result.installed_files) > 0
        result.route_name = route_name
        result.message = (
            f"Installed {len(result.installed_files)} files to route '{route_name}'"
            if result.success else "No files installed"
        )
        _progress(100, result.message)
        return result

    def _extract(self, archive: Path, dest: Path) -> None:
        ext = archive.suffix.lower()
        if ext == ".zip":
            with zipfile.ZipFile(archive) as zf:
                zf.extractall(dest)
        elif ext == ".rar":
            try:
                with rarfile.RarFile(archive) as rf:
                    rf.extractall(dest)
            except rarfile.RarCannotExec:
                raise RuntimeError(
                    "Cannot extract RAR archive: UnRAR backend not available. "
                    "Run: pip install unrar-cffi"
                )
        elif ext == ".7z":
            with py7zr.SevenZipFile(archive, mode="r") as sz:
                sz.extractall(dest)
        else:
            raise ValueError(f"Unsupported archive format: {ext}")

    def _get_target(self, src: Path, route_name: str) -> Path | None:
        ext = src.suffix.lower()
        if ext == ".con":
            return self._fs.consists_dir / src.name
        if route_name:
            folder_map = {
                ".act": self._fs.get_activities_dir(route_name),
                ".srv": self._fs.get_services_dir(route_name),
                ".pat": self._fs.get_paths_dir(route_name),
                ".trf": self._fs.get_traffic_dir(route_name),
            }
            d = folder_map.get(ext)
            return d / src.name if d else None
        return None
