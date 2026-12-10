; Instalador de Muse para Windows (Inno Setup 6).
; No se compila a mano: installer\build.ps1 prepara build\stage y llama a ISCC
; con /DAppVersion, /DStage y /DOutput.
;
; Se instala solo para el usuario actual, sin pedir permisos de administrador.
; Los datos del usuario (vinculación con Muse, permisos, historial) viven en
; %LOCALAPPDATA%\MuseWindows y el instalador nunca los toca; al desinstalar se
; pregunta si se borran, con "No" por defecto.

#ifndef AppVersion
  #define AppVersion "0.1.0"
#endif
#ifndef Stage
  #define Stage "..\build\stage"
#endif
#ifndef Output
  #define Output "..\dist"
#endif

#define AppName "Muse para Windows"
#define AppExe "MuseWindows.exe"
#define RunKey "Software\Microsoft\Windows\CurrentVersion\Run"
#define RunName "MuseWindows"

[Setup]
AppId={{6F0B8C52-3D0E-4B7C-9C1E-5A6D2E7B41F3}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher=Muse para Windows (comunidad)
VersionInfoVersion={#AppVersion}
DefaultDirName={localappdata}\Programs\MuseWindows
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.19041
DisableProgramGroupPage=yes
DisableDirPage=yes
DisableReadyPage=yes
DisableWelcomePage=no
ShowLanguageDialog=no
WizardStyle=modern
SetupIconFile=..\app\Assets\muse.ico
UninstallDisplayIcon={app}\{#AppExe}
UninstallDisplayName={#AppName}
Compression=lzma2/max
SolidCompression=yes
; La app se cierra desde el código de abajo (vive en la bandeja y no atiende al cierre normal).
CloseApplications=no
OutputDir={#Output}
OutputBaseFilename=MuseWindows-Setup-{#AppVersion}

[Languages]
Name: "es"; MessagesFile: "compiler:Languages\Spanish.isl"
Name: "en"; MessagesFile: "compiler:Default.isl"

[CustomMessages]
es.TaskDesktop=Crear un acceso directo en el escritorio
en.TaskDesktop=Create a desktop shortcut
es.TaskStartup=Abrir Muse al iniciar Windows, para que tu PC esté siempre disponible
en.TaskStartup=Open Muse when Windows starts, so your PC is always available
es.OpenNow=Abrir Muse ahora
en.OpenNow=Open Muse now
es.NoWebView=Muse necesita Microsoft Edge WebView2 para mostrar el chat y en este PC no está instalado.%n%nPuedes seguir con la instalación. Después, instala WebView2 desde la página de Microsoft (busca «WebView2 Runtime») y abre Muse de nuevo.
en.NoWebView=Muse needs Microsoft Edge WebView2 to show the chat, and it is not installed on this PC.%n%nYou can continue. Afterwards, install WebView2 from Microsoft's site (search for "WebView2 Runtime") and open Muse again.
es.DeleteData=¿Borrar también tus datos de Muse en este PC?%n%nSe quitaría la vinculación de este PC con Muse, tus permisos, el historial y la sesión de muse.ai. No se puede deshacer.%n%nSi piensas volver a instalar Muse, elige «No».
en.DeleteData=Also delete your Muse data on this PC?%n%nThis removes this PC's link with Muse, your permissions, the history and the muse.ai session. It cannot be undone.%n%nIf you plan to install Muse again, choose "No".

[Tasks]
Name: "desktopicon"; Description: "{cm:TaskDesktop}"
Name: "startup"; Description: "{cm:TaskStartup}"

[Files]
Source: "{#Stage}\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#AppExe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; Tasks: desktopicon

[Registry]
; La identidad con la que la app muestra sus notificaciones (la escribe la app al abrirse).
Root: HKCU; Subkey: "Software\Classes\AppUserModelId\MuseWindows.App"; Flags: dontcreatekey uninsdeletekey

[Run]
Filename: "{app}\{#AppExe}"; Description: "{cm:OpenNow}"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
; Python deja __pycache__ junto a los .py; la carpeta de la app es solo nuestra.
Type: filesandordirs; Name: "{app}"

[Code]
const
  RunKey = '{#RunKey}';
  RunName = '{#RunName}';
  WebViewClient = 'Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}';

var
  TasksShown: Boolean;

{ Cierra la app (y con ella su motor) para poder reemplazar o borrar los archivos. }
procedure CloseMuse;
var
  Code: Integer;
begin
  Exec(ExpandConstant('{sys}\taskkill.exe'), '/IM {#AppExe} /T /F', '', SW_HIDE, ewWaitUntilTerminated, Code);
  if Code = 0 then
    Sleep(1500);
end;

function HasWebView: Boolean;
var
  Version: String;
begin
  Result :=
    (RegQueryStringValue(HKLM32, 'SOFTWARE\' + WebViewClient, 'pv', Version) and (Version <> '') and (Version <> '0.0.0.0')) or
    (RegQueryStringValue(HKCU, 'Software\' + WebViewClient, 'pv', Version) and (Version <> '') and (Version <> '0.0.0.0'));
end;

function InitializeSetup: Boolean;
begin
  if not HasWebView then
    SuppressibleMsgBox(CustomMessage('NoWebView'), mbInformation, MB_OK, IDOK);
  Result := True;
end;

{ Al actualizar, la casilla de inicio con Windows muestra lo que hay ahora. }
procedure CurPageChanged(CurPageID: Integer);
begin
  if (CurPageID = wpSelectTasks) and not TasksShown then
  begin
    TasksShown := True;
    if FileExists(ExpandConstant('{app}\{#AppExe}')) then
    begin
      if RegValueExists(HKCU, RunKey, RunName) then
        WizardSelectTasks('startup')
      else
        WizardSelectTasks('!startup');
    end;
  end;
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  CloseMuse;
  Result := '';
end;

{ El mismo valor que escribe la app desde Configuración. }
procedure CurStepChanged(CurStep: TSetupStep);
begin
  if CurStep = ssPostInstall then
  begin
    if WizardIsTaskSelected('startup') then
      RegWriteStringValue(HKCU, RunKey, RunName, '"' + ExpandConstant('{app}\{#AppExe}') + '" --tray')
    else
      RegDeleteValue(HKCU, RunKey, RunName);
  end;
end;

function InitializeUninstall: Boolean;
begin
  CloseMuse;
  Result := True;
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep = usPostUninstall then
  begin
    RegDeleteValue(HKCU, RunKey, RunName);
    { En una desinstalación silenciosa nunca se borran los datos. }
    if not UninstallSilent then
      if MsgBox(CustomMessage('DeleteData'), mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES then
        DelTree(ExpandConstant('{localappdata}\MuseWindows'), True, True, True);
  end;
end;
