; Installeur Cadre (Inno Setup 6). Compilé par build.ps1 : le dossier build\dist\Cadre doit exister.
#define AppName "Cadre"
#define AppVersion "1.2.11"

[Setup]
AppId={{3C9A5E21-7B4D-4F68-A1E2-9D0B6C8F5A37}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher=Viisp
DefaultDirName={code:DefaultDir}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=Output
OutputBaseFilename=Cadre-Setup-{#AppVersion}
SetupIconFile=..\assets\app.ico
UninstallDisplayIcon={app}\Cadre.exe
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern

[Languages]
Name: "french"; MessagesFile: "compiler:Languages\French.isl"

[Tasks]
Name: "desktopicon"; Description: "Créer un raccourci sur le bureau"

[Files]
Source: "..\build\dist\Cadre\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion

[Icons]
; même identifiant que l'app (Viisp.Cadre) : un seul bouton dans la barre des tâches
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\Cadre.exe"; AppUserModelID: "Viisp.Cadre"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\Cadre.exe"; Tasks: desktopicon; AppUserModelID: "Viisp.Cadre"

[Run]
Filename: "{app}\Cadre.exe"; Description: "Lancer Cadre"; Flags: nowait postinstall skipifsilent
; mise à jour automatique (autoupdate.py) : l'installeur discret rouvre l'app une fois fini
Filename: "{app}\Cadre.exe"; Parameters: "{param:relaunch|}"; Flags: nowait; Check: IsUpdate

[Code]
// installer sur D (D:\Apps\<app>) quand ce disque existe, pour ne pas remplir C
function DefaultDir(Param: String): String;
begin
  if DirExists('D:\') then
    Result := 'D:\Apps\{#AppName}'
  else
    Result := ExpandConstant('{autopf}\{#AppName}');
end;

// /update=1 : installation lancée par l'app elle-même (mise à jour automatique)
function IsUpdate: Boolean;
begin
  Result := ExpandConstant('{param:update|0}') = '1';
end;
