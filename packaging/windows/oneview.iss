; Inno Setup. 빌드: ISCC /DMyAppVersion=0.2.1 packaging\windows\oneview.iss  (먼저 python packaging/gen_exts.py build/exts.iss)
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
Name: "assoc"; Description: "영상·이미지 파일의 「연결 프로그램」 목록에 {#MyAppName} 등록"; GroupDescription: "추가 작업:"; Flags: unchecked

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
