; Inno Setup script for SysVane (works with Inno Setup 6.3+ and 7).
; Build with make_installer.bat, or open this file in Inno Setup and press F9.
; Expects the PyInstaller output in dist\SysVane (made by build_exe.bat).

#ifndef AppVersion
  #define AppVersion "0.7.0"
#endif
#define AppName "SysVane"
#define AppExe "SysVane.exe"

[Setup]
; Never change AppId: it's how Windows recognises upgrades of the same app.
; (v0.7 got a new one with the rename; the [Code] section below removes an old SysDeck install.)
AppId={{26FBA65C-3E91-42A0-A0EA-97768CA0C905}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher=TheBeaf
AppPublisherURL=https://www.thebeaf.net
AppSupportURL=https://www.thebeaf.net
AppUpdatesURL=https://www.thebeaf.net
AppCopyright=Copyright (c) 2026 TheBeaf
VersionInfoVersion={#AppVersion}
VersionInfoCompany=TheBeaf
VersionInfoDescription={#AppName} Setup
DefaultDirName={autopf}\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
LicenseFile=LICENSE.txt
OutputDir=installer
OutputBaseFilename=SysVane-Setup-{#AppVersion}
SetupIconFile=sysvane.ico
UninstallDisplayIcon={app}\{#AppExe}
UninstallDisplayName={#AppName}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
; Installs for all users in Program Files; the user can choose "just for me" instead.
PrivilegesRequired=admin
PrivilegesRequiredOverridesAllowed=dialog
MinVersion=10.0.17763
CloseApplications=yes
RestartApplications=no

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
Source: "dist\SysVane\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#AppExe}"; Comment: "System monitor, cleanup, files, disk usage and more"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; Tasks: desktopicon

[Run]
; runasoriginaluser: start SysVane normally even though Setup itself ran as administrator
Filename: "{app}\{#AppExe}"; Description: "{cm:LaunchProgram,{#AppName}}"; Flags: nowait postinstall skipifsilent runasoriginaluser

[Code]
{ Before v0.7 this app was called SysDeck. If it's installed, uninstall it quietly first so there
  aren't two copies. Settings and sign-ins are kept: SysVane copies them over on first run. }
const
  OldUninstallKey = 'Software\Microsoft\Windows\CurrentVersion\Uninstall\{5B7C1E2A-9F3D-4C8E-A1B6-2D7F0E4C9A13}_is1';

function OldUninstaller(var Path: String): Boolean;
begin
  Result := RegQueryStringValue(HKLM, OldUninstallKey, 'UninstallString', Path) or
            RegQueryStringValue(HKCU, OldUninstallKey, 'UninstallString', Path);
  if Result then
    Path := RemoveQuotes(Path);
end;

procedure CurStepChanged(CurStep: TSetupStep);
var
  Path: String;
  Code: Integer;
begin
  if (CurStep = ssInstall) and OldUninstaller(Path) and FileExists(Path) then
  begin
    WizardForm.StatusLabel.Caption := 'Removing the old SysDeck version...';
    Exec(Path, '/VERYSILENT /SUPPRESSMSGBOXES /NORESTART', '', SW_HIDE, ewWaitUntilTerminated, Code);
  end;
end;
