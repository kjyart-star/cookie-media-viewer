; Inno Setup. 빌드: ISCC /DMyAppVersion=0.1.0 packaging\windows\oneview.iss  (먼저 python packaging/gen_exts.py build/exts.iss)
#ifndef MyAppVersion
  #define MyAppVersion "0.0.0"
#endif
#define MyAppName "OneView"

[Setup]
AppId={{6E1B7F52-4C0A-4B1E-9A53-0A7E1D2C8F31}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher=Appleseed
DefaultDirName={autopf}\{#MyAppName}
DefaultGroupName={#MyAppName}
UninstallDisplayIcon={app}\OneView.exe
OutputDir=..\..\dist
OutputBaseFilename=OneView-Setup-{#MyAppVersion}
SetupIconFile=..\..\build\icons\OneView.ico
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
Name: "assoc"; Description: "영상·이미지 파일의 「연결 프로그램」 목록에 OneView 등록"; GroupDescription: "추가 작업:"; Flags: unchecked

[Files]
Source: "..\..\dist\OneView\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\OneView"; Filename: "{app}\OneView.exe"
Name: "{group}\OneView 제거"; Filename: "{uninstallexe}"
Name: "{autodesktop}\OneView"; Filename: "{app}\OneView.exe"; Tasks: desktopicon

[Registry]
#include "..\..\build\exts.iss"

[Run]
Filename: "{app}\OneView.exe"; Description: "OneView 실행"; Flags: nowait postinstall skipifsilent
