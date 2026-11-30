from __future__ import annotations
import re
import zipfile
from dataclasses import dataclass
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
from services.logger_service import LoggerService
from core.activity_checker import DependencyResolver


ProgressCallback = Callable[[int, str], None]


@dataclass
class StockRequirement:
    """One distinct engine or wagon named in a package's stock report."""
    kind: str            # "Engine" or "Wagon"
    name: str
    folder: str
    missing: bool


# Matches the stock lines written by ActivityPackager.package().
_STOCK_LINE = re.compile(r"^\s*\[(ENG|WAG)\] (.*?)  \((.*)\)((?:  \[\w+\])*)$")


def parse_stock_report(report: str) -> list[StockRequirement]:
    """The report's stock with repeats merged (many trains share the same
    units): missing items first, then engines before wagons, by name."""
    found: dict[tuple[str, str, str], StockRequirement] = {}
    for line in report.splitlines():
        match = _STOCK_LINE.match(line)
        if not match:
            continue
        tag, name, folder, flags = match.groups()
        kind = "Engine" if tag == "ENG" else "Wagon"
        key = (kind, name.casefold(), folder.casefold())
        if key not in found:
            found[key] = StockRequirement(kind, name, folder, "[MISSING]" in flags)
    return sorted(found.values(),
                  key=lambda s: (not s.missing, s.kind, s.name.casefold()))


_ZIP_FOLDER = {
    ".act": ("ACTIVITIES",),
    ".srv": ("SERVICES",),
    ".pat": ("PATHS",),
    ".trf": ("TRAFFIC",),
    ".con": ("TRAINS", "CONSISTS"),
}


class ActivityPackager:
    def __init__(self, file_service: FileService, logger: LoggerService) -> None:
        self._fs = file_service
        self._log = logger

    def package(
        self,
        route_name: str,
        act_path: Path,
        output_dir: str,
        progress: ProgressCallback | None = None,
    ) -> tuple[bool, str, str]:
        """Returns (success, zip_path, stock_report_text)."""
        def _p(pct: int, msg: str) -> None:
            if progress:
                progress(pct, msg)
            self._log.info(msg)

        _p(5, f"Packaging: {act_path.name}")
        route_name = self._route_from_activity_path(act_path, route_name)

        # Build the full dependency tree (same engine as checker)
        resolver = DependencyResolver(self._fs, route_name, self._log)
        report = resolver.build_dependency_tree(act_path)

        # Walk the tree and collect every resolvable file
        collected: list[Path] = [act_path]
        seen: set[Path] = {act_path.resolve()}
        stock_lines: list[str] = ["Required Rolling Stock", "=" * 40]

        def _add(p: Path | None) -> None:
            if p and p.resolve() not in seen:
                seen.add(p.resolve())
                collected.append(p)

        _p(20, "Collecting dependencies from tree...")
        all_trains = ([report.player] if report.player else []) + report.ai_trains
        for train in all_trains:
            svc = train.service
            _add(svc.srv_path)
            if svc.consist:
                _add(svc.consist.con_path)
                if svc.consist.found:
                    for s in svc.consist.stock:
                        tag = "ENG" if s.kind == "Engine" else "WAG"
                        suffix = "" if s.found else "  [MISSING]"
                        stock_lines.append(f"  [{tag}] {s.name}  ({s.folder}){suffix}")
            if svc.path:
                _add(svc.path.pat_path)

        # Traffic file (.trf): DependencyResolver folds traffic services into ai_trains
        # but doesn't store the .trf path — extract it directly from the .act.
        # The name after "Traffic_Definition (" is often an unquoted bareword, not "quoted".
        text = _read_msts_file(act_path)
        trf_match = re.search(
            r'\bTraffic_Definition\s*\(\s*(?:"([^"]+)"|([^\s()"]+))',
            text, re.IGNORECASE,
        )
        if trf_match:
            trf_name = (trf_match.group(1) or trf_match.group(2)).strip()
            trf_path = self._fs.find_traffic_file(route_name, trf_name)
            if trf_path:
                _add(trf_path)
            else:
                self._log.warning(f"Traffic file not found: {trf_name}.trf")

        # Header-level PathID: MSTS uses this for the "trails" path followed by
        # loose/free-roaming background traffic, separate from any service's own PathID.
        header_block = _extract_block(text, "Tr_Activity_Header")
        if header_block:
            trails_path = _clean_msts_value(
                _extract_quoted(header_block, "PathID") or _extract_inner(header_block, "PathID")
            )
            if trails_path:
                _add(self._fs.find_path_file(route_name, trails_path))

        # Static rolling stock (ActivityObject / WagonsList) is embedded in the .act
        # itself — no .con file to package, but its stock is still required.
        for sc in report.static_consists:
            for s in sc.consist.stock:
                tag = "ENG" if s.kind == "Engine" else "WAG"
                suffix = "" if s.found else "  [MISSING]"
                stock_lines.append(f"  [{tag}] {s.name}  ({s.folder}){suffix}  [static]")

        _p(50, f"Collected {len(collected)} files")

        # Build ZIP
        out_dir = Path(output_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        zip_name = f"{act_path.stem}_package.zip"
        zip_path = out_dir / zip_name

        _p(60, "Creating ZIP archive...")
        package_root = self._safe_package_root(act_path.stem)
        with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
            for idx, fp in enumerate(collected):
                arcname = self._archive_name(package_root, fp)
                zf.write(fp, arcname)
                _p(60 + int(35 * idx / len(collected)), f"Added: {arcname}")

        stock_report = "\n".join(stock_lines)
        _p(100, f"Package created: {zip_name}")
        return True, str(zip_path), stock_report

    @staticmethod
    def _route_from_activity_path(act_path: Path, fallback: str) -> str:
        parent = act_path.parent
        if parent.name.casefold() == "activities" and parent.parent.name:
            return parent.parent.name
        return fallback

    @staticmethod
    def _safe_package_root(name: str) -> str:
        safe = "".join(c if c not in '<>:"/\\|?*' else "_" for c in name).strip()
        return safe or "Activity_Package"

    @staticmethod
    def _archive_name(package_root: str, file_path: Path) -> str:
        folder = _ZIP_FOLDER.get(file_path.suffix.lower(), ("OTHER",))
        return str(Path(package_root, *folder, file_path.name)).replace("\\", "/")
