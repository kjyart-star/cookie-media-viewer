"""Inno Setup 용 확장자 연결 항목 생성. 사용: python packaging/gen_exts.py <출력 .iss>
설치하면 언제나 등록한다(업데이트로 덮어 설치할 때도). 기본 프로그램은 뺏지 않는다:
- 탐색기 「연결 프로그램」 목록: 각 확장자의 OpenWithProgids + Applications\\CookieMediaViewer.exe(이름·SupportedTypes)
- 설정 > 기본 앱: RegisteredApplications + Capabilities
- 오른쪽 클릭 「쿠키미디어 뷰어로 열기」: 각 확장자와 폴더(윈도우 11 은 「추가 옵션 표시」 안)"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
from oneview.media import AUDIO_EXT, IMAGE_EXT, MODEL_EXT, VIDEO_EXT  # noqa: E402

NAME = "쿠키미디어 뷰어"
EXE = "{app}\\CookieMediaViewer.exe"
OPEN = f'""{EXE}"" ""%1""'
CLASSES = "Software\\Classes"
APP = f"{CLASSES}\\Applications\\CookieMediaViewer.exe"
CAP = "Software\\CookieMediaViewer\\Capabilities"

exts = sorted(VIDEO_EXT | IMAGE_EXT | AUDIO_EXT | MODEL_EXT)
lines = []


def reg(key: str, name: str, data: str, flags: str = ""):
    lines.append(f'Root: HKA; Subkey: "{key}"; ValueType: string; ValueName: "{name}"; ValueData: "{data}"'
                 + (f"; Flags: {flags}" if flags else ""))


def verb(parent: str):
    """오른쪽 클릭 「쿠키미디어 뷰어로 열기」"""
    key = f"{parent}\\shell\\CookieMediaViewer"
    reg(key, "", f"{NAME}로 열기", "uninsdeletekey")
    reg(key, "Icon", f"{EXE},0")
    reg(f"{key}\\command", "", OPEN)


reg(f"{CLASSES}\\CookieMediaViewer.File", "", f"{NAME} 미디어", "uninsdeletekey")
reg(f"{CLASSES}\\CookieMediaViewer.File", "FriendlyTypeName", f"{NAME} 미디어")
reg(f"{CLASSES}\\CookieMediaViewer.File\\DefaultIcon", "", f"{EXE},0")
reg(f"{CLASSES}\\CookieMediaViewer.File\\shell\\open\\command", "", OPEN)
reg(APP, "FriendlyAppName", NAME, "uninsdeletekey")
reg(f"{APP}\\DefaultIcon", "", f"{EXE},0")
reg(f"{APP}\\shell\\open\\command", "", OPEN)
reg(CAP, "ApplicationName", NAME, "uninsdeletekey")
reg(CAP, "ApplicationDescription", "영상·이미지·시퀀스·소리·3D 뷰어")
reg("Software\\RegisteredApplications", "CookieMediaViewer", CAP, "uninsdeletevalue")
verb(f"{CLASSES}\\Directory")
for e in exts:
    reg(f"{CLASSES}\\.{e}\\OpenWithProgids", "CookieMediaViewer.File", "", "uninsdeletevalue")
    reg(f"{APP}\\SupportedTypes", f".{e}", "")
    reg(f"{CAP}\\FileAssociations", f".{e}", "CookieMediaViewer.File")
    verb(f"{CLASSES}\\SystemFileAssociations\\.{e}")
Path(sys.argv[1]).parent.mkdir(parents=True, exist_ok=True)
Path(sys.argv[1]).write_text("\n".join(lines) + "\n", encoding="utf-8-sig")
