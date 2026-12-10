"""Readable, uniform names for engines, for lists the user searches.

Makers name their files differently: BGPro's CNB_39072 does not say it is a
WAP7, BRW's BRW_WAG7_CNB_27994 does. Every loco whose class can be found is
labelled the same way, "Maker Class Shed Number" ("BGPro WAP7 CNB 39072").
Labels are for display only: consists always refer to stock by file name.
"""
from __future__ import annotations

import re

from core.stock_matcher import _LOCO_CLASS, _loco_classes, _maker_word

_CLASS = re.compile(_LOCO_CLASS.pattern, re.IGNORECASE)


def _spaced(text: str) -> str:
    """Words split by spaces, with "WAP4V1" / "WAP4AI" split after the class."""
    text = text.replace("_", " ")
    text = re.sub(r"(\d[A-Z]?)(V\d+)(?![A-Z0-9])", r"\1 \2", text, flags=re.IGNORECASE)
    text = re.sub(r"(\d)(AI)(?![A-Z])", r"\1 \2", text, flags=re.IGNORECASE)
    return " ".join(text.split())


def _class_in(text: str) -> str:
    """The loco class named in `text` ("WAP-7" -> "WAP7"), or "" if there is
    none or more than one."""
    if len(_loco_classes(text)) != 1:
        return ""
    match = _CLASS.search(_spaced(text))
    return "".join(match.groups()).upper() if match else ""


def engine_label(name: str, folder: str, ingame_name: str = "") -> str:
    """Label for the engine file `name` in `folder`. `ingame_name` is the Name
    field inside the .eng, if known."""
    # A folder like "Wap1_4" holds several classes, so it cannot tell which.
    is_range = re.search(r"W[A-Z]{2,3}[ \-]?\d[_ \-]\d(?!\d)", folder.upper())
    loco = (_class_in(name) or _class_in(ingame_name)
            or ("" if is_range else _class_in(folder)))
    if not loco:
        # Vande Bharat, EMU ...: the in-game name if it says more than the file's.
        if ingame_name and ingame_name.casefold() != name.casefold():
            return _spaced(ingame_name)
        return name

    maker = _maker_word(name, folder)
    if _CLASS.match(maker):
        maker = ""                       # the folder is named after the class
    rest = re.sub(r"[ \-]+", " ", _CLASS.sub(" ", _spaced(name))).strip()
    if maker and rest.casefold().startswith(maker.casefold() + " "):
        rest = rest[len(maker) + 1:]
    elif rest.casefold() == maker.casefold():
        rest = ""
    return " ".join(part for part in (maker, loco, rest) if part)
