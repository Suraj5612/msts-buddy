"""Identifies this PC and encrypts data so that only this PC can read it.

Windows only. Nothing here depends on the network, so the identity stays the
same when the user changes internet connection or location.
"""
from __future__ import annotations
import ctypes
import hashlib
import winreg
from ctypes import wintypes


class DeviceError(Exception):
    """Windows would not give us what we need to identify or encrypt."""


# ── Device identity ───────────────────────────────────────────────────────────

def _machine_guid() -> str:
    """Created by Windows at installation; changes if Windows is reinstalled."""
    try:
        with winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Cryptography", 0,
            winreg.KEY_READ | winreg.KEY_WOW64_64KEY,
        ) as key:
            return str(winreg.QueryValueEx(key, "MachineGuid")[0]).strip().lower()
    except OSError as e:
        raise DeviceError(f"Could not identify this PC: {e}")


def _smbios_uuid() -> str:
    """The motherboard's UUID from the firmware table, or "" if the board
    does not provide a real one."""
    get_table = ctypes.WinDLL("kernel32").GetSystemFirmwareTable
    get_table.argtypes = [wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]
    get_table.restype = wintypes.UINT

    provider = 0x52534D42   # 'RSMB'
    size = get_table(provider, 0, None, 0)
    if not size:
        return ""
    buffer = ctypes.create_string_buffer(size)
    if get_table(provider, 0, buffer, size) != size:
        return ""

    data = buffer.raw[8:]   # skip the RawSMBIOSData header
    offset = 0
    while offset + 4 <= len(data):
        kind, length = data[offset], data[offset + 1]
        if length < 4 or kind == 127:       # malformed / end-of-table
            break
        if kind == 1 and length >= 0x19:    # System Information
            uuid = data[offset + 8:offset + 24]
            return "" if uuid in (bytes(16), b"\xff" * 16) else uuid.hex()
        # Each structure is followed by its strings, ended by a double NUL.
        end = data.find(b"\0\0", offset + length)
        if end < 0:
            break
        offset = end + 2
    return ""


def device_id() -> str:
    """Stable identifier for this PC, e.g. DEV-3F9A…  Only a hash leaves the
    machine, never the underlying hardware values."""
    source = f"msts-am|v1|{_machine_guid()}|{_smbios_uuid()}"
    return "DEV-" + hashlib.sha256(source.encode("utf-8")).hexdigest()[:32].upper()


# ── Windows data protection (DPAPI) ───────────────────────────────────────────

class _Blob(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]


_UI_FORBIDDEN = 0x1
_LOCAL_MACHINE = 0x4      # any Windows user on this PC, but no other PC
_ENTROPY = b"MSTSActivityManager-license-v1"


def _blob(data: bytes) -> tuple[_Blob, object]:
    buffer = ctypes.create_string_buffer(data, len(data))
    return _Blob(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_char))), buffer


def _dpapi(function_name: str, data: bytes) -> bytes:
    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32")
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]

    source, _keep_source = _blob(data)
    entropy, _keep_entropy = _blob(_ENTROPY)
    result = _Blob()
    # CryptProtectData and CryptUnprotectData take the same argument layout.
    ok = getattr(crypt32, function_name)(
        ctypes.byref(source), None, ctypes.byref(entropy), None, None,
        _UI_FORBIDDEN | _LOCAL_MACHINE, ctypes.byref(result),
    )
    if not ok:
        raise DeviceError(f"Windows data protection failed ({ctypes.get_last_error()})")
    try:
        return ctypes.string_at(result.pbData, result.cbData)
    finally:
        kernel32.LocalFree(result.pbData)


def protect(data: bytes) -> bytes:
    """Encrypt so that only this Windows installation can decrypt."""
    return _dpapi("CryptProtectData", data)


def unprotect(data: bytes) -> bytes:
    """Raises DeviceError for data encrypted on another PC, or altered."""
    return _dpapi("CryptUnprotectData", data)
