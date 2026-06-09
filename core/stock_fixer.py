from __future__ import annotations
import re
from dataclasses import dataclass, field
from pathlib import Path

from services.file_service import FileService, _read_msts_file
from services.backup_service import BackupService
from services.logger_service import LoggerService


@dataclass
class FixResult:
    success: bool
    updated: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    message: str = ""


class StockFixer:
    def __init__(
        self,
        file_service: FileService,
        backup_service: BackupService,
        logger: LoggerService,
    ) -> None:
        self._fs = file_service
        self._backup = backup_service
        self._log = logger

    def replace_in_consist(
        self,
        consist_name: str,
        old_name: str,
        old_folder: str,
        new_name: str,
        new_folder: str,
        kind: str,
    ) -> FixResult:
        """Replace one stock item in the named consist file only."""
        con_path = self._fs.find_consist_file(consist_name)
        if not con_path:
            return FixResult(success=False, message=f"Consist not found: {consist_name}.con")
        self._backup.backup_files([con_path], "StockFix")
        ok, msg = self._rewrite(con_path, old_name, old_folder, new_name, new_folder, kind)
        result = FixResult(success=ok, message=msg)
        if ok:
            result.updated.append(con_path.name)
            self._log.info(f"StockFix: replaced {old_name} → {new_name} in {con_path.name}")
        return result

    def replace_in_all_consists(
        self,
        old_name: str,
        old_folder: str,
        new_name: str,
        new_folder: str,
        kind: str,
    ) -> FixResult:
        """Replace the stock item in every .con file that references it."""
        keyword = "EngineData" if kind == "engine" else "WagonData"
        pattern = re.compile(
            rf'\b{keyword}\s*\(\s*{re.escape(old_name)}\s+{re.escape(old_folder)}\s*\)',
            re.IGNORECASE,
        )
        affected: list[Path] = []
        for con_path in self._fs.list_consist_files():
            try:
                if pattern.search(_read_msts_file(con_path)):
                    affected.append(con_path)
            except Exception:
                pass

        if not affected:
            return FixResult(success=False, message="No consists found referencing this stock item")

        self._backup.backup_files(affected, "StockFix")

        result = FixResult(success=False)
        for con_path in affected:
            ok, _ = self._rewrite(con_path, old_name, old_folder, new_name, new_folder, kind)
            if ok:
                result.updated.append(con_path.name)
                self._log.info(f"StockFix: replaced {old_name} → {new_name} in {con_path.name}")
            else:
                result.errors.append(con_path.name)

        result.success = bool(result.updated)
        result.message = (
            f"Updated {len(result.updated)} consist(s)"
            if result.success else "No changes were made"
        )
        return result

    def _rewrite(
        self,
        con_path: Path,
        old_name: str,
        old_folder: str,
        new_name: str,
        new_folder: str,
        kind: str,
    ) -> tuple[bool, str]:
        keyword = "EngineData" if kind == "engine" else "WagonData"
        pattern = re.compile(
            rf'\b{keyword}\s*\(\s*{re.escape(old_name)}\s+{re.escape(old_folder)}\s*\)',
            re.IGNORECASE,
        )
        try:
            text = _read_msts_file(con_path)
            new_text = pattern.sub(f"{keyword} ( {new_name} {new_folder} )", text)
            if new_text == text:
                return False, "Stock reference not found in file"
            con_path.write_text(new_text, encoding="utf-8")
            return True, f"Updated {con_path.name}"
        except OSError as e:
            return False, str(e)
