; EchoNote — Local Qwen3-ASR Meeting Studio Windows Installer Script (Inno Setup 7)

#define MyAppName "EchoNote"
#ifndef MyAppVersion
  #define MyAppVersion "1.0.0"
#endif
#define MyAppPublisher "EchoNote"
#define MyAppURL "https://github.com/DancingLi/EchoNote"
#define MyAppDescription "Local Qwen3-ASR Meeting Transcription & AI Summarization Studio"
#define MyAppExeName "EchoNote.exe"
#define MyAppUserModelID "EchoNote.Studio.Desktop"

[Setup]
AppId={{7E8F3B92-9A41-4F2C-B3E6-81D2C4A95F10}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} {#MyAppVersion}
AppPublisher={#MyAppPublisher}
AppPublisherURL={#MyAppURL}
AppSupportURL={#MyAppURL}/issues
AppUpdatesURL={#MyAppURL}/releases
AppMutex=EchoNoteStudioAppMutex
CloseApplications=force
RestartApplications=yes
DefaultDirName={autopf}\{#MyAppName}
DefaultGroupName={#MyAppName}
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
AllowNoIcons=yes
OutputDir=..\dist
OutputBaseFilename=EchoNote-Setup-{#MyAppVersion}
SetupIconFile=..\assets\echonote.ico
UninstallDisplayIcon={app}\{#MyAppExeName}
UninstallDisplayName={#MyAppName} — Qwen3-ASR Meeting Studio
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
DisableProgramGroupPage=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
VersionInfoVersion={#MyAppVersion}.0
VersionInfoDescription={#MyAppDescription}
VersionInfoProductName={#MyAppName}

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "Create a &Desktop shortcut"; GroupDescription: "Additional shortcuts:"; Flags: checkedonce

[Files]
Source: "stage\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; IconFilename: "{app}\assets\echonote.ico"; AppUserModelID: "{#MyAppUserModelID}"; Comment: "{#MyAppDescription}"
Name: "{autoprograms}\{#MyAppName} (Browser Mode)"; Filename: "{app}\{#MyAppExeName}"; Parameters: "--browser"; IconFilename: "{app}\assets\echonote.ico"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; IconFilename: "{app}\assets\echonote.ico"; AppUserModelID: "{#MyAppUserModelID}"; Tasks: desktopicon; Comment: "{#MyAppDescription}"

[Registry]
; Clean up user-enabled Windows startup entry automatically on uninstall (never forces auto-start on install)
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: none; ValueName: "{#MyAppName}"; Flags: uninsdeletevalue

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "Launch {#MyAppName}"; Flags: nowait postinstall skipifsilent
Filename: "{app}\{#MyAppExeName}"; Flags: nowait; Check: ShouldAutoLaunchAfterUpdate

[Code]
const
  WM_ECHONOTE_QUIT = $8066;

function ShouldAutoLaunchAfterUpdate: Boolean;
begin
  Result := ExpandConstant('{param:AUTOSTART|0}') = '1';
end;

procedure CloseRunningTrayInstance;
var
  TrayHwnd: HWND;
  WaitCount: Integer;
begin
  TrayHwnd := FindWindowByClassName('EchoNoteTrayControlWindow');
  if TrayHwnd <> 0 then
  begin
    PostMessage(TrayHwnd, WM_ECHONOTE_QUIT, 0, 0);
    WaitCount := 0;
    while CheckForMutexes('EchoNoteStudioAppMutex') and (WaitCount < 30) do
    begin
      Sleep(200);
      WaitCount := WaitCount + 1;
    end;
  end;
end;

function InitializeSetup(): Boolean;
begin
  CloseRunningTrayInstance;
  Result := True;
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  CloseRunningTrayInstance;
  Result := '';
end;

function InitializeUninstall(): Boolean;
begin
  CloseRunningTrayInstance;
  Result := True;
end;

