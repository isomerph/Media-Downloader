; Inno Setup script for Media Downloader Ultra.
;
; Prerequisites:
;   1. Build the app with PyInstaller first (see packaging/build.spec).
;   2. Install Inno Setup 6+: https://jrsoftware.org/isdl.php
;
; Build:
;   iscc packaging\installer.iss
;
; Output: packaging\Output\MediaDownloaderUltra-<version>-Setup.exe
;
; Before shipping:
;   - Bump AppVersion below to match constants.__version__.
;   - Sign the output exe with signtool.exe if you have a certificate.

#define AppName "Media Downloader Ultra"
#define AppVersion "0.1.0"
#define AppPublisher "Your Name"
#define AppURL "https://example.com/media-downloader-ultra"
#define AppExeName "MediaDownloaderUltra.exe"
#define BuildDir "dist\MediaDownloaderUltra"
#define IconFile "..\assets\ICON.ico"

[Setup]
; Unique application identifier. DO NOT change this between releases -
; changing it turns an upgrade into a second install.
AppId={{8B7D3F2A-3E1A-4F5B-A3C4-6D2E1F0A9C7B}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher={#AppPublisher}
AppPublisherURL={#AppURL}
AppSupportURL={#AppURL}
AppUpdatesURL={#AppURL}
DefaultDirName={autopf}\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
; {autopf} chooses Program Files on 64-bit Windows and Program Files
; (x86) on 32-bit. Both are fine for a modern app.
LicenseFile=..\README.md
OutputDir=Output
OutputBaseFilename=MediaDownloaderUltra-{#AppVersion}-Setup
SetupIconFile={#IconFile}
UninstallDisplayIcon={app}\{#AppExeName}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
; Per-user installs are friendlier for non-admins. Use "admin" if
; you want to require elevation and install system-wide.
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
ArchitecturesInstallIn64BitMode=x64compatible
; File associations: register the .urls extension. The app handles
; .urls files as "text file containing URLs". .jobs.json files are
; registered by extension on the app side (see _handle_cli_args).
ChangesAssociations=yes

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; \
    GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
; Main app bundle from PyInstaller.
Source: "{#BuildDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
; Ship the README and CHANGELOG so the user has documentation offline.
Source: "..\README.md";    DestDir: "{app}"; Flags: ignoreversion
Source: "..\CHANGELOG.md"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{group}\{#AppName}";         Filename: "{app}\{#AppExeName}"
Name: "{group}\Uninstall {#AppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#AppName}";   Filename: "{app}\{#AppExeName}"; \
    Tasks: desktopicon

[Registry]
; File association for .urls files. Content is text (URLs), open in
; the app.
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

; File association for .jobs.json files. The app inspects the *json*
; extension and JSON content, so a user double-clicking a job file
; gets the URLs inserted.
Root: HKA; Subkey: "Software\Classes\.jobs.json\OpenWithProgids"; \
    ValueType: string; ValueName: "MediaDownloaderUltra.jobs"; \
    ValueData: ""; Flags: uninsdeletevalue
Root: HKA; Subkey: "Software\Classes\MediaDownloaderUltra.jobs"; \
    ValueType: string; ValueName: ""; ValueData: "Media Downloader batch job"; \
    Flags: uninsdeletekey
Root: HKA; Subkey: "Software\Classes\MediaDownloaderUltra.jobs\DefaultIcon"; \
    ValueType: string; ValueName: ""; ValueData: "{app}\{#AppExeName},0"
Root: HKA; Subkey: "Software\Classes\MediaDownloaderUltra.jobs\shell\open\command"; \
    ValueType: string; ValueName: ""; ValueData: """{app}\{#AppExeName}"" ""%1"""

[Run]
Filename: "{app}\{#AppExeName}"; \
    Description: "{cm:LaunchProgram,{#StringChange(AppName, '&', '&&')}}"; \
    Flags: nowait postinstall skipifsilent

[UninstallDelete]
; Remove the app's user data on uninstall. If the user wants to keep
; their history/settings across reinstalls, comment this out.
Type: files;         Name: "{userappdata}\.ytdlp_gui_settings.json"
Type: files;         Name: "{userappdata}\.ytdlp_gui_settings.backup.json"
Type: files;         Name: "{userappdata}\.ytdlp_gui_history.json"
Type: files;         Name: "{userappdata}\.ytdlp_gui_queue_state.json"
Type: files;         Name: "{userappdata}\.ytdlp_gui_stats.json"
Type: files;         Name: "{userappdata}\.ytdlp_gui.log"
Type: files;         Name: "{userappdata}\.ytdlp_gui_cookie_profiles.json"
Type: files;         Name: "{userappdata}\.ytdlp_gui_download_profiles.json"
Type: files;         Name: "{userappdata}\.ytdlp_gui_site_profiles.json"
Type: files;         Name: "{userappdata}\.ytdlp_gui_ignored_urls.json"
Type: files;         Name: "{userappdata}\.ytdlp_gui_url_rules.json"
Type: filesandordirs; Name: "{userappdata}\.ytdlp_gui_login_cookies"