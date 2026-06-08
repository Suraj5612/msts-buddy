"""
Activity dependency checker.

Dependency chain (per idea.txt):
    .act  →  .srv  →  .con  →  .eng / .wag
                   →  .pat
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Callable

from services.file_service import (
    FileService,
    _read_msts_file,
    _extract_block,
    _extract_all_blocks,
    _extract_value,
    _extract_name,
)
from services.logger_service import LoggerService

log = logging.getLogger(__name__)

ProgressCallback = Callable[[int, str], None]


# ── Status ────────────────────────────────────────────────────────────────────

class CheckStatus(Enum):
    PASSED  = "Passed"
    WARNING = "Warning"
    FAILED  = "Failed"


# ── Result dataclasses (idea.txt §Required Return Model) ─────────────────────

@dataclass
class StockItem:
    name: str
    folder: str
    kind: str        # "Engine" or "Wagon"
    found: bool

    @property
    def filename(self) -> str:
        ext = ".eng" if self.kind == "Engine" else ".wag"
        return f"{self.name}{ext}"

    @property
    def status(self) -> CheckStatus:
        return CheckStatus.PASSED if self.found else CheckStatus.FAILED


@dataclass
class ConsistInfo:
    name: str
    con_path: Path | None
    found: bool
    stock: list[StockItem] = field(default_factory=list)

    @property
    def filename(self) -> str:
        return f"{self.name}.con"

    @property
    def status(self) -> CheckStatus:
        if not self.found:
            return CheckStatus.FAILED
        if any(not s.found for s in self.stock):
            return CheckStatus.FAILED
        return CheckStatus.PASSED

    @property
    def missing_stock(self) -> list[StockItem]:
        return [s for s in self.stock if not s.found]


@dataclass
class PathInfo:
    path_id: str
    pat_path: Path | None
    found: bool

    @property
    def filename(self) -> str:
        return f"{self.path_id}.pat"

    @property
    def status(self) -> CheckStatus:
        return CheckStatus.PASSED if self.found else CheckStatus.FAILED


@dataclass
class ServiceInfo:
    name: str
    srv_path: Path | None
    found: bool
    consist: ConsistInfo | None = None
    path: PathInfo | None = None

    @property
    def filename(self) -> str:
        return f"{self.name}.srv"

    @property
    def status(self) -> CheckStatus:
        if not self.found:
            return CheckStatus.FAILED
        consist_ok = (self.consist is None or self.consist.status == CheckStatus.PASSED)
        path_ok    = (self.path    is None or self.path.status    == CheckStatus.PASSED)
        if not consist_ok or not path_ok:
            return CheckStatus.FAILED
        return CheckStatus.PASSED


@dataclass
class TrainDependency:
    label: str           # "Player Train" or "AI Train 1 — <name>"
    service: ServiceInfo

    @property
    def status(self) -> CheckStatus:
        return self.service.status


@dataclass
class TrafficDependency:
    name: str
    trf_path: Path | None
    found: bool
    services: list[ServiceInfo] = field(default_factory=list)

    @property
    def filename(self) -> str:
        return f"{self.name}.trf"

    @property
    def status(self) -> CheckStatus:
        if not self.found:
            return CheckStatus.WARNING   # missing traffic = warning, not crash
        return CheckStatus.PASSED


@dataclass
class DependencyReport:
    activity_name: str
    route_name: str
    player: TrainDependency | None
    ai_trains: list[TrainDependency]
    traffic: list[TrafficDependency]
    missing: list[dict]   # accumulated {type, name} per idea.txt

    # ── Aggregates ────────────────────────────────────────────────────────

    @property
    def overall(self) -> CheckStatus:
        s = self._severity()
        if s == 2:
            return CheckStatus.FAILED
        if s == 1:
            return CheckStatus.WARNING
        return CheckStatus.PASSED

    def _severity(self) -> int:
        best = 0
        trains = ([self.player] if self.player else []) + self.ai_trains
        for t in trains:
            svc = t.service
            if not svc.found:
                return 2
            if svc.consist and not svc.consist.found:
                return 2
            if svc.consist and svc.consist.missing_stock:
                return 2
            if svc.path and not svc.path.found:
                return 2
        if self.missing:
            return 2
        return best

    def counts(self) -> dict[str, int]:
        c = {"Passed": 0, "Warning": 0, "Failed": 0}
        trains = ([self.player] if self.player else []) + self.ai_trains
        for t in trains:
            svc = t.service
            c[svc.status.value] += 1
            if svc.consist:
                c[svc.consist.status.value] += 1
                for s in svc.consist.stock:
                    c[s.status.value] += 1
            if svc.path:
                c[svc.path.status.value] += 1
        for tr in self.traffic:
            c[tr.status.value] += 1
        return c

    def to_text(self) -> str:
        c = self.counts()
        lines = [
            "Activity Dependency Report",
            f"Activity : {self.activity_name}",
            f"Route    : {self.route_name}",
            f"Overall  : {self.overall.value}",
            f"Summary  : {c['Passed']} ok  {c['Warning']} warnings  {c['Failed']} failed",
            "=" * 70,
        ]

        def _mark(status: CheckStatus) -> str:
            return {"Passed": "✓", "Warning": "⚠", "Failed": "✗"}[status.value]

        def _svc_block(t: TrainDependency, indent: str = "") -> None:
            svc = t.service
            lines.append(f"\n{indent}{t.label}")
            lines.append(f"{indent}  {_mark(svc.status)}  Service : {svc.name:<30}  {svc.filename}")
            if not svc.found:
                lines.append(f"{indent}       ✗  (service file missing — cannot resolve consist or path)")
                return
            if svc.consist:
                con = svc.consist
                lines.append(f"{indent}  {_mark(con.status)}  Consist : {con.name:<30}  {con.filename}")
                if con.found:
                    for s in con.stock:
                        lines.append(
                            f"{indent}       {_mark(s.status)}  {s.kind:<7}: "
                            f"{s.name} ({s.folder})  →  {s.filename}"
                        )
            if svc.path:
                lines.append(f"{indent}  {_mark(svc.path.status)}  Path    : {svc.path.path_id:<30}  {svc.path.filename}")

        if self.player:
            _svc_block(self.player)

        if self.ai_trains:
            lines.append("\n── AI Trains " + "─" * 57)
            for t in self.ai_trains:
                _svc_block(t, "  ")

        if self.traffic:
            lines.append("\n── Traffic " + "─" * 59)
            for tr in self.traffic:
                lines.append(f"  {_mark(tr.status)}  {tr.name:<34}  {tr.filename}")

        if self.missing:
            lines.append("\n── Missing Dependencies " + "─" * 47)
            for m in self.missing:
                lines.append(f"  ✗  [{m['type']}]  {m['name']}")

        return "\n".join(lines)


# ── Parsers ───────────────────────────────────────────────────────────────────

class ActivityParser:
    """Step 1 — parse .act file for service names (idea.txt §Step 1)."""

    def parse(self, act_path: Path) -> dict:
        text = _read_msts_file(act_path)

        header = _extract_block(text, "Tr_Activity_Header")
        act_name = _extract_name(header or text) or act_path.stem

        # Player service name + inline fallback data
        ps_block = _extract_block(text, "Player_Service_Definition")
        player_service  = _extract_name(ps_block) if ps_block else ""
        player_consist  = _extract_value(ps_block, "Train_Config") if ps_block else ""
        player_path     = _extract_value(ps_block, "PathID") if ps_block else ""

        # AI service names + inline fallback data
        ai_services: list[dict] = []
        ai_block = _extract_block(text, "AI_Activity")
        if ai_block:
            for blk in _extract_all_blocks(ai_block, "AI_Service_Definition"):
                ai_services.append({
                    "name":    _extract_name(blk) or "(unnamed)",
                    "consist": _extract_value(blk, "Train_Config"),
                    "path":    _extract_value(blk, "PathID"),
                })

        # Traffic file references
        import re as _re
        traffic_names: list[str] = []
        trf_block = _extract_block(text, "Traffic_Definition")
        if trf_block:
            traffic_names = _re.findall(
                r'\bTr_Svc_Item\s*\(\s*"([^"]+)"', trf_block, _re.IGNORECASE
            )
            if not traffic_names:
                traffic_names = _re.findall(
                    r'\bService_Definition\s*\(\s*"?([^")\s]+)"?\s*\)', trf_block, _re.IGNORECASE
                )

        return {
            "activity_name":   act_name,
            "player_service":  player_service,
            "player_consist":  player_consist,
            "player_path":     player_path,
            "ai_services":     ai_services,
            "traffic_names":   list(dict.fromkeys(traffic_names)),
        }


class ServiceParser:
    """Step 2 — locate and parse .srv files (idea.txt §Step 2). Caches results."""

    def __init__(self, fs: FileService, route_name: str) -> None:
        self._fs = fs
        self._route = route_name
        self._cache: dict[str, Path | None] = {}

    def find(self, name: str) -> Path | None:
        key = name.lower()
        if key not in self._cache:
            self._cache[key] = self._fs.find_service_file(self._route, name)
        return self._cache[key]

    def parse(self, name: str) -> tuple[str, str]:
        """Return (consist_name, path_id) from the .srv file, or ("", "") if not found."""
        srv = self.find(name)
        if not srv:
            return ("", "")
        svc = self._fs.parse_service(srv)
        return (svc.get("consist", ""), svc.get("path_id", ""))


class ConsistParser:
    """Step 4 — locate and parse .con files, check all stock (idea.txt §Step 4). Caches results."""

    def __init__(self, fs: FileService) -> None:
        self._fs = fs
        self._cache: dict[str, ConsistInfo] = {}

    def resolve(self, name: str) -> ConsistInfo:
        key = name.lower()
        if key in self._cache:
            return self._cache[key]

        con_path = self._fs.find_consist_file(name)
        if not con_path:
            info = ConsistInfo(name=name, con_path=None, found=False)
            self._cache[key] = info
            return info

        consist = self._fs.parse_consist(con_path)
        stock: list[StockItem] = []
        for eng in consist.engines:
            stock.append(StockItem(
                name=eng.name, folder=eng.folder, kind="Engine",
                found=self._fs.engine_exists(eng.name, eng.folder),
            ))
        for wag in consist.wagons:
            stock.append(StockItem(
                name=wag.name, folder=wag.folder, kind="Wagon",
                found=self._fs.wagon_exists(wag.name, wag.folder),
            ))

        info = ConsistInfo(name=name, con_path=con_path, found=True, stock=stock)
        self._cache[key] = info
        return info


class PathChecker:
    """Step 3 — verify .pat file existence (idea.txt §Step 3). Caches results."""

    def __init__(self, fs: FileService, route_name: str) -> None:
        self._fs = fs
        self._route = route_name
        self._cache: dict[str, PathInfo] = {}

    def resolve(self, path_id: str) -> PathInfo:
        key = path_id.lower()
        if key in self._cache:
            return self._cache[key]
        pat = self._fs.find_path_file(self._route, path_id)
        info = PathInfo(path_id=path_id, pat_path=pat, found=pat is not None)
        self._cache[key] = info
        return info


# ── DependencyResolver ────────────────────────────────────────────────────────

class DependencyResolver:
    """
    Orchestrates the full dependency chain per idea.txt:
        .act → .srv → .con → .eng/.wag
                    → .pat
    Supports 200+ AI trains via caching.
    """

    def __init__(self, fs: FileService, route_name: str, logger: LoggerService) -> None:
        self._fs       = fs
        self._route    = route_name
        self._log      = logger
        self._svc_p    = ServiceParser(fs, route_name)
        self._con_p    = ConsistParser(fs)
        self._path_p   = PathChecker(fs, route_name)

    def build_dependency_tree(
        self, act_path: Path, progress: ProgressCallback | None = None
    ) -> DependencyReport:
        def _prog(pct: int, msg: str) -> None:
            if progress:
                progress(pct, msg)
            self._log.info(msg)

        _prog(5, f"Parsing activity file: {act_path.name}")
        parsed = ActivityParser().parse(act_path)
        act_name  = parsed["activity_name"]
        missing: list[dict] = []

        _prog(15, "Resolving player train dependencies...")
        player = self._resolve_train(
            label="Player Train",
            service_name=parsed["player_service"],
            inline_consist=parsed["player_consist"],
            inline_path=parsed["player_path"],
            missing=missing,
        )

        ai_trains: list[TrainDependency] = []
        ai_list = parsed["ai_services"]
        total_ai = len(ai_list)
        for idx, ai in enumerate(ai_list):
            pct = 20 + int(50 * idx / max(total_ai, 1))
            label = f"AI Train {idx + 1} — {ai['name']}"
            _prog(pct, f"Resolving {label}...")
            ai_trains.append(self._resolve_train(
                label=label,
                service_name=ai["name"],
                inline_consist=ai["consist"],
                inline_path=ai["path"],
                missing=missing,
            ))

        _prog(75, "Checking traffic files...")
        traffic: list[TrafficDependency] = []
        for trf_name in parsed["traffic_names"]:
            trf_path = self._fs.find_traffic_file(self._route, trf_name)
            if not trf_path:
                missing.append({"type": "missing_traffic", "name": trf_name})
            traffic.append(TrafficDependency(
                name=trf_name, trf_path=trf_path, found=trf_path is not None,
            ))

        report = DependencyReport(
            activity_name=act_name,
            route_name=self._route,
            player=player,
            ai_trains=ai_trains,
            traffic=traffic,
            missing=missing,
        )
        c = report.counts()
        _prog(100,
              f"Done: {report.overall.value} — "
              f"{c['Passed']} ok, {c['Warning']} warnings, {c['Failed']} failed")
        return report

    def _resolve_train(
        self,
        label: str,
        service_name: str,
        inline_consist: str,
        inline_path: str,
        missing: list[dict],
    ) -> TrainDependency:
        # Try to find .srv file
        srv_path = self._svc_p.find(service_name) if service_name else None
        srv_found = srv_path is not None

        if srv_found:
            srv_consist, srv_path_id = self._svc_p.parse(service_name)
        else:
            # Fall back to inline data from .act
            srv_consist = inline_consist
            srv_path_id = inline_path
            if service_name:
                missing.append({"type": "missing_service", "name": service_name})
                log.warning("Missing service: %s", service_name)

        # Resolve consist
        consist: ConsistInfo | None = None
        if srv_consist:
            consist = self._con_p.resolve(srv_consist)
            if not consist.found:
                missing.append({"type": "missing_consist", "name": srv_consist})
                log.warning("Missing consist: %s", srv_consist)
            else:
                for s in consist.missing_stock:
                    missing.append({"type": f"missing_{s.kind.lower()}", "name": s.filename})
                    log.warning("Missing %s: %s in %s", s.kind.lower(), s.name, s.folder)

        # Resolve path
        path: PathInfo | None = None
        if srv_path_id:
            path = self._path_p.resolve(srv_path_id)
            if not path.found:
                missing.append({"type": "missing_path", "name": srv_path_id})
                log.warning("Missing path: %s", srv_path_id)

        svc_info = ServiceInfo(
            name=service_name or "(unknown)",
            srv_path=srv_path,
            found=srv_found,
            consist=consist,
            path=path,
        )
        return TrainDependency(label=label, service=svc_info)


# ── Public interface ──────────────────────────────────────────────────────────

class ActivityChecker:
    """Thin facade — wraps DependencyResolver for the UI layer."""

    def __init__(self, file_service: FileService, logger: LoggerService) -> None:
        self._fs  = file_service
        self._log = logger

    def check(
        self,
        route_name: str,
        act_path: Path,
        progress: ProgressCallback | None = None,
    ) -> DependencyReport:
        resolver = DependencyResolver(self._fs, route_name, self._log)
        return resolver.build_dependency_tree(act_path, progress)
