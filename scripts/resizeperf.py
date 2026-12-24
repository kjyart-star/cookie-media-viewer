"""재생 중 창 크기 조절 때 영상이 얼마나 끊기는지 잰다: 새 영상 프레임이 화면에 넘어간 간격(최악값·끊김 수), mpv 드롭,
GUI 이벤트 루프 지연, 창 합성 1회(aboutToCompose -> frameSwapped) 시간, 크기 조절 한 번이 GUI 스레드를 막은 시간.
사용: CMV_TEST_HIDE=screen ONEVIEW_NOAUDIO=1 python scripts/resizeperf.py 파일.mp4 [--seconds 5] [--step-ms 16]
     [--drive ns|qt] [--json out.json] [--sample 출력.txt]
--drive ns(기본, 맥): NSWindow setFrame:display: 를 직접 불러 손으로 끌 때(라이브 리사이즈)처럼 크기 변경을 그 자리에서 처리하게 한다.
       qt: QWidget.setGeometry(Qt 가 geometry 이벤트를 미뤄 한 단계에 합성이 두 번 생긴다 — motionperf.py 와 같은 방식).
--sample: 크기 조절 단계 동안 macOS `sample` 로 호출 스택을 남긴다(붙은 뒤에 단계를 시작한다).
단계: idle(가만히 재생) / resize(step-ms 마다 창 크기 변경). 설정은 임시 폴더로 격리한다.
숨김 모드(기본 1)에서는 창 서버 합성·vsync 가 없어 실제와 다르다 -> 실제 측정은 CMV_TEST_HIDE=screen(보조 화면)으로 짧게.
끊김 = 화면에 넘어간 새 프레임 사이 간격이 영상 프레임 간격의 1.5 배를 넘은 횟수. 빠짐 = 2 배를 넘은 횟수."""
import argparse
import ctypes
import ctypes.util
import json
import math
import os
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

os.environ.setdefault("ONEVIEW_NOAUDIO", "1")
os.environ.setdefault("ONEVIEW_SETTINGS_DIR", tempfile.mkdtemp(prefix="cmv_resize_"))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
if os.environ.get("CMV_TEST_HIDE") not in ("screen", "0"):
    os.environ["CMV_TEST_HIDE"] = "1"
from PySide6.QtCore import QElapsedTimer, QEventLoop, QTimer, Qt  # noqa: E402

from oneview.__main__ import make_app  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("file")
ap.add_argument("--seconds", type=float, default=5.0)
ap.add_argument("--idle", type=float, default=2.0)
ap.add_argument("--step-ms", type=int, default=16)
ap.add_argument("--drive", default="ns" if sys.platform == "darwin" else "qt")
ap.add_argument("--json")
ap.add_argument("--sample")
args = ap.parse_args()

app = make_app()
from oneview import canvas as cvmod  # noqa: E402
from oneview.ui.main_window import MainWindow  # noqa: E402

renders: list[float] = []              # 새 프레임을 FBO 에 그린 시각
swaps: list[float] = []                # 창 합성 끝(frameSwapped) 시각
comp: list[tuple[float, float]] = []   # (합성 끝 시각, 합성 시간 ms)
geo_ms: list[float] = []
_orig_render = cvmod.Player.render


def _render(self, *a, **k):
    _orig_render(self, *a, **k)
    renders.append(time.perf_counter())


cvmod.Player.render = _render


def run(ms):
    loop = QEventLoop()
    QTimer.singleShot(int(ms), loop.quit)
    loop.exec()


def pct(v, q):
    s = sorted(v)
    return s[min(len(s) - 1, int(math.ceil(q * len(s))) - 1)] if s else 0.0


class _NSRect(ctypes.Structure):
    _fields_ = [("x", ctypes.c_double), ("y", ctypes.c_double), ("w", ctypes.c_double), ("h", ctypes.c_double)]


def _ns_window(widget):
    """(NSWindow 포인터, 현재 frame, setFrame 함수). 맥이 아니면 None"""
    if sys.platform != "darwin":
        return None
    objc = ctypes.cdll.LoadLibrary(ctypes.util.find_library("objc"))
    objc.sel_registerName.restype = ctypes.c_void_p
    sel = lambda s: ctypes.c_void_p(objc.sel_registerName(s))  # noqa: E731
    send_p = ctypes.CFUNCTYPE(ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)(("objc_msgSend", objc))
    send_r = ctypes.CFUNCTYPE(_NSRect, ctypes.c_void_p, ctypes.c_void_p)(("objc_msgSend", objc))
    send_f = ctypes.CFUNCTYPE(None, ctypes.c_void_p, ctypes.c_void_p, _NSRect, ctypes.c_bool)(("objc_msgSend", objc))
    w = ctypes.c_void_p(send_p(ctypes.c_void_p(int(widget.winId())), sel(b"window")))
    return w, send_r(w, sel(b"frame")), lambda r: send_f(w, sel(b"setFrame:display:"), r, True)


win = MainWindow()
win.resize(1280, 760)
win.show()
run(500)
cv, sync = win.canvas, win.sync
_ab = [0.0]
cv.aboutToCompose.connect(lambda: _ab.__setitem__(0, time.perf_counter()))


def _swapped():
    t = time.perf_counter()
    swaps.append(t)
    comp.append((t, (t - _ab[0]) * 1000 if _ab[0] else 0.0))


cv.frameSwapped.connect(_swapped)
win.open_paths([Path(args.file)])
run(1500)
p = cv.player(0)
sync.set_loop(True)
sync.play()
run(1500)
fps = p.fps
geo0 = win.geometry()
ns = _ns_window(win) if args.drive == "ns" else None
scr = win.screen()
print("exposed", win.windowHandle().isExposed(), scr.name(), "hz", scr.refreshRate(), "dpr", scr.devicePixelRatio(),
      win.geometry(), "video", p.size, "fps", fps, "drive", args.drive, flush=True)
res = {"file": args.file, "mode": os.environ["CMV_TEST_HIDE"], "screen": scr.name(), "hz": scr.refreshRate(),
       "size": list(p.size), "fps": fps, "step_ms": args.step_ms, "drive": args.drive}


def presented(t0, t1):
    """[t0, t1] 안에서 새 프레임이 화면에 넘어간 시각: 그린 뒤 처음 온 합성. 합성 신호가 없으면(숨김) 그린 시각."""
    rs = [r for r in renders if t0 <= r <= t1]
    if not swaps:
        return rs
    out, j = [], 0
    sw = [s for s in swaps if s >= t0]
    for r in rs:
        while j < len(sw) and sw[j] < r:
            j += 1
        if j < len(sw) and (not out or sw[j] > out[-1]):
            out.append(sw[j])
    return out


def set_size(w, h):
    if ns is not None:  # 위쪽 가장자리 고정(코코아 좌표는 아래가 원점)
        nsw, f0, setf = ns
        fh = f0.h + (h - geo0.height())
        setf(_NSRect(f0.x, f0.y + f0.h - fh, f0.w + (w - geo0.width()), fh))
    else:
        win.setGeometry(geo0.x(), geo0.y(), w, h)


def phase(name, secs):
    gaps: list[float] = []
    el = QElapsedTimer()
    el.start()
    last = [el.nsecsElapsed()]
    t5 = QTimer()
    t5.setTimerType(Qt.PreciseTimer)
    t5.setInterval(5)

    def tick():
        n = el.nsecsElapsed()
        gaps.append((n - last[0]) / 1e6)
        last[0] = n

    t5.timeout.connect(tick)
    mv = QTimer()
    mv.setTimerType(Qt.PreciseTimer)
    mv.setInterval(args.step_ms)
    k = [0]

    def step():
        k[0] += 1
        a = k[0] * 0.07
        t = time.perf_counter()
        set_size(geo0.width() + int(120 * math.sin(a)), geo0.height() + int(80 * math.sin(a * 0.8)))
        geo_ms.append((time.perf_counter() - t) * 1000)

    if name == "resize":
        mv.timeout.connect(step)
    geo_ms.clear()
    sp = None
    if args.sample and name == "resize":
        sp = subprocess.Popen(["sample", str(os.getpid()), str(max(1, int(secs * 0.6))), "1", "-mayDie", "-file", args.sample],
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        started = threading.Event()

        def rd():
            for line in sp.stdout:
                if line.startswith("Sampling process"):
                    started.set()
        threading.Thread(target=rd, daemon=True).start()
        tw = time.perf_counter()
        while not started.is_set() and time.perf_counter() - tw < 20:
            run(50)
    d0, dl0 = p.dropped_frames, p.delayed_frames
    tp0 = p.time_pos
    t0 = time.perf_counter()
    t5.start()
    if name == "resize":
        mv.start()
    run(secs * 1000)
    t5.stop()
    mv.stop()
    t1 = time.perf_counter()
    dt = t1 - t0
    tp1 = p.time_pos
    d1, dl1 = p.dropped_frames, p.delayed_frames
    set_size(geo0.width(), geo0.height())
    run(400)
    while sp is not None and sp.poll() is None:
        run(100)
    pres = presented(t0, t1)
    iv = [(b - a) * 1000 for a, b in zip(pres, pres[1:])]
    fr_ms = 1000.0 / fps
    g = gaps[2:]
    cm = [d for t, d in comp if t0 <= t <= t1]
    r = dict(
        presented=len(pres), shown_fps=round(len(pres) / dt, 1),
        iv_med=round(statistics.median(iv), 1) if iv else 0, iv_p95=round(pct(iv, .95), 1), iv_max=round(max(iv, default=0), 1),
        stutters=sum(1 for x in iv if x > fr_ms * 1.5), skips=sum(1 for x in iv if x > fr_ms * 2), long_gaps=sum(1 for x in iv if x > 100),
        mpv_drops=d1 - d0, mpv_delayed=dl1 - dl0, progress=round((tp1 - tp0) / dt, 2) if tp1 >= tp0 else None,
        loop_med=round(statistics.median(g), 1) if g else 0, loop_p95=round(pct(g, .95), 1), loop_max=round(max(g, default=0), 1),
        steps=len(geo_ms), geo_med=round(statistics.median(geo_ms), 1) if geo_ms else 0,
        geo_p95=round(pct(geo_ms, .95), 1), geo_max=round(max(geo_ms, default=0), 1),
        composes=len(cm), comp_med=round(statistics.median(cm), 1) if cm else 0, comp_p95=round(pct(cm, .95), 1),
        comp_max=round(max(cm, default=0), 1), comp_share=round(sum(cm) / (dt * 1000), 2),
    )
    res[name] = r
    print(name, r, flush=True)


if args.idle > 0:
    phase("idle", args.idle)
phase("resize", args.seconds)
sync.pause()
if args.json:
    Path(args.json).write_text(json.dumps(res, ensure_ascii=False, indent=1))
cv.shutdown()
os._exit(0)
