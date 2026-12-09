from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class RakeCoach:
    """One coach of a train's rake, as the timetable site lists it."""
    position: int            # 0 for the engine
    code: str                # e.g. "ENG", "PWR", "GN", "B3", "S1"
    title: str               # e.g. "AC 3 Tier", "General + Luggage + Brake"


@dataclass
class TrainInfo:
    """A train's timetable details and coach composition (engine end first)."""
    number: str
    name: str
    zone: str = ""                                       # e.g. "CR", "SCR", "ECoR"
    stations: list[str] = field(default_factory=list)    # station codes, origin first
    rake: list[RakeCoach] = field(default_factory=list)

    @property
    def origin(self) -> str:
        return self.stations[0] if self.stations else ""

    @property
    def destination(self) -> str:
        return self.stations[-1] if self.stations else ""
