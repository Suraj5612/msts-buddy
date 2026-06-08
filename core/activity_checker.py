from __future__ import annotations
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path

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

    def to_text(self) -> str:
        lines = [
            f"Activity Validation Report",
            f"Activity : {self.activity_name}",
            f"Route    : {self.route_name}",
            f"Overall  : {self.overall.value}",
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

    def check(self, route_name: str, act_path: Path) -> CheckReport:
        self._log.info(f"Checking activity: {act_path.name} in route {route_name}")
        activity = self._fs.parse_activity(act_path)
        report = CheckReport(activity_name=activity.name or act_path.stem, route_name=route_name)

        # Check player service
        ps_name = activity.player_service
        if ps_name:
            srv_path = self._find_service(route_name, ps_name)
            if srv_path:
                report.add("Services", ps_name, CheckStatus.PASSED, "Player service found")
                self._check_service(route_name, srv_path, report)
            else:
                report.add("Services", ps_name, CheckStatus.FAILED, "Player service file not found")
        else:
            report.add("Services", "Player Service", CheckStatus.WARNING, "Could not determine player service name")

        # Check traffic services
        for svc_name in activity.traffic_service_names:
            if svc_name == ps_name:
                continue
            srv_path = self._find_service(route_name, svc_name)
            if srv_path:
                report.add("Traffic Services", svc_name, CheckStatus.PASSED)
                self._check_service(route_name, srv_path, report)
            else:
                report.add("Traffic Services", svc_name, CheckStatus.FAILED, "Service file not found")

        if not report.items:
            report.add("Activity", act_path.stem, CheckStatus.WARNING, "No services detected in activity")

        self._log.info(f"Check complete: {report.overall.value}")
        return report

    def _find_service(self, route_name: str, name: str) -> Path | None:
        lower = name.lower()
        for p in self._fs.list_service_files(route_name):
            if p.stem.lower() == lower:
                return p
        return None

    def _check_service(self, route_name: str, srv_path: Path, report: CheckReport) -> None:
        svc = self._fs.parse_service(srv_path)

        # Check consist
        consist_name = svc.get("consist", "")
        if consist_name:
            con = self._fs.find_consist_file(consist_name)
            if con:
                report.add("Consists", consist_name, CheckStatus.PASSED)
                self._check_consist(con, report)
            else:
                report.add("Consists", consist_name, CheckStatus.FAILED, "Consist file not found")
        else:
            report.add("Consists", f"(from {srv_path.stem})", CheckStatus.WARNING, "No consist referenced in service")

        # Check path
        path_id = svc.get("path_id", "")
        if path_id:
            paths = self._fs.list_path_files(route_name)
            found = any(p.stem.lower() == path_id.lower() for p in paths)
            status = CheckStatus.PASSED if found else CheckStatus.FAILED
            detail = "" if found else "Path file not found"
            report.add("Paths", path_id, status, detail)
        else:
            report.add("Paths", f"(from {srv_path.stem})", CheckStatus.WARNING, "No path referenced in service")

    def _check_consist(self, con_path: Path, report: CheckReport) -> None:
        consist = self._fs.parse_consist(con_path)
        for eng in consist.engines:
            if self._fs.engine_exists(eng.name, eng.folder):
                report.add("Locomotives", f"{eng.name} ({eng.folder})", CheckStatus.PASSED)
            else:
                report.add("Locomotives", f"{eng.name} ({eng.folder})", CheckStatus.FAILED,
                            "Engine file not found in TRAINSET")
        for wag in consist.wagons:
            if self._fs.wagon_exists(wag.name, wag.folder):
                report.add("Wagons", f"{wag.name} ({wag.folder})", CheckStatus.PASSED)
            else:
                report.add("Wagons", f"{wag.name} ({wag.folder})", CheckStatus.WARNING,
                            "Wagon file not found in TRAINSET")
