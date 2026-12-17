"""Swaps a consist's generic coaches for ones carrying a train's own boards.

Given a train number and a maker (VG, BGPro ...), each generic LHB / ICF coach
is matched to a train-board coach (VG_LHB_AC_3_TIER_17016) of the same build
(LHB / ICF), coach type and maker. Boards may have been made under either
number of a pair (17015 / 17016), so the number entered is tried first, then
the other one. A coach without a matching train board is kept as it is, and
so is a coach that already carries a train number.

Nothing is written here: the consist editor puts the coaches in, then the
user saves.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from core.passenger_builder import TYPE_NAMES
from core.stock_matcher import (
    _TRAIN_NUMBER, _VARIANTS, MIN_LHB_TYPES, Signature, Stock, _maker_word, _tokens, signature,
)
from models.consist import StockEntry
from services.file_service import FileService
from services.logger_service import LoggerService
from services.shape_service import ShapeLocator


def pair_number(number: str) -> str:
    """The other train of the pair: 17016 for 17015 and the other way round."""
    value = int(number)
    return f"{value + 1 if value % 2 else value - 1:05d}"


def generic_coach(entry: StockEntry) -> Signature | None:
    """What an LHB / ICF coach without a train number is; None for anything else."""
    if entry.kind != "Wagon" or _TRAIN_NUMBER.search(entry.name):
        return None
    sig = signature("wagon", entry.name, entry.folder)
    return sig if sig and sig.category == "coach" else None


@dataclass
class TBoardMaker:
    key: str               # e.g. "vg"
    label: str             # e.g. "VG"
    boards: int            # train-board coaches installed


@dataclass
class TBoardCatalog:
    makers: list[TBoardMaker] = field(default_factory=list)      # most train boards first
    # (train number, maker key, LHB / ICF, coach type) -> train-board coaches
    boards: dict[tuple[str, str, str, str], list[tuple[Stock, Signature]]] = field(
        default_factory=dict)

    @classmethod
    def from_stock(cls, wagons: list[Stock], families: set[str]) -> "TBoardCatalog":
        """`families`: the builds in the consist ("LHB", "ICF"); others are left out."""
        catalog = cls()
        labels: dict[str, str] = {}
        counts: dict[str, int] = {}
        types: dict[str, set[str]] = {}
        for name, folder in wagons:
            sig = signature("wagon", name, folder)
            if sig is None or sig.category != "coach" or sig.key[0] not in families:
                continue
            word = _maker_word(name, folder)
            maker = word.casefold()
            if not maker:
                continue
            labels.setdefault(maker, word)
            types.setdefault(maker, set()).add(sig.key[1])
            numbers = set(_TRAIN_NUMBER.findall(name))
            counts[maker] = counts.get(maker, 0) + bool(numbers)
            for number in numbers:
                catalog.boards.setdefault((number, maker, sig.key[0], sig.key[1]), []).append(
                    ((name, folder), sig))
        catalog.makers = sorted(
            (TBoardMaker(key, labels[key], count) for key, count in counts.items()
             if count or len(types[key]) >= MIN_LHB_TYPES),
            key=lambda m: (-m.boards, m.label.casefold()))
        return catalog

    def makers_with(self, numbers: list[str]) -> list[str]:
        """Labels of the makers that have any train board for these numbers."""
        found = {maker for number, maker, _family, _type in self.boards if number in numbers}
        return [m.label for m in self.makers if m.key in found]


@dataclass
class TBoardResult:
    numbers: list[str]                                          # as entered, then its pair
    maker: str                                                  # label
    swaps: dict[int, Stock] = field(default_factory=dict)       # row in the consist -> new coach
    used: dict[str, int] = field(default_factory=dict)          # train number -> coaches
    kept: dict[str, int] = field(default_factory=dict)          # "LHB sleeper" -> coaches left
    other_makers: list[str] = field(default_factory=list)       # who does have this train


class TBoardReplacer:
    def __init__(self, file_service: FileService, logger: LoggerService) -> None:
        self._fs = file_service
        self._log = logger

    @staticmethod
    def has_generic_coach(entries: list[StockEntry]) -> bool:
        return any(generic_coach(e) for e in entries)

    def catalog(self, entries: list[StockEntry]) -> TBoardCatalog:
        """Scans TRAINSET afresh for the builds of coach used in `entries`."""
        families = {sig.key[0] for e in entries if (sig := generic_coach(e))}
        self._fs.invalidate_cache()           # include stock installed just now
        return TBoardCatalog.from_stock(self._fs.list_all_wagons(), families)

    def find(self, entries: list[StockEntry], number: str, maker: str,
             catalog: TBoardCatalog) -> TBoardResult:
        """Choose train-board coaches for the generic ones in `entries`."""
        number = number.strip()
        if not re.fullmatch(r"[0-9]{5}", number):
            raise ValueError("Enter a 5-digit train number, e.g. 17015")
        numbers = [number, pair_number(number)]
        label = next((m.label for m in catalog.makers if m.key == maker), maker)
        result = TBoardResult(numbers, label)
        locator = ShapeLocator(self._fs)
        usable: dict[Stock, bool] = {}
        turns: dict[tuple, int] = {}

        def has_shape(stock: Stock) -> bool:
            if stock not in usable:
                try:
                    usable[stock] = locator.find_shape("Wagon", *stock) is not None
                except Exception as e:        # unreadable stock file
                    self._log.warning(f"TBoard: skipped {stock[0]} ({stock[1]}): {e}")
                    usable[stock] = False
            return usable[stock]

        for row, entry in enumerate(entries):
            sig = generic_coach(entry)
            if sig is None:
                continue
            family, kind, styles, livery = sig.key
            variants = _tokens(entry.name) & _VARIANTS
            for candidate in numbers:
                items = [(stock, s) for stock, s in catalog.boards.get(
                    (candidate, maker, family, kind), []) if has_shape(stock)]
                if not items:
                    continue

                def closeness(item: tuple[Stock, Signature]) -> tuple:
                    # The coach's own livery, else a plain one; then its look (dirty ...).
                    (name, _folder), other = item
                    return (other.key[2] != styles, bool(other.key[2]), other.key[3] != livery,
                            len(variants ^ (_tokens(name) & _VARIANTS)))

                best = min(map(closeness, items))
                # Several equally good designs are used in turn.
                pool = sorted((stock for stock, s in items if closeness((stock, s)) == best),
                              key=lambda s: s[0].casefold())
                turn = (candidate, family, kind)
                index = turns.get(turn, 0)
                turns[turn] = index + 1
                result.swaps[row] = pool[index % len(pool)]
                result.used[candidate] = result.used.get(candidate, 0) + 1
                break
            else:
                name = f"{family} {TYPE_NAMES.get(kind, kind)}"
                result.kept[name] = result.kept.get(name, 0) + 1

        if not result.swaps:
            result.other_makers = [m for m in catalog.makers_with(numbers) if m != label]
        self._log.info(f"TBoard: train {number} ({label}): {len(result.swaps)} coach(es) matched, "
                       f"{sum(result.kept.values())} kept generic")
        return result
