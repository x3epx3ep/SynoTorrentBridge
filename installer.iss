; build_installer.ps1 passes syno_bridge.__version__ via /DVersion.
#ifndef Version
  #error Version required
#endif
#define App "SynoTorrentBridge"
#ifdef Smoke
  #define Product "SynoTorrentBridge-Sandbox"
#else
  #define Product App
#endif

[Setup]
AppId={#Product}.User
AppName={#Product}
AppVersion={#Version}
AppPublisher=x3epx3ep
AppPublisherURL=https://github.com/x3epx3ep/SynoTorrentBridge
DefaultDirName={localappdata}\Programs\{#Product}
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
MinVersion=10.0
DisableProgramGroupPage=yes
DisableDirPage=auto
UsePreviousTasks=yes
WizardStyle=modern
SetupIconFile=icon.ico
UninstallDisplayIcon={app}\{#App}.exe
OutputDir=dist
OutputBaseFilename={#Product}-Setup-{#Version}
VersionInfoVersion={#Version}.0
Compression=lzma2/fast
SolidCompression=yes
ChangesAssociations=yes
CloseApplications=no
RestartApplications=no
SetupMutex={#Product}.Installer

[Languages]
Name: "ru"; MessagesFile: "compiler:Languages\Russian.isl"
Name: "en"; MessagesFile: "compiler:Default.isl"

[CustomMessages]
ru.Open=Открыть настройки SynoTorrentBridge
en.Open=Open SynoTorrentBridge settings
ru.Associate=Открывать magnet-ссылки и файлы .torrent в SynoTorrentBridge
en.Associate=Open magnet links and .torrent files with SynoTorrentBridge
ru.Monitor=Запускать монитор загрузок при входе в Windows
en.Monitor=Start the download monitor at sign-in
ru.Menu=Добавить «Отправить на Synology» в меню файлов .torrent
en.Menu=Add "Send to Synology" to the .torrent context menu
ru.Send=Отправить на Synology
en.Send=Send to Synology
ru.Wipe=Удалить также настройки NAS, сохранённый пароль и журналы?
en.Wipe=Also delete NAS settings, saved password and logs?
ru.Failure=Не удалось настроить интеграцию с Windows. Проверьте настройки программы.
en.Failure=Windows integration failed. Check the application settings.
ru.Busy=Закройте SynoTorrentBridge и повторите попытку.
en.Busy=Close SynoTorrentBridge and try again.

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"
Name: "context"; Description: "{cm:Menu}"
#ifndef Smoke
Name: "associate"; Description: "{cm:Associate}"; Check: Fresh
Name: "monitor"; Description: "{cm:Monitor}"; Check: Fresh and MonitorEnabled
Name: "monitor"; Description: "{cm:Monitor}"; Flags: unchecked; Check: Fresh and not MonitorEnabled
#endif

[Files]
Source: "dist\{#App}.exe"; DestDir: "{app}"; Flags: ignoreversion
Source: "LICENSE"; DestDir: "{app}"; Flags: ignoreversion

[INI]
Filename: "{app}\bridge-install.ini"; Section: "Install"; Key: "Version"; String: "{#Version}"; Flags: uninsdeleteentry uninsdeletesectionifempty

[UninstallDelete]
Type: files; Name: "{app}\bridge-install.ini"

[Icons]
Name: "{userprograms}\{#Product}"; Filename: "{app}\{#App}.exe"; Parameters: "--settings"
Name: "{userdesktop}\{#Product}"; Filename: "{app}\{#App}.exe"; Parameters: "--settings"; Tasks: desktopicon

[InstallDelete]
Type: files; Name: "{userdesktop}\{#Product}.lnk"; Tasks: not desktopicon

[Registry]
Root: HKCU; Subkey: "Software\Classes\SystemFileAssociations\.torrent\shell\{#Product}"; Flags: deletekey; Tasks: not context
Root: HKCU; Subkey: "Software\Classes\SystemFileAssociations\.torrent\shell\{#Product}"; ValueType: string; ValueData: "{cm:Send}"; Tasks: context; Flags: uninsdeletekey
Root: HKCU; Subkey: "Software\Classes\SystemFileAssociations\.torrent\shell\{#Product}"; ValueType: string; ValueName: "Icon"; ValueData: """{app}\{#App}.exe"",0"; Tasks: context
Root: HKCU; Subkey: "Software\Classes\SystemFileAssociations\.torrent\shell\{#Product}\command"; ValueType: string; ValueData: """{app}\{#App}.exe"" ""%1"""; Tasks: context

#ifndef Smoke
[Run]
Filename: "{app}\{#App}.exe"; Parameters: "--monitor"; Flags: nowait runhidden; Check: MonitorEnabled
Filename: "{app}\{#App}.exe"; Parameters: "--settings"; Description: "{cm:Open}"; Flags: nowait postinstall skipifsilent
Filename: "{app}\{#App}.exe"; Parameters: "--settings"; Flags: nowait; Check: AutoUpdate
#endif

[Code]
function Fresh: Boolean;
begin
  Result := not RegKeyExists(HKCU, 'Software\Microsoft\Windows\CurrentVersion\Uninstall\{#Product}.User_is1');
end;

function AutoUpdate: Boolean;
begin
  Result := WizardSilent and (ExpandConstant('{param:UPDATE|0}') = '1');
end;

function MonitorEnabled: Boolean;
begin
  Result := RegValueExists(HKCU, 'Software\Microsoft\Windows\CurrentVersion\Run', 'SynoTorrentBridgeMonitor');
end;

var Upgrade: Boolean;

function SetProcessEnv(Name, Value: String): Boolean;
  external 'SetEnvironmentVariableW@kernel32.dll stdcall';

function Helper(Params: String): Boolean;
var Code: Integer;
begin
  { Older apps launch Setup from a PyInstaller onefile process. Its temporary
    runtime can vanish before --setup-stop, --setup-configure or [Run]. }
  if not SetProcessEnv('PYINSTALLER_RESET_ENVIRONMENT', '1') then begin
    Log('Could not isolate the PyInstaller environment');
    Result := False;
    exit;
  end;
  Result := Exec(ExpandConstant('{app}\{#App}.exe'), Params, '', SW_HIDE, ewWaitUntilTerminated, Code) and (Code = 0);
end;

function OpenForWrite(Path: String; Access, Sharing, Security, Creation, Flags, Template: LongWord): Integer;
  external 'CreateFileW@kernel32.dll stdcall';
function ReleaseFile(Handle: Integer): Boolean;
  external 'CloseHandle@kernel32.dll stdcall';

function StopAndWait: Boolean;
var Exe: String; I, Handle: Integer;
begin
  Exe := ExpandConstant('{app}\{#App}.exe');
  Result := True;
  if not FileExists(Exe) then exit;
  Result := False;
  if FileExists(ExpandConstant('{app}\bridge-install.ini')) then
    if not Helper('--setup-stop') then exit;
  { The onefile bootloader can outlive the Tk process. Wait for the image itself. }
  for I := 1 to 150 do begin
    Handle := OpenForWrite(Exe, $40000000, 7, 0, 3, 0, 0);
    if Handle <> -1 then begin
      ReleaseFile(Handle);
      Result := True;
      exit;
    end;
    Sleep(100);
  end;
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  Result := '';
  Upgrade := not Fresh;
  if not StopAndWait then Result := CustomMessage('Busy');
end;

#ifndef Smoke
procedure CurStepChanged(Step: TSetupStep);
var Params: String;
begin
  if Step <> ssPostInstall then exit;
  Params := '--setup-configure';
  if Upgrade then Params := Params + ' preserve'
  else begin
    if WizardIsTaskSelected('associate') then Params := Params + ' associate';
    if WizardIsTaskSelected('monitor') then Params := Params + ' monitor';
  end;
  if not Helper(Params) then SuppressibleMsgBox(CustomMessage('Failure'), mbError, MB_OK, IDOK);
end;

#endif

procedure CurUninstallStepChanged(Step: TUninstallStep);
var Folder: String;
begin
  if Step <> usUninstall then exit;
  if not StopAndWait then begin
    SuppressibleMsgBox(CustomMessage('Busy'), mbError, MB_OK, IDOK);
    Abort;
  end;
#ifndef Smoke
  if FileExists(ExpandConstant('{app}\{#App}.exe')) then
    if not Helper('--setup-remove') then begin
      SuppressibleMsgBox(CustomMessage('Failure'), mbError, MB_OK, IDOK);
      Abort;
    end;
  if SuppressibleMsgBox(CustomMessage('Wipe'), mbConfirmation, MB_YESNO or MB_DEFBUTTON2, IDNO) = IDYES then begin
    Folder := ExpandConstant('{userappdata}\{#App}\');
    DeleteFile(Folder + 'config.json');
    DeleteFile(Folder + 'config.lock');
    DeleteFile(Folder + 'monitor_state.json');
    DeleteFile(Folder + 'bridge.log');
    DeleteFile(Folder + 'bridge.log.1');
    DeleteFile(Folder + 'bridge.log.2');
    DeleteFile(Folder + 'bridge.log.3');
    RemoveDir(Folder);
  end;
#endif
end;
