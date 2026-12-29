"""진단용 앱 실행: 상태 하나를 만들고 창을 띄운다. 표준 입력 "dump" -> 시각 기록을 JSON 으로."""
import ctypes
import json
import os
import sys
import tempfile
import threading
import time
from ctypes import wintypes
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TMP = Path(tempfile.mkdtemp(prefix="winres-"))
os.environ["CMV_TEST_HIDE"] = "0"
os.environ["ONEVIEW_NOAUDIO"] = "1"
for k in ("SETTINGS", "THUMB", "CACHE"):
    os.environ[f"ONEVIEW_{k}_DIR"] = str(TMP / k.lower())
sys.path.insert(0, str(ROOT / "src"))
state, opts, out = sys.argv[1], set(filter(None, sys.argv[2].split("+"))), sys.argv[3]

if os.environ.get("QT_OPENGL") == "desktop":     # Qt 가 묶어 주는 llvmpipe 를 opengl32.dll 이름으로 먼저 올려 Qt·PyOpenGL·mpv 가 같은 GL 을 쓰게 한다
    import shutil

    import PySide6

    (TMP / "gl").mkdir()
    shutil.copy(Path(PySide6.__file__).parent / "opengl32sw.dll", TMP / "gl" / "opengl32.dll")
    _gl = ctypes.WinDLL(str(TMP / "gl" / "opengl32.dll"))
from PySide6.QtCore import QTimer  # noqa: E402
from PySide6.QtGui import QSurfaceFormat  # noqa: E402

from oneview import __main__ as m  # noqa: E402

orig = QSurfaceFormat.setDefaultFormat


def sdf(f):
    if "swap0" in opts:
        f.setSwapInterval(0)
    orig(f)


class Fmt(QSurfaceFormat):
    setDefaultFormat = staticmethod(sdf)

    def setVersion(self, a, b):  # noqa: N802
        super().setVersion(*((3, 3) if os.environ.get("QT_OPENGL") == "software" else (a, b)))

    @staticmethod
    def defaultFormat():  # noqa: N802
        return Fmt(QSurfaceFormat.defaultFormat())


m.QSurfaceFormat = Fmt
sys.argv = sys.argv[:1]
app = m.make_app()
from oneview import canvas as cvmod  # noqa: E402
from oneview.model3d import renderer as mg  # noqa: E402
from oneview.ui import model_view as mv  # noqa: E402

mv.QSurfaceFormat = Fmt
if os.environ.get("QT_OPENGL") == "software":      # 묶인 llvmpipe 는 GL 3.3 까지라 셰이더 판만 낮춘다
    for mod in (cvmod, mg):
        for k, v in list(vars(mod).items()):
            if isinstance(v, str) and "#version 410 core" in v:
                setattr(mod, k, v.replace("#version 410 core", "#version 330 core"))
from oneview import qa  # noqa: E402
from oneview.ui.main_window import MainWindow  # noqa: E402

u = ctypes.WinDLL("user32", use_last_error=True)
u.GetDC.restype = ctypes.c_void_p
dwm = ctypes.WinDLL("dwmapi")
log = {"wm_size": [], "resize": [], "swap": [], "render": [], "paint": [], "posted": [], "comp": []}
now = time.perf_counter
_r = cvmod.Player.render


def render(self, *a, **k):
    _r(self, *a, **k)
    log["render"].append(now())


cvmod.Player.render = render
_native = MainWindow.nativeEvent
MSG_UPD = 0x8000 + 77


def native(self, et, msg):
    mm = wintypes.MSG.from_address(int(msg))
    if mm.message == 0x0005:
        log["wm_size"].append(now())
        if "fill" in opts:      # 양성 대조: 새 크기에 일부러 흰 칠을 하고 화면에 나갈 때까지 기다린다 -> 측정이 잡아야 한다
            dc = u.GetDC(wintypes.HWND(mm.hWnd))
            u.FillRect(wintypes.HDC(dc), ctypes.byref(wintypes.RECT(0, 0, 4000, 4000)), wintypes.HBRUSH(6))
            u.ReleaseDC(wintypes.HWND(mm.hWnd), wintypes.HDC(dc))
            dwm.DwmFlush()
            dwm.DwmFlush()
        if "post" in opts:
            u.PostMessageW(mm.hWnd, MSG_UPD, 0, 0)
    elif mm.message == 0x000F:
        log["paint"].append(now())
    elif mm.message == MSG_UPD:
        log["posted"].append(now())
        u.RedrawWindow(wintypes.HWND(mm.hWnd), None, None, 0x0001 | 0x0100)
        return True, 0
    return _native(self, et, msg)


MainWindow.nativeEvent = native
_rs = MainWindow.resizeEvent


def resized(self, e):
    log["resize"].append(now())
    _rs(self, e)
    if "slow" in opts:      # 양성 대조: 그리기가 늦을 때 화면에 무엇이 보이는지
        time.sleep(0.06)
    down = u.GetAsyncKeyState(1) & 0x8000       # 끄는 동안에만(기준 화면은 정상이어야 한다)
    if "freeze" in opts and down:
        time.sleep(0.4)
    if "flash" in opts:         # 진짜 깜박임: 세 번에 한 번 흰 판을 덮은 채 그려서 내보낸다
        flash.setGeometry(self.rect())
        flash.setVisible(bool(down) and len(log["resize"]) % 3 == 0)
        flash.raise_()


MainWindow.resizeEvent = resized
from PySide6.QtGui import QColor, QImage  # noqa: E402

med = TMP / "media"
med.mkdir()
for i in range(12):
    im = QImage(320, 240, QImage.Format_RGB32)
    im.fill(QColor.fromHsv(i * 30, 200, 200))
    im.save(str(med / f"p{i}_x{chr(97 + i)}.png"))
pngs = sorted(med.glob("*.png"))
vid = ROOT / "diag" / "v.mp4"
win = MainWindow()
from PySide6.QtWidgets import QWidget  # noqa: E402

flash = QWidget(win)
flash.setStyleSheet("background: white")
flash.hide()
win.setGeometry(110, 90, 820, 540)
win.set_always_on_top(True)
win.show()
win.raise_()
win.activateWindow()


def setup():
    if state == "thumbs":
        win.show_browser(med)
    elif state == "image":
        win.open_paths([str(pngs[0])])
    elif state in ("play", "pause"):
        win.open_paths([str(vid)])
        win.sync.set_loop(True)
        QTimer.singleShot(1500, win.sync.play if state == "play" else win.sync.pause)
    elif state in ("cmp2", "cmp4"):
        n = int(state[3])
        win.open_paths([str(p) for p in pngs[:n]])
        win.canvas.set_layout("side" if n == 2 else "quad")
        win.canvas.fit()
    elif state == "3d":
        win.open_paths([str(qa.make_models(TMP / "3d")[1])])
    elif state == "board":
        win.show_board()
        win.board.add_paths(pngs[:4])
        QTimer.singleShot(1000, win.board.fit_all)


QTimer.singleShot(300, setup)
cv = win.canvas
_ab = [0.0]
cv.aboutToCompose.connect(lambda: _ab.__setitem__(0, now()))


def swapped():
    if "vs" in opts:            # 실제 GPU 드라이버의 스왑 간격 1 흉내: 버퍼 교체마다 다음 화면 주기까지 GUI 스레드를 막는다
        dwm.DwmFlush()
    t = now()
    log["swap"].append(t)
    log["comp"].append((t - _ab[0]) * 1000)


cv.frameSwapped.connect(swapped)
hwnd = int(win.winId())
if "one" in opts:       # 크기 변경 처리에서 이미 한 번 그렸으니, 바로 뒤따르는 같은 크기의 Expose(두 번째 합성·버퍼 교체)를 건너뛴다
    from PySide6.QtCore import QEvent, QObject

    class One(QObject):
        size = None

        def eventFilter(self, o, e):  # noqa: N802
            if e.type() == QEvent.Resize:
                self.size = e.size()
            elif e.type() == QEvent.Expose and self.size is not None and o.isExposed():
                same, self.size = self.size == o.size(), None
                return same
            return False
    one = One()
    win.windowHandle().installEventFilter(one)
if "sync" in opts:     # Qt 의 창 프로시저가 WM_SIZE 를 처리한 바로 뒤에 그린다
    cc = ctypes.WinDLL("comctl32")
    PROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT, ctypes.c_size_t, ctypes.c_ssize_t, ctypes.c_size_t, ctypes.c_size_t)
    cc.DefSubclassProc.argtypes = [wintypes.HWND, wintypes.UINT, ctypes.c_size_t, ctypes.c_ssize_t]
    cc.DefSubclassProc.restype = ctypes.c_ssize_t
    cc.SetWindowSubclass.argtypes = [wintypes.HWND, PROC, ctypes.c_size_t, ctypes.c_size_t]

    @PROC
    def proc(h, message, w, lp, _id, _d):
        r = cc.DefSubclassProc(h, message, w, lp)
        if message == 0x0005 and w != 1:
            u.RedrawWindow(wintypes.HWND(h), None, None, 0x0001 | 0x0100)
        return r
    print("subclass", cc.SetWindowSubclass(hwnd, proc, 1, 0), flush=True)
if "brush" in opts:
    u.SetClassLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_void_p]
    gdi = ctypes.WinDLL("gdi32")
    gdi.CreateSolidBrush.restype = ctypes.c_void_p
    u.SetClassLongPtrW(hwnd, -10, gdi.CreateSolidBrush(0x1A1A1A))


def info():
    kids = []
    E = ctypes.WINFUNCTYPE(ctypes.c_int, wintypes.HWND, wintypes.LPARAM)
    u.EnumChildWindows(wintypes.HWND(hwnd), E(lambda h, _l: kids.append(h) or 1), 0)
    gl = {}
    c = cv.context()
    if c is not None:
        cv.makeCurrent()
        f = c.functions()
        gl = {"renderer": f.glGetString(0x1F01), "version": f.glGetString(0x1F02), "swap": win.windowHandle().format().swapInterval()}
        try:
            g = ctypes.WinDLL("opengl32sw") if os.environ.get("QT_OPENGL") == "software" else ctypes.WinDLL("opengl32")
            g.wglGetProcAddress.restype = ctypes.c_void_p
            g.wglGetProcAddress.argtypes = [ctypes.c_char_p]
            p = g.wglGetProcAddress(b"wglGetSwapIntervalEXT")
            gl["ext"] = bool(p)
        except OSError as e:
            gl["ext"] = str(e)
        cv.doneCurrent()
        p0 = cv.player(0)
        gl["canvas"] = [cv._ready, len(cv._pending_loads), str(p0 and p0.source), str(p0 and p0.size), str(c.format().version()), str(c.format().profile())]
        gl["glsl"] = f.glGetString(0x8B8C)
    st = u.GetClassLongPtrW
    st.restype = ctypes.c_size_t
    st.argtypes = [wintypes.HWND, ctypes.c_int]
    print("READY", json.dumps({"hwnd": hwnd, "kids": len(kids), "gl": gl, "class_style": hex(st(hwnd, -26)), "brush": st(hwnd, -10),
                               "surface": str(win.windowHandle().surfaceType()), "mode": win.mode, "dpr": win.devicePixelRatio()}), flush=True)


QTimer.singleShot(4500, info)


def rd():
    for line in sys.stdin:
        if line.strip() == "dump":
            Path(out).write_text(json.dumps(log))
            print("DUMPED", flush=True)
        else:
            os._exit(0)


threading.Thread(target=rd, daemon=True).start()
app.exec()
