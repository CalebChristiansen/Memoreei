; Memoreei-Setup-x64.exe: the install wizard. Built by windows/build.sh --installer, which
; passes AppVersion, NumericVersion, SourceDir (the tree it made), OutputDir and IconFile.
;
; Per user, no administrator: the app reads one person's messages, so it lives in their
; %LOCALAPPDATA%\Programs, like the Mac app in /Applications only for them. Updating is
; running a newer setup: the same AppId replaces the old files in place, after closing the
; running app (found by the mutex Program.cs holds). Data in %LOCALAPPDATA%\Memoreei is
; never touched by an update, and on uninstall only if the person says so.

#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif
#ifndef NumericVersion
  #define NumericVersion "0.0.0"
#endif

[Setup]
AppId={{6F1C2E5A-8C3B-4E7D-9A0F-4D2B7C1E9A35}
AppName=Memoreei
AppVersion={#AppVersion}
AppVerName=Memoreei {#AppVersion}
AppPublisher=Memoreei
AppPublisherURL=https://github.com/CalebChristiansen/Memoreei
AppSupportURL=https://github.com/CalebChristiansen/Memoreei/issues
AppUpdatesURL=https://github.com/CalebChristiansen/Memoreei/releases
VersionInfoVersion={#NumericVersion}
VersionInfoProductName=Memoreei
VersionInfoDescription=Memoreei Setup
DefaultDirName={localappdata}\Programs\Memoreei
DisableDirPage=auto
DisableProgramGroupPage=yes
DefaultGroupName=Memoreei
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.17763
WizardStyle=modern
SetupIconFile={#IconFile}
UninstallDisplayIcon={app}\Memoreei.exe
UninstallDisplayName=Memoreei
LicenseFile={#SourceDir}\LICENSE.txt
OutputDir={#OutputDir}
OutputBaseFilename=Memoreei-Setup-x64
Compression=lzma2/max
SolidCompression=yes
; Compress in a 64-bit process of its own: the 32-bit compiler runs out of memory on
; 300 MB of Python and model.
LZMAUseSeparateProcess=yes
AppMutex=Local\Memoreei.Tray
CloseApplications=yes
RestartApplications=no
ChangesEnvironment=yes

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "Put Memoreei on the desktop"; Flags: unchecked
Name: "addtopath"; Description: "Add the memoreei command to PATH, for a terminal"; Flags: unchecked

[InstallDelete]
; An update replaces the Python packages whole, so nothing from an older version lingers.
Type: filesandordirs; Name: "{app}\server"
Type: filesandordirs; Name: "{app}\models"

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\Memoreei"; Filename: "{app}\Memoreei.exe"; Comment: "Search your own messages from the AI apps you use"
Name: "{autodesktop}\Memoreei"; Filename: "{app}\Memoreei.exe"; Tasks: desktopicon

[Registry]
Root: HKCU; Subkey: "Environment"; ValueType: expandsz; ValueName: "Path"; ValueData: "{olddata};{app}\bin"; \
  Tasks: addtopath; Check: NeedsAddPath(ExpandConstant('{app}\bin'))

[Run]
Filename: "{app}\Memoreei.exe"; Description: "Open Memoreei"; Flags: nowait postinstall skipifsilent

[UninstallRun]
; Start at login names this copy; it goes with it.
Filename: "{sys}\reg.exe"; Parameters: "delete HKCU\Software\Microsoft\Windows\CurrentVersion\Run /v Memoreei /f"; \
  Flags: runhidden; RunOnceId: "RemoveRunValue"

[UninstallDelete]
Type: filesandordirs; Name: "{app}\server"
Type: filesandordirs; Name: "{app}\models"

[Code]
function NeedsAddPath(Dir: string): Boolean;
var
  Path: string;
begin
  if not RegQueryStringValue(HKEY_CURRENT_USER, 'Environment', 'Path', Path) then
  begin
    Result := True;
    exit;
  end;
  Result := Pos(';' + Uppercase(Dir) + ';', ';' + Uppercase(Path) + ';') = 0;
end;

procedure RemoveFromPath(Dir: string);
var
  Path: string;
  P: Integer;
begin
  if not RegQueryStringValue(HKEY_CURRENT_USER, 'Environment', 'Path', Path) then exit;
  P := Pos(';' + Uppercase(Dir), Uppercase(Path));
  if P > 0 then
  begin
    Delete(Path, P, Length(Dir) + 1);
    RegWriteExpandStringValue(HKEY_CURRENT_USER, 'Environment', 'Path', Path);
  end;
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  Data: string;
begin
  if CurUninstallStep = usUninstall then
    RemoveFromPath(ExpandConstant('{app}\bin'));
  if CurUninstallStep = usPostUninstall then
  begin
    Data := ExpandConstant('{localappdata}\Memoreei');
    if DirExists(Data) and not UninstallSilent then
      if MsgBox('Also delete everything Memoreei kept on this computer?' + #13#10#13#10 +
                'That is its database of your messages and mail, its settings and keys, in ' + Data + '.' + #13#10 +
                'Choose No to keep them for a later install.',
                mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES then
        DelTree(Data, True, True, True);
  end;
end;
