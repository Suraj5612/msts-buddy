"""In-app updates from GitHub Releases.

Every release on github.com/Suraj5612/msts-buddy carries two assets: the
Inno Setup installer and `latest.json`, a manifest made by
tools/make_release.py:

    {"version": "1.4", "url": ".../MSTSActivityManager-Setup-1.4.exe",
     "sha256": "...", "size": 123, "notes": "...", "date": "2026-12-08",
     "signature": "<base64>"}

GitHub serves the newest release's asset at a fixed URL (MANIFEST_URL), so
the app needs no server of its own. The manifest is signed with the license
key (services/license_public_key.py), so only the holder of
license_backend/private_key.txt can publish an update, even if the GitHub
account or download were tampered with; the installer's SHA-256 is then
checked against the signed manifest before it is run.
"""
from __future__ import annotations

import hashlib
import os
import re
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import requests

from services.license_service import verify_signature

REPO = "Suraj5612/msts-buddy"
MANIFEST_URL = f"https://github.com/{REPO}/releases/latest/download/latest.json"
# Installers may only come from this repo's releases (the signature covers
# the URL too; this is a second line of defence).
DOWNLOAD_PREFIX = f"https://github.com/{REPO}/releases/download/"
_TIMEOUT = 10


def parse_version(text: str) -> tuple[int, ...]:
    """'1.3' -> (1, 3), 'v1.10.2' -> (1, 10, 2). Trailing zeros are dropped so
    1.3 == 1.3.0."""
    parts = [int(p) for p in re.findall(r"\d+", text or "")]
    while len(parts) > 1 and parts[-1] == 0:
        parts.pop()
    return tuple(parts) or (0,)


def is_newer(candidate: str, current: str) -> bool:
    return parse_version(candidate) > parse_version(current)


def manifest_message(version: str, url: str, sha256: str) -> str:
    """The exact text tools/make_release.py signs."""
    return f"upd1|{version}|{url}|{sha256.lower()}"


@dataclass
class UpdateInfo:
    version: str
    url: str
    sha256: str
    size: int
    notes: str
    date: str

    @property
    def file_name(self) -> str:
        return self.url.rsplit("/", 1)[-1]


class UpdateError(Exception):
    pass


def check_for_update(current: str) -> UpdateInfo | None:
    """The newer release, or None if this is the latest. Raises UpdateError
    when the check cannot be completed (offline, bad manifest...)."""
    # Testing a release before customers get it: point this at a pre-release's
    # latest.json (pre-releases are not served at MANIFEST_URL). It must still
    # be signed, so this cannot be used to install anything else.
    url = os.environ.get("MSTS_UPDATE_MANIFEST") or MANIFEST_URL
    try:
        response = requests.get(url, timeout=_TIMEOUT,
                                headers={"Cache-Control": "no-cache"})
    except requests.RequestException as e:
        raise UpdateError(f"Could not reach the update server: {e}") from e
    if response.status_code == 404:
        return None                      # no release published yet
    if response.status_code != 200:
        raise UpdateError(f"Update server answered HTTP {response.status_code}")
    try:
        data = response.json()
        info = UpdateInfo(
            version=str(data["version"]), url=str(data["url"]),
            sha256=str(data["sha256"]).lower(), size=int(data.get("size") or 0),
            notes=str(data.get("notes") or ""), date=str(data.get("date") or ""))
        signature = str(data["signature"])
    except (ValueError, KeyError, TypeError) as e:
        raise UpdateError(f"Update information is malformed: {e}") from e

    if not info.url.startswith(DOWNLOAD_PREFIX):
        raise UpdateError(f"Update URL is not from {REPO}: {info.url}")
    if not re.fullmatch(r"[0-9a-f]{64}", info.sha256):
        raise UpdateError("Update checksum is malformed")
    if not verify_signature(manifest_message(info.version, info.url, info.sha256), signature):
        raise UpdateError("Update information is not signed by the publisher - ignored")
    return info if is_newer(info.version, current) else None


def download_update(info: UpdateInfo,
                    progress: Callable[[int, str], None] | None = None) -> Path:
    """Download the installer to %TEMP% and check its SHA-256. Returns its path."""
    folder = Path(tempfile.gettempdir()) / "MSTSActivityManager-update"
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / info.file_name
    partial = target.with_suffix(".part")

    digest = hashlib.sha256()
    done = 0
    try:
        with requests.get(info.url, stream=True, timeout=_TIMEOUT) as response:
            response.raise_for_status()
            total = int(response.headers.get("Content-Length") or info.size or 0)
            with open(partial, "wb") as out:
                for chunk in response.iter_content(chunk_size=256 * 1024):
                    if not chunk:
                        continue
                    out.write(chunk)
                    digest.update(chunk)
                    done += len(chunk)
                    if progress:
                        mb = f"{done / 1048576:.1f}"
                        if total:
                            progress(int(done * 100 / total),
                                     f"{mb} of {total / 1048576:.1f} MB")
                        else:
                            progress(0, f"{mb} MB")
    except (requests.RequestException, OSError) as e:
        partial.unlink(missing_ok=True)
        raise UpdateError(f"Download failed: {e}") from e

    if digest.hexdigest() != info.sha256:
        partial.unlink(missing_ok=True)
        raise UpdateError("The downloaded installer is damaged (checksum mismatch). "
                          "Please try again.")
    target.unlink(missing_ok=True)
    partial.rename(target)
    return target


def launch_installer(installer: Path) -> None:
    """Run the installer silently. It closes this app (Inno Setup's
    CloseApplications), installs over the current folder (same AppId) and
    starts the new version when done. The caller must quit right after."""
    flags = 0
    if os.name == "nt":
        flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    subprocess.Popen(
        # No /RESTARTAPPLICATIONS: the installer's own [Run] entry starts the
        # new version after a silent install, and doing both would open two.
        [str(installer), "/SILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/CLOSEAPPLICATIONS"],
        creationflags=flags, close_fds=True)


def updates_enabled() -> bool:
    """Only the installed (frozen) app updates itself; running from source
    never does, unless MSTS_UPDATE_TEST=1 is set for testing."""
    return bool(getattr(sys, "frozen", False)) or os.environ.get("MSTS_UPDATE_TEST") == "1"
