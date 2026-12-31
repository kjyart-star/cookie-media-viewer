; Inno Setup. 빌드: ISCC /DMyAppVersion=0.2.2 packaging\windows\oneview.iss  (먼저 python packaging/gen_exts.py build/exts.iss)
; 이 파일은 UTF-8(BOM 포함)이어야 한글이 제대로 읽힌다. 설치 폴더·실행 파일 이름은 ASCII, 화면에 보이는 이름만 한글.
#ifndef MyAppVersion
  #define MyAppVersion "0.0.0"
#endif
#define MyAppName "쿠키미디어 뷰어"
#define MyAppExe "CookieMediaViewer.exe"

[Setup]
; AppId 는 OneView 때와 같다(그 위에 덮어 설치되어 설정·연결이 유지된다)
AppId={{6E1B7F52-4C0A-4B1E-9A53-0A7E1D2C8F31}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} {#MyAppVersion}
AppPublisher=Appleseed
AppMutex=CookieMediaViewerMutex
CloseApplications=yes
RestartApplications=yes
DefaultDirName={autopf}\CookieMediaViewer
DefaultGroupName={#MyAppName}
UninstallDisplayName={#MyAppName}
UninstallDisplayIcon={app}\{#MyAppExe}
OutputDir=..\..\dist
OutputBaseFilename=CookieMediaViewer-Setup-{#MyAppVersion}
SetupIconFile=..\..\build\icons\CookieMediaViewer.ico
Compression=lzma2
SolidCompression=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
WizardStyle=modern
ChangesAssociations=yes

[Languages]
#if FileExists(CompilerPath + "Languages\Korean.isl")
Name: "korean"; MessagesFile: "compiler:Languages\Korean.isl"
#else
Name: "english"; MessagesFile: "compiler:Default.isl"
#endif

[Tasks]
Name: "desktopicon"; Description: "바탕화면에 바로가기 만들기"; GroupDescription: "추가 작업:"

[Files]
Source: "..\..\dist\CookieMediaViewer\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExe}"
Name: "{group}\{#MyAppName} 제거"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExe}"; Tasks: desktopicon

[Registry]
#include "..\..\build\exts.iss"

[Run]
Filename: "{app}\{#MyAppExe}"; Description: "{#MyAppName} 실행"; Flags: nowait postinstall skipifsilent
; 업데이트(조용한 설치)는 여기서 다시 켠다. runasoriginaluser: 모두 사용자용 설치로 올라간 권한이어도 원래 사용자로 켠다
Filename: "{app}\{#MyAppExe}"; Flags: nowait runasoriginaluser; Check: IsUpdate

[Code]
// 앱의 업데이트만 가려낸다: 조용한 설치 + /RESTARTAPPLICATIONS (0.2.20 부터의 앱이 붙이는 인자).
// 앱은 Restart Manager 에 다시 켜 달라고 등록하지 않으므로 RM 이 따로 켜지는 않는다.
function IsUpdate: Boolean;
var
  I: Integer;
begin
  Result := False;
  if WizardSilent then
    for I := 1 to ParamCount do
      if CompareText(ParamStr(I), '/RESTARTAPPLICATIONS') = 0 then
        Result := True;
end;

// 앱은 Setup 을 켜 놓고 끝나는 중이다. AppMutex 검사(「실행 중」 알림)보다 먼저 최대 30초 기다린다.
function InitializeSetup: Boolean;
var
  I: Integer;
begin
  Result := True;
  // InitializeSetup 때는 WizardSilent 가 이미 정해져 있다
  if IsUpdate then
  begin
    I := 0;
    while CheckForMutexes('CookieMediaViewerMutex') and (I < 150) do
    begin
      Sleep(200);
      I := I + 1;
    end;
  end;
end;
