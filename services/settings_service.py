from __future__ import annotations
import json
from pathlib import Path
from typing import Any

from services.app_paths import app_root


class SettingsService:
    _instance: "SettingsService | None" = None

    CONFIG_PATH = app_root() / "config" / "settings.json"

    def __init__(self) -> None:
        self._data: dict[str, Any] = {}
        self._load()

    @classmethod
    def instance(cls) -> "SettingsService":
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    def _load(self) -> None:
        self.CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
        if self.CONFIG_PATH.exists():
            try:
                with open(self.CONFIG_PATH, "r", encoding="utf-8") as f:
                    self._data = json.load(f)
            except (json.JSONDecodeError, OSError):
                self._data = {}
        self._apply_defaults()

    def _apply_defaults(self) -> None:
        defaults = {
            "msts_root": "",
            "auto_backup": True,
            "theme": "dark",
            "last_route": "",
        }
        for key, value in defaults.items():
            self._data.setdefault(key, value)

    def _save(self) -> None:
        self.CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
        with open(self.CONFIG_PATH, "w", encoding="utf-8") as f:
            json.dump(self._data, f, indent=2)

    def get(self, key: str, default: Any = None) -> Any:
        return self._data.get(key, default)

    def set(self, key: str, value: Any) -> None:
        self._data[key] = value
        self._save()

    def get_msts_root(self) -> str:
        return self._data.get("msts_root", "")

    def set_msts_root(self, path: str) -> None:
        self.set("msts_root", path)

    def is_configured(self) -> bool:
        root = self.get_msts_root()
        if not root:
            return False
        p = Path(root)
        return p.exists() and (p / "ROUTES").exists()

    def get_auto_backup(self) -> bool:
        return bool(self._data.get("auto_backup", True))

    def get_license_key(self) -> str:
        return self._data.get("license_key", "")

    def set_license_key(self, key: str) -> None:
        self.set("license_key", key)
