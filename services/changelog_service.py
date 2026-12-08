"""Reads CHANGELOG.md (bundled into the build by MSTSActivityManager.spec)
and decides when to show "What's new" after an update.

CHANGELOG.md format: one "## <version>" heading per release, newest first,
with Markdown underneath, e.g.

    ## 1.4 - 2026-12-08
    ### Added
    - Auto Fix for a single consist
    ### Fixed
    - All Consists page no longer freezes
"""
from __future__ import annotations

import re
import sys
from dataclasses import dataclass
from pathlib import Path

from services.app_paths import app_root
from services.update_service import parse_version

_HEADING = re.compile(r"^##\s+v?(\d+(?:\.\d+)*)\b(.*)$")
_LAST_RUN_KEY = "last_run_version"


@dataclass
class Release:
    version: str
    title: str        # the full heading text, e.g. "1.4 - 2026-12-08"
    body: str         # Markdown under the heading


def changelog_path() -> Path:
    """Inside the PyInstaller bundle (_internal/) when frozen, else the repo root."""
    base = Path(getattr(sys, "_MEIPASS", "")) if getattr(sys, "frozen", False) else app_root()
    return base / "CHANGELOG.md"


def parse_changelog(text: str) -> list[Release]:
    releases: list[Release] = []
    current: Release | None = None
    lines: list[str] = []
    for line in text.splitlines():
        match = _HEADING.match(line)
        if match:
            if current:
                current.body = "\n".join(lines).strip()
                releases.append(current)
            current = Release(match.group(1), line.lstrip("#").strip(), "")
            lines = []
        elif current:
            lines.append(line)
    if current:
        current.body = "\n".join(lines).strip()
        releases.append(current)
    return releases


def load_releases() -> list[Release]:
    try:
        return parse_changelog(changelog_path().read_text(encoding="utf-8"))
    except OSError:
        return []


def notes_for(version: str) -> str:
    """The Markdown body for one version ('' if not in the changelog)."""
    wanted = parse_version(version)
    for release in load_releases():
        if parse_version(release.version) == wanted:
            return release.body
    return ""


def releases_between(after: str, up_to: str) -> list[Release]:
    """Releases newer than `after` and not newer than `up_to`, newest first."""
    low, high = parse_version(after), parse_version(up_to)
    return [r for r in load_releases() if low < parse_version(r.version) <= high]


def pending_whats_new(current: str, settings) -> list[Release]:
    """What to show on this launch, and records `current` as seen.

    - Same version as last run: nothing.
    - Upgraded: every release since the last-run version.
    - No record yet: a fresh install shows nothing; an existing user updating
      from a version before this feature (they already have settings) sees
      this version's notes.
    """
    last = settings.get(_LAST_RUN_KEY)
    settings.set(_LAST_RUN_KEY, current)
    if last is None:
        if not settings.is_configured():
            return []
        return [r for r in load_releases() if parse_version(r.version) == parse_version(current)]
    if parse_version(last) >= parse_version(current):
        return []
    return releases_between(last, current)
