from __future__ import annotations
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class EngineRef:
    name: str
    folder: str


@dataclass
class WagonRef:
    name: str
    folder: str


@dataclass
class Consist:
    name: str
    file_path: Path
    engines: list[EngineRef] = field(default_factory=list)
    wagons: list[WagonRef] = field(default_factory=list)

    @property
    def all_stock(self) -> list:
        return self.engines + self.wagons

    @property
    def stem(self) -> str:
        return self.file_path.stem
