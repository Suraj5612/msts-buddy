from __future__ import annotations
import zipfile
from pathlib import Path
from typing import Callable

from services.file_service import FileService
from services.logger_service import LoggerService


ProgressCallback = Callable[[int, str], None]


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
        """
        Returns (success, zip_path, stock_report_text).
        """
        def _p(pct: int, msg: str) -> None:
            if progress:
                progress(pct, msg)
            self._log.info(msg)

        _p(5, f"Packaging: {act_path.name}")
        activity = self._fs.parse_activity(act_path)
        collected: list[Path] = [act_path]
        stock_lines: list[str] = ["Required Rolling Stock", "=" * 40]
        seen_consists: set[str] = set()
        services_to_check = list(activity.traffic_service_names)
        if activity.player_service:
            services_to_check.insert(0, activity.player_service)

        _p(15, "Collecting service files...")
        for svc_name in services_to_check:
            srv_path = self._find_service(route_name, svc_name)
            if srv_path:
                collected.append(srv_path)
                svc = self._fs.parse_service(srv_path)
                # Collect path
                path_id = svc.get("path_id", "")
                if path_id:
                    pat = self._find_path(route_name, path_id)
                    if pat:
                        collected.append(pat)
                # Collect consist
                consist_name = svc.get("consist", "")
                if consist_name and consist_name.lower() not in seen_consists:
                    seen_consists.add(consist_name.lower())
                    con_path = self._fs.find_consist_file(consist_name)
                    if con_path:
                        collected.append(con_path)
                        consist = self._fs.parse_consist(con_path)
                        for eng in consist.engines:
                            stock_lines.append(f"  [ENG] {eng.name}  ({eng.folder})")
                        for wag in consist.wagons:
                            stock_lines.append(f"  [WAG] {wag.name}  ({wag.folder})")

        # Deduplicate
        unique = list({p.resolve(): p for p in collected}.values())
        _p(50, f"Collected {len(unique)} files")

        # Build ZIP
        out_dir = Path(output_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        zip_name = f"{act_path.stem}_package.zip"
        zip_path = out_dir / zip_name

        _p(60, "Creating ZIP archive...")
        with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
            for idx, fp in enumerate(unique):
                arcname = fp.name
                zf.write(fp, arcname)
                pct = 60 + int(35 * idx / len(unique))
                _p(pct, f"Added: {fp.name}")

        stock_report = "\n".join(stock_lines)
        _p(100, f"Package created: {zip_name}")
        return True, str(zip_path), stock_report

    def _find_service(self, route_name: str, name: str) -> Path | None:
        lower = name.lower()
        for p in self._fs.list_service_files(route_name):
            if p.stem.lower() == lower:
                return p
        return None

    def _find_path(self, route_name: str, name: str) -> Path | None:
        lower = name.lower()
        for p in self._fs.list_path_files(route_name):
            if p.stem.lower() == lower:
                return p
        return None
