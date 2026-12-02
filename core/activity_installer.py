from __future__ import annotations
import os
import platform
import shutil
import sys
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


def _configure_rar_tool() -> None:
    """Try to find UnRAR on Windows in common WinRAR install paths."""
    if platform.system() != "Windows":
        return
    candidates = [
        # Bundled into _internal/ by MSTSActivityManager.spec, for PCs without WinRAR.
        str(Path(getattr(sys, "_MEIPASS", "")) / "UnRAR.exe") if getattr(sys, "frozen", False) else "",
        r"C:\Program Files\WinRAR\UnRAR.exe",
        r"C:\Program Files (x86)\WinRAR\UnRAR.exe",
        r"C:\Program Files\WinRAR\Rar.exe",
    ]
    for path in candidates:
        if os.path.exists(path):
            rarfile.UNRAR_TOOL = path
            return


_configure_rar_tool()

# Folder names in archives that map to route sub-folders
_ARCHIVE_FOLDER_MAP = {
    "ACTIVITIES": "activities",
    "SERVICES": "services",
    "PATHS": "paths",
    "TRAFFIC": "traffic",
    "CONSISTS": "consists",
}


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

    def install(
        self,
        archive_path: str,
        route_name: str = "",
        progress: ProgressCallback | None = None,
    ) -> InstallResult:
        path = Path(archive_path)
        result = InstallResult(success=False)

        def _progress(pct: int, msg: str) -> None:
            if progress:
                progress(pct, msg)
            self._log.info(msg)

        _progress(5, f"Extracting archive: {path.name}")
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp = Path(tmp_dir)
            try:
                self._extract(path, tmp, progress)   # not logged per file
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

            # Auto-detect route from any .act file if not provided
            if not route_name:
                act_files = [f for f in msts_files if f.suffix.lower() == ".act"]
                if act_files:
                    route_name = self._fs.detect_route_from_activity(act_files[0])
                    if route_name:
                        _progress(40, f"Auto-detected route: {route_name}")

            if not route_name:
                # Check if archive has only .con files — those don't need a route
                non_con = [f for f in msts_files if f.suffix.lower() != ".con"]
                if non_con:
                    result.errors.append("Could not detect target route — select one manually")
                    result.message = "Could not determine route. Select a route from the dropdown."
                    return result

            # Backup existing files that will be overwritten
            _progress(50, "Backing up existing files...")
            files_to_backup: list[Path] = []
            for src in msts_files:
                rel = src.relative_to(tmp)
                target = self._get_target(src, rel, route_name)
                if target and target.exists():
                    files_to_backup.append(target)
            if files_to_backup:
                self._backup.backup_files(files_to_backup, f"Install_{path.stem}")

            # Copy files
            total = len(msts_files)
            for idx, src in enumerate(msts_files):
                pct = 60 + int(40 * idx / total)
                rel = src.relative_to(tmp)
                target = self._get_target(src, rel, route_name)
                if target is None:
                    result.skipped_files.append(src.name)
                    _progress(pct, f"Skipped (unknown target): {src.name}")
                    continue
                try:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(src, target)
                    result.installed_files.append(str(target))
                    _progress(pct, f"Installed: {src.name} → {target.parent.name}/")
                except OSError as e:
                    result.errors.append(f"{src.name}: {e}")

        if result.installed_files:
            self._fs.invalidate_cache()
        result.success = len(result.installed_files) > 0
        result.route_name = route_name
        result.message = (
            f"Installed {len(result.installed_files)} files to route '{route_name}'"
            if result.success else "No files installed"
        )
        _progress(100, result.message)
        return result

    def _extract(self, archive: Path, dest: Path,
                 progress: ProgressCallback | None = None) -> None:
        """Extract into `dest`. ZIP reports progress as it goes (5-20 %);
        RAR and 7z are extracted in one go, so they report nothing meanwhile."""
        ext = archive.suffix.lower()
        if ext == ".zip":
            with zipfile.ZipFile(archive) as zf:
                members = zf.infolist()
                total = sum(m.file_size for m in members) or 1
                done = 0
                for index, member in enumerate(members):
                    zf.extract(member, dest)
                    done += member.file_size
                    last = index == len(members) - 1
                    if progress and (index % 10 == 0 or last):
                        name = Path(member.filename).name
                        progress(5 + int(15 * done / total),
                                 f"Extracting {index + 1} of {len(members)}: {name}")
        elif ext == ".rar":
            try:
                with rarfile.RarFile(archive) as rf:
                    rf.extractall(dest)
            except rarfile.RarCannotExec:
                raise RuntimeError(
                    "Cannot extract RAR: UnRAR not found. "
                    "Install WinRAR (it includes UnRAR.exe) or download UnRAR from rarlab.com and add it to PATH."
                )
        elif ext == ".7z":
            with py7zr.SevenZipFile(archive, mode="r") as sz:
                sz.extractall(dest)
        else:
            raise ValueError(f"Unsupported archive format: {ext}")

    def _get_target(self, src: Path, rel: Path, route_name: str) -> Path | None:
        """
        Determine the MSTS install destination.
        Priority: archive folder names → file extension.
        """
        # Check archive folder structure (parts excluding filename)
        parts_upper = [p.upper() for p in rel.parts[:-1]]

        if "CONSISTS" in parts_upper:
            return self._fs.consists_dir / src.name

        if route_name:
            folder_getters = {
                "ACTIVITIES": self._fs.get_activities_dir,
                "SERVICES": self._fs.get_services_dir,
                "PATHS": self._fs.get_paths_dir,
                "TRAFFIC": self._fs.get_traffic_dir,
            }
            for folder, getter in folder_getters.items():
                if folder in parts_upper:
                    return getter(route_name) / src.name

            # Fallback: use file extension
            ext = src.suffix.lower()
            ext_map = {
                ".act": self._fs.get_activities_dir(route_name),
                ".srv": self._fs.get_services_dir(route_name),
                ".pat": self._fs.get_paths_dir(route_name),
                ".trf": self._fs.get_traffic_dir(route_name),
                ".con": self._fs.consists_dir,
            }
            d = ext_map.get(ext)
            return d / src.name if d else None

        # No route — only .con files can be placed
        if src.suffix.lower() == ".con":
            return self._fs.consists_dir / src.name
        return None
