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
    _extract_leading_token,
    _parse_stock_refs,
    _extract_value,
    _extract_inner,
    _extract_name,
    _clean_msts_value,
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
    inline: bool = False   # stock embedded in the .act (static consist) — no .con file exists

    @property
    def filename(self) -> str:
        if self.inline:
            return "(inline in .act)"
        if self.con_path:
            return self.con_path.name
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
        if self.pat_path:
            return self.pat_path.name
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
        if self.srv_path:
            return self.srv_path.name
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
class StaticConsistDependency:
    """A consist placed directly in the activity's world (ActivityObject /
    WagonsList) — idle rolling stock with no Service_Definition, so it never
    shows up via the player/AI train chain."""
    label: str            # "Static Consist — <name>"
    consist: ConsistInfo

    @property
    def status(self) -> CheckStatus:
        return self.consist.status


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
    static_consists: list[StaticConsistDependency] = field(default_factory=list)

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
        for sc in self.static_consists:
            if sc.status != CheckStatus.PASSED:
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
        for sc in self.static_consists:
            c[sc.status.value] += 1
            for s in sc.consist.stock:
                c[s.status.value] += 1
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

        if self.static_consists:
            lines.append("\n── Static Consists " + "─" * 51)
            for sc in self.static_consists:
                con = sc.consist
                lines.append(f"  {_mark(con.status)}  Consist : {con.name:<30}  {con.filename}")
                if con.found:
                    for s in con.stock:
                        lines.append(
                            f"       {_mark(s.status)}  {s.kind:<7}: "
                            f"{s.name} ({s.folder})  →  {s.filename}"
                        )

        if self.missing:
            lines.append("\n── Missing Dependencies " + "─" * 47)
            for m in self.missing:
                lines.append(f"  ✗  [{m['type']}]  {m['name']}")

        return "\n".join(lines)


# ── Parsers ───────────────────────────────────────────────────────────────────

def _leading_quoted(block: str) -> str:
    """Extract the first quoted string at the start of a block (after optional whitespace).
    Handles: Player_Service_Definition ( "name" ... ) and Service_Definition ( "name" 16200 ... )
    """
    import re as _re
    m = _re.match(r'\s*"([^"]+)"', block)
    return m.group(1).strip() if m else ""


def _leading_service_name(block: str) -> str:
    """
    Extract the service name from a Traffic_Definition Service_Definition block.

    Handles both:
        "12675 Kovai SF Express" 19200
        amgrfr01 20700
    """
    import re as _re

    quoted = _leading_quoted(block)
    if quoted:
        return quoted

    m = _re.match(r'\s*([^\s()"]+)(?:\s+\d{4,5}\b|\s*$)', block)
    return m.group(1).strip() if m else ""


def _extract_service_name_from_block(block: str) -> str:
    """
    Try every known MSTS format to extract a service name from a block's inner content.

    Formats handled (in priority order):
      0)  "My Service"  ... (leading quoted — most common in modern Indian routes)
      A)  Serial ( 0  Service_Name ( My Service ) )
      D)  Service_Name ( My Service )
      B)  Service_Definition ( Name ( My Service ) )
      E)  Name ( My Service )
      F)  any "quoted string" anywhere in block
    """
    import re as _re

    # 0  Leading quoted string — "name" [optional number/stuff]
    v = _leading_quoted(block)
    if v:
        log.debug("  name via leading-quoted: %r", v)
        return v

    # 0b Leading unquoted token — 22475_player_player  Player_Traffic_Definition ( ... )
    v = _extract_leading_token(block)
    if v:
        log.debug("  name via leading-token: %r", v)
        return v

    # A  Serial > Service_Name
    serial = _extract_block(block, "Serial")
    if serial:
        v = _extract_inner(serial, "Service_Name")
        if v:
            log.debug("  name via Serial>Service_Name: %r", v)
            return v

    # D  Service_Name directly in block
    v = _extract_inner(block, "Service_Name")
    if v:
        log.debug("  name via Service_Name: %r", v)
        return v

    # B  Service_Definition > Name
    svc_def = _extract_block(block, "Service_Definition")
    if svc_def:
        v = _extract_name(svc_def)
        if v:
            log.debug("  name via Service_Definition>Name: %r", v)
            return v

    # E  Name directly in block
    v = _extract_name(block)
    if v:
        log.debug("  name via Name: %r", v)
        return v

    # F  Any quoted string anywhere in block
    m = _re.search(r'"([^"]{2,})"', block)
    if m:
        v = m.group(1).strip()
        log.debug("  name via quoted fallback: %r", v)
        return v

    log.debug("  name extraction FAILED.  Block (200 chars): %r", block[:200])
    return ""


class ActivityParser:
    """
    Step 1 — parse .act file for service names (idea.txt §Step 1).

    Player service patterns (all handled):
        Serial ( 0  Service_Name ( name ) )
        Service_Definition ( Name ( name ) )
        Service_Definition ( name )
        Service_Name ( name )
        Name ( name )
        "name"

    AI/traffic services are in Traffic_Definition → Service_Definition blocks.
    Each maps to SERVICES/<name>.srv  (idea.txt §Step 2).
    """

    def parse(self, act_path: Path) -> dict:
        import re as _re
        text = _read_msts_file(act_path)
        log.debug("Parsing: %s  (%d chars)", act_path.name, len(text))

        # Activity name
        header   = _extract_block(text, "Tr_Activity_Header")
        act_name = _extract_name(header or text) or act_path.stem
        log.debug("Activity name: %r", act_name)

        # ── Player service name ───────────────────────────────────────────
        ps_block       = _extract_block(text, "Player_Service_Definition")
        player_service = ""
        if ps_block:
            log.debug("Player_Service_Definition found (%d chars)", len(ps_block))
            player_service = _extract_service_name_from_block(ps_block)
        else:
            log.warning("Player_Service_Definition block NOT FOUND in %s", act_path.name)

        # Inline Train_Config / PathID as fallback when .srv not found
        player_consist = _clean_msts_value(_extract_inner(ps_block, "Train_Config")) if ps_block else ""
        player_path    = _clean_msts_value(_extract_inner(ps_block, "PathID"))       if ps_block else ""
        log.debug("Player: service=%r  consist=%r  path=%r",
                  player_service, player_consist, player_path)

        # ── Traffic / AI services → .srv (idea.txt Step 2) ───────────────
        traffic_services: list[str] = []
        trf_block = _extract_block(text, "Traffic_Definition")
        if trf_block:
            for svc_blk in _extract_all_blocks(trf_block, "Service_Definition"):
                # Most common: "Service Name" 16200, also supports amgrfr01 20700
                name = _leading_service_name(svc_blk)
                if not name:
                    # Fallback: Name ( value ) sub-key
                    name = _extract_name(svc_blk)
                if not name:
                    # Last resort: strip sub-blocks, take plain text
                    plain = _re.sub(r'\([^()]*\)', '', svc_blk).strip()
                    m = _re.match(r'\s*(?:"([^"]+)"|([^\s()"]+))(?:\s+\d{4,5}\b)?', plain)
                    name = ((m.group(1) or m.group(2)) if m else "").strip() if m else ""
                    name = name or plain.strip("\" \t\r\n") or svc_blk.strip("\" ()\t\r\n")
                name = name.strip()
                if name:
                    traffic_services.append(name)
            log.debug("Traffic services (%d): %s", len(traffic_services), traffic_services[:5])
        else:
            log.debug("No Traffic_Definition block in %s", act_path.name)

        # ── Inline AI trains (AI_Activity — some MSTS versions) ──────────
        ai_services: list[dict] = []
        ai_block = _extract_block(text, "AI_Activity")
        if ai_block:
            for blk in _extract_all_blocks(ai_block, "AI_Service_Definition"):
                ai_services.append({
                    "name":    _extract_name(blk) or "(unnamed AI)",
                    "consist": _clean_msts_value(_extract_inner(blk, "Train_Config")),
                    "path":    _clean_msts_value(_extract_inner(blk, "PathID")),
                })
            log.debug("Inline AI services: %d", len(ai_services))

        # ── Static consists (ActivityObject / WagonsList) ────────────────
        # Idle rolling stock placed directly in the world, with no
        # Service_Definition of its own — so it never surfaces via the
        # player/AI train chain above. The full TrainCfg (Engine/Wagon list)
        # is embedded in the .act; there is no .con file in TRAINS\CONSISTS.
        # Objects sharing a name are merged, keeping each stock ref once.
        static_consists: dict[str, dict] = {}
        for obj_block in _extract_all_blocks(text, "ActivityObject"):
            if not _re.search(r'\bObjectType\s*\(\s*WagonsList\s*\)', obj_block, _re.IGNORECASE):
                continue
            m = _re.search(r'\bTrainCfg\s*\(\s*"([^"]+)"', obj_block, _re.IGNORECASE)
            if not m:
                continue
            name = m.group(1).strip()
            cfg  = _extract_block(obj_block, "TrainCfg") or obj_block
            entry = static_consists.setdefault(name, {"name": name, "engines": [], "wagons": []})
            for key, kind in (("engines", "EngineData"), ("wagons", "WagonData")):
                for ref in _parse_stock_refs(cfg, kind):
                    if ref not in entry[key]:
                        entry[key].append(ref)
        log.debug("Static consists (%d): %s", len(static_consists), list(static_consists)[:5])

        return {
            "activity_name":    act_name,
            "player_service":   player_service,
            "player_consist":   player_consist,
            "player_path":      player_path,
            "traffic_services": list(dict.fromkeys(traffic_services)),
            "ai_services":      ai_services,
            "static_consists":  list(static_consists.values()),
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
        parsed     = ActivityParser().parse(act_path)
        act_name   = parsed["activity_name"]
        missing: list[dict] = []

        # Log parse summary so user can see what was extracted
        ps = parsed["player_service"]
        ts = parsed["traffic_services"]
        self._log.info(f"Parsed '{act_name}'")
        self._log.info(f"  Player service : {ps or '(not found — check DEBUG log)'}")
        self._log.info(f"  Traffic services ({len(ts)}): {', '.join(ts[:5])}{'...' if len(ts) > 5 else ''}")

        if not ps:
            # Dump raw block so user can report the format
            from services.file_service import _read_msts_file, _extract_block
            raw = _read_msts_file(act_path)
            blk = _extract_block(raw, "Player_Service_Definition")
            self._log.warning(
                "Could not extract player service name. "
                f"Player_Service_Definition block (first 300 chars): "
                f"{repr(blk[:300]) if blk else 'BLOCK NOT FOUND'}"
            )

        # ── Player train ──────────────────────────────────────────────────
        _prog(15, f"Resolving player service: {ps or '(not extracted)'}")
        player = self._resolve_train(
            label="Player Train",
            service_name=parsed["player_service"],
            inline_consist=parsed["player_consist"],
            inline_path=parsed["player_path"],
            missing=missing,
        )

        # ── Traffic / AI trains (Traffic_Definition → .srv per idea.txt) ─
        ai_trains: list[TrainDependency] = []
        traffic_list = parsed["traffic_services"]
        total = len(traffic_list)
        for idx, svc_name in enumerate(traffic_list):
            pct   = 20 + int(55 * idx / max(total, 1))
            label = f"AI Train {idx + 1} — {svc_name}"
            _prog(pct, f"Resolving {label}...")
            ai_trains.append(self._resolve_train(
                label=label,
                service_name=svc_name,
                inline_consist="",
                inline_path="",
                missing=missing,
            ))

        # ── Inline AI trains (AI_Activity block, other MSTS versions) ────
        for idx, ai in enumerate(parsed["ai_services"], len(ai_trains) + 1):
            label = f"AI Train {idx} — {ai['name']}"
            _prog(80, f"Resolving {label}...")
            ai_trains.append(self._resolve_train(
                label=label,
                service_name=ai["name"],
                inline_consist=ai["consist"],
                inline_path=ai["path"],
                missing=missing,
            ))

        # ── Static consists (idle rolling stock placed directly in the world) ─
        static_consists: list[StaticConsistDependency] = []
        sc_list  = parsed["static_consists"]
        total_sc = len(sc_list)
        for idx, sc in enumerate(sc_list):
            name = sc["name"]
            pct = 85 + int(10 * idx / max(total_sc, 1))
            _prog(pct, f"Resolving static consist: {name}...")
            stock = [
                StockItem(name=n, folder=f, kind="Engine", found=self._fs.engine_exists(n, f))
                for n, f in sc["engines"]
            ] + [
                StockItem(name=n, folder=f, kind="Wagon", found=self._fs.wagon_exists(n, f))
                for n, f in sc["wagons"]
            ]
            con = ConsistInfo(name=name, con_path=None, found=True, stock=stock, inline=True)
            for s in con.missing_stock:
                missing.append({
                    "type": f"missing_{s.kind.lower()}",
                    "name": s.filename,
                    "consist": name,
                    "stock_name": s.name,
                    "stock_folder": s.folder,
                    "act_path": str(act_path),   # inline stock — fixes rewrite the .act
                })
                log.warning("Missing %s: %s in %s (static consist)", s.kind.lower(), s.name, s.folder)
            static_consists.append(StaticConsistDependency(label=f"Static Consist — {name}", consist=con))

        report = DependencyReport(
            activity_name=act_name,
            route_name=self._route,
            player=player,
            ai_trains=ai_trains,
            traffic=[],   # traffic is folded into ai_trains above
            missing=missing,
            static_consists=static_consists,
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
        # Try to find .srv file (idea.txt Step 2)
        srv_path  = self._svc_p.find(service_name) if service_name else None
        srv_found = srv_path is not None

        if srv_found:
            srv_consist, srv_path_id = self._svc_p.parse(service_name)
            log.info("Service resolved: %s → consist=%s  path=%s", service_name, srv_consist, srv_path_id)
        else:
            # Fall back to inline data embedded in .act (player train only)
            srv_consist = inline_consist
            srv_path_id = inline_path
            if service_name:
                missing.append({"type": "missing_service", "name": service_name})
                log.warning("Missing service file: %s.srv", service_name)
            if not srv_consist and not srv_path_id:
                # Completely unresolvable
                svc_info = ServiceInfo(
                    name=service_name or "(unknown)",
                    srv_path=None, found=False,
                )
                return TrainDependency(label=label, service=svc_info)

        # Resolve consist
        consist: ConsistInfo | None = None
        if srv_consist:
            consist = self._con_p.resolve(srv_consist)
            if not consist.found:
                missing.append({"type": "missing_consist", "name": srv_consist})
                log.warning("Missing consist: %s", srv_consist)
            else:
                for s in consist.missing_stock:
                    missing.append({
                        "type": f"missing_{s.kind.lower()}",
                        "name": s.filename,
                        "consist": srv_consist,
                        "stock_name": s.name,
                        "stock_folder": s.folder,
                    })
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
        route_name = self._route_from_activity_path(act_path, route_name)
        resolver = DependencyResolver(self._fs, route_name, self._log)
        return resolver.build_dependency_tree(act_path, progress)

    @staticmethod
    def _route_from_activity_path(act_path: Path, fallback: str) -> str:
        """Use the route folder that actually contains the selected activity."""
        parent = act_path.parent
        if parent.name.casefold() == "activities" and parent.parent.name:
            return parent.parent.name
        return fallback
