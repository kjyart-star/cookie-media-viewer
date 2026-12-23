"""전체 화면 진입/해제 시간: 「키 입력(toggle_fullscreen) → 전체 크기 첫 프레임이 그려진 시각」과 전환 중 재생 끊김.
사용: CMV_TEST_HIDE=screen ONEVIEW_NOAUDIO=1 uv run python scripts/fsperf.py 파일.mp4 [--native 0|1] [--repeat 3] [--json out.json]
--native 1 = macOS 기본 전체화면(Space 애니메이션), 0 = 즉시(기본). 설정은 임시 폴더로 격리한다. 창은 보조(내장) 화면에만 뜬다."""
import argparse
import json
import math
import os
import statistics
import sys
import tempfile
import time
from pathlib import Path

os.environ.setdefault("ONEVIEW_NOAUDIO", "1")
os.environ.setdefault("ONEVIEW_SETTINGS_DIR", tempfile.mkdtemp(prefix="cmv_fsperf_"))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
if os.environ.get("CMV_TEST_HIDE") not in ("screen", "0"):
    os.environ["CMV_TEST_HIDE"] = "1"
from PySide6.QtCore import QElapsedTimer, QEventLoop, QTimer, Qt  # noqa: E402

from oneview.__main__ import make_app  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("file")
ap.add_argument("--native", type=int, default=0)
ap.add_argument("--repeat", type=int, default=3)
ap.add_argument("--json")
args = ap.parse_args()

app = make_app()
from oneview import canvas as cvmod  # noqa: E402
from oneview.ui.main_window import MainWindow  # noqa: E402

paints: list[tuple[float, int, int]] = []   # (시각, 캔버스 폭, 높이) paintGL 마다
allocs = [0]
_orig_paint = cvmod.Canvas.paintGL
_orig_alloc = cvmod.Canvas._alloc


def _paint(self):
    t = time.perf_counter()
    _orig_paint(self)
    if os.environ.get('XP_DBG'):
        print('    paintGL %.1fms size %dx%d' % ((time.perf_counter() - t) * 1000, self.width(), self.height()), flush=True)
    paints.append((time.perf_counter(), self.width(), self.height()))


def _alloc(self, *a, **k):
    allocs[0] += 1
    return _orig_alloc(self, *a, **k)


cvmod.Canvas.paintGL = _paint
cvmod.Canvas._alloc = _alloc


def run(ms):
    loop = QEventLoop()
    QTimer.singleShot(int(ms), loop.quit)
    loop.exec()


def pct(v, q):
    s = sorted(v)
    return s[min(len(s) - 1, int(math.ceil(q * len(s))) - 1)] if s else 0.0


def ns_state(win):
    """NSWindow 의 전체 화면 Space 사용 여부(맥만)"""
    if sys.platform != "darwin":
        return {}
    import ctypes
    import ctypes.util
    objc = ctypes.cdll.LoadLibrary(ctypes.util.find_library("objc"))
    objc.objc_getClass.restype = ctypes.c_void_p
    objc.sel_registerName.restype = ctypes.c_void_p
    send = objc.objc_msgSend
    send.restype = ctypes.c_void_p
    send.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    w = send(ctypes.c_void_p(int(win.winId())), objc.sel_registerName(b"window"))
    sm = ctypes.cast(send, ctypes.CFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p, ctypes.c_void_p))
    return {"collectionBehavior": sm(w, objc.sel_registerName(b"collectionBehavior")),
            "styleMask": sm(w, objc.sel_registerName(b"styleMask"))}


win = MainWindow()
win.resize(1280, 760)
if hasattr(win, "mac_native_fs"):
    win.mac_native_fs = bool(args.native)
win.show()
run(500)
xp = os.environ.get("XP_MODE", "")
if xp.startswith("ns"):
    import ctypes, ctypes.util
    objc = ctypes.cdll.LoadLibrary(ctypes.util.find_library("objc"))
    objc.objc_getClass.restype = ctypes.c_void_p
    objc.sel_registerName.restype = ctypes.c_void_p
    send = objc.objc_msgSend
    send.restype = ctypes.c_void_p
    send.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    w = send(ctypes.c_void_p(int(win.winId())), objc.sel_registerName(b"window"))
    setb = ctypes.cast(send, ctypes.CFUNCTYPE(None, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_ulong))
    getb = ctypes.cast(send, ctypes.CFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p, ctypes.c_void_p))
    cur = getb(w, objc.sel_registerName(b"collectionBehavior"))
    new = {"nsnone": (cur & ~128) | 512, "nsclear": cur & ~128, "nsaux": (cur & ~128) | 256}[xp]
    setb(w, objc.sel_registerName(b"setCollectionBehavior:"), new)
    print("behavior", cur, "->", new, flush=True)
if xp == "flags":
    h = win.windowHandle()
    h.setFlags(h.flags() | Qt.CustomizeWindowHint | Qt.WindowTitleHint | Qt.WindowSystemMenuHint
               | Qt.WindowMinMaxButtonsHint | Qt.WindowCloseButtonHint)
    print("flags", int(h.flags().value), flush=True)
    run(300)
cv, sync = win.canvas, win.sync
win.open_paths([Path(args.file)])
run(1500)
p = cv.player(0)
sync.set_loop(True)   # 짧은 파일도 계속 재생
sync.play()
run(1500)
scr = win.screen()
sg = scr.geometry()
print("screen", scr.name(), sg, "window", win.geometry(), flush=True)
res = {"file": args.file, "native": args.native, "screen": scr.name(), "runs": []}


t0 = 0.0


def one(entering: bool):
    """toggle 한 번을 재고, 안정될 때까지 1.5초 관찰. 반환: 지표 dict"""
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
        if os.environ.get('XP_DBG') and gaps[-1] > 40:
            print('    gap %.0fms ended at +%.0fms' % (gaps[-1], (time.perf_counter() - t0) * 1000), flush=True)
        last[0] = n

    t5.timeout.connect(tick)
    t5.start()
    run(300)
    global t0
    paints.clear()
    allocs[0] = 0
    gaps.clear()
    t0 = time.perf_counter()
    tp0 = p.time_pos
    d0 = p.dropped_frames
    f0 = cv.frames_painted
    t0 = time.perf_counter()
    win.toggle_fullscreen()
    t_ret = time.perf_counter()
    state_t = [None]
    chk = QTimer()
    chk.setInterval(1)

    def poll():
        if state_t[0] is None and win.isFullScreen() == entering:
            state_t[0] = time.perf_counter()

    chk.timeout.connect(poll)
    chk.start()
    run(900)
    if os.environ.get('XP_DBG'):
        print('  dbg 900ms: tp', round(p.time_pos, 2), 'paused', getattr(p, 'paused', None), 'frames', cv.frames_painted, flush=True)
    run(900)
    chk.stop()
    t5.stop()
    # 목표 크기: 진입이면 화면 전체, 해제면 전체 화면 전 크기
    tw, th = (sg.width(), sg.height()) if entering else (win.canvas.width(), win.canvas.height())
    if entering:
        hit = [t for t, w, h in paints if t >= t0 and w >= sg.width() - 8 and h >= sg.height() - 45]  # 노치 화면은 메뉴 막대 높이만큼 빠질 수 있다
    else:
        hit = [t for t, w, h in paints if t >= t0 and w < sg.width() - 100]
    first = hit[0] if hit else None
    # 첫 목표 프레임 이후 안정(마지막 paint 크기 = 최종 크기)
    sizes = sorted({(w, h) for t, w, h in paints if t >= t0})
    after = [g for g in gaps]
    pn = [t for t, _w, _h in paints if t >= t0]
    win_end = (first + 0.3) if first else (t0 + 1.0)
    in_win = [t for t in pn if t0 <= t <= win_end]
    r = dict(entering=entering,
             call_ms=round((t_ret - t0) * 1000, 1),                        # toggle_fullscreen() 이 돌아오기까지(앱 몫, 동기 부분)
             state_ms=round((state_t[0] - t0) * 1000, 1) if state_t[0] else None,   # isFullScreen() 이 바뀐 시각
             first_full_ms=round((first - t0) * 1000, 1) if first else None,       # 목표 크기 첫 프레임이 그려진 시각
             paints_to_first=len([t for t in pn if first and t <= first]),
             allocs=allocs[0], sizes=[list(s) for s in sizes][:6],
             loop_max=round(max(after, default=0), 1), loop_p95=round(pct(after, .95), 1),
             paints_300ms_after=len(in_win),
             drops=p.dropped_frames - d0, frames_painted=cv.frames_painted - f0,
             progress=round((p.time_pos - tp0) / 1.8, 2),                  # 1.8 초 동안 재생이 나아간 비율(1.0 = 끊김 없음)
             ns=ns_state(win))
    return r


for i in range(args.repeat):
    a = one(True)
    run(600)
    b = one(False)
    run(600)
    res["runs"].append({"enter": a, "leave": b})
    print("enter", a, flush=True)
    print("leave", b, flush=True)
for k in ("enter", "leave"):
    v = [r[k]["first_full_ms"] for r in res["runs"] if r[k]["first_full_ms"] is not None]
    if v:
        print(k, "first_full_ms 중앙값", statistics.median(v), "최소", min(v), "최대", max(v), flush=True)
sync.pause()
if args.json:
    Path(args.json).write_text(json.dumps(res, ensure_ascii=False, indent=1))
cv.shutdown()
os._exit(0)
