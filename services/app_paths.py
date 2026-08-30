from __future__ import annotations
import sys
from pathlib import Path


def app_root() -> Path:
    """Directory that config/, logs/, and backups/ live next to.

    When frozen by PyInstaller, __file__-relative paths resolve inside the
    temporary extraction dir (onefile) or a bundled internals folder
    (onedir) — neither is a stable, writable place for user data, and a
    onefile build's temp dir is deleted on exit, silently losing settings/
    logs/backups every run. Use the executable's own directory instead.
    """
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return Path(__file__).resolve().parent.parent
