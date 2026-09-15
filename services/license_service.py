from __future__ import annotations
import requests


class LicenseError(Exception):
    """Raised with a user-facing message when a license key fails to
    validate — invalid key, revoked key, already active elsewhere, or the
    license server / geolocation lookup couldn't be reached."""


class LicenseService:
    """Validates the user's license key against the Google Apps Script
    backend on every app launch — this is a paid tool, so there is
    deliberately no local persistence of a "logged in" state; the key must
    be re-entered and re-validated each time (see ui/license_dialog.py).

    A key is bound to the location it's first activated from (approximate,
    via IP geolocation) and rejected if reused far from that location, to
    discourage one purchased key being shared between people in different
    places. This is friction against casual sharing, not real DRM: IP
    geolocation is only accurate to city block at best, coordinates are
    trusted as reported by the client, and a determined user could spoof
    them — but it raises the bar for the common "share the key with a
    friend" case."""

    # Deployed Apps Script Web App URL (Deploy > New deployment > Web app,
    # "Execute as: Me", "Who has access: Anyone") — see license_backend/.
    _APPS_SCRIPT_URL = "https://script.google.com/macros/s/AKfycbyFPc48gwBQkbVTlenSE1fSmE3BSTBmZYpKh2Jx-12G4-WlHEiTlI41WWUDE6oiuuCymg/exec"
    _TIMEOUT = 10
    # Apps Script has variable cold-start latency plus a redirect hop
    # (script.google.com -> script.googleusercontent.com), so this needs
    # more headroom than the plain geolocation GETs above.
    _APPS_SCRIPT_TIMEOUT = 25

    _instance: "LicenseService | None" = None

    @classmethod
    def instance(cls) -> "LicenseService":
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    def validate(self, key: str) -> None:
        """Raises LicenseError on any failure; returns normally on success."""
        key = (key or "").strip()
        if not key:
            raise LicenseError("Enter your license key.")

        location = self._get_location()
        payload = {"key": key, "lat": location["lat"], "lon": location["lon"], "ip": location["ip"]}

        try:
            resp = requests.post(self._APPS_SCRIPT_URL, json=payload, timeout=self._APPS_SCRIPT_TIMEOUT)
            resp.raise_for_status()
            result = resp.json()
        except (requests.RequestException, ValueError) as e:
            raise LicenseError(f"Could not reach the license server: {e}")

        if not result.get("valid"):
            raise LicenseError(result.get("message") or "Invalid license key.")

    def _get_location(self) -> dict:
        """Try ipapi.co first, falling back to geojs.io if it's unreachable
        or rate-limited (both offer only a limited free tier, and every
        launch of every customer's copy calls this). Both are HTTPS-only —
        plain-HTTP lookups (e.g. ip-api.com) get silently dropped by a lot
        of home/corporate firewalls that block outbound port 80 while
        leaving 443 open, which shows up as a confusing connect timeout."""
        last_error: Exception | None = None
        for lookup in (self._lookup_ipapi_co, self._lookup_geojs_io):
            try:
                return lookup()
            except LicenseError as e:
                last_error = e
        raise last_error or LicenseError("Could not determine your location.")

    def _lookup_ipapi_co(self) -> dict:
        try:
            resp = requests.get("https://ipapi.co/json/", timeout=self._TIMEOUT)
            resp.raise_for_status()
            data = resp.json()
        except (requests.RequestException, ValueError) as e:
            raise LicenseError(f"Could not determine your location: {e}")

        if data.get("error") or "latitude" not in data or "longitude" not in data:
            raise LicenseError("Could not determine your location.")
        return {"lat": data["latitude"], "lon": data["longitude"], "ip": data.get("ip", "")}

    def _lookup_geojs_io(self) -> dict:
        try:
            resp = requests.get("https://get.geojs.io/v1/ip/geo.json", timeout=self._TIMEOUT)
            resp.raise_for_status()
            data = resp.json()
        except (requests.RequestException, ValueError) as e:
            raise LicenseError(f"Could not determine your location: {e}")

        try:
            lat = float(data["latitude"])
            lon = float(data["longitude"])
        except (KeyError, TypeError, ValueError):
            raise LicenseError("Could not determine your location.")
        return {"lat": lat, "lon": lon, "ip": data.get("ip", "")}
