; Inno Setup script for Media Downloader Ultra.
;
; Prerequisites:
;   1. Build the app with PyInstaller first (see packaging/build.spec).
;   2. Install Inno Setup 6+: https://jrsoftware.org/isdl.php
;
; Build (run from the repository root or the packaging folder):
;   iscc packaging\installer.iss
; To set the version from the command line instead of editing this file:
;   iscc /DAppVersion=0.2.0 packaging\installer.iss
;
; Output: packaging\Output\MediaDownloaderUltra-<version>-Setup.exe
;
; Before shipping:
;   - Make AppVersion match constants.__version__ (the only other place
;     the version is written).
;   - Check AppPublisher and AppURL below (set to the GitHub project).
;   - Put a plain-text LICENSE.txt in the repository root (shown on the
;     licence page; the page is skipped if the file is missing).
;   - Sign the output exe with signtool.exe if you have a certificate.

#ifndef AppVersion
  #define AppVersion "0.1.0"
#endif
#define AppName "Media Downloader Ultra"
#define AppPublisher "isomerph"
#define AppURL "https://github.com/isomerph/Media-Downloader"
#define AppExeName "MediaDownloaderUltra.exe"
#define BuildDir "dist\MediaDownloaderUltra"
#define IconFile "..\assets\ICON.ico"

[Setup]
; Unique application identifier. DO NOT change this between releases -
; changing it turns an upgrade into a second install.
AppId={8B7D3F2A-3E1A-4F5B-A3C4-6D2E1F0A9C7B}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher={#AppPublisher}
AppPublisherURL={#AppURL}
AppSupportURL={#AppURL}
AppUpdatesURL={#AppURL}
DefaultDirName={autopf}\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
#ifexist "..\LICENSE.txt"
LicenseFile=..\LICENSE.txt
#endif
OutputDir=Output
OutputBaseFilename=MediaDownloaderUltra-{#AppVersion}-Setup
SetupIconFile={#IconFile}
UninstallDisplayIcon={app}\{#AppExeName}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
; Per-user install by default (no admin prompt); the dialog lets the
; user choose an all-users install instead.
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
ArchitecturesInstallIn64BitMode=x64compatible
; Needed because of the file associations (.urls here, .torrent through the app's own setup).
ChangesAssociations=yes

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; \
    GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked
Name: "autostart"; Description: "Start with Windows (minimised to the tray, so browser downloads always work)"; \
    GroupDescription: "Default download manager:"

[Files]
; Main app bundle from PyInstaller (GUI exe, mdu-cli.exe and libraries).
Source: "{#BuildDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
; Offline documentation. Skipped quietly if a file does not exist yet.
Source: "..\README.md";    DestDir: "{app}"; Flags: ignoreversion skipifsourcedoesntexist
Source: "..\CHANGELOG.md"; DestDir: "{app}"; Flags: ignoreversion skipifsourcedoesntexist
Source: "..\LICENSE.txt";  DestDir: "{app}"; Flags: ignoreversion skipifsourcedoesntexist

[Icons]
Name: "{group}\{#AppName}";           Filename: "{app}\{#AppExeName}"
Name: "{group}\Uninstall {#AppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#AppName}";     Filename: "{app}\{#AppExeName}"; \
    Tasks: desktopicon

[Registry]
; .urls files (text files with one URL per line) open in the app.
; Batch job files (*.jobs.json) are NOT registered here: Windows only
; looks at the last extension (".json"), so a ".jobs.json" association
; never matches and registering ".json" would hijack every JSON file.
; Open a job file with "Open with" or drag it onto the window / exe;
; the app reads it through its command-line handling.
Root: HKA; Subkey: "Software\Classes\.urls\OpenWithProgids"; \
    ValueType: string; ValueName: "MediaDownloaderUltra.urls"; \
    ValueData: ""; Flags: uninsdeletevalue
Root: HKA; Subkey: "Software\Classes\MediaDownloaderUltra.urls"; \
    ValueType: string; ValueName: ""; ValueData: "URL list"; \
    Flags: uninsdeletekey
Root: HKA; Subkey: "Software\Classes\MediaDownloaderUltra.urls\DefaultIcon"; \
    ValueType: string; ValueName: ""; ValueData: "{app}\{#AppExeName},0"
Root: HKA; Subkey: "Software\Classes\MediaDownloaderUltra.urls\shell\open\command"; \
    ValueType: string; ValueName: ""; ValueData: """{app}\{#AppExeName}"" ""%1"""

; Start with Windows: the same value the app's own "Make this my default" writes, so the two never disagree.
Root: HKA; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; \
    ValueType: string; ValueName: "MediaDownloaderUltra"; \
    ValueData: """{app}\{#AppExeName}"" --background"; Flags: uninsdeletevalue; Tasks: autostart
; Everything the app's "Make this my default" adds (magnet links, .torrent files, mdu://) is removed on uninstall.
Root: HKA; Subkey: "Software\Classes\MediaDownloaderUltra.Url"; Flags: dontcreatekey uninsdeletekey
Root: HKA; Subkey: "Software\Classes\MediaDownloaderUltra.Torrent"; Flags: dontcreatekey uninsdeletekey
Root: HKA; Subkey: "Software\MediaDownloaderUltra"; Flags: dontcreatekey uninsdeletekey
Root: HKA; Subkey: "Software\RegisteredApplications"; ValueName: "MediaDownloaderUltra"; \
    Flags: dontcreatekey uninsdeletevalue

[Run]
Filename: "{app}\{#AppExeName}"; \
    Description: "{cm:LaunchProgram,{#StringChange(AppName, '&', '&&')}}"; \
    Flags: nowait postinstall skipifsilent

[UninstallRun]
; Remove the link/file-type handlers, autostart entry and browser host registration the app wrote.
Filename: "{app}\{#AppExeName}"; Parameters: "--unregister-defaults"; \
    Flags: runhidden skipifdoesntexist; RunOnceId: "MduUnregisterDefaults"

[Code]
{ The app keeps its data directly in the user's profile folder
  (C:\Users\<name>\.ytdlp_gui_*), NOT in AppData, so the files are
  removed from {%USERPROFILE}. Data is only deleted if the user says
  yes; a silent uninstall and the default answer both keep it, so a
  reinstall or upgrade never loses history or settings. A portable
  install (data\ folder inside the app folder) is removed with the app. }

procedure RemoveDataFile(const Dir, Name: String);
begin
  DeleteFile(Dir + '\' + Name);
  DeleteFile(Dir + '\' + Name + '.bak');
  DeleteFile(Dir + '\' + Name + '.tmp');
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  Dir: String;
begin
  if CurUninstallStep <> usPostUninstall then
    Exit;
  if UninstallSilent then
    Exit;
  if MsgBox(
       'Also delete your Media Downloader Ultra settings, download history, ' +
       'saved cookie profiles and logs?' + #13#10 + #13#10 +
       'Choose No to keep them for a future reinstall.',
       mbConfirmation, MB_YESNO or MB_DEFBUTTON2) <> IDYES then
    Exit;
  Dir := ExpandConstant('{%USERPROFILE}');
  RemoveDataFile(Dir, '.ytdlp_gui_settings.json');
  RemoveDataFile(Dir, '.ytdlp_gui_settings.backup.json');
  RemoveDataFile(Dir, '.ytdlp_gui_history.json');
  RemoveDataFile(Dir, '.ytdlp_gui_queue_state.json');
  RemoveDataFile(Dir, '.ytdlp_gui_stats.json');
  RemoveDataFile(Dir, '.ytdlp_gui_cookie_profiles.json');
  RemoveDataFile(Dir, '.ytdlp_gui_download_profiles.json');
  RemoveDataFile(Dir, '.ytdlp_gui_site_profiles.json');
  RemoveDataFile(Dir, '.ytdlp_gui_ignored_urls.json');
  RemoveDataFile(Dir, '.ytdlp_gui_url_rules.json');
  RemoveDataFile(Dir, '.ytdlp_gui_subscriptions.json');
  RemoveDataFile(Dir, '.ytdlp_gui_archive.txt');
  RemoveDataFile(Dir, '.ytdlp_gui_session_active');
  DeleteFile(Dir + '\.ytdlp_gui.log');
  DeleteFile(Dir + '\.ytdlp_gui.log.1');
  DeleteFile(Dir + '\.ytdlp_gui.log.2');
  DeleteFile(Dir + '\.ytdlp_gui.log.3');
  DelTree(Dir + '\.ytdlp_gui_login_cookies', True, True, True);
end;
