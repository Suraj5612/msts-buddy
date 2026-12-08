"""Make installer/output/latest.json - the signed update manifest - for the
installer built by build_installer.bat.

    python tools/make_release.py            (version from version.py)

Then create a GitHub release tagged v<version> on Suraj5612/msts-buddy and
attach BOTH installer/output/MSTSActivityManager-Setup-<version>.exe and
installer/output/latest.json. Installed apps find it within their next start.

Signs with license_backend/private_key.txt (never commit it) using openssl,
then checks the signature the same way the app does before writing.
"""
from __future__ import annotations

import datetime
import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from services.changelog_service import parse_changelog            # noqa: E402
from services.license_service import verify_signature             # noqa: E402
from services.update_service import DOWNLOAD_PREFIX, manifest_message, parse_version  # noqa: E402
from version import __version__                                   # noqa: E402

PRIVATE_KEY = ROOT / "license_backend" / "private_key.txt"
OUTPUT = ROOT / "installer" / "output"


def find_openssl() -> str:
    for candidate in (shutil.which("openssl"),
                      r"C:\Program Files\Git\mingw64\bin\openssl.exe",
                      r"C:\Program Files\Git\usr\bin\openssl.exe"):
        if candidate and Path(candidate).exists():
            return candidate
    sys.exit("openssl was not found. Install Git for Windows.")


def sign(message: str) -> str:
    if not PRIVATE_KEY.exists():
        sys.exit(f"{PRIVATE_KEY} is missing - it is needed to sign updates.")
    body = PRIVATE_KEY.read_text(encoding="ascii").strip()
    with tempfile.TemporaryDirectory() as tmp:
        pem = Path(tmp) / "key.pem"
        lines = [body[i:i + 64] for i in range(0, len(body), 64)]
        pem.write_text("-----BEGIN PRIVATE KEY-----\n" + "\n".join(lines)
                       + "\n-----END PRIVATE KEY-----\n", encoding="ascii")
        result = subprocess.run(
            [find_openssl(), "dgst", "-sha256", "-sign", str(pem)],
            input=message.encode("utf-8"), capture_output=True, check=True)
    import base64
    return base64.b64encode(result.stdout).decode("ascii")


def release_notes(version: str) -> str:
    changelog = ROOT / "CHANGELOG.md"
    for release in parse_changelog(changelog.read_text(encoding="utf-8")):
        if parse_version(release.version) == parse_version(version):
            return release.body
    sys.exit(f"CHANGELOG.md has no '## {version}' section - write the release notes first.")


def main() -> None:
    version = __version__
    installer = OUTPUT / f"MSTSActivityManager-Setup-{version}.exe"
    if not installer.exists():
        sys.exit(f"{installer} not found - run build_installer.bat first.")
    notes = release_notes(version)

    data = installer.read_bytes()
    sha256 = hashlib.sha256(data).hexdigest()
    url = f"{DOWNLOAD_PREFIX}v{version}/{installer.name}"
    message = manifest_message(version, url, sha256)
    signature = sign(message)
    if not verify_signature(message, signature):
        sys.exit("Signature check failed - is private_key.txt the pair of "
                 "services/license_public_key.py?")

    manifest = {
        "version": version, "url": url, "sha256": sha256, "size": len(data),
        "notes": notes, "date": datetime.date.today().isoformat(), "signature": signature,
    }
    out = OUTPUT / "latest.json"
    out.write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"Wrote {out}")
    print()
    print("Publish it:")
    print(f"  1. https://github.com/Suraj5612/msts-buddy/releases/new")
    print(f"  2. Tag: v{version}   Title: Version {version}   (paste the notes below)")
    print(f"  3. Attach: {installer.name}  and  latest.json   (both from installer\\output)")
    print(f"  4. Publish release (leave 'Set as the latest release' ticked)")
    print()
    print(notes)


if __name__ == "__main__":
    main()
