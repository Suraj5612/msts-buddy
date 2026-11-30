from __future__ import annotations
import re
from dataclasses import dataclass, field
from pathlib import Path

from services.file_service import FileService, _read_msts_file_for_edit, _write_msts_file
from services.backup_service import BackupService
from services.logger_service import LoggerService


@dataclass
class FixResult:
    success: bool
    updated: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    message: str = ""


def _stock_pattern(keyword: str, name: str, folder: str) -> re.Pattern:
    """Match `Keyword ( name folder )` whether or not name/folder are quoted
    in the file (MSTS quotes any token containing spaces, e.g. many folder
    display names like "BGPro - LHB AC Rajdhani Coaches")."""
    return re.compile(
        rf'(\b{keyword}\s*\(\s*)"?{re.escape(name)}"?(\s+)"?{re.escape(folder)}"?(\s*\))',
        re.IGNORECASE,
    )


def _quoted_if_needed(value: str) -> str:
    # Spaces and brackets would otherwise break the parenthesised file format.
    return f'"{value}"' if re.search(r'[\s()]', value) else value


@dataclass
class StockEdit:
    """One stock reference to swap inside a consist or activity file."""
    kind: str            # "engine" or "wagon"
    old_name: str
    old_folder: str
    new_name: str
    new_folder: str


@dataclass
class BulkEditResult:
    updated: list[Path] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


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

    def replace_in_activity(
        self,
        act_path: Path,
        old_name: str,
        old_folder: str,
        new_name: str,
        new_folder: str,
        kind: str,
    ) -> FixResult:
        """Replace a stock item inside an .act file — static consists (ActivityObject /
        WagonsList) embed their stock inline, so there is no .con to edit."""
        if not act_path.exists():
            return FixResult(success=False, message=f"Activity not found: {act_path.name}")
        self._backup.backup_files([act_path], "StockFix")
        ok, msg = self._rewrite(act_path, old_name, old_folder, new_name, new_folder, kind)
        result = FixResult(success=ok, message=msg)
        if ok:
            result.updated.append(act_path.name)
            self._log.info(f"StockFix: replaced {old_name} → {new_name} in {act_path.name} (static consists)")
        return result

    def apply_edits(self, edits: dict[Path, list[StockEdit]], operation: str) -> BulkEditResult:
        """Make many replacements across many files, with one backup holding
        every file that is about to change."""
        result = BulkEditResult()
        pending: dict[Path, tuple[str, str]] = {}   # path -> (new_text, encoding)
        for path, file_edits in edits.items():
            try:
                text, encoding = _read_msts_file_for_edit(path)
            except OSError as e:
                result.errors.append(f"{path.name}: {e}")
                continue
            new_text = text
            for edit in file_edits:
                keyword = "EngineData" if edit.kind == "engine" else "WagonData"
                pattern = _stock_pattern(keyword, edit.old_name, edit.old_folder)
                name = _quoted_if_needed(edit.new_name)
                folder = _quoted_if_needed(edit.new_folder)
                new_text, count = pattern.subn(
                    lambda m: f"{m.group(1)}{name}{m.group(2)}{folder}{m.group(3)}", new_text)
                if not count:
                    result.errors.append(f"{path.name}: {edit.old_name} not found in file")
            if new_text != text:
                pending[path] = (new_text, encoding)

        if not pending:
            return result
        # Nothing is written unless this backup succeeds.
        self._backup.backup_files(list(pending), operation)
        for path, (new_text, encoding) in pending.items():
            try:
                _write_msts_file(path, new_text, encoding)
                result.updated.append(path)
                self._log.info(f"{operation}: updated {path.name}")
            except OSError as e:
                result.errors.append(f"{path.name}: {e}")
                self._log.error(f"{operation}: could not write {path.name}: {e}")
        return result

    def replace_in_all_consists(
        self,
        old_name: str,
        old_folder: str,
        new_name: str,
        new_folder: str,
        kind: str,
    ) -> FixResult:
        """Replace the stock item in every .con file that references it.

        Reads each consist exactly once (find affected + build the replacement text in
        the same pass) instead of reading it once to check and again to rewrite — with
        folders holding thousands of consists, that halves the I/O for this operation."""
        keyword = "EngineData" if kind == "engine" else "WagonData"
        pattern = _stock_pattern(keyword, old_name, old_folder)
        name_repl = _quoted_if_needed(new_name)
        folder_repl = _quoted_if_needed(new_folder)

        pending: dict[Path, tuple[str, str]] = {}  # con_path -> (new_text, encoding)
        for con_path in self._fs.list_consist_files():
            try:
                text, encoding = _read_msts_file_for_edit(con_path)
            except Exception:
                continue
            if not text or not pattern.search(text):
                continue
            new_text = pattern.sub(
                lambda m: f"{m.group(1)}{name_repl}{m.group(2)}{folder_repl}{m.group(3)}", text
            )
            if new_text != text:
                pending[con_path] = (new_text, encoding)

        if not pending:
            return FixResult(success=False, message="No consists found referencing this stock item")

        affected = list(pending.keys())
        self._backup.backup_files(affected, "StockFix")

        result = FixResult(success=False)
        for con_path in affected:
            new_text, encoding = pending[con_path]
            try:
                _write_msts_file(con_path, new_text, encoding)
                result.updated.append(con_path.name)
                self._log.info(f"StockFix: replaced {old_name} → {new_name} in {con_path.name}")
            except OSError as e:
                result.errors.append(con_path.name)
                self._log.error(f"StockFix: could not write {con_path.name}: {e}")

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
        pattern = _stock_pattern(keyword, old_name, old_folder)
        name_repl = _quoted_if_needed(new_name)
        folder_repl = _quoted_if_needed(new_folder)
        try:
            text, encoding = _read_msts_file_for_edit(con_path)
            new_text = pattern.sub(
                lambda m: f"{m.group(1)}{name_repl}{m.group(2)}{folder_repl}{m.group(3)}", text
            )
            if new_text == text:
                return False, "Stock reference not found in file"
            _write_msts_file(con_path, new_text, encoding)
            return True, f"Updated {con_path.name}"
        except OSError as e:
            return False, str(e)
