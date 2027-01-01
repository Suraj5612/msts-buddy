"""Swaps a consist's generic coaches for ones carrying a train's own boards.

Given a train number and a maker (VG, BGPro ...), each generic LHB / ICF coach
is matched to a train-board coach (VG_LHB_AC_3_TIER_17016) of the same build
(LHB / ICF), coach type and maker. Boards may have been made under either
number of a pair (17015 / 17016), so the number entered is tried first, then
its return train, found the way the auto builder finds it (etrain.info). A coach without a matching train board is kept as it is, and
so is a coach that already carries a train number.

`find` works on the consist editor's open consist and writes nothing: the
editor puts the coaches in, then the user saves.

For a whole activity (the Check Activity page) `scan` reads its consists,
`plan` chooses the coaches in either direction (train boards -> generic, or
generic -> train boards) and `apply` writes them after one backup. Units whose
file is missing are fixed in the same plan: coaches by the same rules, anything
else (engine, other wagon) the way Auto Fix does it.
"""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field, replace
from pathlib import Path

from core.auto_fixer import AutoFixer
from core.passenger_builder import TYPE_NAMES, _livery_group
from core.stock_matcher import (
    _TRAIN_NUMBER, _VARIANTS, MIN_LHB_TYPES, Signature, Stock, _maker_word, _tokens, lhb_maker,
    signature,
)
from models.consist import StockEntry
from services.backup_service import BackupService
from services.etrain_service import ETrainService, TrainLookupError
from services.file_service import FileService
from services.logger_service import LoggerService
from services.shape_service import ShapeLocator


FAMILIES = ("LHB", "ICF")
# Brake / power cars: a maker that builds only one of the two uses it for both.
_END_CAR_SWAP = {"SLR": "EOG", "EOG": "SLR"}


def coach_signature(entry: StockEntry) -> Signature | None:
    """What an LHB / ICF coach is, with or without train boards."""
    if entry.kind != "Wagon":
        return None
    sig = signature("wagon", entry.name, entry.folder)
    return sig if sig and sig.category == "coach" else None


def has_boards(entry: StockEntry) -> bool:
    return bool(_TRAIN_NUMBER.search(entry.name))


def parse_train_numbers(text: str) -> list[str]:
    """The train numbers typed in ("17015", or "17015/10716")."""
    return list(dict.fromkeys(re.findall(r"(?<!\d)\d{5}(?!\d)", text)))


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
    # (maker key, LHB / ICF, coach type) -> coaches without a train number
    generic: dict[tuple[str, str, str], list[tuple[Stock, Signature]]] = field(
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
            if not numbers and "NUMBER" not in _tokens(name):
                catalog.generic.setdefault((maker, sig.key[0], sig.key[1]), []).append(
                    ((name, folder), sig))
            counts[maker] = counts.get(maker, 0) + bool(numbers)
            for number in numbers:
                catalog.boards.setdefault((number, maker, sig.key[0], sig.key[1]), []).append(
                    ((name, folder), sig))
        catalog.makers = sorted(
            (TBoardMaker(key, labels[key], count) for key, count in counts.items()
             if count or len(types[key]) >= MIN_LHB_TYPES),
            key=lambda m: (-m.boards, m.label.casefold()))
        return catalog

    def productions(self, family: str, boards_wanted: bool) -> list["Production"]:
        """Whose coaches of one build (LHB / ICF) are installed. With
        `boards_wanted`, makers with more train boards come first; otherwise
        only makers with plain coaches are offered, most coaches first."""
        found = []
        for maker in self.makers:
            types = [k for m, f, k in self.generic if m == maker.key and f == family]
            generic = sum(len(self.generic[maker.key, family, k]) for k in types)
            boards = sum(len(items) for (_n, m, f, _k), items in self.boards.items()
                         if m == maker.key and f == family)
            if generic or (boards and boards_wanted):
                found.append((len(types) >= MIN_LHB_TYPES,
                              Production(maker.key, maker.label, boards, generic)))
        found.sort(key=lambda item: (
            -item[1].boards if boards_wanted else 0, not item[0], -item[1].generic,
            item[1].label.casefold()))
        return [production for _full, production in found]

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
    note: str = ""                                              # why there is no return train


@dataclass
class Production:
    """One maker's coaches of one build, for the "which coaches?" choice."""
    key: str
    label: str
    boards: int            # train-board coach files (one per number painted)
    generic: int           # coaches without a train number


@dataclass
class TBoardConsist:
    """A passenger consist used by the activity."""
    path: Path
    entries: list[StockEntry]
    used_by: list[str]
    numbers: str = ""      # detected train number(s), e.g. "17015" or "17015/10716"
    missing: set[int] = field(default_factory=set)     # rows whose file is not installed

    @property
    def name(self) -> str:
        return self.path.stem

    @property
    def coaches(self) -> int:
        return sum(1 for e in self.entries if coach_signature(e))

    @property
    def boarded(self) -> int:
        return sum(1 for e in self.entries if has_boards(e) and coach_signature(e))

    @property
    def families(self) -> set[str]:
        return {sig.key[0] for e in self.entries if (sig := coach_signature(e))}


@dataclass
class TBoardScan:
    consists: list[TBoardConsist]
    catalog: TBoardCatalog
    skipped: list[str] = field(default_factory=list)      # consists that could not be read


@dataclass
class ConsistPlan:
    consist: TBoardConsist
    swaps: dict[int, Stock] = field(default_factory=dict)       # row -> new coach
    boards: int = 0                                             # swaps to train boards
    generic: int = 0                                            # swaps to plain coaches
    fixed: list[str] = field(default_factory=list)              # "missing -> replacement"
    left: list[str] = field(default_factory=list)               # coaches nothing was found for
    numbers: list[str] = field(default_factory=list)            # trains whose boards were searched
    note: str = ""                                              # why there is no return train

    @property
    def entries(self) -> list[StockEntry]:
        """The consist with the new coaches: same order, UiD and direction."""
        return [replace(e, name=self.swaps[row][0], folder=self.swaps[row][1])
                if row in self.swaps else e
                for row, e in enumerate(self.consist.entries)]


class TBoardReplacer:
    def __init__(self, file_service: FileService, logger: LoggerService,
                 backup_service: BackupService | None = None,
                 etrain: ETrainService | None = None,
                 auto_fixer: AutoFixer | None = None) -> None:
        self._fs = file_service
        self._log = logger
        self._backup = backup_service
        self._etrain = etrain
        self._auto_fixer = auto_fixer
        self._usable: dict[Stock, bool] = {}

    def twin_numbers(self, number: str) -> tuple[list[str], str]:
        """(numbers to search, note). The same check as the auto builder: the
        train is looked up online and its return train is used only if it runs
        the same route the other way. The note says why there is none."""
        try:
            train = self._etrain.train(number)
        except TrainLookupError as e:
            return [number], str(e)
        other = self._etrain.return_train(train)
        if other is None:
            return [number], f"No return train could be confirmed for {number}"
        return [number, other.number], ""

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
        numbers, note = self.twin_numbers(number)
        label = next((m.label for m in catalog.makers if m.key == maker), maker)
        result = TBoardResult(numbers, label, note=note)
        turns: dict[tuple, int] = {}
        self._usable.clear()

        for row, entry in enumerate(entries):
            sig = generic_coach(entry)
            if sig is None:
                continue
            family, kind = sig.key[:2]
            for candidate in numbers:
                stock = self._pick(catalog.boards.get((candidate, maker, family, kind), []),
                                   entry, sig, turns, (candidate, family, kind))
                if stock is None:
                    continue
                result.swaps[row] = stock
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

    # ── A whole activity ─────────────────────────────────────────────────

    def scan(self, consists: list[tuple[Path, list[str]]], progress=None) -> TBoardScan:
        """Read the activity's consists (path, who uses it) and TRAINSET.
        Only consists with LHB / ICF coaches are returned."""
        if progress:
            progress(5, "Reading your trainset…")
        self._fs.invalidate_cache()           # include stock installed just now
        catalog = TBoardCatalog.from_stock(self._fs.list_all_wagons(), set(FAMILIES))
        result = TBoardScan([], catalog)
        for index, (path, used_by) in enumerate(consists):
            if progress:
                progress(20 + int(75 * index / len(consists)), f"Reading {path.name}")
            loaded = self._fs.parse_consist_ordered(path)
            if loaded.parse_error:
                result.skipped.append(f"{path.name}: {loaded.parse_error}")
                continue
            consist = TBoardConsist(path, loaded.entries, used_by)
            if consist.coaches:
                consist.missing = {
                    row for row, e in enumerate(consist.entries)
                    if not (self._fs.engine_exists if e.kind == "Engine"
                            else self._fs.wagon_exists)(e.name, e.folder)}
                consist.numbers = self._detect_numbers(consist, loaded.name)
                result.consists.append(consist)
        return result

    @staticmethod
    def _detect_numbers(consist: TBoardConsist, display_name: str) -> str:
        """The train number from the consist's names or the services using it,
        else the one most of its coaches already carry."""
        text = " ".join([consist.name, display_name, *consist.used_by])
        found = list(dict.fromkeys(re.findall(r"(?<!\d)\d{5}(?!\d)", text)))
        if not found:
            carried = Counter(n for e in consist.entries if coach_signature(e)
                              for n in re.findall(r"(?<!\d)\d{5}(?!\d)", e.name))
            found = [n for n, _count in carried.most_common(1)]
        return "/".join(found[:4])

    def plan(self, consists: list[tuple[TBoardConsist, str]], catalog: TBoardCatalog,
             makers: dict[str, str], to_boards: bool, progress=None,
             freight_maker: str = "", near_matches: bool = False) -> list[ConsistPlan]:
        """Choose new coaches. `consists`: (consist, train number text);
        `makers`: LHB / ICF -> the chosen maker key. `freight_maker` and
        `near_matches` are Auto Fix's choices, for missing freight wagons.
        Nothing is written."""
        self._usable.clear()
        plans = []
        twins: dict[str, tuple[list[str], str]] = {}
        for index, (consist, text) in enumerate(consists):
            if progress:
                progress(int(100 * index / len(consists)), f"Matching {consist.name}")
            numbers = parse_train_numbers(text) if to_boards else []
            if to_boards and not numbers and not consist.missing:
                raise ValueError(f"Enter a 5-digit train number for {consist.name}")
            note = ""
            if len(numbers) == 1:              # several typed in are taken as written
                if numbers[0] not in twins:
                    twins[numbers[0]] = self.twin_numbers(numbers[0])
                numbers, note = twins[numbers[0]]
            plan = ConsistPlan(consist, numbers=numbers, note=note)
            turns: dict[tuple, int] = {}
            for row, entry in enumerate(consist.entries):
                sig = coach_signature(entry)
                if sig is None or not makers.get(sig.key[0]):
                    continue
                missing = row in consist.missing
                # Installed coaches change only as the chosen direction says;
                # with no train number there is nothing to put boards on.
                if not missing and not (numbers if to_boards else has_boards(entry)):
                    continue
                self._plan_coach(plan, row, entry, sig, numbers, makers[sig.key[0]],
                                 catalog, turns, missing)
            plans.append(plan)
        self._fix_missing(plans, makers.get("LHB", ""), freight_maker, near_matches)
        return plans

    def _fix_missing(self, plans: list[ConsistPlan], lhb_maker_key: str, freight_maker: str,
                     near_matches: bool) -> None:
        """Give every missing unit the coach rules could not replace an Auto Fix
        substitute, and record what each missing unit became."""
        def key(entry: StockEntry) -> tuple[str, str, str]:
            return entry.kind.lower(), entry.name.casefold(), entry.folder.casefold()

        todo = [(e.kind.lower(), e.name, e.folder) for p in plans
                for row, e in enumerate(p.consist.entries)
                if row in p.consist.missing and row not in p.swaps]
        found: dict[tuple[str, str, str], Stock] = {}
        if todo and self._auto_fixer:
            result = self._auto_fixer.suggest(todo, None, lhb_maker_key, freight_maker,
                                              near_matches)
            found = {(i.kind, i.name.casefold(), i.folder.casefold()): (i.new_name, i.new_folder)
                     for i in result.replaced}
        for plan in plans:
            for row in sorted(plan.consist.missing):
                entry = plan.consist.entries[row]
                if row not in plan.swaps and key(entry) in found:
                    plan.swaps[row] = found[key(entry)]
                if row in plan.swaps:
                    plan.fixed.append(f"{entry.name} → {plan.swaps[row][0]}")
                else:
                    plan.left.append(entry.name)

    def _plan_coach(self, plan: ConsistPlan, row: int, entry: StockEntry, sig: Signature,
                    numbers: list[str], maker: str, catalog: TBoardCatalog,
                    turns: dict[tuple, int], missing: bool) -> None:
        family, kind = sig.key[:2]
        kinds = [kind] + ([_END_CAR_SWAP[kind]] if kind in _END_CAR_SWAP else [])
        own_maker = lhb_maker(entry.name, entry.folder)
        right_train = bool(set(numbers) & set(re.findall(r"\d{5,6}", entry.name)))
        if right_train and own_maker == maker and not missing:
            return                                    # already what was asked for

        for number in numbers:
            stock = self._pick(catalog.boards.get((number, maker, family, kind), []),
                               entry, sig, turns, ("board", number, family, kind))
            if stock:
                plan.swaps[row] = stock
                plan.boards += 1
                return
        if right_train and not missing:
            return                  # keep this train's boards over a plain coach
        if numbers and not has_boards(entry) and own_maker == maker and not missing:
            return                  # already a plain coach of the chosen maker

        # A missing coach, or one carrying (another) train's boards, must go, so
        # any maker's plain coach will do when the chosen one has none.
        others = ([m.key for m in catalog.makers if m.key != maker]
                  if missing or has_boards(entry) else [])
        for source in [maker, *others]:
            for option in kinds:
                items = catalog.generic.get((source, family, option), [])
                # BGPro paints per railway zone: keep the rake to one zone.
                zones = Counter(_livery_group(s[0]) for (m, f, _k), group in catalog.generic.items()
                                if m == source and f == family for s, _sig in group)
                if items:
                    zone = max((_livery_group(s[0]) for s, _sig in items),
                               key=lambda z: (zones[z], z))
                    items = [i for i in items if _livery_group(i[0][0]) == zone]
                stock = self._pick(items, entry, sig, turns, ("generic", source, family, option))
                if stock:
                    plan.swaps[row] = stock
                    plan.generic += 1
                    return
        if not missing:
            plan.left.append(entry.name)

    def _pick(self, items: list[tuple[Stock, Signature]], entry: StockEntry, sig: Signature,
              turns: dict[tuple, int], turn: tuple) -> Stock | None:
        """The closest looking coach with a 3D shape; several equally good
        designs are used in turn, so a rake is mixed."""
        _family, _kind, styles, livery = sig.key
        variants = _tokens(entry.name) & _VARIANTS

        def closeness(item: tuple[Stock, Signature]) -> tuple:
            # The coach's own livery, else a plain one; then its look (dirty ...).
            (name, _folder), other = item
            return (other.key[2] != styles, bool(other.key[2]), other.key[3] != livery,
                    len(variants ^ (_tokens(name) & _VARIANTS)))

        usable = [item for item in items if self._has_shape(item[0])]
        if not usable:
            return None
        best = min(map(closeness, usable))
        pool = sorted((item[0] for item in usable if closeness(item) == best),
                      key=lambda s: (s[0].casefold(), s[1].casefold()))
        index = turns.get(turn, 0)
        turns[turn] = index + 1
        return pool[index % len(pool)]

    def _has_shape(self, stock: Stock) -> bool:
        if stock not in self._usable:
            try:
                self._usable[stock] = (
                    ShapeLocator(self._fs).find_shape("Wagon", *stock) is not None)
            except Exception as e:            # unreadable stock file
                self._log.warning(f"TBoard: skipped {stock[0]} ({stock[1]}): {e}")
                self._usable[stock] = False
        return self._usable[stock]

    def apply(self, plans: list[ConsistPlan], progress=None) -> tuple[list[str], list[str]]:
        """Write the planned consists, all backed up together first.
        Returns (updated file names, errors)."""
        changed = [p for p in plans if p.swaps]
        if not changed:
            return [], []
        self._backup.backup_files([p.consist.path for p in changed], "TBoard")
        updated, errors = [], []
        for index, plan in enumerate(changed):
            if progress:
                progress(int(100 * index / len(changed)), f"Saving {plan.consist.name}")
            try:
                self._fs.write_consist_stock(plan.consist.path, plan.entries)
                updated.append(plan.consist.path.name)
            except (OSError, ValueError) as e:
                errors.append(f"{plan.consist.path.name}: {e}")
                self._log.error(f"TBoard: could not write {plan.consist.path.name}: {e}")
        self._fs.invalidate_cache()
        self._log.info(f"TBoard: updated {len(updated)} consist(s)")
        return updated, errors
