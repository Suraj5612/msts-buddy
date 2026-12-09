"""Write access to the MSTS folder, and restarting the app as administrator.

MSTS is often installed under C:\\Program Files (x86), which only programs
running as administrator may write to. The app itself installs per user and
runs without admin rights, so saving a consist, installing an activity or
fixing stock there fails with "Permission denied". These helpers detect that
and relaunch the app elevated (Windows shows its UAC prompt).
"""
from __future__ import annotations

import ctypes
import os
import subprocess
import sys
import uuid
from pathlib import Path


def is_admin() -> bool:
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except (AttributeError, OSError):
        return False


def _can_write_in(folder: Path) -> bool:
    # os.access() is unreliable on Windows (it ignores ACLs), so actually
    # create and remove a file.
    probe = folder / f".msts_manager_write_test_{uuid.uuid4().hex}"
    try:
        with open(probe, "w", encoding="ascii") as f:
            f.write("x")
        probe.unlink()
        return True
    except OSError:
        return False


def msts_folder_writable(msts_root: str | Path) -> bool:
    """True when the app may write in the MSTS folder. Checks TRAINS\\CONSISTS
    (where consists are saved) when it exists, else the MSTS root itself."""
    root = Path(msts_root)
    if not root.is_dir():
        return True   # nothing to check; settings validation reports this
    target = root
    for name in ("TRAINS", "CONSISTS"):
        match = next((p for p in target.iterdir()
                      if p.is_dir() and p.name.upper() == name), None) if target.is_dir() else None
        if match is None:
            break
        target = match
    return _can_write_in(target)


def relaunch_as_admin() -> bool:
    """Start a new elevated copy of the app. True if Windows started it (the
    user accepted the UAC prompt); the caller should then quit this copy."""
    if getattr(sys, "frozen", False):
        exe, args = sys.executable, sys.argv[1:]
    else:
        exe, args = sys.executable, [os.path.abspath(sys.argv[0]), *sys.argv[1:]]
    params = subprocess.list2cmdline(args)
    try:
        rc = ctypes.windll.shell32.ShellExecuteW(None, "runas", exe, params, None, 1)
    except (AttributeError, OSError):
        return False
    return rc > 32   # ShellExecuteW returns <= 32 on failure or UAC "No"
