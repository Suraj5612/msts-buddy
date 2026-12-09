"""Builds a passenger consist for a real train from its coach composition.

The composition (engine end first, from services.etrain_service) is turned
into coach types (SL, 3A, GS, EOG ...). Each coach is then filled, in order:

1. a train-board coach painted for this train (VG_LHB_AC_3_TIER_17016): the
   number entered first, then its return train (17015 <-> 17016), because a
   train board may have been made for either number of the pair;
2. a generic LHB coach of the same type from the maker the user picked;
3. if that maker has no coach of that type, a stand-in type
   (_STAND_INS: BGPro has no 3AC economy, so 3A; no chair car, so GS ...),
   again train board first.

Only LHB coaches are used. Generic coaches avoid special liveries (Duronto,
Humsafar ...) and appearance variants (dirty, bezel-less ...); where a maker
has several plain designs of one type they are used in turn so the rake is
not identical coach after coach. BGPro paints its LHB coaches per railway
zone (CR_EXPRESS_3A_1, SCR_EXPRESS_3A_1 ...): the train's own zone is used
when installed.

The loco can be narrowed by traction (electric / diesel), loco type (WAP7,
WAG9 ...) and shed (KYN, BZA ..., read from the loco's file name). Any
single-unit loco may be chosen; a Random loco type is a passenger class
(WAP, WDP ...) when one is installed.
"""
from __future__ import annotations

import random
import re
from dataclasses import dataclass, field

from core.freight_builder import TRACTION_ANY, traction_of
from core.stock_matcher import (
    _LOCO_CLASS, _TRAIN_NUMBER, _VARIANTS, Stock, _tokens, lhb_maker, lhb_makers, signature,
)
from models.consist import StockEntry
from models.train_info import RakeCoach, TrainInfo

RANDOM = ""
LOCO = "LOCO"

# Coach type -> what to use, in order, when the chosen maker has none.
_STAND_INS = {
    "3E": ["3A"],                 # 3AC economy
    "2S": ["GS"],                 # second sitting chair car
    "CC": ["3A"],                 # AC chair car
    "EC": ["CC", "1A", "3A"],     # executive chair car
    "SLR": ["EOG"],               # brake / luggage van
    "EOG": ["SLR"],               # power car
    "HA": ["1A", "2A"],           # first AC cum 2AC
    "1A": ["HA", "2A"],
    "HCPV": ["SLR", "EOG"],       # parcel van
}

TYPE_NAMES = {
    "1A": "First AC", "HA": "First AC cum 2AC", "2A": "AC 2 tier", "3A": "AC 3 tier",
    "3E": "AC 3 tier economy", "SL": "sleeper", "GS": "general", "2S": "chair car",
    "CC": "AC chair car", "EC": "executive chair car", "EOG": "power car (EOG)",
    "SLR": "brake van (SLR)", "PC": "pantry car", "HCPV": "parcel van",
}

# What the site's coach description says, checked in this order.
_BY_TITLE = [
    (LOCO, r"\bengine\b|\bloco"),
    ("EOG", r"generator|power car"),
    ("SLR", r"brake"),
    ("PC", r"pantry|dining"),
    ("HCPV", r"parcel|luggage"),
    ("3E", r"economy"),
    ("HA", r"first.*2 tier|2 tier.*first"),
    ("3A", r"ac 3 tier|3 ?ac\b|third ac"),
    ("2A", r"ac 2 tier|2 ?ac\b|second ac"),
    ("EC", r"executive"),
    ("1A", r"first"),
    ("CC", r"ac chair|chair car.*\bac\b"),
    ("2S", r"chair car|second sitting|2s\b"),
    ("SL", r"sleeper"),
    ("GS", r"general|unreserved|second class"),
]
# Otherwise the coach code (B1, S3, GN ...).
_BY_CODE = [
    (LOCO, r"ENG|LOCO|L"),
    ("EOG", r"PWR|EOG|PC?EOG"),
    ("SLR", r"GRD|SLRD?|LSLRD?|BRK"),
    ("GS", r"GN|GS|GEN|UR|D?L?GS"),
    ("HA", r"HA\d*"),
    ("1A", r"H\d+"),
    ("2A", r"A\d+"),
    ("3A", r"B\d+|G\d+"),
    ("3E", r"M\d+"),
    ("SL", r"S\d+"),
    ("EC", r"E\d+|EC\d*|EV\d*"),
    ("CC", r"C\d+|CC\d*|J\d+"),
    ("2S", r"D\d+"),
    ("PC", r"PC|PANTRY"),
    ("HCPV", r"VP|LPR|PRC|VPU|VPH"),
]


def coach_type(coach: RakeCoach) -> str | None:
    """LOCO, a coach type (SL, 3A ...), or None if it cannot be told."""
    title = coach.title.lower()
    for kind, pattern in _BY_TITLE:
        if re.search(pattern, title):
            return kind
    for kind, pattern in _BY_CODE:
        if re.fullmatch(pattern, coach.code):
            return kind
    return None


# ── Locomotives ──────────────────────────────────────────────────────────────

_PASSENGER_LOCO = re.compile(r"^(WAP|WDP|WDM|WCAM|WAM|YDM|YAM)")
_NOT_A_SHED = {
    "KRG", "BRW", "BKS", "BGPRO", "VG", "AI", "MU", "HOG", "DEAD", "LOCO", "IR", "NEW", "OLD",
    "HR", "PP", "AB", "HH", "HS", "EMD", "ALCO", "GE", "CLW", "DLW", "BLW", "TRG", "VS", "WW",
}
# Sheds some names spell out in full.
_SHED_NAMES = {
    "ERODE": "ED", "GONDA": "GD", "VATVA": "VTA", "JHANSI": "JHS", "KALYAN": "KYN",
    "GOOTY": "GY", "ITARSI": "ET", "HOWRAH": "HWH", "GHAZIABAD": "GZB", "LUDHIANA": "LDH",
    "SANTRAGACHI": "SRC", "ROYAPURAM": "RPM", "TUGHLAKABAD": "TKD", "ARAKKONAM": "AJJ",
    "LALLAGUDA": "LGD", "VIJAYAWADA": "BZA", "BHILAI": "BIA", "HUBLI": "UBL", "SILIGURI": "SGUJ",
    "IZZATNAGAR": "IZN", "KAZIPET": "KZJ", "BHUSAVAL": "BSL", "ASANSOL": "ASN",
    "KHARAGPUR": "KGP", "VADODARA": "BRC", "BARODA": "BRC", "KANPUR": "CNB", "LUCKNOW": "LKO",
    "RATLAM": "RTM", "VISAKHAPATNAM": "VSKP", "AJNI": "AJNI", "TATANAGAR": "TATA",
}
# A shed code right before the loco number: KYN_30579, KRG_WAP7-BZA-39369.
_SHED_BEFORE_NUMBER = re.compile(r"(?:^|[_\-\s])([A-Z]{2,4})(?=[_\-\s]?\d{5}(?!\d))")


def _shed_code(name: str) -> str:
    upper = name.upper()
    for match in _SHED_BEFORE_NUMBER.finditer(upper):
        code = match.group(1)
        if code not in _NOT_A_SHED and not _LOCO_CLASS.match(f"{code}1"):
            return code
    for word in re.split(r"[^A-Z]+", upper):
        if word in _SHED_NAMES:
            return _SHED_NAMES[word]
    return ""


@dataclass(frozen=True)
class PassengerLoco:
    stock: Stock
    loco_class: str
    shed: str                        # "" if the name does not say

    @property
    def key(self) -> str:
        return f"{self.stock[0]}\t{self.stock[1]}"


def _usable_loco(name: str) -> bool:
    words = _tokens(name)
    return not (words & {"DEAD", "BANKER", "AI"} or re.search(r"\dAI(?![A-Z])", name.upper()))


# ── Coaches ──────────────────────────────────────────────────────────────────

def _livery_group(name: str) -> str:
    """BGPro's zone livery (CR_EXPRESS_3A_1 -> "CR"); "" for other makers."""
    upper = name.upper()
    return upper.split("_EXPRESS")[0] if "_EXPRESS" in upper else ""


def _variant_words(name: str) -> int:
    return len(_tokens(name) & _VARIANTS)


@dataclass
class PassengerCatalog:
    """Installed stock usable for passenger trains."""
    locos: list[PassengerLoco] = field(default_factory=list)
    makers: list = field(default_factory=list)                  # LhbMaker, most coaches first
    # maker key -> coach type -> plain generic LHB coaches
    coaches: dict[str, dict[str, list[Stock]]] = field(default_factory=dict)
    # train number -> coach type -> LHB train-board coaches, best first
    boards: dict[str, dict[str, list[Stock]]] = field(default_factory=dict)

    @classmethod
    def from_stock(cls, engines: list[Stock], wagons: list[Stock]) -> "PassengerCatalog":
        catalog = cls(makers=lhb_makers(wagons))
        for name, folder in engines:
            sig = signature("engine", name, folder)
            # Twin-section locos (WAG12B) are left out: a passenger rake has one loco.
            if (sig is None or sig.category != "engine" or sig.key[1]
                    or not _usable_loco(name)):
                continue
            catalog.locos.append(PassengerLoco((name, folder), sig.key[0], _shed_code(name)))
        catalog.locos.sort(key=lambda l: (l.shed or "~", l.loco_class, l.stock[0].casefold()))

        boards: dict[str, dict[str, list[tuple]]] = {}
        for name, folder in wagons:
            sig = signature("wagon", name, folder)
            if sig is None or sig.category != "coach" or sig.key[0] != "LHB":
                continue
            _family, kind, styles, _livery = sig.key
            numbers = _TRAIN_NUMBER.findall(name)
            if numbers:
                for number in numbers:
                    if len(number) == 5:
                        boards.setdefault(number, {}).setdefault(kind, []).append(
                            (bool(styles), _variant_words(name), name.casefold(), (name, folder)))
            elif not styles and "NUMBER" not in _tokens(name) and _variant_words(name) == 0:
                maker = lhb_maker(name, folder)
                catalog.coaches.setdefault(maker, {}).setdefault(kind, []).append((name, folder))

        for number, kinds in boards.items():
            catalog.boards[number] = {kind: [item[-1] for item in sorted(items)]
                                      for kind, items in kinds.items()}
        for kinds in catalog.coaches.values():
            for items in kinds.values():
                items.sort(key=lambda s: s[0].casefold())
        return catalog

    def loco_classes(self, traction: str = TRACTION_ANY) -> list[tuple[str, int]]:
        """(loco type, number installed) of a traction, passenger types first,
        then most installed."""
        counts: dict[str, int] = {}
        for loco in self.locos:
            if traction == TRACTION_ANY or traction_of(loco.loco_class) == traction:
                counts[loco.loco_class] = counts.get(loco.loco_class, 0) + 1
        return sorted(counts.items(), key=lambda item: (
            not _PASSENGER_LOCO.match(item[0]), -item[1], item[0]))

    def sheds(self, traction: str = TRACTION_ANY, loco_class: str = RANDOM) -> list[tuple[str, int]]:
        """(shed, number of locos) among the matching locos, most locos first."""
        counts: dict[str, int] = {}
        for loco in self.locos_of(traction, loco_class):
            if loco.shed:
                counts[loco.shed] = counts.get(loco.shed, 0) + 1
        return sorted(counts.items(), key=lambda item: (-item[1], item[0]))

    def locos_of(self, traction: str = TRACTION_ANY, loco_class: str = RANDOM,
                 shed: str = RANDOM) -> list[PassengerLoco]:
        """Matching locos. With a Random loco type, passenger classes only when
        any of them match."""
        found = [l for l in self.locos
                 if (traction == TRACTION_ANY or traction_of(l.loco_class) == traction)
                 and (loco_class == RANDOM or l.loco_class == loco_class)
                 and (shed == RANDOM or l.shed == shed)]
        if loco_class == RANDOM:
            found = [l for l in found if _PASSENGER_LOCO.match(l.loco_class)] or found
        return found


# ── Building ─────────────────────────────────────────────────────────────────

@dataclass
class PassengerSpec:
    train_number: str
    traction: str = TRACTION_ANY    # TRACTION_ANY / ELECTRIC / DIESEL
    loco_class: str = RANDOM        # e.g. "WAP7", or RANDOM (a passenger type)
    shed: str = RANDOM              # a shed code, or RANDOM (any shed)
    loco: str = RANDOM              # a PassengerLoco.key, or RANDOM
    maker: str = ""                 # LHB maker key (e.g. "vg", "bgpro")


@dataclass
class BuiltPassenger:
    train: TrainInfo
    entries: list[StockEntry]
    loco: PassengerLoco
    boards: dict[str, int] = field(default_factory=dict)   # train number -> coaches used
    generic: int = 0
    stand_ins: list[str] = field(default_factory=list)      # "3AC economy -> AC 3 tier"
    skipped: list[str] = field(default_factory=list)        # coach codes left out

    @property
    def coaches(self) -> int:
        return len(self.entries) - 1

    @property
    def summary(self) -> str:
        parts = [f"{self.coaches} coaches behind {self.loco.stock[0]}"]
        for number, count in self.boards.items():
            parts.append(f"{count} with {number} train boards")
        if self.generic:
            parts.append(f"{self.generic} generic")
        text = ", ".join(parts)
        if self.stand_ins:
            text += ". Stand-ins: " + ", ".join(self.stand_ins)
        if self.skipped:
            text += ". Left out (none installed): " + ", ".join(self.skipped)
        return text


class BuildError(Exception):
    pass


class PassengerBuilder:
    def __init__(self, catalog: PassengerCatalog, rng: random.Random | None = None) -> None:
        self._catalog = catalog
        self._rng = rng or random.Random()

    def build(self, spec: PassengerSpec, train: TrainInfo,
              return_train: TrainInfo | None = None) -> BuiltPassenger:
        catalog = self._catalog
        if not train.rake:
            raise BuildError(f"etrain.info has no coach position for train {train.number}")

        locos = catalog.locos_of(spec.traction, spec.loco_class, spec.shed)
        if not locos:
            what = " ".join(filter(None, [
                spec.traction if spec.traction != TRACTION_ANY else "",
                spec.loco_class, f"of {spec.shed} shed" if spec.shed else ""]))
            raise BuildError(f"No {what or 'passenger'} locomotive is installed".replace("  ", " "))
        loco = next((l for l in locos if l.key == spec.loco), None) or self._rng.choice(locos)

        maker = spec.maker or (catalog.makers[0].key if catalog.makers else "")
        generic = catalog.coaches.get(maker, {})
        # The train's own zone livery (BGPro), else the livery with most types.
        groups: dict[str, set[str]] = {}
        for kind, items in generic.items():
            for name, _folder in items:
                groups.setdefault(_livery_group(name), set()).add(kind)
        zone = train.zone.upper()
        livery = zone if zone in groups else max(
            groups, key=lambda g: (len(groups[g]), g == ""), default="")

        numbers = [train.number] + ([return_train.number] if return_train else [])
        boards = [(n, catalog.boards.get(n, {})) for n in numbers]
        turns: dict[tuple, int] = {}

        def take(source: tuple, items: list[Stock]) -> Stock:
            index = turns.get(source, 0)
            turns[source] = index + 1
            return items[index % len(items)]

        def board_coach(kind: str) -> tuple[str, Stock] | None:
            for number, kinds in boards:
                items = kinds.get(kind)
                if items:
                    # Plain designs (no special livery or variant) in turn.
                    plain = [s for s in items if _variant_words(s[0]) == 0
                             and not signature("wagon", *s).key[2]] or items
                    return number, take(("board", number, kind), plain)
            return None

        def generic_coach(kind: str) -> Stock | None:
            items = generic.get(kind)
            if not items:
                return None
            own = [s for s in items if _livery_group(s[0]) == livery] or items
            return take(("generic", kind), own)

        result = BuiltPassenger(train, [StockEntry("Engine", *loco.stock)], loco)
        noted: set[tuple[str, str]] = set()
        for coach in train.rake:
            kind = coach_type(coach)
            if kind == LOCO:
                continue
            if kind is None:
                result.skipped.append(coach.code)
                continue
            picked = None
            for option in [kind, *_STAND_INS.get(kind, [])]:
                board = board_coach(option)
                if board:
                    number, stock = board
                    result.boards[number] = result.boards.get(number, 0) + 1
                    picked = (option, stock)
                    break
                stock = generic_coach(option)
                if stock:
                    result.generic += 1
                    picked = (option, stock)
                    break
            if picked is None:
                result.skipped.append(coach.code)
                continue
            option, stock = picked
            if option != kind and (kind, option) not in noted:
                noted.add((kind, option))
                result.stand_ins.append(f"{TYPE_NAMES[kind]} → {TYPE_NAMES[option]}")
            # The brake van / power car right behind the loco faces it.
            behind_loco = len(result.entries) == 1
            result.entries.append(StockEntry("Wagon", *stock,
                                             flip=behind_loco and option in ("SLR", "EOG")))

        if len(result.entries) == 1:
            raise BuildError(f"None of the coaches of train {train.number} could be matched "
                             "to installed LHB coaches")
        return result
