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
class ConsistHealth:
    """Whether a consist, as it currently sits on disk, is usable."""
    con_path: Path | None
    problem: str = ""      # short reason; empty means the consist is fine
    missing: list[StockEntry] = field(default_factory=list)

    @property
    def broken(self) -> bool:
        return bool(self.problem)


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

    def list_all_consists(self, progress=None) -> list[tuple[ConsistUsage, ConsistHealth]]:
        """Every .con file in TRAINS\\CONSISTS with its health, for the
        All Consists page. Reads every file, so run it off the UI thread.
        Stock existence is memoised: most consists share the same stock."""
        paths = self._fs.list_consist_files()
        known: dict[tuple[str, str, str], bool] = {}

        def exists(entry: StockEntry) -> bool:
            key = (entry.kind, entry.folder.casefold(), entry.name.casefold())
            if key not in known:
                known[key] = self.stock_exists(entry)
            return known[key]

        result = []
        total = len(paths) or 1
        for i, path in enumerate(paths):
            if progress and i % 20 == 0:
                progress(int(i * 100 / total), path.name)
            usage = ConsistUsage(consist=ConsistInfo(name=path.stem, con_path=path, found=True))
            result.append((usage, self.health_of(self.load(path), exists)))
        return sorted(result, key=lambda r: r[0].consist.name.casefold())

    def load(self, con_path: Path) -> OrderedConsist:
        return self._fs.parse_consist_ordered(con_path)

    def check_health(self, consist: ConsistInfo) -> ConsistHealth:
        """Re-read a report's consist from disk. The report itself may be out
        of date if stock was fixed or files changed after the check ran."""
        path = consist.con_path
        if path is None or not path.exists():
            path = self._fs.find_consist_file(consist.name)
        if path is None or not path.exists():
            return ConsistHealth(con_path=None, problem="Consist file not found")
        return self.health_of(self.load(path))

    def health_of(self, consist: OrderedConsist, exists=None) -> ConsistHealth:
        path = consist.file_path
        if consist.parse_error:
            return ConsistHealth(con_path=path, problem=consist.parse_error)
        exists = exists or self.stock_exists
        missing = [e for e in consist.entries if not exists(e)]
        problem = ""
        if missing:
            problem = f"{len(missing)} missing item{'s' if len(missing) != 1 else ''}"
        return ConsistHealth(con_path=path, problem=problem, missing=missing)

    def stock_exists(self, entry: StockEntry) -> bool:
        if entry.kind == "Engine":
            return self._fs.engine_exists(entry.name, entry.folder)
        return self._fs.wagon_exists(entry.name, entry.folder)

    def create(self, name: str, display_name: str, entries: list[StockEntry]) -> ConsistEditResult:
        try:
            con_path = self._fs.create_consist_file(name, display_name, entries)
        except (OSError, ValueError) as e:
            return ConsistEditResult(success=False, message=str(e))

        self._fs.invalidate_cache()
        self._log.info(f"ConsistEdit: created {con_path.name} ({len(entries)} items)")
        return ConsistEditResult(success=True, message=f"Created {con_path.name}", updated=self.load(con_path))

    def create_many(self, consists: list[tuple[str, list[StockEntry]]],
                    progress=None) -> tuple[list[Path], list[str]]:
        """Write several new consists (name, entries), the name doubling as the
        display name. Returns (created files, error messages)."""
        created: list[Path] = []
        errors: list[str] = []
        for index, (name, entries) in enumerate(consists, 1):
            if progress:
                progress(int(index * 100 / max(1, len(consists))),
                         f"Creating {index} of {len(consists)}: {name}")
            try:
                created.append(self._fs.create_consist_file(name, name, entries))
            except (OSError, ValueError) as e:
                errors.append(f"{name}: {e}")
        if created:
            self._fs.invalidate_cache()
        self._log.info(f"ConsistEdit: bulk-created {len(created)} consists"
                       + (f", {len(errors)} failed" if errors else ""))
        for error in errors:
            self._log.warning(f"ConsistEdit: bulk create failed for {error}")
        return created, errors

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
