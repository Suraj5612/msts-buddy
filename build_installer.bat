@echo off
rem Builds build\release\MSTSActivityManager\ (PyInstaller) and then
rem installer\output\MSTSActivityManager-Setup-<version>.exe (Inno Setup).
rem Usage:  build_installer.bat [version]      e.g.  build_installer.bat 1.3
setlocal
cd /d "%~dp0"
set VERSION=%~1
if "%VERSION%"=="" set VERSION=1.3

call venv\Scripts\activate.bat || goto :fail

echo === [1/3] Generating icon
python installer\make_icon.py || goto :fail

echo === [2/3] Building exe with PyInstaller
pyinstaller MSTSActivityManager.spec --noconfirm --clean --distpath build\release --workpath build\work || goto :fail

echo === [3/3] Compiling installer with Inno Setup
set ISCC=%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe
if not exist "%ISCC%" set ISCC=%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe
if not exist "%ISCC%" set ISCC=%ProgramFiles%\Inno Setup 6\ISCC.exe
if not exist "%ISCC%" (
    echo Inno Setup 6 not found. Install it:  winget install JRSoftware.InnoSetup
    goto :fail
)
"%ISCC%" /DAppVersion=%VERSION% installer\MSTSActivityManager.iss || goto :fail

echo.
echo Done: installer\output\MSTSActivityManager-Setup-%VERSION%.exe
exit /b 0

:fail
echo BUILD FAILED
exit /b 1
