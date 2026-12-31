"""윈도우 전용: 창 가장자리를 실제 마우스로 끌어(SendInput -> WM_SIZING) 크기를 바꾸는 동안 화면에 깜박임이 나오는지 센다.

    uv run python scripts/winresizecheck.py [--software] [--swap 0] [--states thumbs,image,play]

끄는 동안 화면을 BitBlt 로 계속 잡고, 끝난 뒤 거친 크기마다 가만히 둔 화면(기준)을 잡는다. 끄는 중의 화면이 최근 크기의 기준 중
어느 것과도 다르면 깜박임(빈 띠·흰/검은 화면·찌그러진 옛 그림)이다. 상태마다 일부러 흰 판을 번쩍이는 대조도 돌려,
그것을 못 잡으면 측정이 잘못된 것으로 보고 실패한다.
--software: GPU 없는 서버용(Qt 에 묶인 llvmpipe). 실제 GPU 드라이버의 화면 올리기 방식과 다르니 통과해도 실제 PC 의 보증은 아니다.
--swap 0: 스왑 간격 0 으로 띄워 비교한다(기본은 앱 그대로). 실제 PC 에서 돌릴 때는 1~2분 동안 마우스를 만지지 않는다."""
from __future__ import annotations

import argparse
import ctypes
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

if sys.platform != "win32":
    print("winresizecheck: 윈도우 전용 — 실행하지 않음(통과 아님)")
    sys.exit(0)

from ctypes import wintypes  # noqa: E402

sys.stdout.reconfigure(encoding="utf-8")
ap = argparse.ArgumentParser()
ap.add_argument("--software", action="store_true")
ap.add_argument("--swap", type=int)
ap.add_argument("--states", default="thumbs,image,play")
ap.add_argument("--edges", default="R,B,L,T")
ap.add_argument("--child", help=argparse.SUPPRESS)
ap.add_argument("--flash", action="store_true", help=argparse.SUPPRESS)
args = ap.parse_args()
user32 = ctypes.WinDLL("user32")
user32.GetDC.restype = ctypes.c_void_p
now = time.perf_counter


def child(state: str):
    """앱 창 하나를 띄우고 창 핸들을 알린다. 표준 입력에 한 줄이 오면 그동안의 지연을 내고, 닫히면 끝난다."""
    tmp = Path(tempfile.mkdtemp(prefix="winresize-"))
    os.environ.update(CMV_TEST_HIDE="0", ONEVIEW_NOAUDIO="1", **{f"ONEVIEW_{k}_DIR": str(tmp / k) for k in ("SETTINGS", "THUMB", "CACHE")})
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
    if args.software:       # llvmpipe 를 opengl32.dll 이름으로 먼저 올려 Qt·PyOpenGL·mpv 가 같은 GL 을 쓰게 한다
        import shutil

        import PySide6
        shutil.copy(Path(PySide6.__file__).parent / "opengl32sw.dll", tmp / "opengl32.dll")
        ctypes.WinDLL(str(tmp / "opengl32.dll"))
    from PySide6.QtCore import Qt, QTimer
    from PySide6.QtGui import QSurfaceFormat
    from PySide6.QtWidgets import QWidget

    from oneview import __main__ as entry
    from oneview import qa

    if state == "backdrop":
        app = entry.make_app(sys.argv[:1])
        w = QWidget(None, Qt.FramelessWindowHint)
        w.setStyleSheet("background: #ff00ff")
        w.setGeometry(app.primaryScreen().geometry())
        w.show()
        return app.exec()
    if args.swap is not None:
        class Fmt(QSurfaceFormat):
            @staticmethod
            def setDefaultFormat(f):  # noqa: N802
                f.setSwapInterval(args.swap)
                QSurfaceFormat.setDefaultFormat(f)
        entry.QSurfaceFormat = Fmt
    app = entry.make_app(sys.argv[:1])
    from oneview.sync import SyncController
    from oneview.ui import timefmt
    from oneview.ui.main_window import MainWindow

    if state == "play":
        # 끄는 중의 화면과 기준 화면은 찍는 때가 달라, 재생 따라 바뀌는 표시는 배치가 같아도 다르게 보인다.
        # 재생은 그대로 두고 타임바·시간·프레임 번호·실측 fps 가 읽는 값만 고정한다(그 자리는 계속 비교한다).
        SyncController.frame = property(lambda _s: 45)
        timefmt.fps_text = lambda target, *_a, **_k: ("live", f"{target:g}", "24.0")

    media = tmp / "media"           # 재생은 같은 그림 90장: 프레임이 바뀌어도 기준 화면과 비교할 수 있다
    media.mkdir()
    for i in range(1, 91):
        qa.frame_image(640, 360, 1, "A", 0).save(media / f"a_{i:04d}.png", compress_level=1)
    sized: list[float] = []
    delay: list[float] = []         # 창 크기가 바뀐 뒤 첫 버퍼 교체까지(ms)

    class Win(MainWindow):
        def nativeEvent(self, kind, msg):  # noqa: N802
            if wintypes.MSG.from_address(int(msg)).message == 0x0005:      # WM_SIZE
                sized.append(now())
            return super().nativeEvent(kind, msg)

        def resizeEvent(self, e):  # noqa: N802
            super().resizeEvent(e)
            self.count = getattr(self, "count", 0) + 1
            if args.flash:
                veil.setGeometry(self.rect())
                veil.setVisible(bool(user32.GetAsyncKeyState(1) & 0x8000) and self.count % 3 == 0)
                veil.raise_()

    veil = QWidget()
    win = Win()
    veil.setParent(win)
    veil.setStyleSheet("background: white")
    veil.hide()
    win.setGeometry(150, 130, 770, 490)
    win.set_always_on_top(True)
    win.show()
    win.activateWindow()

    seen: set[int] = set()          # 교체된 화면들의 실제 재생 프레임(표시를 고정해도 재생은 도는지 로그로 본다)

    def swapped():
        if state == "play" and (p := win.canvas.player(0)) is not None:
            seen.add(p.frame)
        if sized:
            delay.append((now() - sized[0]) * 1000)
            sized.clear()
    win.canvas.frameSwapped.connect(swapped)

    def setup():
        if state == "thumbs":
            win.show_browser(media)
        elif state == "image":
            win.open_paths([str(media / "a_0001.png")])
        else:
            win.open_sequence(media / "a_0001.png")
            win.sync.set_loop(True)
            win.sync.play()
    QTimer.singleShot(300, setup)
    QTimer.singleShot(5000, lambda: print("READY", int(win.winId()), win.mode, flush=True))

    def commands():
        for _ in sys.stdin:
            if state == "play":
                print(f"지난 재생 프레임 {len(seen)}종", flush=True)
                seen.clear()
            print("DELAY", json.dumps(delay), flush=True)
            delay.clear()
        os._exit(0)
    threading.Thread(target=commands, daemon=True).start()
    return app.exec()


if args.child:
    raise SystemExit(child(args.child))

import numpy as np  # noqa: E402

gdi32, dwm = ctypes.WinDLL("gdi32"), ctypes.WinDLL("dwmapi")
user32.SetProcessDpiAwarenessContext.argtypes = [ctypes.c_void_p]
user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND] + [ctypes.c_int] * 4 + [wintypes.UINT]
gdi32.CreateCompatibleDC.restype = gdi32.CreateDIBSection.restype = ctypes.c_void_p
gdi32.CreateCompatibleDC.argtypes = [ctypes.c_void_p]
gdi32.CreateDIBSection.argtypes = [ctypes.c_void_p, ctypes.c_void_p, wintypes.UINT, ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p, wintypes.DWORD]
gdi32.SelectObject.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
gdi32.BitBlt.argtypes = [ctypes.c_void_p] + [ctypes.c_int] * 4 + [ctypes.c_void_p] + [ctypes.c_int] * 2 + [wintypes.DWORD]
SW, SH = user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)
EDGES = {"R": (1, 0), "B": (0, 1), "L": (-1, 0), "T": (0, -1), "BR": (1, 1), "TL": (-1, -1)}
AMP, STEP = 64, 8
OUT = Path(__file__).resolve().parents[1] / "build" / "qa_out" / "winresize"      # 워크플로가 qa-windows-exe 로 올리는 곳


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD), ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("mi", MOUSEINPUT)]


def mouse(flags: int, x=0, y=0):
    i = INPUT(type=0)
    i.mi.dwFlags = flags
    if flags & 1:
        i.mi.dwFlags |= 0x8000
        i.mi.dx, i.mi.dy = int((x + 0.5) * 65536 / SW), int((y + 0.5) * 65536 / SH)
    user32.SendInput(1, ctypes.byref(i), ctypes.sizeof(INPUT))


def frame(hwnd) -> tuple:
    r = wintypes.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(r))
    return r.left, r.top, r.right, r.bottom


def visible(hwnd) -> tuple:
    r = wintypes.RECT()
    dwm.DwmGetWindowAttribute(wintypes.HWND(hwnd), 9, ctypes.byref(r), 16)      # DWMWA_EXTENDED_FRAME_BOUNDS
    return r.left, r.top, r.right, r.bottom


class Camera:
    """창 둘레만 잡는다"""

    def __init__(self, hwnd):
        x0, y0, x1, y1 = visible(hwnd)
        self.x, self.y = max(0, x0 - AMP - 20), max(0, y0 - AMP - 20)
        self.w, self.h = min(SW, x1 + AMP + 20) - self.x, min(SH, y1 + AMP + 20) - self.y
        self.screen = user32.GetDC(None)
        self.dc = gdi32.CreateCompatibleDC(self.screen)
        head = (ctypes.c_int32 * 12)(40, self.w, -self.h, 1 | (32 << 16))
        bits = ctypes.c_void_p()
        gdi32.SelectObject(self.dc, gdi32.CreateDIBSection(self.screen, head, 0, ctypes.byref(bits), None, 0))
        self.px = np.ctypeslib.as_array(ctypes.cast(bits, ctypes.POINTER(ctypes.c_uint8)), (self.h, self.w, 4))

    def shot(self):
        gdi32.BitBlt(self.dc, 0, 0, self.w, self.h, self.screen, self.x, self.y, 0x00CC0020)
        return self.px[::2, ::2, :3].astype(np.int16)


def drag(cam, hwnd, edge):
    ex, ey = EDGES[edge]
    x0, y0, x1, y1 = visible(hwnd)
    px = {1: x1 + 1, -1: x0 - 2, 0: x0 + 300}[ex]
    py = {1: y1 + 1, -1: y0 + 2, 0: (y0 + y1) // 2}[ey]
    mouse(1, px, py)
    time.sleep(0.15)
    mouse(2)
    time.sleep(0.15)
    shots, sizes, stop = [], [(now(), frame(hwnd))], threading.Event()

    def film():
        while not stop.is_set() and len(shots) < 400:
            shots.append((now(), cam.shot()))
    t = threading.Thread(target=film)
    t.start()
    once = [*range(0, AMP + 1, STEP), *range(AMP - STEP, -1, -STEP)]
    for v in once * 4:
        mouse(1, px + ex * v, py + ey * v)
        end = now() + 0.014
        while now() < end:
            time.sleep(0.002)
            r = frame(hwnd)
            if r != sizes[-1][1]:
                sizes.append((now(), r))
    stop.set()
    t.join()
    mouse(4)
    time.sleep(0.2)
    return shots, sizes


def save_worst(name: str, img, ref):
    """실패 원인 보기: 가장 나쁜 화면·가장 가까운 기준 화면·다른 점을 빨갛게 칠한 그림"""
    from PIL import Image
    OUT.mkdir(parents=True, exist_ok=True)
    mark = ref.copy()
    mark[np.abs(img - ref).max(2) > 28] = (0, 0, 255)          # 화면은 BGR
    for kind, a in (("worst", img), ("ref", ref), ("diff", mark)):
        Image.fromarray(a[:, :, ::-1].astype(np.uint8)).save(OUT / f"{name}-{kind}.png")


def flickers(cam, hwnd, shots, sizes) -> tuple[int, float, tuple | None]:
    """(기준과 다른 화면 수, 가장 나쁜 화면에서 다른 점의 비율, (그 화면, 가장 가까운 기준) 또는 None)"""
    mouse(1, 2, SH - 2)
    still = {}
    for r in {s[1] for s in sizes}:
        user32.SetWindowPos(hwnd, None, r[0], r[1], r[2] - r[0], r[3] - r[1], 0x0014)
        time.sleep(0.22)
        still[r] = cam.shot()
    home = sizes[0][1]
    user32.SetWindowPos(hwnd, None, home[0], home[1], home[2] - home[0], home[3] - home[1], 0x0014)
    time.sleep(0.2)
    bad, worst, pair = 0, 0.0, None
    for t, img in shots:
        k = max((i for i, s in enumerate(sizes) if s[0] <= t + 0.004), default=0)
        near = {sizes[i][1] for i in range(max(0, k - 4), min(len(sizes), k + 2))}
        share, ref = min(((float((np.abs(img - still[r]).max(2) > 28).mean()), still[r]) for r in near), key=lambda x: x[0])
        bad += share > 0.0015       # 고친 코드는 최대 0.02%, 옛 결함은 0.19~0.34%
        if share > worst:
            worst, pair = share, (img, ref)
    return bad, worst, pair


def spawn(*extra):
    env = dict(os.environ, PYTHONUTF8="1")
    if args.software:
        env.update(QT_OPENGL="desktop", MESA_GL_VERSION_OVERRIDE="4.1", MESA_GLSL_VERSION_OVERRIDE="410")
    cmd = [sys.executable, __file__, *extra] + (["--software"] if args.software else []) + (["--swap", str(args.swap)] if args.swap is not None else [])
    return subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace", env=env)


def read_until(p, word: str) -> str:
    for line in p.stdout:
        if line.startswith(word):
            return line[len(word):].strip()
        print("  앱:", line.rstrip())
    raise SystemExit(f"winresizecheck 실패: 앱이 {word} 전에 끝났다")


def main() -> int:
    fails = []
    full = wintypes.BOOL()          # 「끄는 동안 창 내용 표시」가 꺼진 PC(서버)는 놓을 때만 크기가 바뀐다 -> 도는 동안만 켠다
    user32.SystemParametersInfoW(0x0026, 0, ctypes.byref(full), 0)
    user32.SystemParametersInfoW(0x0025, 1, None, 0)
    back = spawn("--child", "backdrop")
    time.sleep(3)
    try:
        for state in args.states.split(","):
            for flash in (False, True):
                p = spawn("--child", state, *(["--flash"] if flash else []))
                hwnd = int(read_until(p, "READY").split()[0])
                cam = Camera(hwnd)
                for edge in ["R"] if flash else args.edges.split(","):
                    shots, sizes = drag(cam, hwnd, edge)
                    p.stdin.write("delay\n")
                    p.stdin.flush()
                    d = sorted(json.loads(read_until(p, "DELAY")))
                    bad, worst, pair = flickers(cam, hwnd, shots, sizes)
                    moved = len({s[1] for s in sizes})
                    ok = moved >= 5 and (bad > 0) == flash
                    print(f"{'PASS' if ok else 'FAIL'} {state} {'대조(흰 번쩍임)' if flash else '앱 그대로'} {edge}: 화면 {len(shots)}장 중 깜박임 {bad}장"
                          f"(최대 {worst:.2%}), 거친 크기 {moved}개" + (f", 크기 변경 -> 화면 교체 중앙값 {d[len(d) // 2]:.0f}ms·최대 {d[-1]:.0f}ms" if d else ""), flush=True)
                    if not ok:
                        fails.append(f"{state} {edge} {'대조' if flash else ''}")
                        if pair:
                            save_worst(f"{state}-{edge}{'-flash' if flash else ''}", *pair)
                p.stdin.close()
                p.wait(20)
    finally:
        back.kill()
        user32.SystemParametersInfoW(0x0025, full.value, None, 0)
    print("실패:" if fails else "모두 통과", *fails)
    return 1 if fails else 0


raise SystemExit(main())
