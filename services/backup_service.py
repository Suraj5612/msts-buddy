import shutil
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path


@dataclass
class BackupInfo:
    backup_id: str
    operation: str
    timestamp: datetime
    path: Path
    file_count: int = 0
    files: list[str] = field(default_factory=list)

    @property
    def display_time(self) -> str:
        return self.timestamp.strftime("%Y-%m-%d %H:%M:%S")

    @property
    def size_str(self) -> str:
        total = sum(f.stat().st_size for f in self.path.rglob("*") if f.is_file())
        for unit in ("B", "KB", "MB", "GB"):
            if total < 1024:
                return f"{total:.1f} {unit}"
            total /= 1024
        return f"{total:.1f} TB"


class BackupService:
    def __init__(self, backups_dir: Path) -> None:
        self.backups_dir = backups_dir
        self.backups_dir.mkdir(parents=True, exist_ok=True)

    def backup_files(self, files: list[Path], operation: str) -> Path:
        """Create a timestamped backup of given files. Returns backup directory."""
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        safe_op = operation.replace(" ", "_").replace("/", "-")
        backup_path = self.backups_dir / f"{ts}_{safe_op}"
        backup_path.mkdir(parents=True, exist_ok=True)

        manifest: list[str] = []
        for src in files:
            if not src.exists():
                continue
            # Preserve relative path from MSTS root inside backup
            dest = backup_path / src.name
            counter = 1
            while dest.exists():
                dest = backup_path / f"{src.stem}_{counter}{src.suffix}"
                counter += 1
            shutil.copy2(src, dest)
            manifest.append(str(src))

        manifest_file = backup_path / "_manifest.txt"
        manifest_file.write_text("\n".join(manifest), encoding="utf-8")
        return backup_path

    def list_backups(self) -> list[BackupInfo]:
        backups: list[BackupInfo] = []
        if not self.backups_dir.exists():
            return backups
        for d in sorted(self.backups_dir.iterdir(), reverse=True):
            if not d.is_dir():
                continue
            name = d.name
            parts = name.split("_", 2)
            if len(parts) < 3:
                continue
            try:
                ts_str = f"{parts[0]}_{parts[1]}"
                ts = datetime.strptime(ts_str, "%Y%m%d_%H%M%S")
            except ValueError:
                continue
            operation = parts[2].replace("_", " ")
            files = [str(f) for f in d.iterdir() if f.is_file() and f.name != "_manifest.txt"]
            manifest_path = d / "_manifest.txt"
            original_files: list[str] = []
            if manifest_path.exists():
                original_files = manifest_path.read_text(encoding="utf-8").splitlines()
            backups.append(BackupInfo(
                backup_id=name,
                operation=operation,
                timestamp=ts,
                path=d,
                file_count=len(files),
                files=original_files,
            ))
        return backups

    def restore_backup(self, backup_id: str) -> tuple[bool, str]:
        """Restore files from backup to their original locations."""
        backup_path = self.backups_dir / backup_id
        if not backup_path.exists():
            return False, "Backup not found"
        manifest_path = backup_path / "_manifest.txt"
        if not manifest_path.exists():
            return False, "Backup manifest missing"

        original_paths = manifest_path.read_text(encoding="utf-8").splitlines()
        restored = 0
        errors: list[str] = []
        for original in original_paths:
            original_p = Path(original)
            backup_file = backup_path / original_p.name
            if not backup_file.exists():
                errors.append(f"Missing in backup: {original_p.name}")
                continue
            try:
                original_p.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(backup_file, original_p)
                restored += 1
            except OSError as e:
                errors.append(f"{original_p.name}: {e}")

        if errors:
            return False, f"Restored {restored} files. Errors: {'; '.join(errors)}"
        return True, f"Restored {restored} files successfully"

    def delete_backup(self, backup_id: str) -> tuple[bool, str]:
        backup_path = self.backups_dir / backup_id
        if not backup_path.exists():
            return False, "Backup not found"
        try:
            shutil.rmtree(backup_path)
            return True, "Backup deleted"
        except OSError as e:
            return False, str(e)

    def delete_all_backups(self) -> tuple[bool, str]:
        errors: list[str] = []
        deleted = 0
        for info in self.list_backups():
            success, msg = self.delete_backup(info.backup_id)
            if success:
                deleted += 1
            else:
                errors.append(f"{info.backup_id}: {msg}")
        if errors:
            return False, f"Deleted {deleted} backup(s). Errors: {'; '.join(errors)}"
        return True, f"Deleted {deleted} backup(s)"
