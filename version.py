"""Single source of truth for the application version shown in the UI.

build_installer.bat reads it from here. Bump it for every release, and add a
matching "## <version>" section to CHANGELOG.md (shown to users as the
release notes).
"""

__version__ = "1.9"
