; AltConvert Windows Installer Script (Inno Setup 6)
; Copyright (C) 2026 Çağatay Kendir — Licensed under AGPL-3.0-or-later

#define MyAppName "AltConvert"
#ifndef MyAppVersion
#define MyAppVersion "1.6.3"
#endif
#define MyAppPublisher "Çağatay Kendir"
#define MyAppURL "https://github.com/caca0638/AltConvert"
#define MyAppExeName "AltConvert.exe"

[Setup]
AppId={{7E8B4D21-9A14-4C3A-B25F-1F5E8C3B9D41}
AppMutex=AltConvert_SingleInstance_Mutex
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} {#MyAppVersion}
AppPublisher={#MyAppPublisher}
AppPublisherURL={#MyAppURL}
AppSupportURL={#MyAppURL}/issues
AppUpdatesURL={#MyAppURL}/releases
DefaultDirName={autopf}\{#MyAppName}
DefaultGroupName={#MyAppName}
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
LicenseFile=..\LICENSE
OutputDir=..\dist\release
OutputBaseFilename=AltConvert-v{#MyAppVersion}-win64-setup
SetupIconFile=..\assets\altconvert.ico
UninstallDisplayIcon={app}\{#MyAppExeName}
Compression=lzma2/ultra64
SolidCompression=yes
WizardStyle=modern

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"
Name: "turkish"; MessagesFile: "compiler:Languages\Turkish.isl"
Name: "spanish"; MessagesFile: "compiler:Languages\Spanish.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"
Name: "contextmenu"; Description: "Add 'Convert with AltConvert' to Windows Explorer context menu"; GroupDescription: "Windows Integration:"
Name: "autostart"; Description: "Start AltConvert minimized in system tray with Windows"; GroupDescription: "Windows Integration:"; Flags: unchecked

[Files]
Source: "..\dist\AltConvert\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"
Name: "{group}\{cm:UninstallProgram,{#MyAppName}}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon

[Registry]
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "AltConvert"; ValueData: """{app}\{#MyAppExeName}"" --minimized"; Flags: uninsdeletevalue; Tasks: autostart
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: none; ValueName: "AltConvert"; Flags: uninsdeletevalue

[Run]
Filename: "{app}\{#MyAppExeName}"; Parameters: "context-menu install"; Flags: runhidden waituntilterminated; Tasks: contextmenu
Filename: "{app}\{#MyAppExeName}"; Description: "{cm:LaunchProgram,{#StringChange(MyAppName, '&', '&&')}}"; Flags: nowait postinstall skipifsilent

[UninstallRun]
Filename: "{app}\{#MyAppExeName}"; Parameters: "context-menu uninstall"; Flags: runhidden waituntilterminated; RunOnceId: "UninstallContextMenu"
