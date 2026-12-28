"""Inno Setup 용 확장자 연결 항목 생성. 사용: python packaging/gen_exts.py <출력 .iss>
선택 태스크 'assoc' 를 고르면 HKA\\Software\\Classes 에 CookieMediaViewer.File 을 만들고 각 확장자의 OpenWithProgids 에 등록한다
(기본 프로그램을 뺏지 않고 「연결 프로그램」 목록에만 나타난다)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
from oneview.media import AUDIO_EXT, IMAGE_EXT, MODEL_EXT, VIDEO_EXT  # noqa: E402

exts = sorted(VIDEO_EXT | IMAGE_EXT | AUDIO_EXT | MODEL_EXT)
lines = [
    'Root: HKA; Subkey: "Software\\Classes\\CookieMediaViewer.File"; ValueType: string; ValueName: ""; ValueData: "쿠키미디어 뷰어 미디어"; Flags: uninsdeletekey; Tasks: assoc',
    'Root: HKA; Subkey: "Software\\Classes\\CookieMediaViewer.File\\DefaultIcon"; ValueType: string; ValueName: ""; ValueData: "{app}\\CookieMediaViewer.exe,0"; Tasks: assoc',
    'Root: HKA; Subkey: "Software\\Classes\\CookieMediaViewer.File\\shell\\open\\command"; ValueType: string; ValueName: ""; ValueData: """{app}\\CookieMediaViewer.exe"" ""%1"""; Tasks: assoc',
    'Root: HKA; Subkey: "Software\\Classes\\Applications\\CookieMediaViewer.exe\\shell\\open\\command"; ValueType: string; ValueName: ""; ValueData: """{app}\\CookieMediaViewer.exe"" ""%1"""; Flags: uninsdeletekey; Tasks: assoc',
]
for e in exts:
    lines.append(
        f'Root: HKA; Subkey: "Software\\Classes\\.{e}\\OpenWithProgids"; ValueType: string; ValueName: "CookieMediaViewer.File"; ValueData: ""; Flags: uninsdeletevalue; Tasks: assoc'
    )
Path(sys.argv[1]).parent.mkdir(parents=True, exist_ok=True)
Path(sys.argv[1]).write_text("\n".join(lines) + "\n", encoding="utf-8-sig")
