; Setup per Windows di ShioriShift (Inno Setup 6).
; Installa la cartella creata da PyInstaller (dist\ShioriShift) e mette accanto all'eseguibile «installed.ini»:
; con quel file ShioriShift tiene i dati (modelli, memoria, impostazioni, log) in %LOCALAPPDATA%\ShioriShift,
; separati dal programma, così aggiornare o disinstallare non li tocca. La versione portabile (.zip) non lo ha
; e continua a tenere i dati accanto al programma.
;
; Build:  iscc /DAppVersion=1.2.0 /DTag=v1.2.0 installer\ShioriShift.iss
;         (dopo «pyinstaller ShioriShift.spec»; oppure: .\build.ps1 -Installer)

#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif
#ifndef Tag
  #define Tag "v" + AppVersion
#endif
#ifndef SourceDir
  #define SourceDir "..\dist\ShioriShift"
#endif
#ifndef OutputDir
  #define OutputDir ".."
#endif

[Setup]
; AppId identifica il programma per aggiornamenti e disinstallazione: non cambiarlo mai
AppId={{EF6EA0A2-0690-4CE1-B3E8-A4D5A9FFE713}
AppName=ShioriShift
AppVersion={#AppVersion}
AppVerName=ShioriShift {#AppVersion}
VersionInfoVersion={#AppVersion}
AppPublisher=LainX84
AppPublisherURL=https://github.com/LainX84/ShioriShift
AppSupportURL=https://github.com/LainX84/ShioriShift/issues
AppUpdatesURL=https://github.com/LainX84/ShioriShift/releases
AppCopyright=ShioriShift by LainX84 - GPL-3.0
; Per l'utente corrente (nessun diritto di amministratore) in %LOCALAPPDATA%\Programs\ShioriShift;
; il setup permette anche l'installazione per tutti gli utenti in Program Files.
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
DefaultDirName={autopf}\ShioriShift
DisableProgramGroupPage=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
LicenseFile=..\LICENSE
SetupIconFile=..\app\resources\icon.ico
UninstallDisplayIcon={app}\ShioriShift.exe
UninstallDisplayName=ShioriShift {#AppVersion}
WizardStyle=modern
Compression=lzma2/max
SolidCompression=yes
; chiude ShioriShift se è aperto durante un aggiornamento
CloseApplications=yes
RestartApplications=no
OutputDir={#OutputDir}
OutputBaseFilename=ShioriShift-{#Tag}-windows-x64-setup

[Languages]
Name: "italian"; MessagesFile: "compiler:Languages\Italian.isl"
Name: "english"; MessagesFile: "compiler:Default.isl"

[CustomMessages]
italian.DeleteData=Eliminare anche i dati di ShioriShift (modelli scaricati, memoria di traduzione, contesti, impostazioni e log) in:%n%n%1%n%nI modelli possono occupare molti GB. Scegli «No» per conservarli e ritrovarli reinstallando.
english.DeleteData=Also delete ShioriShift's data (downloaded models, translation memory, story contexts, settings and logs) in:%n%n%1%n%nModels can take up many GB. Choose "No" to keep them for a later reinstall.

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[INI]
; segnale per app\paths.py: versione installata, dati in %LOCALAPPDATA%\ShioriShift
Filename: "{app}\installed.ini"; Section: "ShioriShift"; Key: "version"; String: "{#AppVersion}"

[Icons]
Name: "{autoprograms}\ShioriShift"; Filename: "{app}\ShioriShift.exe"
Name: "{autodesktop}\ShioriShift"; Filename: "{app}\ShioriShift.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\ShioriShift.exe"; Description: "{cm:LaunchProgram,ShioriShift}"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
Type: files; Name: "{app}\installed.ini"
Type: dirifempty; Name: "{app}"

[Code]
// Alla disinstallazione chiede se eliminare anche i dati (predefinito: no). In modalità silenziosa li conserva.
procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  DataDir: String;
begin
  if CurUninstallStep = usPostUninstall then
  begin
    DataDir := ExpandConstant('{localappdata}\ShioriShift');
    if DirExists(DataDir) and not UninstallSilent() then
      if MsgBox(FmtMessage(CustomMessage('DeleteData'), [DataDir]), mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES then
        DelTree(DataDir, True, True, True);
  end;
end;
