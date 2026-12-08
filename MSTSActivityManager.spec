# PyInstaller spec — build with build_installer.bat (or:
#   pyinstaller MSTSActivityManager.spec --noconfirm --distpath build\release --workpath build\work)
#
# One-folder build (fast startup, no temp extraction). The app writes
# config/, logs/, backups/, cache/ next to the exe (services/app_paths.py),
# so the installer installs per-user into a writable folder.
import os

block_cipher = None

# Optional: ship UnRAR.exe in the bundle so .rar installs work on PCs
# without WinRAR (UnRAR is freely redistributable). core/activity_installer.py
# looks for it in the bundle (_internal/) first.
binaries = []
for candidate in (r"C:\Program Files\WinRAR\UnRAR.exe",
                  r"C:\Program Files (x86)\WinRAR\UnRAR.exe"):
    if os.path.exists(candidate):
        binaries.append((candidate, "."))
        break

a = Analysis(
    ["main.py"],
    pathex=[],
    binaries=binaries,
    datas=[("CHANGELOG.md", ".")],     # read by services/changelog_service.py
    hiddenimports=[],
    hookspath=[],
    runtime_hooks=[],
    excludes=["tkinter"],
    noarchive=False,
)
pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="MSTSActivityManager",
    icon="installer/app.ico",
    console=False,            # GUI app — no console window
    upx=False,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="MSTSActivityManager",
)
