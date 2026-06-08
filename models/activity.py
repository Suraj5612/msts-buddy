from __future__ import annotations
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class TrafficItem:
    service_name: str
    start_time: str = ""


@dataclass
class ServiceRef:
    name: str
    consist_name: str = ""
    path_id: str = ""


@dataclass
class Activity:
    name: str
    route_id: str
    file_path: Path
    player_service: str = ""       # name of player service (for display)
    player_consist: str = ""       # Train_Config from Player_Service_Definition
    player_path: str = ""          # PathID from Player_Service_Definition
    ai_services: list[ServiceRef] = field(default_factory=list)
    traffic_service_names: list[str] = field(default_factory=list)
    description: str = ""
    start_time: str = ""
    duration: str = ""

    @property
    def stem(self) -> str:
        return self.file_path.stem
