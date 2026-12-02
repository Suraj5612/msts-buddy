from __future__ import annotations
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from services.file_service import FileService
from services.logger_service import LoggerService
from services.shape_service import ShapeLocator
from core.activity_checker import DependencyReport
from core.stock_fixer import StockEdit, StockFixer
from core.stock_matcher import Candidate, LhbMaker, StockMatcher, lhb_makers, signature

ProgressCallback = Callable[[int, str], None]


@dataclass
class AutoFixItem:
    """One distinct missing engine or wagon and what happened to it."""
    kind: str                    # "engine" or "wagon"
    name: str
    folder: str
    files: list[Path] = field(default_factory=list)    # consists / .act using it
    new_name: str = ""
    new_folder: str = ""
    note: str = ""               # what was matched, or why it was left

    @property
    def fixed(self) -> bool:
        return bool(self.new_name)


@dataclass
class AutoFixResult:
    replaced: list[AutoFixItem] = field(default_factory=list)
    left: list[AutoFixItem] = field(default_factory=list)
    updated_files: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


class AutoFixer:
    """Replaces an activity's missing engines and wagons with suitable
    installed stock (see core/stock_matcher.py). Anything without a suitable
    substitute is left untouched."""

    def __init__(self, file_service: FileService, stock_fixer: StockFixer,
                 logger: LoggerService) -> None:
        self._fs = file_service
        self._fixer = stock_fixer
        self._log = logger

    def fix(self, report: DependencyReport,
            progress: ProgressCallback | None = None,
            lhb_preference: str = "") -> AutoFixResult:
        """`lhb_preference` ('vg' / 'bgpro') picks whose LHB coaches replace
        missing ones; see StockMatcher."""
        def _progress(pct: int, message: str) -> None:
            if progress:
                progress(pct, message)

        result = AutoFixResult()
        items = self._collect(report, result.errors)
        if not items:
            return result

        _progress(5, "Reading your trainset…")
        self._fs.invalidate_cache()       # include stock installed just now
        matcher = StockMatcher(self._fs.list_all_engines(), self._fs.list_all_wagons(),
                               lhb_preference)
        locator = ShapeLocator(self._fs)

        for index, item in enumerate(items):
            _progress(15 + int(60 * index / len(items)),
                      f"Finding substitutes… {index + 1} of {len(items)}")
            match = matcher.find(item.kind, item.name, item.folder)
            chosen = self._first_usable(locator, item.kind, match.candidates)
            if chosen:
                item.new_name, item.new_folder, item.note = chosen
            elif match.candidates:
                item.note = "Every suitable substitute is missing its 3D shape file"
                result.left.append(item)
            else:
                item.note = match.reason
                result.left.append(item)

        edits: dict[Path, list[StockEdit]] = {}
        for item in items:
            if item.fixed:
                for path in item.files:
                    edits.setdefault(path, []).append(StockEdit(
                        item.kind, item.name, item.folder, item.new_name, item.new_folder))

        if edits:
            _progress(80, f"Backing up and updating {len(edits)} file(s)…")
            written = self._fixer.apply_edits(edits, "AutoFix")
            result.updated_files = [path.name for path in written.updated]
            result.errors.extend(written.errors)
            for item in items:
                if not item.fixed:
                    continue
                if any(path in written.updated for path in item.files):
                    result.replaced.append(item)
                else:
                    item.new_name = item.new_folder = ""
                    item.note = "The file using it could not be updated"
                    result.left.append(item)

        self._log.info(f"AutoFix: replaced {len(result.replaced)} stock item(s) in "
                       f"{len(result.updated_files)} file(s); {len(result.left)} left")
        _progress(100, "Done")
        return result

    def _collect(self, report: DependencyReport, errors: list[str]) -> list[AutoFixItem]:
        """The report's missing stock, one entry per distinct engine / wagon."""
        items: dict[tuple[str, str, str], AutoFixItem] = {}
        for missing in report.missing:
            if missing["type"] not in ("missing_engine", "missing_wagon"):
                continue
            kind = missing["type"].removeprefix("missing_")
            name, folder = missing["stock_name"], missing["stock_folder"]
            # Static stock lives inside the .act; everything else in a .con.
            path = (Path(missing["act_path"]) if missing.get("act_path")
                    else self._fs.find_consist_file(missing.get("consist", "")))
            if path is None:
                errors.append(f"Consist not found: {missing.get('consist')}")
                continue
            key = (kind, name.casefold(), folder.casefold())
            item = items.setdefault(key, AutoFixItem(kind, name, folder))
            if path not in item.files:
                item.files.append(path)
        return sorted(items.values(), key=lambda i: (i.kind, i.name.casefold()))

    def available_lhb_makers(self) -> list[LhbMaker]:
        """Whose LHB coaches are installed (enough of them to fix a normal
        rake), most coaches first. Scans TRAINSET afresh."""
        self._fs.invalidate_cache()
        return lhb_makers(self._fs.list_all_wagons())

    @staticmethod
    def has_missing_lhb(report: DependencyReport) -> bool:
        """Whether any missing wagon is an LHB coach, so a maker choice matters."""
        for missing in report.missing:
            if missing["type"] != "missing_wagon":
                continue
            sig = signature("wagon", missing["stock_name"], missing["stock_folder"])
            if sig and sig.category == "coach" and sig.key[0] == "LHB":
                return True
        return False

    def _first_usable(self, locator: ShapeLocator, kind: str,
                      candidates: list[Candidate]) -> Candidate | None:
        """The best substitute that also has its 3D shape installed. Some packs
        ship engine files whose shapes are absent, so every one may be tried."""
        for candidate in candidates:
            try:
                shape = locator.find_shape(kind.capitalize(), candidate.name, candidate.folder)
            except Exception as e:           # unreadable stock file
                self._log.warning(
                    f"AutoFix: skipped {candidate.name} ({candidate.folder}): {e}")
                continue
            if shape is not None:
                return candidate
        return None
