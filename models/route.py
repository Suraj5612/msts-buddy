from __future__ import annotations
from dataclasses import dataclass
from pathlib import Path


@dataclass
class Route:
    name: str
    path: Path
    activity_count: int = 0
    service_count: int = 0
    path_count: int = 0
    traffic_count: int = 0

    def __str__(self) -> str:
        return self.name
