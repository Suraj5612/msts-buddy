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
   - another brake van;
   - an AI horn (BKS_WAP5_AI_V2 counts as one) for the same loco from any
     maker, otherwise any AI horn;
   - another OHE / tower car;
   - for a Vistadome coach, another Vistadome, whether or not its name says LHB
     / ICF or a coach type (same build preferred);
   - a car of the same kind of multiple unit (EMU / MEMU / DEMU / Vande
     Bharat), same role (driving / motor / trailer) and end preferred;
   - for a shipping-line container (CON_MAERSK_A) a 40 ft BLCA / BLCB wagon,
     of the same line if installed, otherwise of another line;
   - for a BLCA / BLCB whose name gives no size, one of the same type with the
     same kind of load (tank / container / none).
4. For a BOXN-HS wagon with none installed, a plain BOXN with the same cargo.
5. For a coach, after every exact match, the same coach type in another livery
   or service (a near match). A coach whose name says neither LHB nor ICF gets
   ICF first, then LHB.

LHB coaches come from the maker the user picks (VG or BGPro) when it has a
match, otherwise from the other. Freight wagons likewise come first from the
freight maker the user picks (BGPro, JJJPro ...), if any, when it has a
compatible wagon; otherwise the best compatible wagon from any maker is used.

With near matches allowed, a freight wagon with no exact match may also get
(in this order) the same wagon in another load state, the same wagon with
other or no cargo, or a related wagon type (BOXNHL for BOXN ...).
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
    text = re.sub(r"(?<![A-Z])(AC[123]|2S|CC)(WW)", r"\1 \2 ", text)     # AC2WW
    text = re.sub(r"(?<![A-Z])(CC)(\d+)", r"\1 \2 ", text)                 # CC1
    text = re.sub(r"(?<![A-Z])(GS)(DD|RLD)", r"\1 \2", text)                # GSDD, GSRLD
    text = re.sub(r"(?<![A-Z])(BCNHL|BCNA|BOXN|BRN)(RED|BLUE|GREEN|BROWN)", r"\1 \2", text)
    text = re.sub(r"PARCEL ?SLR", "PARCEL", text)                            # a parcel van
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
    ("3A",   r"AC 3 TIER|AC 3(?= (?:WW|UTK|UKT|UTKRISHT) )|AC3|3AC|3A"),
    ("2A",   r"AC 2 TIER|AC 2(?= (?:WW|UTK|UKT|UTKRISHT) )|AC2|2AC|2A"),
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


def _coach_signature(name: str, folder: str, any_build: bool = False) -> Signature | None:
    """`any_build`: also describe a coach that says neither LHB nor ICF (its
    family is then ""), to look for a stand-in for it."""
    words = _tokens(name, folder)
    # "UKT" is a common misspelling of Utkrisht in stock file names.
    utkrisht = bool(words & {"UTK", "UKT", "UTKRISHT"}) or "UTKRISHT" in name.upper()
    lhb = "LHB" in words or "LHB" in name.upper() or "LHB" in folder.upper().split("_")
    icf = "ICF" in words or utkrisht
    if lhb == icf and (lhb or not any_build):    # contradictory, or neither
        return None
    family = "LHB" if lhb else "ICF" if icf else ""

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
        coach_type = "CC"                # it has no sleeping or first class coaches
    livery = ""
    if family == "ICF":
        livery = "Utkrisht" if utkrisht else "blue"
    description = " ".join(filter(None, [
        family, " ".join(sorted(styles)), livery, coach_type, "coach"]))
    return Signature("coach", (family, coach_type, frozenset(styles), livery), description)


# ── Freight wagons, brake vans, AI horns ──────────────────────────────────────

_FREIGHT_TYPE = re.compile(
    r"(?<= )(BOXN HL|BOXNHL|BOXN HS|BOXNHS|BOXN|BCNHL|BCNA HS|BCNAHS|BCNA|BCN|BRNA|BRN|"
    r"BLCA|BLCB|BTPGLN|BTPN|BTFLN|BOBRN|BOBYN|BOST|BCCW|BCFC)(?=\d* )")
_LOADED = {"LD", "LOADED", "LOAD", "FULL"}

# Freight wagon types close enough to stand in for one another when nothing of
# the same type is installed (near matches only). Tankers and specialist
# wagons (BTPN, BTFLN, BOST, BCCW, BCFC) have no relatives.
_RELATED_FREIGHT = [
    ("BOXN", "BOXNHL", "BOXNHS"),            # open wagons
    ("BCNA", "BCN", "BCNAHS", "BCNHL"),      # covered wagons
    ("BRN", "BRNA"),                         # flat wagons
    ("BOBRN", "BOBYN"),                      # hoppers
    ("BLCA", "BLCB"),                        # container flats
]

# Every near-match note starts with this, so the UI can tell them apart.
NEAR_MATCH = "Near match: "
_EMPTY = {"MT", "EMPTY"}


def _freight_types(text: str) -> set[str]:
    return {t.replace(" ", "") for t in _FREIGHT_TYPE.findall(_words(text))}


_CONTAINER_WORDS = {"CO", "CON", "CONT", "CONTAINER", "CONTAINERS"}


def _blc_load(cargo: frozenset) -> str:
    """What a BLCA / BLCB container flat carries: tank, container or nothing."""
    if "TANK" in cargo:
        return "tank"
    if cargo & {"20FT", "40FT", "STACK", "CONTAINER"}:
        return "container"
    return "empty"


def _freight_signature(name: str, folder: str) -> Signature | None:
    types = _freight_types(name) or _freight_types(folder)
    if len(types) != 1:
        return None
    wagon = next(iter(types))
    words = _tokens(name)
    load = "loaded" if words & _LOADED else "empty" if words & _EMPTY else ""
    # Plurals count as the singular word: SLABS is the same cargo as SLAB.
    singular = {w[:-1] if w.endswith("S") and w[:-1] in _CARGO else w for w in words}
    cargo = set(singular & _CARGO)
    if wagon in ("BLCA", "BLCB") and words & _CONTAINER_WORDS:
        cargo.add("CONTAINER")           # JJJPro_BLCB_CO_B_2, ..._CON_B_11
    cargo = frozenset(cargo)
    description = " ".join(filter(None, [
        wagon, " ".join(sorted(cargo)).lower(), load, "wagon"]))
    return Signature("freight", (wagon, cargo, load), description)


# ── Multiple units (EMU / MEMU / DEMU / Vande Bharat) and OHE cars ───────────

def _unit_family(name: str, folder: str) -> str:
    # Word by word, so RTW_OLD_EMU is not read as "...DEMU".
    words = _tokens(name, folder)
    if any("MEMU" in w for w in words):
        return "MEMU"
    if any("DEMU" in w for w in words):
        return "DEMU"
    compact = re.sub(r"[^A-Z0-9]", "", f"{name} {folder}".upper())
    if "VANDEBHARAT" in compact or "VB" in words:
        return "Vande Bharat"
    if any("EMU" in w for w in words):
        return "EMU"
    return ""


def _unit_signature(name: str, folder: str) -> Signature | None:
    family = _unit_family(name, folder)
    if not family:
        return None
    return Signature("unit", (family,), f"{family} car")


def _unit_traits(name: str) -> tuple[str, bool]:
    """(role, rear) of a multiple-unit car, read from its file name."""
    upper = name.upper()
    words = _words(name).split()
    if "POWER" in upper or "MOTOR" in upper or any(re.fullmatch(r"M+C\d*|MOTOR", w) for w in words):
        role = "motor"
    elif ("VBDC" in upper or "DRIV" in upper
          or any(re.fullmatch(r"DC\d*|LOCO\d*|ENGINE", w) for w in words)):
        role = "driving"
    else:
        role = "trailer"
    return role, "REAR" in upper


def _ohe_signature(name: str, folder: str) -> Signature | None:
    if _tokens(name, folder) & {"OHE", "TOWER"}:
        return Signature("ohe", (), "OHE / tower car")
    return None


# ── Vistadome and camping coaches ─────────────────────────────────────────────

# Their names often give no build (LHB / ICF) or coach type, and no other coach
# can stand in for one, so each is a kind of its own.
_SPECIAL_COACHES = {
    "Vistadome": re.compile(r"VISTA ?DOME|VISTA ?COACH| VDOME"),
    "camping": re.compile(r" CAMPING "),
}


def _special_kind(text: str) -> str:
    words = _words(text)
    return next((kind for kind, p in _SPECIAL_COACHES.items() if p.search(words)), "")


def _special_signature(name: str, folder: str) -> Signature | None:
    kind = _special_kind(name)
    if not kind:
        # Such a pack's folder may also hold ordinary coaches or a power car.
        kind = _special_kind(folder)
        if not kind or _tokens(name) & {"EOG", "SLR", "SLRD", "PANTRY"}:
            return None
    words = _tokens(name, folder)
    family = "LHB" if "LHB" in words else "ICF" if "ICF" in words else ""
    return Signature("special", (kind, family), f"{kind} coach")


# ── AI horns ──────────────────────────────────────────────────────────────────

# What an AI horn is made for, beyond plain loco classes.
_HORN_TARGETS = {"MEMU", "DEMU", "EMU", "VB", "ALCO", "EMD", "WCAM"}


def _is_ai_horn(kind: str, name: str, folder: str) -> bool:
    text = f"{name} {folder}".upper()
    if "HORN" in text or "HONKER" in text:
        return True
    # BKS packs: BKS_WAP5_AI_V2.wag is an AI horn wagon.
    if kind != "wagon":
        return False
    # Level-crossing horn wagons: WAG9_Crossing in a folder "AI WAG9".
    return "AI" in _tokens(name) or ("CROSSING" in text and "AI" in _tokens(folder))


def _horn_targets(text: str) -> set[str]:
    targets = _loco_classes(text) | (_tokens(text) & _HORN_TARGETS)
    if "VANDE" in text.upper():
        targets.add("VB")
    return targets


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
    if _is_ai_horn(kind, name, folder):
        return Signature("horn", (), "AI horn")
    if sig := _ohe_signature(name, folder) or _unit_signature(name, folder):
        return sig
    if kind == "wagon" and (sig := _special_signature(name, folder)):
        return sig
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


# ── LHB coach makers (for the Auto Fix "whose LHB coaches?" choice) ───────────

# Words that start a folder name without naming who made the stock.
_NOT_A_MAKER = {"LHB", "ICF", "IR", "COACH", "COACHES", "NEW", "INDIAN"}
# A maker is offered only if it has this many ordinary coach types (SL, 3A ...).
MIN_LHB_TYPES = 3


def _maker_word(name: str, folder: str) -> str:
    """The maker as written: the first word of the folder ("BGPro - LHB ...",
    "VG_LHB_COACHES"), or of the file name if the folder does not start with one."""
    for text in (folder, name):
        words = [w for w in re.split(r"[^A-Za-z0-9]+", text) if w]
        if words and words[0].upper() not in _NOT_A_MAKER and not words[0].isdigit():
            return words[0]
    return ""


def lhb_maker(name: str, folder: str) -> str:
    """Key of an LHB coach's maker, e.g. 'bgpro' or 'vg'; '' if unknown."""
    return _maker_word(name, folder).casefold()


@dataclass
class LhbMaker:
    key: str               # e.g. "bgpro"
    label: str             # e.g. "BGPro"
    coaches: int           # usable LHB coaches installed
    types: int             # ordinary coach types covered (SL, 3A, GS ...)


def lhb_makers(wagons: list[Stock]) -> list[LhbMaker]:
    """The makers whose LHB coaches are installed and cover enough ordinary
    coach types to stand in for a normal rake, most coaches first."""
    found: dict[str, dict] = {}
    for name, folder in wagons:
        sig = signature("wagon", name, folder)
        if sig is None or sig.category != "coach" or sig.key[0] != "LHB":
            continue
        if _TRAIN_NUMBER.search(name) or "NUMBER" in _tokens(name):
            continue                     # never used as a substitute
        word = _maker_word(name, folder)
        if not word:
            continue
        entry = found.setdefault(word.casefold(), {"label": word, "coaches": 0, "types": set()})
        entry["coaches"] += 1
        if not sig.key[2]:               # no special livery (Tejas, Duronto ...)
            entry["types"].add(sig.key[1])
    makers = [LhbMaker(key, e["label"], e["coaches"], len(e["types"]))
              for key, e in found.items() if len(e["types"]) >= MIN_LHB_TYPES]
    return sorted(makers, key=lambda m: (-m.coaches, -m.types, m.label.casefold()))


@dataclass
class FreightMaker:
    key: str               # e.g. "jjjpro"
    label: str             # e.g. "JJJPro"
    wagons: int            # freight wagons installed
    types: int             # wagon types covered (BOXN, BCNA, BTPN ...)


# A freight maker is offered only if it builds this many wagon types.
MIN_FREIGHT_TYPES = 2


def freight_makers(wagons: list[Stock]) -> list[FreightMaker]:
    """The makers whose freight wagons are installed, covering at least
    MIN_FREIGHT_TYPES wagon types, most wagons first."""
    found: dict[str, dict] = {}
    for name, folder in wagons:
        sig = signature("wagon", name, folder)
        if sig is None or sig.category != "freight":
            continue
        word = _maker_word(name, folder)
        if not word:
            continue
        entry = found.setdefault(word.casefold(), {"label": word, "wagons": 0, "types": set()})
        entry["wagons"] += 1
        entry["types"].add(sig.key[0])
    makers = [FreightMaker(key, e["label"], e["wagons"], len(e["types"]))
              for key, e in found.items() if len(e["types"]) >= MIN_FREIGHT_TYPES]
    return sorted(makers, key=lambda m: (-m.wagons, -m.types, m.label.casefold()))


class StockMatcher:
    def __init__(self, engines: list[Stock], wagons: list[Stock],
                 lhb_preference: str = "", freight_preference: str = "",
                 near_matches: bool = False) -> None:
        """`lhb_preference` (a maker key from `lhb_makers`, e.g. 'bgpro') picks
        whose LHB coaches stand in for missing ones; other makers are used
        only when it has no match. `freight_preference` (a key from
        `freight_makers`) does the same for freight and container wagons;
        '' means the best compatible wagon from any maker.

        `near_matches`: for freight wagons, after the exact matches, also offer
        (in this order) the same wagon and cargo in another load state, the
        same wagon with other or no cargo, then a related wagon type
        (_RELATED_FREIGHT). Their notes start with NEAR_MATCH."""
        self._lhb_preference = lhb_preference
        self._freight_preference = freight_preference
        self._near_matches = near_matches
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

        # The user's chosen LHB maker beats everything else, even the missing
        # coach's own un-numbered twin or the same file elsewhere: with BGPro
        # chosen, VG_LHB_AC_3_TIER_17015 becomes a BGPro 3A coach. Another
        # maker's coach is used only if the chosen one has none suitable.
        preferred = self._lhb_preference
        if preferred and wanted and wanted.category == "coach" and wanted.key[0] == "LHB":
            found = self._prefer_lhb_maker(found, wanted, name, folder, preferred)

        # Same for freight: the chosen maker's compatible wagons go first.
        freight = self._freight_preference
        if freight and wanted and wanted.category in ("freight", "container"):
            found = self._prefer_maker(found, freight)

        # Near matches come only after every exact one, tier by tier, so an
        # exact match whose shape file is missing still falls back sensibly.
        if self._near_matches and wanted and wanted.category == "freight":
            for tier in self._near_freight(wanted, name, folder, freight):
                for stock, note in tier.items():
                    found.setdefault(stock, note)

        # A coach with no exact match gets the same coach type in another
        # livery; one that says neither LHB nor ICF is matched by type alone.
        if kind == "wagon":
            loose = wanted if wanted and wanted.category == "coach" else None
            if wanted is None:
                loose = _coach_signature(name, folder, any_build=True)
            if loose:
                for stock, note in self._near_coach(loose, name, folder).items():
                    found.setdefault(stock, note)

        if found:
            return Match([Candidate(*stock, note) for stock, note in found.items()])
        if wanted is None:
            return Match([], "Could not tell for certain what kind of stock this is")
        return Match([], f"No suitable {wanted.description} is installed")

    @staticmethod
    def _prefer_maker(found: dict[Stock, str], maker: str) -> dict[Stock, str]:
        mine = {s: n for s, n in found.items() if _maker_word(*s).casefold() == maker}
        return {**mine, **{s: n for s, n in found.items() if s not in mine}}

    def _near_freight(self, wanted: Signature, name: str, folder: str,
                      maker: str = "") -> list[dict[Stock, str]]:
        """Near-match tiers for a freight wagon, best tier first. Within a
        tier the closest wagon wins; the preferred `maker` only breaks ties."""
        wagon, cargo, load = wanted.key
        pool = self._by_category.get(("wagon", "freight"), [])
        cargo_text = " ".join(sorted(cargo)).lower()

        def label(sig: Signature) -> str:
            return " ".join(filter(None, [sig.key[0], " ".join(sorted(sig.key[1])).lower(),
                                          sig.key[2]]))

        def ranked(items: list[tuple[Stock, Signature]], note) -> dict[Stock, str]:
            def order(item: tuple[Stock, Signature]):
                (other_name, other_folder), sig = item
                return (len(sig.key[1] ^ cargo),            # closest cargo first
                        sig.key[2] != load,                  # same load state
                        bool(load) and sig.key[2] != "",     # then unstated, not opposite
                        bool(maker) and _maker_word(other_name, other_folder).casefold() != maker,
                        other_folder.casefold() != folder.casefold(),
                        -_similarity(name, other_name), other_name.casefold())
            return {stock: NEAR_MATCH + note(sig) for stock, sig in sorted(items, key=order)}

        tiers = []
        # 2. Same wagon and cargo, another load state (loaded <-> unstated <-> empty).
        if load:
            tiers.append(ranked(
                [(s, g) for s, g in pool if g.key[0] == wagon and g.key[1] == cargo
                 and g.key[2] != load],
                lambda g: f"{label(g)} in place of {wanted.description.removesuffix(' wagon')}"))
        # 3. Same wagon, other cargo (a plain wagon first).
        tiers.append(ranked(
            [(s, g) for s, g in pool if g.key[0] == wagon and g.key[1] != cargo],
            lambda g: (f"{label(g)} in place of {wagon} {cargo_text}".rstrip()
                       if cargo else f"{label(g)} in place of plain {wagon}")))
        # 4. A related wagon type, closest cargo and load first.
        related = next((group for group in _RELATED_FREIGHT if wagon in group), ())
        tiers.append(ranked(
            [(s, g) for s, g in pool if g.key[0] in related and g.key[0] != wagon],
            lambda g: f"{label(g)} in place of {wanted.description.removesuffix(' wagon')}"))
        return tiers

    def _near_coach(self, wanted: Signature, name: str, folder: str) -> dict[Stock, str]:
        """Coaches of the same type (an EOG for an SLR and back), any livery, of
        the same build and track gauge; the closest first."""
        family, coach_type, styles, livery = wanted.key
        gauges = {"metre gauge", "narrow gauge"}
        swap = self._END_CAR_SWAP.get(coach_type)

        def order(item: tuple[Stock, Signature]):
            (other_name, other_folder), sig = item
            other_family, other_type, other_styles, other_livery = sig.key
            return (other_type != coach_type,
                    not family and other_family != "ICF",
                    len(styles ^ other_styles), other_livery != livery,
                    other_family == "LHB" and bool(self._lhb_preference)
                    and lhb_maker(other_name, other_folder) != self._lhb_preference,
                    -_similarity(name, other_name), other_name.casefold())

        items = [(stock, sig) for stock, sig in self._by_category.get(("wagon", "coach"), [])
                 if sig.key[1] in (coach_type, swap) and (not family or sig.key[0] == family)
                 and sig.key[2] & gauges == styles & gauges]
        return {stock: NEAR_MATCH + sig.description for stock, sig in sorted(items, key=order)}

    # Brake / power cars at the rake ends: a maker that builds one but not the
    # other (BGPro's LHB rakes have EOG cars, no SLR) uses it for both.
    _END_CAR_SWAP = {"SLR": "EOG", "EOG": "SLR"}

    def _prefer_lhb_maker(self, found: dict[Stock, str], wanted: Signature,
                          name: str, folder: str, preferred: str) -> dict[Stock, str]:
        """Put the chosen maker's coaches first. If it has none of this type
        but makes the other end car (EOG for SLR, SLR for EOG), use that."""
        mine = {s: n for s, n in found.items() if lhb_maker(*s) == preferred}
        if not mine and wanted.key[1] in self._END_CAR_SWAP:
            other_type = self._END_CAR_SWAP[wanted.key[1]]
            family, _type, styles, livery = wanted.key
            swapped = replace(wanted, key=(family, other_type, styles, livery))
            pool = self._by_category.get(("wagon", "coach"), [])
            for stock in self._rank_coach(swapped, name, folder, pool):
                if lhb_maker(*stock) == preferred:
                    mine[stock] = (f"{wanted.description.replace(wanted.key[1], other_type)}"
                                   f" in place of {wanted.key[1]}")
        others = {s: n for s, n in found.items() if s not in mine}
        return {**mine, **others}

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

        preferred = self._lhb_preference if wanted.key[0] == "LHB" else ""

        def order(stock: Stock):
            other_name, other_folder = stock
            same_maker = other_name.split("_")[0].casefold() == prefix
            # Rakes not tied to one train, e.g. CR_EXPRESS_2A_1 or Generic_..._2A.
            generic = bool(re.search(r"_EXPRESS_|^GENERIC|^LHB_|^ICF_", other_name.upper()))
            return (
                # The user's chosen LHB maker comes before anything else.
                bool(preferred) and lhb_maker(other_name, other_folder) != preferred,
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

        # A container flat whose name gives no container size: any flat of the
        # same type carrying the same kind of load (tank / container / none).
        blc_any_size = wagon in ("BLCA", "BLCB") and not cargo & {"20FT", "40FT"}

        def suitable(sig: Signature) -> bool:
            other_wagon, other_cargo, other_load = sig.key
            if other_wagon != wagon:
                return False
            if blc_any_size:
                return _blc_load(other_cargo) == _blc_load(cargo)
            return other_cargo == cargo and (not load or other_load == load)

        def order(item: tuple[Stock, Signature]):
            (other_name, other_folder), sig = item
            if blc_any_size and _blc_load(cargo) == "container":
                # 40 ft boxes first, in a fixed but varied order so a rake of
                # containers stays mixed.
                return (sig.key[1] & {"40FT"} != {"40FT"}, "STACK" in sig.key[1],
                        zlib.crc32(f"{name}|{other_name}".casefold().encode()))
            return (sig.key[2] != load,
                    other_folder.casefold() != folder.casefold(),
                    _extra_words(name, other_name),
                    -_similarity(name, other_name), other_name.casefold())

        return [s for s, _ in sorted(
            ((s, sig) for s, sig in pool if suitable(sig)), key=order)]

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
        """Horns for the same loco (WAP5 for WAP5) from any maker first, then
        any other AI horn."""
        targets = _horn_targets(name) or _horn_targets(folder)
        prefix = name.split("_")[0].casefold()
        return [s for s, _ in sorted(
            pool, key=lambda item: (
                not (_horn_targets(f"{item[0][0]} {item[0][1]}") & targets),
                item[0][0].split("_")[0].casefold() != prefix,
                -_similarity(name, item[0][0]), item[0][0].casefold()))]

    def _rank_special(self, wanted, name, folder, pool) -> list[Stock]:
        """Every installed coach of the same special kind: one named as such and
        without a train number first, then the same build and folder."""
        kind, family = wanted.key
        return [s for s, _ in sorted(
            ((s, sig) for s, sig in pool if sig.key[0] == kind), key=lambda item: (
                _special_kind(item[0][0]) != kind,
                bool(_TRAIN_NUMBER.search(item[0][0])),
                bool(family) and item[1].key[1] != family,
                item[0][1].casefold() != folder.casefold(),
                -_similarity(name, item[0][0]), item[0][0].casefold()))]

    def _rank_ohe(self, wanted, name, folder, pool) -> list[Stock]:
        return [s for s, _ in sorted(
            pool, key=lambda item: (item[0][1].casefold() != folder.casefold(),
                                    -_similarity(name, item[0][0]), item[0][0].casefold()))]

    def _rank_unit(self, wanted, name, folder, pool) -> list[Stock]:
        """Cars of the same kind of multiple unit, the same role (driving /
        motor / trailer) and end first; any other model of that unit after."""
        role, rear = _unit_traits(name)
        prefix = name.split("_")[0].casefold()

        def air_conditioned(stock_name: str, stock_folder: str) -> bool:
            return bool(re.search(r"(?<![A-Z])AC(?![A-Z])|ACEMU",
                                  _words(f"{stock_name} {stock_folder}")))

        ac = air_conditioned(name, folder)

        def order(stock: Stock):
            other_name, other_folder = stock
            other_role, other_rear = _unit_traits(other_name)
            return (
                other_role != role,
                other_rear != rear,
                air_conditioned(other_name, other_folder) != ac,
                other_folder.casefold() != folder.casefold(),
                other_name.split("_")[0].casefold() != prefix,
                -_similarity(name, other_name),
                other_name.casefold(),
            )

        return sorted((s for s, sig in pool if sig.key == wanted.key), key=order)
