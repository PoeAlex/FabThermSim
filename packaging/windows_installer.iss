; Per-User Inno Setup 6 installer script for FabThermSim (no Admin rights required)

#ifndef AppVersion
  #define AppVersion "0.2.5"
#endif
#ifndef DistDir
  #define DistDir "..\dist\FabThermSim"
#endif
#ifndef OutDir
  #define OutDir "..\desktop_out"
#endif

[Setup]
AppId={{8F3B4D1E-6C2A-4D95-9E71-FAB7E1258100}
AppName=FabThermSim
AppVersion={#AppVersion}
AppPublisher=PoeAlex
AppPublisherURL=https://github.com/PoeAlex/FabThermSim
AppSupportURL=https://github.com/PoeAlex/FabThermSim/issues
AppUpdatesURL=https://github.com/PoeAlex/FabThermSim/releases
DefaultDirName={autopf}\FabThermSim
DefaultGroupName=FabThermSim
DisableProgramGroupPage=yes
LicenseFile=..\LICENSE
OutputDir={#OutDir}
OutputBaseFilename=FabThermSim-v{#AppVersion}-Windows-x64-Setup
SetupIconFile=..\assets\fabthermsim.ico
UninstallDisplayIcon={app}\FabThermSim.exe
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
Compression=lzma2/ultra64
SolidCompression=yes
WizardStyle=modern
ChangesAssociations=yes

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"
Name: "german"; MessagesFile: "compiler:Languages\German.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked
Name: "assoc_ipc2581"; Description: "Associate .ipc2581 and .cvg files with FabThermSim (per-user)"; GroupDescription: "File associations:"; Flags: unchecked

[Files]
Source: "{#DistDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\FabThermSim"; Filename: "{app}\FabThermSim.exe"
Name: "{autodesktop}\FabThermSim"; Filename: "{app}\FabThermSim.exe"; Tasks: desktopicon

[Registry]
; Optional per-user HKCU associations only for .ipc2581 and .cvg (never hijack .xml/.zip)
Root: HKA; Subkey: "Software\Classes\.ipc2581\OpenWithProgids"; ValueType: string; ValueName: "FabThermSim.Board"; ValueData: ""; Flags: uninsdeletevalue; Tasks: assoc_ipc2581
Root: HKA; Subkey: "Software\Classes\.cvg\OpenWithProgids"; ValueType: string; ValueName: "FabThermSim.Board"; ValueData: ""; Flags: uninsdeletevalue; Tasks: assoc_ipc2581
Root: HKA; Subkey: "Software\Classes\FabThermSim.Board"; ValueType: string; ValueName: ""; ValueData: "IPC-2581 PCB Design"; Flags: uninsdeletekey; Tasks: assoc_ipc2581
Root: HKA; Subkey: "Software\Classes\FabThermSim.Board\DefaultIcon"; ValueType: string; ValueName: ""; ValueData: "{app}\FabThermSim.exe,0"; Tasks: assoc_ipc2581
Root: HKA; Subkey: "Software\Classes\FabThermSim.Board\shell\open\command"; ValueType: string; ValueName: ""; ValueData: """{app}\FabThermSim.exe"" ""%1"""; Tasks: assoc_ipc2581

[Run]
Filename: "{app}\FabThermSim.exe"; Description: "{cm:LaunchProgram,FabThermSim}"; Flags: nowait postinstall skipifsilent
