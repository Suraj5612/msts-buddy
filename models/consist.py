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


@dataclass
class StockEntry:
    """One engine or wagon inside a consist, in the file's true (interleaved)
    order — unlike Consist.engines/wagons, which are two flat, order-losing
    lists. Used by the consist editor, which needs to preserve/edit train
    order, UiD, and Flip (direction) when writing a .con file back out."""
    kind: str                  # "Engine" or "Wagon"
    name: str
    folder: str
    uid: int | None = None     # None => new entry; writer assigns on save
    flip: bool = False         # unit faces backwards


@dataclass
class OrderedConsist:
    name: str
    file_path: Path
    entries: list[StockEntry] = field(default_factory=list)
    parse_error: str = ""      # non-empty => entries is NOT a reliable "0 stock" result
