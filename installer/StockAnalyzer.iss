; Inno Setup script for a per-user install of Stock Analyzer: no
; administrator rights, installed under %LOCALAPPDATA%\Programs.
; Built by scripts\build_installer.ps1, which passes the version and the
; folder PyInstaller produced:
;   ISCC.exe /DAppVersion=4.24.0 /DSourceDir=<dist\StockAnalyzer> /DOutputDir=<folder> StockAnalyzer.iss
; Settings live in %APPDATA%\StockAnalyzer and the working folder is chosen
; by the user, so updating or uninstalling never touches either.

#ifndef AppVersion
  #error Pass /DAppVersion=X.Y.Z
#endif
#ifndef SourceDir
  #error Pass /DSourceDir=<the PyInstaller output folder>
#endif
#ifndef OutputDir
  #define OutputDir "..\dist-installer"
#endif

#define AppName "Stock Analyzer"
#define AppExe "StockAnalyzer.exe"

[Setup]
; Keep this id: Windows uses it to find the installed program on update.
AppId={{6B1F3E2A-8C4D-4E8B-9A57-2D3C4B5A6E71}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher=StockAnalyzer
DefaultDirName={localappdata}\Programs\StockAnalyzer
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
OutputDir={#OutputDir}
OutputBaseFilename=StockAnalyzer-{#AppVersion}-setup
SetupIconFile=..\src\gui\assets\app.ico
UninstallDisplayIcon={app}\{#AppExe}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
CloseApplications=yes
VersionInfoVersion={#AppVersion}

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[Files]
; The old version's files are removed first, so nothing stale is left
; behind when a library is dropped from the build.
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[InstallDelete]
Type: filesandordirs; Name: "{app}\_internal"

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\{#AppExe}"
Name: "{group}\{cm:UninstallProgram,{#AppName}}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppExe}"; Description: "{cm:LaunchProgram,{#AppName}}"; Flags: nowait postinstall skipifsilent
