from __future__ import annotations
from dataclasses import dataclass, field
from pathlib import Path

from services.file_service import FileService, _normalize_msts_name
from services.backup_service import BackupService
from services.logger_service import LoggerService
from core.activity_checker import ConsistInfo, DependencyReport
from models.consist import OrderedConsist, StockEntry


@dataclass
class ConsistUsage:
    """One consist referenced by the activity, and every train/static object
    that references it (a consist is often reused across several trains)."""
    consist: ConsistInfo
    used_by: list[str] = field(default_factory=list)


@dataclass
class ConsistEditResult:
    success: bool
    message: str = ""
    updated: OrderedConsist | None = None   # re-parsed file after a successful save


class ConsistEditor:
    """Business logic for the activity-scoped consist editor: gathers the
    distinct consists an activity's DependencyReport references, and loads/
    saves an individual consist's ordered stock list."""

    def __init__(self, file_service: FileService, backup_service: BackupService, logger: LoggerService) -> None:
        self._fs = file_service
        self._backup = backup_service
        self._log = logger

    def list_consists_for_report(self, report: DependencyReport) -> list[ConsistUsage]:
        by_key: dict[str, ConsistUsage] = {}

        def _add(consist: ConsistInfo | None, label: str) -> None:
            if consist is None:
                return
            key = _normalize_msts_name(consist.name)
            usage = by_key.get(key)
            if usage is None:
                by_key[key] = ConsistUsage(consist=consist, used_by=[label])
            else:
                usage.used_by.append(label)

        trains = ([report.player] if report.player else []) + list(report.ai_trains)
        for t in trains:
            _add(t.service.consist, t.label)
        for sc in report.static_consists:
            if not sc.consist.inline:   # inline static stock has no .con file to edit
                _add(sc.consist, sc.label)

        return sorted(by_key.values(), key=lambda u: u.consist.name.casefold())

    def load(self, con_path: Path) -> OrderedConsist:
        return self._fs.parse_consist_ordered(con_path)

    def create(self, name: str, display_name: str, entries: list[StockEntry]) -> ConsistEditResult:
        try:
            con_path = self._fs.create_consist_file(name, display_name, entries)
        except (OSError, ValueError) as e:
            return ConsistEditResult(success=False, message=str(e))

        self._fs.invalidate_cache()
        self._log.info(f"ConsistEdit: created {con_path.name} ({len(entries)} items)")
        return ConsistEditResult(success=True, message=f"Created {con_path.name}", updated=self.load(con_path))

    def save(self, con_path: Path, entries: list[StockEntry]) -> ConsistEditResult:
        if not entries:
            return ConsistEditResult(success=False, message="A consist must have at least one item")

        self._backup.backup_files([con_path], "ConsistEdit")
        try:
            self._fs.write_consist_stock(con_path, entries)
        except (OSError, ValueError) as e:
            self._log.error(f"ConsistEdit: failed to save {con_path.name}: {e}")
            return ConsistEditResult(success=False, message=str(e))

        self._log.info(f"ConsistEdit: saved {con_path.name} ({len(entries)} items)")
        return ConsistEditResult(success=True, message=f"Saved {con_path.name}", updated=self.load(con_path))
