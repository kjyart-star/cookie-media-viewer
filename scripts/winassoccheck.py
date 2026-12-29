"""윈도우 설치본의 「연결 프로그램」·오른쪽 클릭 「…로 열기」 등록 점검(윈도우 전용).
설치 뒤: uv run python scripts/winassoccheck.py   /   제거 뒤: uv run python scripts/winassoccheck.py --gone
실패하면 이유를 적고 종료 코드 1. 레지스트리는 읽기만 하고 아무 프로그램도 실행하지 않는다."""
import ctypes
import ntpath
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
from oneview import winshell  # noqa: E402

EXTS = (".mp4", ".png", ".wav", ".glb", ".exr")
EXE = "cookiemediaviewer.exe"
NAME = "쿠키미디어 뷰어"
VERB = f"{NAME}로 열기"


def ours(h) -> bool:
    return ntpath.basename(h.name).lower() == EXE or h.title == NAME


def menu_titles(path: Path) -> list[str]:
    """탐색기 오른쪽 클릭 메뉴의 첫 단계 글자들"""
    get = ctypes.WinDLL("user32").GetMenuStringW
    get.restype = ctypes.c_int
    get.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_wchar_p, ctypes.c_int, ctypes.c_uint]
    out = []
    with winshell.ShellMenu([path]) as m:
        for i in range(m.count):
            buf = ctypes.create_unicode_buffer(512)
            if get(m.hmenu, i, buf, len(buf), 0x400):          # MF_BYPOSITION
                out.append(buf.value.split("\t")[0].replace("&", ""))
    return out


def user_default(ext: str) -> str:
    """HKCU\\Software\\Classes\\<확장자> 의 기본값(없으면 빈 글자)"""
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, f"Software\\Classes\\{ext}") as k:
            return str(winreg.QueryValueEx(k, "")[0])
    except FileNotFoundError:
        return ""


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if sys.platform != "win32":
        print("윈도우 전용 점검이다")
        return 1
    gone = "--gone" in sys.argv[1:]
    bad: list[str] = []

    for ext in EXTS:
        try:
            found = winshell.handlers(ext)
        except OSError as e:
            bad.append(f"{ext} 연결 프로그램 목록을 읽지 못함: {e}")
            continue
        names = [h.title for h in found]
        print(f"{ext} 권장 목록: {names}")
        if any(map(ours, found)) == gone:
            bad.append(f"{ext} 연결 프로그램 권장 목록에 {NAME} 이(가) {'아직 있다' if gone else '없다'}: {names}")

    with tempfile.TemporaryDirectory() as d:
        clip, folder = Path(d) / "check.mp4", Path(d) / "check folder"
        clip.write_bytes(b"x")
        folder.mkdir()
        for label, path in ((".mp4 파일", clip), ("폴더", folder)):
            try:
                titles = menu_titles(path)
            except OSError as e:
                bad.append(f"{label} 오른쪽 클릭 메뉴를 읽지 못함: {e}")
                continue
            print(f"{label} 메뉴: {titles}")
            if (VERB in titles) == gone:
                bad.append(f"{label} 오른쪽 클릭 메뉴에 「{VERB}」 이(가) {'아직 있다' if gone else '없다'}")

    for ext in EXTS:
        v = user_default(ext)
        if "cookiemediaviewer" in v.lower():
            bad.append(f"{ext} 의 기본값을 이 앱이 바꿨다: HKCU\\Software\\Classes\\{ext} = {v}")

    for reason in bad:
        print("실패:", reason)
    print(f"winassoccheck({'제거 뒤' if gone else '설치 뒤'}): {'실패 %d건' % len(bad) if bad else '통과'}")
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
