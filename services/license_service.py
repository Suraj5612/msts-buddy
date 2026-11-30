from __future__ import annotations
import base64
import hashlib
import hmac
import json
from dataclasses import asdict, dataclass
from pathlib import Path

import requests

from services import device_service
from services.app_paths import app_root
from services.license_public_key import EXPONENT, MODULUS

# DER prefix that PKCS#1 v1.5 places in front of a SHA-256 digest.
_SHA256_PREFIX = bytes.fromhex("3031300d060960864801650304020105000420")


class LicenseError(Exception):
    """Activation could not be completed; the message is shown to the user."""


class LicenseRejected(LicenseError):
    """The license server was reached and refused the activation."""


@dataclass
class Activation:
    email: str
    key: str
    device_id: str
    signature: str


def signed_message(device_id: str, email: str, key: str) -> str:
    """The exact text the server signs (see license_backend/AppsScript.gs)."""
    return f"v1|{device_id}|{email}|{key}"


def verify_signature(message: str, signature_b64: str,
                     modulus: int = MODULUS, exponent: int = EXPONENT) -> bool:
    """RSA PKCS#1 v1.5 / SHA-256 check. Only the public key is in the app, so
    a valid signature can only have come from the license server."""
    try:
        signature = int.from_bytes(base64.b64decode(signature_b64, validate=True), "big")
    except (ValueError, TypeError):
        return False
    size = (modulus.bit_length() + 7) // 8
    if not 0 < signature < modulus:
        return False
    digest = _SHA256_PREFIX + hashlib.sha256(message.encode("utf-8")).digest()
    expected = b"\x00\x01" + b"\xff" * (size - len(digest) - 3) + b"\x00" + digest
    return hmac.compare_digest(pow(signature, exponent, modulus).to_bytes(size, "big"), expected)


class LicenseService:
    """One license key activates one PC.

    First launch: the user's email and key are sent to the Google Apps Script
    backend with this PC's device ID. The server binds the key to that ID and
    returns a signature, which is stored in config/license.dat, encrypted so
    that only this PC can read it.

    Later launches check that file alone, so no internet is needed and a
    change of network or location makes no difference. When the server can be
    reached, check_online() additionally withdraws activations that were
    revoked or moved to another PC.

    This stops ordinary key and file sharing. It cannot stop someone who
    modifies the program itself to skip the check."""

    # Deployed Apps Script Web App URL (Deploy > New deployment > Web app,
    # "Execute as: Me", "Who has access: Anyone") — see license_backend/.
    _APPS_SCRIPT_URL = "https://script.google.com/macros/s/AKfycbyFPc48gwBQkbVTlenSE1fSmE3BSTBmZYpKh2Jx-12G4-WlHEiTlI41WWUDE6oiuuCymg/exec"
    # Apps Script has variable cold-start latency plus a redirect hop
    # (script.google.com -> script.googleusercontent.com).
    _TIMEOUT = 30

    _instance: "LicenseService | None" = None

    @classmethod
    def instance(cls) -> "LicenseService":
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    def __init__(self, store_path: Path | None = None) -> None:
        self.store_path = store_path or app_root() / "config" / "license.dat"

    def device_id(self) -> str:
        return device_service.device_id()

    # ── Local activation ──────────────────────────────────────────────────

    def load_activation(self) -> Activation | None:
        """The stored activation if it is genuine and belongs to this PC.
        Works offline. A file copied from another PC fails to decrypt, and
        its device ID and signature would not match either."""
        try:
            data = device_service.unprotect(self.store_path.read_bytes())
            activation = Activation(**json.loads(data.decode("utf-8")))
            if activation.device_id != self.device_id():
                return None
            message = signed_message(activation.device_id, activation.email, activation.key)
        except (OSError, ValueError, TypeError, device_service.DeviceError):
            return None
        return activation if verify_signature(message, activation.signature) else None

    def _save(self, activation: Activation) -> None:
        data = json.dumps(asdict(activation)).encode("utf-8")
        self.store_path.parent.mkdir(parents=True, exist_ok=True)
        self.store_path.write_bytes(device_service.protect(data))

    def clear_activation(self) -> None:
        self.store_path.unlink(missing_ok=True)

    # ── Server ────────────────────────────────────────────────────────────

    def activate(self, email: str, key: str) -> Activation:
        """Bind `key` to this PC and store the result. Raises LicenseError."""
        email, key = (email or "").strip().lower(), (key or "").strip()
        if not email or not key:
            raise LicenseError("Enter your email address and license key.")
        try:
            device = self.device_id()
            result = self.post({"action": "activate", "email": email,
                                "key": key, "deviceId": device})
            if not result.get("ok"):
                raise LicenseRejected(result.get("message") or "Activation was refused.")

            activation = Activation(email, key, device, str(result.get("signature", "")))
            if not verify_signature(signed_message(device, email, key), activation.signature):
                raise LicenseError("The license server's reply could not be verified.")
            self._save(activation)
        except device_service.DeviceError as e:
            raise LicenseError(str(e))
        except OSError as e:
            raise LicenseError(f"Could not save the activation on this PC: {e}")
        return activation

    def check_online(self, activation: Activation) -> str:
        """Ask whether the activation still stands. Returns the reason if the
        server withdrew it (and removes it here), otherwise "". Being offline
        or a server fault never withdraws anything."""
        try:
            result = self.post({"action": "check", "email": activation.email,
                                "key": activation.key, "deviceId": activation.device_id})
        except LicenseError:
            return ""
        if result.get("status") not in ("revoked", "moved"):
            return ""
        self.clear_activation()
        return result.get("message") or "This license is no longer active on this PC."

    def post(self, payload: dict) -> dict:
        """Send one request to the server. Raises LicenseError if it cannot be
        reached or does not answer in the expected form."""
        try:
            response = requests.post(self._APPS_SCRIPT_URL, json=payload, timeout=self._TIMEOUT)
            response.raise_for_status()
            result = response.json()
        except (requests.RequestException, ValueError) as e:
            raise LicenseError(
                "Could not reach the license server. Check your internet connection "
                f"and try again.\n({type(e).__name__})")
        if not isinstance(result, dict) or "status" not in result:
            raise LicenseError("The license server has not been updated for this version yet.")
        return result
