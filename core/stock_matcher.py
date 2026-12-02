"""Finds a suitable installed substitute for a missing engine or wagon.

Matching works on what the names say the stock *is* (loco class, coach type,
wagon type), taken from the stock's file name and folder name. It is
deliberately strict: when the kind of stock cannot be told for certain, or
nothing installed is the same kind, no substitute is offered and the item is
left for the user to fix by hand.

All substitutes found are returned, best first, so the caller can move on to
the next one if a file turns out to be unusable:
1. A file with exactly the same name in another folder.
2. A coach that differs only by a train number (VG_LHB_SLR2_12615 is
   VG_LHB_SLR2 with a train board).
3. The same kind of stock:
   - engines of the same loco class (WAP7 for WAP7), front/rear units kept;
   - coaches of the same build (LHB / ICF), type and special livery, using
     only coaches that carry no train number;
   - freight wagons of the same type, load state and cargo;
   - another brake van or AI horn;
   - for a shipping-line container (CON_MAERSK_A) a 40 ft BLCA / BLCB wagon,
     of the same line if installed, otherwise of another line.
4. For a BOXN-HS wagon with none installed, a plain BOXN with the same cargo.
"""
from __future__ import annotations
import re
import zlib
from dataclasses import dataclass, replace
from difflib import SequenceMatcher
from typing import NamedTuple

Stock = tuple[str, str]          # (file name without extension, folder)

# Container wagons named only after the shipping line, e.g. CON_MAERSK_A.
_LINE_CONTAINER = re.compile(r"^CON_([A-Z0-9]+)_([AB])$", re.IGNORECASE)

# A train number painted on a particular rake, e.g. VG_LHB_SLR2_12615.
_TRAIN_NUMBER = re.compile(r"(?<!\d)\d{5,6}(?!\d)")


@dataclass(frozen=True)
class Signature:
    """What a piece of stock is. Stock with equal `key`s is interchangeable."""
    category: str           # engine / coach / freight / container / caboose / horn
    key: tuple
    description: str


# Words naming what a freight wagon carries. A substitute must carry the same.
_CARGO = {
    "COAL", "COIL", "FOLDED", "SINTEX", "STACK", "TANK", "TARP", "MILK", "STEEL",
    "ORE", "IRON", "SAND", "STONE", "BALLAST", "RAIL", "PIPE", "TIMBER", "WOOD",
    "LOG", "SLAB", "PLATE", "SHEET", "BILLET", "BEAM", "GIRDER", "SPOOL", "WHEEL",
    "SCRAP", "FLYASH", "SALT", "SUGAR", "OIL", "PETROL", "DIESEL", "LPG", "ACID",
    "WATER", "CHEMICAL", "TRACTOR", "CAR", "TRUCK", "JEEP", "BUS", "BIKE", "JCB",
    "TRANSFORMER", "MACHINE", "ARMY", "MILITARY", "20FT", "40FT",
}
# Cargo words that may be glued to a number, e.g. COIL2 or SLABS1.
_CARGO_PATTERN = "|".join(sorted(
    {w for w in _CARGO if w.isalpha()} | {"COILS", "SLABS", "PIPES", "RAILS", "LOGS"},
    key=len, reverse=True))


def _words(text: str) -> str:
    """Upper-case words padded by single spaces, e.g. " VG LHB SLR 2 "."""
    text = text.upper()
    text = re.sub(r"[^A-Z0-9]+", " ", text)
    text = re.sub(r"(CLOSED)", r" \1 ", text)
    text = re.sub(r"(CHAIRCAR|SECONDCLASS|SLEEPER|PANTRY|SLRD|SLR|SLP|HCPV|EOG|GS|"
                  r"EMPTY|FULL|LOADED)(\d+)", r"\1 \2 ", text)
    text = re.sub(rf"(?<![A-Z])({_CARGO_PATTERN})(\d+)", r"\1 \2 ", text)
    return f" {' '.join(text.split())} "


def _tokens(*texts: str) -> set[str]:
    return {word for text in texts for word in _words(text).split()}


# ── Engines ───────────────────────────────────────────────────────────────────

_LOCO_CLASS = re.compile(
    r"(?<![A-Z])(WCAM|WAP|WAG|WAM|WCG|WCM|WDM|WDP|WDG|WDS|WDA|YDM|YAM|ZDM)"
    r"[ \-]?(\d{1,2})([A-Z]{0,3})(?![A-Z0-9])")


def _loco_classes(text: str) -> set[str]:
    text = text.upper().replace("_", " ")
    text = re.sub(r"(\d[A-Z]?)V\d+(?![A-Z0-9])", r"\1", text)   # WAP4V1 -> WAP4
    text = re.sub(r"(\d)AI(?![A-Z])", r"\1 AI", text)           # WAP4AI -> WAP4 AI
    found = set()
    for prefix, number, suffix in _LOCO_CLASS.findall(text):
        # WAG9H / WAG9HC / WAG9HH are builds of the WAG9.
        if prefix == "WAG" and number == "9" and set(suffix) <= set("HCI"):
            suffix = ""
        name = f"{prefix}{number}{suffix}"
        found.add("WAG12B" if name == "WAG12" else name)
    return found


def _engine_signature(name: str, folder: str) -> Signature | None:
    words = _tokens(name, folder)
    if any(word.endswith("EMU") for word in words):
        return None                      # EMU cars are not interchangeable
    in_name, in_folder = _loco_classes(name), _loco_classes(folder)
    # A folder such as "Wap1_4" holds a range of classes.
    folder_is_range = bool(re.search(r"W[A-Z]{2,3}[ \-]?\d[_ \-]\d(?!\d)", folder.upper()))
    if folder_is_range:
        in_folder = set()
    if len(in_name) > 1 or len(in_folder) > 1:
        return None
    if in_name and in_folder and in_name != in_folder:
        return None                      # e.g. a WAG7 filed under a WAP4 folder
    classes = in_name or in_folder
    if not classes:
        return None
    loco = next(iter(classes))
    name_words = _tokens(name)
    end = "front" if "FRONT" in name_words else "rear" if "REAR" in name_words else ""
    return Signature("engine", (loco, end), f"{loco}{' ' + end + ' unit' if end else ''}")


# ── Coaches ───────────────────────────────────────────────────────────────────

# Applied in order; each match is removed so it cannot be counted twice.
_COACH_TYPES = [
    ("HA",   r"AC FIRST CUM AC 2 TIER|FIRST CUM|AC12|HA\d|1A2A|1A 2A"),
    ("?",    r"1ST|2ND"),                       # class of travel unclear
    ("EC",   r"CHAIRCAR AC(?: [A-Z]+){0,3} FIRST|EXCC|ACCC FIRST"),
    ("CC",   r"CHAIRCAR AC|AC CHAIRCAR|ACCC|AC CC|ACC"),
    ("2S",   r"CHAIRCAR|2S CC|2S WW|2S|CC"),
    ("3E",   r"AC 3 TIER ECONOMY|3 TIER ECONOMY|3AC ECONOMY|3E"),
    ("3A",   r"AC 3 TIER|AC3|3AC|3A"),
    ("2A",   r"AC 2 TIER|AC2|2AC|2A"),
    ("1A",   r"AC FIRST|FIRST AC|AC1|1AC|1A"),
    ("SL",   r"SLEEPER|SLP|SL"),
    ("SLR",  r"SLRD|SLR"),
    ("GS",   r"SECONDCLASS|SECOND CLASS|GENERAL|GEN|GS"),
    ("EOG",  r"EOG|POWER CAR|POWERCAR|GENERATOR"),
    ("PC",   r"PANTRY CAR|PANTRY|DINING CAR|DINING|DINE|PC"),
    ("HCPV", r"HCPV|PARCEL|VPU|VPH|LVPH"),
]
# Indian Railways coach letters (A1, B2, S3 ...), used only if nothing above fits.
_COACH_LETTERS = [("1A", r"H\d"), ("2A", r"A\d"), ("3A", r"B\d{1,2}"),
                  ("3E", r"M\d"), ("SL", r"S\d{1,2}")]

# Words marking a particular service or livery. A substitute must have the
# same set, so a Tejas coach is only ever replaced by a Tejas coach.
_STYLES = {
    "DURONTO": "Duronto", "DUR": "Duronto",
    "HUMSAFAR": "Humsafar", "HAMSAFAR": "Humsafar", "HS": "Humsafar",
    "TEJAS": "Tejas", "ANTYODAYA": "Antyodaya", "ANTYODYA": "Antyodaya",
    "DEENDAYALU": "Deen Dayalu", "DD": "DD",
    "GARIBRATH": "Garib Rath", "GARIB": "Garib Rath", "GR": "Garib Rath",
    "DECCAN": "Deccan Queen", "DQ": "Deccan Queen",
    "JAN": "Jan Shatabdi", "JS": "Jan Shatabdi", "SHATABDI": "Shatabdi",
    "SHAT": "Shatabdi", "SHUNT": "shunting",
    "GATIMAAN": "Gatimaan", "GATIMAN": "Gatimaan",
    "VISTADOME": "Vistadome", "ANUBHUTI": "Anubhuti", "VANDE": "Vande",
    "DECKER": "Double Decker", "TRICOLOUR": "Tricolour", "TRICOLOR": "Tricolour",
    "ARMY": "Military", "MILITARY": "Military", "DEFENCE": "Military",
    "ART": "Relief train", "ACCIDENT": "Relief train", "MEDICAL": "Medical",
    "CAMPING": "Camping", "INSPECTION": "Inspection", "SALOON": "Saloon",
    "MG": "metre gauge", "METREGAUGE": "metre gauge", "METRE": "metre gauge",
    "NARROW": "narrow gauge", "NG": "narrow gauge",
    "EMU": "EMU", "MEMU": "MEMU", "DEMU": "DEMU",
}


def _coach_signature(name: str, folder: str) -> Signature | None:
    words = _tokens(name, folder)
    # "UKT" is a common misspelling of Utkrisht in stock file names.
    utkrisht = bool(words & {"UTK", "UKT", "UTKRISHT"}) or "UTKRISHT" in name.upper()
    lhb = "LHB" in words or "LHB" in name.upper() or "LHB" in folder.upper().split("_")
    icf = "ICF" in words or utkrisht
    if lhb == icf:                       # neither, or contradictory
        return None
    family = "LHB" if lhb else "ICF"

    text = _words(_TRAIN_NUMBER.sub(" ", name))
    found = set()
    for coach_type, pattern in _COACH_TYPES:
        text, count = re.subn(rf"(?<= )(?:{pattern})(?= )", "|", text)
        if count:
            found.add(coach_type)
    if not found:
        for coach_type, pattern in _COACH_LETTERS:
            if re.search(rf"(?<= )(?:{pattern})(?= )", text):
                found.add(coach_type)
    if "SLR" in found:
        found.discard("GS")              # "SLR general" is still an SLR
    if len(found) != 1 or "?" in found:
        return None
    coach_type = next(iter(found))

    styles = {_STYLES[word] for word in words if word in _STYLES}
    if family == "ICF" and words & {"RAJ", "RAJDHANI"}:
        styles.add("Rajdhani")           # on LHB it is just the usual red coach
    # Jan Shatabdi packs number their chair cars AC1, AC2..., so there "AC1"
    # does not reliably mean first class.
    if "Jan Shatabdi" in styles and coach_type in ("1A", "2A", "3A"):
        return None
    livery = ""
    if family == "ICF":
        livery = "Utkrisht" if utkrisht else "blue"
    description = " ".join(filter(None, [
        family, " ".join(sorted(styles)), livery, coach_type, "coach"]))
    return Signature("coach", (family, coach_type, frozenset(styles), livery), description)


# ── Freight wagons, brake vans, AI horns ──────────────────────────────────────

_FREIGHT_TYPE = re.compile(
    r"(?<= )(BOXN HL|BOXNHL|BOXN HS|BOXNHS|BOXN|BCNHL|BCNA HS|BCNAHS|BCNA|BCN|BRNA|BRN|"
    r"BLCA|BLCB|BTPN|BTFLN|BOBRN|BOBYN|BOST|BCCW|BCFC)(?=\d* )")
_LOADED = {"LD", "LOADED", "LOAD", "FULL"}
_EMPTY = {"MT", "EMPTY"}


def _freight_types(text: str) -> set[str]:
    return {t.replace(" ", "") for t in _FREIGHT_TYPE.findall(_words(text))}


def _freight_signature(name: str, folder: str) -> Signature | None:
    types = _freight_types(name) or _freight_types(folder)
    if len(types) != 1:
        return None
    wagon = next(iter(types))
    words = _tokens(name)
    load = "loaded" if words & _LOADED else "empty" if words & _EMPTY else ""
    # Plurals count as the singular word: SLABS is the same cargo as SLAB.
    singular = {w[:-1] if w.endswith("S") and w[:-1] in _CARGO else w for w in words}
    cargo = frozenset(singular & _CARGO)
    # A container flat's name must say what size it carries; otherwise whether
    # it is empty, loaded or a tank wagon is guesswork.
    if wagon in ("BLCA", "BLCB") and not cargo & {"20FT", "40FT"}:
        return None
    description = " ".join(filter(None, [
        wagon, " ".join(sorted(cargo)).lower(), load, "wagon"]))
    return Signature("freight", (wagon, cargo, load), description)


def _caboose_signature(name: str, folder: str) -> Signature | None:
    text = _words(f"{name} {folder}")
    codes = set(re.findall(r"(?<= )(BVZI|BVCM|BVZC|BVG)", text))
    if "CABOOSE" not in text and not codes:
        return None
    named = set(re.findall(r"(?<= )(BVZI|BVCM|BVZC|BVG)", _words(name))) or codes
    code = next(iter(named)) if len(named) == 1 else ""
    return Signature("caboose", (code,), f"{code or 'any'} brake van")


def signature(kind: str, name: str, folder: str) -> Signature | None:
    """What this stock is, or None if that cannot be told for certain."""
    if "HORN" in f"{name} {folder}".upper():
        return Signature("horn", (), "AI horn")
    if kind == "engine":
        return _engine_signature(name, folder)
    if container := _LINE_CONTAINER.match(name):
        line, car = (part.upper() for part in container.groups())
        return Signature("container", (line, car), f"{line} container wagon")
    return (_caboose_signature(name, folder)
            or _freight_signature(name, folder)
            or _coach_signature(name, folder))


# ── Matching ──────────────────────────────────────────────────────────────────

class Candidate(NamedTuple):
    name: str
    folder: str
    note: str                    # how it matches


@dataclass
class Match:
    candidates: list[Candidate]  # best first; empty if nothing is suitable
    reason: str = ""             # why there are none


def _similarity(a: str, b: str) -> float:
    return SequenceMatcher(None, a.casefold(), b.casefold()).ratio()


# Appearance variants: avoided unless the missing item names the same one.
_VARIANTS = {"WW", "PAINTLESS", "BEZELLES", "BEZELLESS", "SQ", "DIRT", "DIRTY", "DUSTY",
             "CLOSED", "BLUE", "BLU", "RED", "GREY", "BROWN", "GREEN", "CBC", "BEML"}


def _extra_words(name: str, candidate: str) -> int:
    """Words in the candidate's name that the missing item's name lacks,
    ignoring the leading maker word and numbers."""
    wanted = _tokens(name)
    return sum(1 for word in _words(candidate).split()[1:]
               if word not in wanted and not word.isdigit())


class StockMatcher:
    def __init__(self, engines: list[Stock], wagons: list[Stock]) -> None:
        self._by_name: dict[tuple[str, str], list[Stock]] = {}
        self._by_category: dict[tuple[str, str], list[tuple[Stock, Signature]]] = {}
        for kind, items in (("engine", engines), ("wagon", wagons)):
            for stock in items:
                name, folder = stock
                self._by_name.setdefault((kind, name.casefold()), []).append(stock)
                sig = signature(kind, name, folder)
                if sig is None:
                    continue
                # Substitute coaches must not carry another train's number.
                if sig.category == "coach" and (
                        _TRAIN_NUMBER.search(name) or "NUMBER" in _tokens(name)):
                    continue
                self._by_category.setdefault((kind, sig.category), []).append((stock, sig))

    def find(self, kind: str, name: str, folder: str) -> Match:
        wanted = signature(kind, name, folder)
        found: dict[Stock, str] = {}         # ordered: best substitute first

        def offer(stocks: list[Stock], note: str) -> None:
            for stock in stocks:
                found.setdefault(stock, note)

        same_name = [s for s in self._by_name.get((kind, name.casefold()), [])
                     if s[1].casefold() != folder.casefold()]
        # A short generic file name alone does not prove it is the same stock.
        if wanted is None:
            same_name = [s for s in same_name if len(name) >= 8]
        else:
            same_name = [s for s in same_name
                         if (other := signature(kind, *s)) and other.key == wanted.key]
        offer(sorted(same_name, key=lambda s: (-_similarity(s[1], folder), s[1].casefold())),
              "same file in another folder")

        if kind == "wagon":
            offer(self._unnumbered_twins(name, folder), "same coach without the train number")

        if wanted is not None:
            if wanted.category == "container":
                for stock, note in self._rank_container(wanted):
                    found.setdefault(stock, note)
            else:
                pool = self._by_category.get((kind, wanted.category), [])
                rank = getattr(self, f"_rank_{wanted.category}")
                offer(rank(wanted, name, folder, pool), wanted.description)

            # BOXN-HS is a high-speed BOXN; a plain BOXN stands in for it.
            if wanted.category == "freight" and wanted.key[0] == "BOXNHS":
                plain = replace(wanted, key=("BOXN",) + wanted.key[1:])
                pool = self._by_category.get((kind, "freight"), [])
                offer(self._rank_freight(plain, name, folder, pool),
                      wanted.description.replace("BOXNHS", "BOXN") + " in place of BOXNHS")

        if found:
            return Match([Candidate(*stock, note) for stock, note in found.items()])
        if wanted is None:
            return Match([], "Could not tell for certain what kind of stock this is")
        return Match([], f"No suitable {wanted.description} is installed")

    def _unnumbered_twins(self, name: str, folder: str) -> list[Stock]:
        """Installed coaches named exactly like this one minus its train number."""
        if not _TRAIN_NUMBER.search(name):
            return []
        if not re.search(r"LHB|ICF", f"{name} {folder}".upper()):
            return []
        plain = re.sub(r"_+", "_", _TRAIN_NUMBER.sub("", name)).strip("_ ")
        return sorted(
            self._by_name.get(("wagon", plain.casefold()), []),
            key=lambda s: (s[1].casefold() != folder.casefold(),
                           -_similarity(s[1], folder), s[1].casefold()))

    # Each ranker returns only suitable stock, best first.

    def _rank_engine(self, wanted, name, folder, pool) -> list[Stock]:
        def traits(stock_name: str) -> tuple:
            words = _tokens(stock_name)
            ai = any(w == "AI" or w.endswith("AI") and w[:-2].isdigit() for w in words) \
                or bool(re.search(r"\dAI(?![A-Z])", stock_name.upper()))
            return (ai, "DEAD" in words, "MU" in words, "BANKER" in words)

        mine = traits(name)

        def order(stock: Stock):
            other_name, other_folder = stock
            theirs = traits(other_name)
            special = bool(re.search(r"ADVERT|FICTION|MILITARY|VANDE|SADHARAN|BANKER",
                                     other_folder.upper()))
            return (
                sum(a != b for a, b in zip(mine, theirs)),
                other_folder.casefold() != folder.casefold(),
                special,
                other_name.split("_")[0].casefold() != name.split("_")[0].casefold(),
                -_similarity(name, other_name),
                other_name.casefold(),
            )

        return sorted((s for s, sig in pool if sig.key == wanted.key), key=order)

    def _rank_coach(self, wanted, name, folder, pool) -> list[Stock]:
        plain = re.sub(r"_+", "_", _TRAIN_NUMBER.sub("", name)).strip("_ ")
        prefix = name.split("_")[0].casefold()

        # "Blue" is the standard ICF livery (part of the signature), not a variant.
        variants = _VARIANTS - ({"BLUE", "BLU"} if wanted.key[0] == "ICF" else set())
        mine = _tokens(name) & variants

        def order(stock: Stock):
            other_name, other_folder = stock
            same_maker = other_name.split("_")[0].casefold() == prefix
            # Rakes not tied to one train, e.g. CR_EXPRESS_2A_1 or Generic_..._2A.
            generic = bool(re.search(r"_EXPRESS_|^GENERIC|^LHB_|^ICF_", other_name.upper()))
            return (
                other_name.casefold() != plain.casefold(),        # same coach, no number
                not same_maker,                                   # same maker
                not other_folder.casefold().startswith("bgpro"),  # then BGPro
                not generic,
                len(mine ^ (_tokens(other_name) & variants)),
                # Otherwise ties go in name order, so a rake gets matching coaches.
                -_similarity(plain, other_name) if same_maker else 0,
                0 if generic else _extra_words(plain, other_name),
                other_name.casefold(),
            )

        return sorted((s for s, sig in pool if sig.key == wanted.key), key=order)

    def _rank_freight(self, wanted, name, folder, pool) -> list[Stock]:
        wagon, cargo, load = wanted.key

        def suitable(sig: Signature) -> bool:
            other_wagon, other_cargo, other_load = sig.key
            return (other_wagon == wagon and other_cargo == cargo
                    and (not load or other_load == load))

        return [s for s, _ in sorted(
            ((s, sig) for s, sig in pool if suitable(sig)),
            key=lambda item: (item[1].key[2] != load,
                              item[0][1].casefold() != folder.casefold(),
                              _extra_words(name, item[0][0]),
                              -_similarity(name, item[0][0]), item[0][0].casefold()))]

    def _rank_container(self, wanted) -> list[tuple[Stock, str]]:
        """40 ft container wagons for the same car (A -> BLCA, B -> BLCB): the
        same shipping line first, then other lines. No tank or stacked wagons."""
        line, car = wanted.key
        wagons = [stock for stock, sig in self._by_category.get(("wagon", "freight"), [])
                  if sig.key[0] == f"BLC{car}" and sig.key[1] == frozenset({"40FT"})]
        own = sorted((s for s in wagons if line in _tokens(s[0])), key=lambda s: s[0].casefold())
        # A fixed but varied order, so a rake of mixed lines stays mixed.
        others = sorted((s for s in wagons if s not in own),
                        key=lambda s: zlib.crc32(f"{line}|{s[0].casefold()}".encode()))
        return ([(s, f"{line} container wagon") for s in own]
                + [(s, f"no {line} wagon installed — another line's container") for s in others])

    def _rank_caboose(self, wanted, name, folder, pool) -> list[Stock]:
        code = wanted.key[0]
        return [s for s, _ in sorted(
            ((s, sig) for s, sig in pool if not code or sig.key[0] == code),
            key=lambda item: (item[1].key[0] != (code or "BVZI"),
                              -_similarity(name, item[0][0]), item[0][0].casefold()))]

    def _rank_horn(self, wanted, name, folder, pool) -> list[Stock]:
        classes = _loco_classes(f"{name} {folder}")
        return [s for s, _ in sorted(
            pool, key=lambda item: (not (_loco_classes(item[0][0]) & classes),
                                    -_similarity(name, item[0][0]), item[0][0].casefold()))]
