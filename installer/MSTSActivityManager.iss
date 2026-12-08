; Inno Setup script — compiled by build_installer.bat (needs Inno Setup 6).
; Produces installer\output\MSTSActivityManager-Setup-<version>.exe

#define AppName "MSTS Activity Manager"
#ifndef AppVersion
  #define AppVersion "1.3"
#endif
#define AppExe "MSTSActivityManager.exe"
#define Publisher "Suraj Kumar Jena"
#define BuildDir "..\build\release\MSTSActivityManager"

[Setup]
; Keep this AppId fixed forever — it's how upgrades find the old install.
AppId={{6E3B9F2A-4C1D-4F7B-9A8E-2D5C7B1E0F43}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher={#Publisher}
; Per-user install: the app writes config/logs/backups/license beside its exe,
; so it must live somewhere writable without admin rights.
PrivilegesRequired=lowest
DefaultDirName={localappdata}\Programs\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
UninstallDisplayIcon={app}\{#AppExe}
SetupIconFile=app.ico
WizardStyle=modern
Compression=lzma2/max
SolidCompression=yes
OutputDir=output
OutputBaseFilename=MSTSActivityManager-Setup-{#AppVersion}
CloseApplications=yes

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[Files]
; Never ship the developer's own settings, license, logs, backups or cache.
Source: "{#BuildDir}\*"; DestDir: "{app}"; \
  Excludes: "config\*,logs\*,backups\*,cache\*"; \
  Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\{#AppExe}"
Name: "{group}\Uninstall {#AppName}"; Filename: "{uninstallexe}"
Name: "{userdesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppExe}"; Description: "{cm:LaunchProgram,{#AppName}}"; Flags: nowait postinstall skipifsilent
; In-app updates run this installer with /SILENT: start the new version after.
Filename: "{app}\{#AppExe}"; Flags: nowait; Check: WizardSilent

[UninstallDelete]
; Regenerable data only. config\ (settings + license activation) and
; backups\ are kept so a reinstall/upgrade doesn't lose them.
Type: filesandordirs; Name: "{app}\logs"
Type: filesandordirs; Name: "{app}\cache"
