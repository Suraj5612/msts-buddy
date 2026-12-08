@echo off
rem Builds build\release\MSTSActivityManager\ (PyInstaller) and then
rem installer\output\MSTSActivityManager-Setup-<version>.exe (Inno Setup), then
rem installer\output\latest.json (signed update manifest) for GitHub Releases.
rem Usage:  build_installer.bat        (version comes from version.py)
setlocal
cd /d "%~dp0"

call venv\Scripts\activate.bat || goto :fail
for /f "delims=" %%v in ('python -c "from version import __version__; print(__version__)"') do set VERSION=%%v
if "%VERSION%"=="" goto :fail
echo === Building version %VERSION%

echo === [1/4] Generating icon
python installer\make_icon.py || goto :fail

echo === [2/4] Building exe with PyInstaller
pyinstaller MSTSActivityManager.spec --noconfirm --clean --distpath build\release --workpath build\work || goto :fail

echo === [3/4] Compiling installer with Inno Setup
set ISCC=%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe
if not exist "%ISCC%" set ISCC=%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe
if not exist "%ISCC%" set ISCC=%ProgramFiles%\Inno Setup 6\ISCC.exe
if not exist "%ISCC%" (
    echo Inno Setup 6 not found. Install it:  winget install JRSoftware.InnoSetup
    goto :fail
)
"%ISCC%" /DAppVersion=%VERSION% installer\MSTSActivityManager.iss || goto :fail

echo === [4/4] Signing the update manifest
python tools\make_release.py || goto :fail

echo.
echo Done: installer\output\MSTSActivityManager-Setup-%VERSION%.exe
echo       installer\output\latest.json
exit /b 0

:fail
echo BUILD FAILED
exit /b 1
