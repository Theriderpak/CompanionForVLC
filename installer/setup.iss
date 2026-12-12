; Inno Setup script - builds a single-file, offline, per-user installer.
; Build with:  iscc /DAppVersion=1.0.0 installer\setup.iss   (build.ps1 does this)

#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif

[Setup]
AppId={{B7E3C8A1-5D4F-4C0B-9A52-7E1D2F6A9C31}
AppName=Companion for VLC
AppVersion={#AppVersion}
AppPublisher=Companion for VLC contributors
DefaultDirName={localappdata}\Programs\CompanionForVLC
DefaultGroupName=Companion for VLC
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir=..\dist\installer
OutputBaseFilename=CompanionForVLC-Setup
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
SetupIconFile=..\assets\icon.ico
UninstallDisplayIcon={app}\CompanionForVLC.exe
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
UninstallDisplayName=Companion for VLC

[Tasks]
Name: "autostart"; Description: "Start Companion for VLC when Windows starts"

[Files]
; the app (PyInstaller one-folder build)
Source: "..\dist\CompanionForVLC\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
; bundled ffmpeg / ffprobe (offline: nothing is downloaded at install time)
Source: "..\vendor\*"; DestDir: "{app}\ffmpeg"; Flags: ignoreversion
Source: "..\LICENSE"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\THIRD_PARTY_NOTICES.md"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
; Launching it again while it runs opens the small control window.
Name: "{autoprograms}\Companion for VLC"; Filename: "{app}\CompanionForVLC.exe"

[Registry]
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "CompanionForVLC"; ValueData: """{app}\CompanionForVLC.exe"""; Flags: uninsdeletevalue; Tasks: autostart

[Run]
Filename: "{app}\CompanionForVLC.exe"; Description: "Start Companion for VLC now"; Flags: nowait postinstall skipifsilent

[Code]
procedure StopApp();
var
  rc: Integer;
begin
  Exec('taskkill.exe', '/IM CompanionForVLC.exe /F', '', SW_HIDE, ewWaitUntilTerminated, rc);
end;

function InitializeSetup(): Boolean;
begin
  StopApp();  { so upgrades can replace the running program }
  Result := True;
end;

function InitializeUninstall(): Boolean;
begin
  StopApp();
  Result := True;
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep = usPostUninstall then
  begin
    if MsgBox('Also delete your settings (seek bar calibration)?', mbConfirmation, MB_YESNO) = IDYES then
      DelTree(ExpandConstant('{userappdata}\CompanionForVLC'), True, True, True);
  end;
end;
