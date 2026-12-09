"""Train details and coach composition from etrain.info.

A train's schedule page (https://etrain.info/train/<number>/schedule, which
redirects to the page named after the train) lists the rake from the engine
end, each coach as

    <div class="inlineblock"><span>3</span><div etitle="AC 3 Tier ..."
     class="rake rake-ac" ...></div><span>B1</span></div>

and the fare form lists every stop's station code in running order, which
gives the origin and destination.

Pages are cached on disk for CACHE_DAYS so building the same train again
makes no request, and the site is asked at most twice per build (the train
and its return train).
"""
from __future__ import annotations

import html
import json
import re
import time
from dataclasses import asdict

import requests

from models.train_info import RakeCoach, TrainInfo
from services.app_paths import app_root
from version import __version__

URL = "https://etrain.info/train/{number}/schedule"
TIMEOUT_S = 20
CACHE_DAYS = 7
_CACHE_VERSION = 1

_COACH = re.compile(
    r'<div class="inlineblock"><span>(\d*)</span>\s*<div etitle="([^"]*)"[^>]*class="rake[^"]*"'
    r'[^>]*>\s*</div>\s*<span>([^<]*)</span>')
_NAME = re.compile(r"<title>\s*Train Schedule of (.*?) \((\d{5})\)", re.S)
_ZONE = re.compile(r"Zone:\s*([A-Za-z]+)")
_STATIONS = re.compile(r'<select[^>]*name="src"[^>]*>(.*?)</select>', re.S)
_OPTION = re.compile(r'value="([^"]+)"')


class TrainLookupError(Exception):
    """The train could not be looked up; the message says why, for the user."""


def normalise_number(text: str) -> str:
    number = re.sub(r"\D", "", text or "")
    if len(number) != 5:
        raise TrainLookupError("Enter a 5-digit train number, e.g. 12139")
    return number


def parse_schedule(number: str, page: str) -> TrainInfo:
    name_match = _NAME.search(page)
    name = html.unescape(name_match.group(1)).strip() if name_match else ""
    zone = _ZONE.search(page)
    stations_block = _STATIONS.search(page)
    stations = _OPTION.findall(stations_block.group(1)) if stations_block else []
    rake = []
    for position, title, code in _COACH.findall(page):
        title = html.unescape(re.sub(r"<[^>]+>.*", "", title, flags=re.S)).strip()
        rake.append(RakeCoach(int(position) if position else 0, code.strip().upper(), title))
    return TrainInfo(number, name, zone.group(1) if zone else "", stations, rake)


class ETrainService:
    def __init__(self) -> None:
        self._dir = app_root() / "cache" / "etrain"
        self._session = requests.Session()
        self._session.headers["User-Agent"] = f"MSTSActivityManager/{__version__}"

    def train(self, number: str) -> TrainInfo:
        """The train's details. Raises TrainLookupError."""
        number = normalise_number(number)
        cached = self._read_cache(number)
        if cached is not None:
            return cached
        try:
            response = self._session.get(URL.format(number=number), timeout=TIMEOUT_S)
        except requests.RequestException as e:
            raise TrainLookupError(
                f"Could not reach etrain.info to look up train {number}. "
                f"Check your internet connection. ({e.__class__.__name__})") from e
        if response.status_code == 404:
            raise TrainLookupError(f"Train {number} was not found on etrain.info")
        if response.status_code != 200:
            raise TrainLookupError(
                f"etrain.info answered with error {response.status_code} for train {number}")
        info = parse_schedule(number, response.text)
        if not info.name and not info.rake:
            raise TrainLookupError(f"Train {number} was not found on etrain.info")
        self._write_cache(info)
        return info

    def return_train(self, info: TrainInfo) -> TrainInfo | None:
        """The same service running the other way (17016 for 17015), checked
        online: Indian Railways numbers a pair odd / even, one apart, and the
        return train must run between the same end stations, reversed.
        None if there is no such train or it could not be checked."""
        number = int(info.number)
        candidate = f"{number + 1 if number % 2 else number - 1:05d}"
        try:
            other = self.train(candidate)
        except TrainLookupError:
            return None
        return other if _runs_reversed(info, other) else None

    # ── cache ───────────────────────────────────────────────────────────

    def _cache_file(self, number: str):
        return self._dir / f"{number}.json"

    def _read_cache(self, number: str) -> TrainInfo | None:
        try:
            data = json.loads(self._cache_file(number).read_text(encoding="utf-8"))
            if (data.get("version") != _CACHE_VERSION
                    or time.time() - data.get("saved", 0) > CACHE_DAYS * 86400):
                return None
            train = data["train"]
            train["rake"] = [RakeCoach(**coach) for coach in train["rake"]]
            return TrainInfo(**train)
        except (OSError, ValueError, KeyError, TypeError):
            return None

    def _write_cache(self, info: TrainInfo) -> None:
        try:
            self._dir.mkdir(parents=True, exist_ok=True)
            self._cache_file(info.number).write_text(json.dumps(
                {"version": _CACHE_VERSION, "saved": time.time(), "train": asdict(info)}),
                encoding="utf-8")
        except OSError:
            pass                       # caching is only a nicety


def _runs_reversed(a: TrainInfo, b: TrainInfo) -> bool:
    """b starts near where a ends and ends near where a starts. "Near" allows
    for a pair whose terminals differ by a station or two (BBS / BBSN)."""
    if not a.stations or not b.stations:
        return False
    a_end, a_start = set(a.stations[-3:]), set(a.stations[:3])
    return b.stations[0] in a_end and b.stations[-1] in a_start
