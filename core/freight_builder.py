"""Builds freight consists automatically from installed stock.

The stock is grouped with the same name rules Auto Fix uses (core.stock_matcher):
locos by class (WAG9, WDG4 ...), freight wagons by type (BOXN, BCNA ...) and
brake vans. A consist is: the loco(s), a brake van right behind them when two
are asked for, the wagons, then a brake van at the end.

The train is sized either by a number of wagons or by a maximum length in
metres, using each unit's Size from its .eng / .wag file; wagons are added
until the next one would no longer fit.
"""
from __future__ import annotations

import random
import re
from dataclasses import dataclass, field
from typing import Callable

from core.stock_matcher import Stock, signature
from models.consist import StockEntry

# Used for a unit whose .eng / .wag gives no Size, so length mode still works.
FALLBACK_LENGTH_M = 15.0
MAX_WAGONS = 300

RANDOM = ""                      # "pick for me" in every choice below
MIX = "*mix*"                    # wagons: a random design for every wagon

LOAD_ANY, LOAD_LOADED, LOAD_EMPTY = "any", "loaded", "empty"
RANDOM_BRAKE_VANS = -1           # 1 or 2, picked per consist

# Loco classes built for freight. A random loco type is one of these, if any
# is installed (a WAP7 on a coal rake looks wrong); otherwise any class.
_FREIGHT_LOCO = re.compile(r"^(WAG|WDG|WCG)")

TRACTION_ANY, ELECTRIC, DIESEL = "any", "electric", "diesel"
# Indian loco classes: the second letter is the traction, W-A-G = broad gauge,
# AC electric, goods; WCAM / WCG / WCM are DC (or AC/DC) electrics.
_DIESEL_LOCO = re.compile(r"^(WD|YD|ZD)")


def traction_of(loco_class: str) -> str:
    return DIESEL if _DIESEL_LOCO.match(loco_class) else ELECTRIC


@dataclass(frozen=True)
class Loco:
    """One locomotive: a single unit, or a twin-section loco (WAG12B) whose
    front and rear units always run together."""
    units: tuple[Stock, ...]

    @property
    def label(self) -> str:
        return self.units[0][0] if len(self.units) == 1 else f"{self.units[0][0]} + rear unit"

    @property
    def key(self) -> str:
        return "|".join(f"{n}\t{f}" for n, f in self.units)


@dataclass(frozen=True)
class FreightWagon:
    stock: Stock
    load: str                    # "loaded" / "empty" / "" (not stated)
    cargo: frozenset

    @property
    def loaded(self) -> bool:
        return self.load == "loaded" or (self.load == "" and bool(self.cargo))

    @property
    def empty(self) -> bool:
        return self.load == "empty" or (self.load == "" and not self.cargo)


@dataclass
class FreightCatalog:
    """Installed stock usable for freight trains."""
    locos: dict[str, list[Loco]] = field(default_factory=dict)          # by class
    wagons: dict[str, list[FreightWagon]] = field(default_factory=dict)  # by type
    brake_vans: list[Stock] = field(default_factory=list)

    @classmethod
    def from_stock(cls, engines: list[Stock], wagons: list[Stock]) -> "FreightCatalog":
        catalog = cls()
        ends: dict[str, dict[str, list[Stock]]] = {}
        for name, folder in engines:
            sig = signature("engine", name, folder)
            if sig is None or sig.category != "engine":
                continue
            loco_class, end = sig.key
            if end:
                ends.setdefault(loco_class, {"front": [], "rear": []})[end].append((name, folder))
            else:
                catalog.locos.setdefault(loco_class, []).append(Loco(((name, folder),)))
        for loco_class, units in ends.items():
            for front in units["front"]:
                rear = _partner(front, units["rear"])
                if rear:
                    catalog.locos.setdefault(loco_class, []).append(Loco((front, rear)))

        for name, folder in wagons:
            sig = signature("wagon", name, folder)
            if sig is None:
                continue
            if sig.category == "caboose":
                catalog.brake_vans.append((name, folder))
            elif sig.category == "freight":
                wagon_type, cargo, load = sig.key
                catalog.wagons.setdefault(wagon_type, []).append(
                    FreightWagon((name, folder), load, cargo))

        for group in (*catalog.locos.values(), *catalog.wagons.values()):
            group.sort(key=lambda item: _stock_of(item)[0].casefold())
        catalog.brake_vans.sort(key=lambda s: s[0].casefold())
        return catalog

    def loco_classes(self, traction: str = TRACTION_ANY) -> list[str]:
        return sorted(c for c in self.locos
                      if traction == TRACTION_ANY or traction_of(c) == traction)

    def freight_loco_classes(self, traction: str = TRACTION_ANY) -> list[str]:
        classes = self.loco_classes(traction)
        return [c for c in classes if _FREIGHT_LOCO.match(c)] or classes

    def wagon_types_for(self, load: str) -> list[str]:
        """Wagon types with at least one wagon in this load state."""
        return sorted(t for t in self.wagons if self.wagons_for(t, load))

    def wagons_for(self, wagon_type: str, load: str) -> list[FreightWagon]:
        pool = self.wagons.get(wagon_type, [])
        if load == LOAD_LOADED:
            return [w for w in pool if w.loaded]
        if load == LOAD_EMPTY:
            return [w for w in pool if w.empty]
        return list(pool)


def _stock_of(item) -> Stock:
    return item.units[0] if isinstance(item, Loco) else item.stock


def _partner(front: Stock, rears: list[Stock]) -> Stock | None:
    """The rear unit belonging to a front unit: same folder, and the name with
    FRONT swapped for REAR if there is one."""
    same_folder = [r for r in rears if r[1].casefold() == front[1].casefold()]
    wanted = re.sub("front", "rear", front[0], flags=re.IGNORECASE).casefold()
    for rear in same_folder:
        if rear[0].casefold() == wanted:
            return rear
    return same_folder[0] if same_folder else None


@dataclass
class FreightSpec:
    loco_class: str                  # RANDOM: a freight loco class per consist
    traction: str = TRACTION_ANY     # limits a RANDOM loco class
    loco: str = RANDOM               # a Loco.key, or RANDOM
    loco_count: int = 1
    brake_vans: int = 1              # 0, 1 (at the end), 2 (behind the locos too)
                                     # or RANDOM_BRAKE_VANS (1 or 2 per consist)
    brake_van: str = RANDOM          # "name\tfolder", or RANDOM
    wagon_type: str = ""             # RANDOM: a type per consist
    load: str = LOAD_ANY
    wagon: str = RANDOM              # "name\tfolder", RANDOM (one design) or MIX
    wagon_count: int | None = 40     # either this ...
    max_length_m: float | None = None  # ... or this


@dataclass
class BuiltConsist:
    entries: list[StockEntry]
    length_m: float
    wagons: int
    estimated: bool                  # some unit had no Size: length is approximate

    @property
    def summary(self) -> str:
        approx = "about " if self.estimated else ""
        return f"{self.wagons} wagon{'s' if self.wagons != 1 else ''}, {approx}{self.length_m:.0f} m"


class BuildError(Exception):
    pass


def _key(stock: Stock) -> str:
    return f"{stock[0]}\t{stock[1]}"


class FreightBuilder:
    def __init__(self, catalog: FreightCatalog,
                 length_of: Callable[[str, str, str], float | None],
                 rng: random.Random | None = None) -> None:
        """`length_of(kind, name, folder)` gives a unit's length in metres."""
        self._catalog = catalog
        self._length_of = length_of
        self._rng = rng or random.Random()

    def build(self, spec: FreightSpec) -> BuiltConsist:
        catalog, rng = self._catalog, self._rng

        loco_class = spec.loco_class
        if loco_class == RANDOM:
            classes = catalog.freight_loco_classes(spec.traction)
            if not classes:
                raise BuildError(f"No {spec.traction} locomotive is installed")
            loco_class = rng.choice(classes)
        locos = catalog.locos.get(loco_class)
        if not locos:
            raise BuildError(f"No {loco_class or 'locomotive'} is installed")

        wagon_type = spec.wagon_type
        if wagon_type == RANDOM:
            types = catalog.wagon_types_for(spec.load)
            if not types:
                raise BuildError(f"No {spec.load} freight wagon is installed")
            wagon_type = rng.choice(types)
        brake_vans = (rng.choice((1, 2)) if spec.brake_vans == RANDOM_BRAKE_VANS
                      else spec.brake_vans)
        loco = next((l for l in locos if l.key == spec.loco), None) or rng.choice(locos)

        pool = catalog.wagons_for(wagon_type, spec.load)
        if spec.wagon not in (RANDOM, MIX):
            pool = [w for w in pool if _key(w.stock) == spec.wagon] or pool
        if not pool:
            raise BuildError(f"No {spec.load if spec.load != LOAD_ANY else ''} "
                             f"{wagon_type} wagon is installed".replace("  ", " "))
        one_design = rng.choice(pool) if spec.wagon != MIX else None

        van = None
        if brake_vans and catalog.brake_vans:
            van = next((v for v in catalog.brake_vans if _key(v) == spec.brake_van), None) \
                or rng.choice(catalog.brake_vans)

        estimated = False

        def length(kind: str, stock: Stock) -> float:
            nonlocal estimated
            value = self._length_of(kind, *stock)
            if not value:
                estimated = True
                return FALLBACK_LENGTH_M
            return value

        head = [StockEntry("Engine", n, f) for _ in range(max(1, spec.loco_count))
                for n, f in loco.units]
        if van and brake_vans >= 2:
            head.append(StockEntry("Wagon", *van))
        tail = [StockEntry("Wagon", *van)] if van else []
        total = sum(length(e.kind, (e.name, e.folder)) for e in head + tail)

        if spec.max_length_m is not None and total > spec.max_length_m:
            raise BuildError(
                f"The locos and brake vans alone are {total:.0f} m, longer than "
                f"{spec.max_length_m:.0f} m")

        wagons: list[StockEntry] = []
        limit = spec.wagon_count if spec.max_length_m is None else MAX_WAGONS
        limit = max(0, min(limit or 0, MAX_WAGONS))
        while len(wagons) < limit:
            pick = one_design or rng.choice(pool)
            size = length("Wagon", pick.stock)
            if spec.max_length_m is not None and total + size > spec.max_length_m:
                if one_design:
                    break
                # Mixed designs: a shorter wagon might still fit.
                fits = [w for w in pool if total + length("Wagon", w.stock) <= spec.max_length_m]
                if not fits:
                    break
                pick = rng.choice(fits)
                size = length("Wagon", pick.stock)
            wagons.append(StockEntry("Wagon", *pick.stock))
            total += size

        if not wagons:
            raise BuildError("No wagon fits within the length asked for")
        return BuiltConsist(head + wagons + tail, total, len(wagons), estimated)


def bulk_names(prefix: str, count: int, taken: set[str]) -> list[str]:
    """`count` free consist names: prefix plus a number (PREFIX_01, PREFIX_02 ...),
    skipping numbers whose name is already used. `taken` is lower-case."""
    prefix = prefix.strip()
    sep = "" if not prefix or prefix[-1] in " _-" else "_"
    width = max(2, len(str(count)))
    names, number = [], 1
    while len(names) < count:
        name = f"{prefix}{sep}{number:0{width}d}"
        if name.casefold() not in taken:
            names.append(name)
        number += 1
    return names
