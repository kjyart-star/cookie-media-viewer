"""윈도우 전용: 마우스 「뒤로/앞으로」가 실제 창에서 되는지 본다.
실제 windows 플랫폼으로 창을 띄우고(SendInput·PostMessage) 뷰어→썸네일, 폴더 뒤로/앞으로, 보드→썸네일이 각각 정확히 한 번인지 확인한다.

    uv run python scripts/winnavcheck.py [--report-only]

--report-only: 실패해도 종료 코드 0(고치기 전 동작과 비교용). 러너가 입력을 못 받으면 그 방식은 「건너뜀」(통과 아님)."""
from __future__ import annotations

import os
import sys
import tempfile
import time
from pathlib import Path

if sys.platform != "win32":
    print("winnavcheck: 윈도우 전용 — 실행하지 않음(통과 아님)")
    sys.exit(0)

import ctypes
from ctypes import wintypes

sys.stdout.reconfigure(encoding="utf-8")
TMP = Path(tempfile.mkdtemp(prefix="winnav-"))
os.environ["CMV_TEST_HIDE"] = "0"
os.environ["ONEVIEW_NOAUDIO"] = "1"
for _k in ("SETTINGS", "THUMB", "CACHE"):
    os.environ[f"ONEVIEW_{_k}_DIR"] = str(TMP / _k.lower())
os.environ.setdefault("QT_OPENGL", "software")
os.environ.pop("QT_QPA_PLATFORM", None)
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from PySide6.QtCore import QEvent, QObject, Qt  # noqa: E402
from PySide6.QtGui import QColor, QImage  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

user32 = ctypes.WinDLL("user32", use_last_error=True)
ULONG_PTR = ctypes.c_size_t


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
                ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR)]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR)]


class _U(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("u", _U)]


user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.SetForegroundWindow.argtypes = [wintypes.HWND]
user32.GetForegroundWindow.restype = wintypes.HWND
user32.ClientToScreen.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.POINT)]
user32.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]


def pump(ms: int):
    end = time.monotonic() + ms / 1000
    while time.monotonic() < end:
        QApplication.processEvents()
        time.sleep(0.005)


def wait(cond, t: float = 10.0) -> bool:
    end = time.monotonic() + t
    while time.monotonic() < end:
        QApplication.processEvents()
        if cond():
            return True
        time.sleep(0.01)
    return False


def _send(inp: INPUT):
    if user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT)) != 1:
        print(f"  SendInput 실패: {ctypes.get_last_error()}")


def key(vk: int, up: bool = False, ext: bool = False):
    i = INPUT(type=1)
    i.u.ki = KEYBDINPUT(wVk=vk, dwFlags=(2 if up else 0) | (1 if ext else 0))
    _send(i)


def mouse(flags: int, data: int = 0):
    i = INPUT(type=0)
    i.u.mi = MOUSEINPUT(mouseData=data, dwFlags=flags)
    _send(i)


def aim(hwnd: int):
    """커서를 창 가운데로"""
    r, p = wintypes.RECT(), wintypes.POINT()
    user32.GetClientRect(hwnd, ctypes.byref(r))
    p.x, p.y = r.right // 2, r.bottom // 2
    user32.ClientToScreen(hwnd, ctypes.byref(p))
    user32.SetCursorPos(p.x, p.y)


def xbutton(hwnd, back, hold=60):
    aim(hwnd)
    pump(30)
    n = 1 if back else 2
    mouse(0x0080, n)
    pump(hold)
    mouse(0x0100, n)


def browser_key(hwnd, back):
    vk = 0xA6 if back else 0xA7
    key(vk)
    pump(60)
    key(vk, up=True)


def alt_arrow(hwnd, back):
    vk = 0x25 if back else 0x27
    key(0x12)
    key(vk, ext=True)
    pump(60)
    key(vk, up=True, ext=True)
    key(0x12, up=True)


def app_command(device):
    def send(hwnd, back):
        user32.PostMessageW(hwnd, 0x0319, hwnd, (device | (1 if back else 2)) << 16)
    return send


# (이름, 보내는 함수, 필요한 입력: key | mouse | None(PostMessage 는 입력 권한이 필요 없다))
METHODS = [
    ("마우스 XBUTTON1/2", xbutton, "mouse"),
    ("마우스 XBUTTON1/2 길게(600ms)", lambda h, b: xbutton(h, b, 600), "mouse"),
    ("VK_BROWSER_BACK/FORWARD", browser_key, "key"),
    ("Alt+←/→", alt_arrow, "key"),
    ("WM_APPCOMMAND(키 표시)", app_command(0), None),
    ("WM_APPCOMMAND(마우스 표시)", app_command(0x8000), None),
]


class Spy(QObject):
    """Qt 가 실제로 무엇을 받았는지(진단용)"""

    def __init__(self):
        super().__init__()
        self.seen: list[str] = []

    def eventFilter(self, obj, ev):
        if obj.isWindowType():
            t = ev.type()
            if t == QEvent.KeyPress:
                self.seen.append(f"KeyPress {Qt.Key(ev.key()).name}")
            elif t == QEvent.MouseButtonPress:
                self.seen.append(f"MousePress {ev.button().name}")
        return False


def main() -> int:
    report_only = "--report-only" in sys.argv[1:]
    from oneview.ui.main_window import MainWindow

    app = QApplication.instance() or QApplication(sys.argv[:1])
    root = TMP / "한글 미디어"
    a, b = root / "가", root / "가" / "나"
    b.mkdir(parents=True)
    for d in (root, a, b):
        for n in ("사진.png", "그림.png"):
            img = QImage(64, 48, QImage.Format_RGB32)
            img.fill(QColor("#c03030"))
            img.save(str(d / n))
    spy = Spy()
    app.installEventFilter(spy)
    w = MainWindow()
    w.setGeometry(60, 60, 900, 600)
    w.set_always_on_top(True)
    w.show()
    w.raise_()
    w.activateWindow()
    pump(800)
    br = w.browser

    def hwnd() -> int:
        return int(w.winId())

    def front():
        user32.SetForegroundWindow(hwnd())
        w.activateWindow()
        pump(100)

    def at(folder) -> bool:
        return w.mode == "browser" and br.folder == folder and not br._loading

    def go(folder):
        w.show_browser(folder)
        wait(lambda: at(folder))

    def chain():
        """기록: 상위 → 가 → 나 (두 번 움직이면 어긋난 것이 드러나게)"""
        go(root)
        for f in (a, b):
            br.navigate(f)
            wait(lambda: at(f))
        br.view.setFocus()
        pump(500)

    # 입력을 받을 수 있는 환경인지 먼저 본다
    go(root)
    front()
    spy.seen.clear()
    key(0x87)
    key(0x87, up=True)          # F24
    can = {"key": wait(lambda: "KeyPress Key_F24" in spy.seen, 3), None: True}
    spy.seen.clear()
    aim(hwnd())
    pump(100)
    mouse(0x0020)
    mouse(0x0040)               # 가운데 버튼
    can["mouse"] = wait(lambda: "MousePress MiddleButton" in spy.seen, 3)
    print(f"Qt 플랫폼 {app.platformName()} / 앞 창 {user32.GetForegroundWindow() == hwnd()} / 키 입력 {can['key']} / 마우스 입력 {can['mouse']}")

    passed, failed, skipped = 0, [], []
    for name, send, need in METHODS:
        print(f"\n== {name} ==")
        if not can[need]:
            print(f"::warning::winnavcheck 건너뜀(통과 아님): {name} — 이 러너의 창이 {need} 입력을 받지 못한다")
            skipped.append(name)
            continue

        def step(label, back, ok):
            nonlocal passed
            front()
            spy.seen.clear()
            send(hwnd(), back)
            wait(ok, 5)
            pump(700)                    # 두 번 움직였다면 여기서 드러난다
            good = bool(ok())
            where = f"{w.mode} {br.folder.name if br.folder else None}"
            print(f"  {'PASS' if good else 'FAIL'} {label}  (화면 {where} / Qt 수신 {spy.seen})")
            if good:
                passed += 1
            else:
                failed.append(f"{name}: {label}")

        chain()
        step("폴더 뒤로", True, lambda: at(a))
        step("폴더 뒤로 한 번 더", True, lambda: at(root))
        step("폴더 앞으로", False, lambda: at(a))
        chain()
        w.open_paths([str(b / "사진.png")])
        wait(lambda: w.mode == "viewer")
        pump(500)
        step("뷰어 → 썸네일", True, lambda: at(b))
        step("썸네일 → 뷰어(앞으로)", False, lambda: w.mode == "viewer")
        chain()
        w.show_board()
        pump(500)
        step("보드 → 썸네일", True, lambda: at(b))
        if w.menuBar().activeAction() is not None:
            print("  FAIL 메뉴 줄이 켜져 있음")
            failed.append(f"{name}: 메뉴 줄 활성")

    w.close()
    print(f"\nwinnavcheck: 통과 {passed} / 실패 {len(failed)} / 건너뜀 {len(skipped)}개 방식")
    for f in failed:
        print(f"  실패: {f}")
    return 0 if report_only or not failed else 1


if __name__ == "__main__":
    sys.exit(main())
