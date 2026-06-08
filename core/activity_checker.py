from __future__ import annotations
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path

from models.activity import ServiceRef
from services.file_service import FileService
from services.logger_service import LoggerService


class CheckStatus(Enum):
    PASSED = "Passed"
    WARNING = "Warning"
    FAILED = "Failed"


@dataclass
class CheckItem:
    category: str
    name: str
    status: CheckStatus
    detail: str = ""


@dataclass
class CheckReport:
    activity_name: str
    route_name: str
    items: list[CheckItem] = field(default_factory=list)
    overall: CheckStatus = CheckStatus.PASSED

    def add(self, category: str, name: str, status: CheckStatus, detail: str = "") -> None:
        self.items.append(CheckItem(category, name, status, detail))
        if status == CheckStatus.FAILED:
            self.overall = CheckStatus.FAILED
        elif status == CheckStatus.WARNING and self.overall != CheckStatus.FAILED:
            self.overall = CheckStatus.WARNING

    @property
    def counts(self) -> dict[str, int]:
        c: dict[str, int] = {"Passed": 0, "Warning": 0, "Failed": 0}
        for item in self.items:
            c[item.status.value] += 1
        return c

    def to_text(self) -> str:
        c = self.counts
        lines = [
            "Activity Validation Report",
            f"Activity : {self.activity_name}",
            f"Route    : {self.route_name}",
            f"Overall  : {self.overall.value}",
            f"Summary  : {c['Passed']} passed, {c['Warning']} warnings, {c['Failed']} failed",
            "-" * 60,
        ]
        current_cat = ""
        for item in self.items:
            if item.category != current_cat:
                lines.append(f"\n[{item.category}]")
                current_cat = item.category
            mark = {"Passed": "✓", "Warning": "⚠", "Failed": "✗"}[item.status.value]
            detail = f" — {item.detail}" if item.detail else ""
            lines.append(f"  {mark} {item.name}{detail}")
        return "\n".join(lines)


class ActivityChecker:
    def __init__(self, file_service: FileService, logger: LoggerService) -> None:
        self._fs = file_service
        self._log = logger

    # ── Public ────────────────────────────────────────────────────────────

    def check(self, route_name: str, act_path: Path) -> CheckReport:
        self._log.info(f"Checking: {act_path.name}  (route: {route_name})")
        activity = self._fs.parse_activity(act_path)
        report = CheckReport(
            activity_name=activity.name or act_path.stem,
            route_name=route_name,
        )

        # ── 1. Player consist ──────────────────────────────────────────────
        if activity.player_consist:
            self._check_consist_by_name(
                activity.player_consist,
                "Player Consist",
                report,
            )
        else:
            report.add("Player Train", "Train_Config", CheckStatus.WARNING,
                       "Could not extract player consist name from .act file")

        # ── 2. Player path ─────────────────────────────────────────────────
        if activity.player_path:
            found = self._fs.find_path_file(route_name, activity.player_path)
            if found:
                report.add("Player Train", f"Path: {activity.player_path}", CheckStatus.PASSED)
            else:
                report.add("Player Train", f"Path: {activity.player_path}", CheckStatus.FAILED,
                           f"'{activity.player_path}.pat' not found in PATHS")
        else:
            report.add("Player Train", "PathID", CheckStatus.WARNING,
                       "Could not extract player path from .act file")

        # ── 3. AI trains ───────────────────────────────────────────────────
        if activity.ai_services:
            for idx, svc in enumerate(activity.ai_services, 1):
                label = svc.name or f"AI Train {idx}"
                if svc.consist_name:
                    self._check_consist_by_name(svc.consist_name, f"AI: {label}", report)
                else:
                    report.add(f"AI Train {idx}", label, CheckStatus.WARNING,
                               "No Train_Config found in AI_Service_Definition")
                if svc.path_id:
                    found = self._fs.find_path_file(route_name, svc.path_id)
                    status = CheckStatus.PASSED if found else CheckStatus.FAILED
                    detail = "" if found else f"'{svc.path_id}.pat' not found in PATHS"
                    report.add(f"AI Train {idx}", f"Path: {svc.path_id}", status, detail)
                else:
                    report.add(f"AI Train {idx}", label, CheckStatus.WARNING,
                               "No PathID found in AI_Service_Definition")
        else:
            report.add("AI Trains", "No AI trains", CheckStatus.PASSED, "Activity has no AI trains")

        # ── 4. Traffic services ────────────────────────────────────────────
        if activity.traffic_service_names:
            for trf_name in activity.traffic_service_names:
                trf = self._fs.find_traffic_file(route_name, trf_name)
                if trf:
                    report.add("Traffic", trf_name, CheckStatus.PASSED, ".trf file found")
                    # Parse the .trf file for the service names it references
                    self._check_trf_services(route_name, trf, report)
                else:
                    # May be a .srv reference instead
                    srv = self._fs.find_service_file(route_name, trf_name)
                    if srv:
                        report.add("Traffic", trf_name, CheckStatus.PASSED,
                                   ".srv service found (no .trf)")
                        self._check_service_file(route_name, srv, "Traffic", report)
                    else:
                        report.add("Traffic", trf_name, CheckStatus.FAILED,
                                   "Neither .trf nor .srv file found")
        else:
            report.add("Traffic", "No traffic defined", CheckStatus.PASSED)

        c = report.counts
        self._log.info(
            f"Check complete: {report.overall.value} — "
            f"{c['Passed']} ok, {c['Warning']} warn, {c['Failed']} fail"
        )
        return report

    # ── Internal helpers ──────────────────────────────────────────────────

    def _check_consist_by_name(
        self, consist_name: str, category: str, report: CheckReport
    ) -> None:
        con = self._fs.find_consist_file(consist_name)
        if not con:
            report.add(category, f"Consist: {consist_name}", CheckStatus.FAILED,
                       f"'{consist_name}.con' not found in TRAINS\\CONSISTS")
            return
        report.add(category, f"Consist: {consist_name}", CheckStatus.PASSED)
        self._check_consist_stock(con, category, report)

    def _check_consist_stock(self, con_path: Path, category: str, report: CheckReport) -> None:
        consist = self._fs.parse_consist(con_path)
        if not consist.engines and not consist.wagons:
            report.add(category, con_path.stem, CheckStatus.WARNING,
                       "Consist file has no engine or wagon entries")
            return
        for eng in consist.engines:
            if self._fs.engine_exists(eng.name, eng.folder):
                report.add(category, f"Engine: {eng.name} ({eng.folder})", CheckStatus.PASSED)
            else:
                report.add(category, f"Engine: {eng.name} ({eng.folder})", CheckStatus.FAILED,
                           f"'{eng.name}.eng' not found in TRAINSET\\{eng.folder}")
        for wag in consist.wagons:
            if self._fs.wagon_exists(wag.name, wag.folder):
                report.add(category, f"Wagon: {wag.name} ({wag.folder})", CheckStatus.PASSED)
            else:
                report.add(category, f"Wagon: {wag.name} ({wag.folder})", CheckStatus.FAILED,
                           f"'{wag.name}.wag' not found in TRAINSET\\{wag.folder}")

    def _check_service_file(
        self, route_name: str, srv_path: Path, category: str, report: CheckReport
    ) -> None:
        svc = self._fs.parse_service(srv_path)
        consist_name = svc.get("consist", "")
        if consist_name:
            self._check_consist_by_name(consist_name, category, report)
        path_id = svc.get("path_id", "")
        if path_id:
            found = self._fs.find_path_file(route_name, path_id)
            status = CheckStatus.PASSED if found else CheckStatus.FAILED
            detail = "" if found else f"'{path_id}.pat' not found in PATHS"
            report.add(category, f"Path: {path_id}", status, detail)

    def _check_trf_services(
        self, route_name: str, trf_path: Path, report: CheckReport
    ) -> None:
        """Parse a .trf file and check each service it references."""
        from services.file_service import _read_msts_file, _extract_all_blocks, _extract_value, _extract_name
        text = _read_msts_file(trf_path)
        # .trf files contain Service_Definition blocks
        svc_blocks = _extract_all_blocks(text, "Service_Definition")
        for block in svc_blocks:
            svc_name = _extract_name(block) or _extract_value(block, "Name")
            consist_name = _extract_value(block, "Train_Config")
            path_id = _extract_value(block, "PathID")
            cat = f"Traffic/{trf_path.stem}"
            if svc_name:
                report.add(cat, f"Service: {svc_name}", CheckStatus.PASSED)
            if consist_name:
                self._check_consist_by_name(consist_name, cat, report)
            if path_id:
                found = self._fs.find_path_file(route_name, path_id)
                status = CheckStatus.PASSED if found else CheckStatus.FAILED
                detail = "" if found else f"'{path_id}.pat' not found in PATHS"
                report.add(cat, f"Path: {path_id}", status, detail)
