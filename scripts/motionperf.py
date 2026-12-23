"""재생 중 창 이동·리사이즈 성능: GUI 이벤트 루프 지연(5ms 타이머 실제 간격), paintGL 1회 시간, 재생 fps(그려진 프레임/초)를 잰다.
사용: CMV_TEST_HIDE=screen ONEVIEW_NOAUDIO=1 uv run python scripts/motionperf.py 파일.mov [--seconds 4] [--json out.json]
단계: idle(가만히 재생) / move(16ms 마다 창 이동) / resize(16ms 마다 크기 변경) / both. 설정은 임시 폴더로 격리한다.
숨김 모드(기본 1)에서는 vsync 대기가 재현되지 않을 수 있으니 실제 측정은 CMV_TEST_HIDE=screen(보조 화면) 으로 한다."""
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
os.environ.setdefault("ONEVIEW_SETTINGS_DIR", tempfile.mkdtemp(prefix="cmv_motion_"))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
if os.environ.get("CMV_TEST_HIDE") not in ("screen", "0"):
    os.environ["CMV_TEST_HIDE"] = "1"
from PySide6.QtCore import QElapsedTimer, QEventLoop, QPoint, QTimer, Qt  # noqa: E402

from oneview.__main__ import make_app  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("file")
ap.add_argument("--seconds", type=float, default=4.0)
ap.add_argument("--json")
ap.add_argument("--phases", default="idle,move,resize,both")
args = ap.parse_args()

app = make_app()
from oneview import canvas as cvmod  # noqa: E402
from oneview.ui.main_window import MainWindow  # noqa: E402

paint_ms: list[float] = []
_orig = cvmod.Canvas.paintGL


def _timed(self):
    t = time.perf_counter()
    _orig(self)
    paint_ms.append((time.perf_counter() - t) * 1000)


cvmod.Canvas.paintGL = _timed
alloc_n = [0]
_orig_alloc = cvmod.Canvas._alloc


def _count_alloc(self, *a, **k):
    alloc_n[0] += 1
    return _orig_alloc(self, *a, **k)


cvmod.Canvas._alloc = _count_alloc
render_ms: list[float] = []
geo_ms: list[float] = []   # setGeometry 호출 1회가 막힌 시간(리사이즈/이동 중)
_orig_render = cvmod.Player.render


def _old_render(self, fbo, w, h, fmt):  # 수정 전 동작(block_for_target_time 기본 True) 재현: MOTION_BASELINE=1
    self.ctx.render(opengl_fbo={"w": w, "h": h, "fbo": fbo, "internal_format": fmt}, flip_y=False)


if os.environ.get("MOTION_BASELINE"):
    _orig_render = _old_render


def _timed_render(self, *a, **k):
    t = time.perf_counter()
    _orig_render(self, *a, **k)
    render_ms.append((time.perf_counter() - t) * 1000)


cvmod.Player.render = _timed_render


def run(ms):
    loop = QEventLoop()
    QTimer.singleShot(int(ms), loop.quit)
    loop.exec()


def pct(v, q):
    s = sorted(v)
    return s[min(len(s) - 1, int(math.ceil(q * len(s))) - 1)] if s else 0.0


win = MainWindow()
win.resize(1280, 760)
win.show()
run(500)
cv, sync = win.canvas, win.sync
win.open_paths([Path(args.file)])
run(1500)
p = cv.player(0)
sync.play()
run(1200)

geo0 = win.geometry()
print("exposed", win.windowHandle().isExposed(), win.screen().name(), win.geometry(), flush=True)
res = {"file": args.file, "mode": os.environ["CMV_TEST_HIDE"], "size": list(p.size)}


def phase(name):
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
    mv.setInterval(16)
    k = [0]

    def move():
        k[0] += 1
        a = k[0] * 0.15
        x, y, w, h = geo0.x(), geo0.y(), geo0.width(), geo0.height()
        if name in ("move", "both"):
            x += int(60 * math.sin(a))
            y += int(40 * math.cos(a))
        if name in ("resize", "both"):
            w += int(120 * math.sin(a * 0.7))
            h += int(80 * math.cos(a * 0.7))
        t = time.perf_counter()
        win.setGeometry(x, y, w, h)
        geo_ms.append((time.perf_counter() - t) * 1000)

    if name != "idle":
        mv.timeout.connect(move)
        mv.start()
    paint_ms.clear()
    render_ms.clear()
    geo_ms.clear()
    alloc_n[0] = 0
    f0, tp0, t0 = cv.frames_painted, p.time_pos, time.perf_counter()
    t5.start()
    run(args.seconds * 1000)
    t5.stop()
    mv.stop()
    dt = time.perf_counter() - t0
    f1, tp1 = cv.frames_painted, p.time_pos
    win.setGeometry(geo0)
    run(400)
    g = gaps[2:]
    r = dict(loop_med=round(statistics.median(g), 2), loop_p95=round(pct(g, .95), 2), loop_max=round(max(g), 1),
             fps=round((f1 - f0) / dt, 1), progress=round((tp1 - tp0) / dt, 2),
             paint_med=round(statistics.median(paint_ms), 2) if paint_ms else 0,
             paint_p95=round(pct(paint_ms, .95), 2), paint_max=round(max(paint_ms, default=0), 1),
             render_med=round(statistics.median(render_ms), 2) if render_ms else 0, render_p95=round(pct(render_ms, .95), 2),
             geo_med=round(statistics.median(geo_ms), 2) if geo_ms else 0, geo_p95=round(pct(geo_ms, .95), 2),
             geo_max=round(max(geo_ms, default=0), 1), fbo_allocs=alloc_n[0])
    res[name] = r
    print(name, r, flush=True)


for ph in args.phases.split(","):
    phase(ph)
sync.pause()
if args.json:
    Path(args.json).write_text(json.dumps(res, ensure_ascii=False, indent=1))
cv.shutdown()
os._exit(0)
