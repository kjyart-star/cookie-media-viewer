"""시퀀스 재생 실측: 실제 앱 경로(Canvas + Player + SyncController)로 시퀀스를 목표 fps 로 재생해 실제 fps·드롭을 잰다.
사용: uv run python scripts/seqbench.py 폴더1 폴더2 ... [--fps 24 30 60] [--opts "demuxer-readahead-secs=10,..."] [--json 출력.json]
      [--cache always] [--limit-gb 2]   <- 프레임 캐시를 만들고 다 되어 교체된 뒤에 잰다(없으면 원본 재생). 설정·캐시는 임시 폴더로 격리한다.
 - 폴더 = 번호 붙은 이미지 시퀀스 하나(예: .../png_4k). 창은 숨김 모드(CMV_TEST_HIDE=1)로만 띄운다.
 - --opts 는 ONEVIEW_MPVOPTS 와 같다(mpv 옵션 실험용). 옵션은 Player 생성 때 읽히므로 옵션 조합마다 따로 실행한다.
 - 출력 열: 목표 fps / 진행 fps(time-pos 진행 x fps = 앱이 실제로 따라간 속도) / 그린 fps(화면에 새로 그려진 횟수/초) / 드롭 합 / 시작 지연.
   진행 fps(actual) = 정상 구간(전체 진행의 10~90%)의 time-pos 기울기 x fps. api_fps 는 같은 값을 SyncController.measured_fps(최근 1초 창)로 읽은 평균."""
import argparse
import json
import os
import sys
import time
from pathlib import Path

os.environ.setdefault("ONEVIEW_NOAUDIO", "1")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

ap = argparse.ArgumentParser()
ap.add_argument("dirs", nargs="+")
ap.add_argument("--fps", nargs="*", type=float, default=[24, 30, 60])
ap.add_argument("--opts", default="")
ap.add_argument("--json")
ap.add_argument("--max", type=float, default=6.0, help="한 번 재생을 최대 몇 초 지켜볼지")
ap.add_argument("--cache", choices=("off", "always"), default="off", help="always: 시퀀스를 열면 캐시를 만들고 교체된 뒤에 잰다")
ap.add_argument("--limit-gb", type=float, default=0.0, help="캐시 용량 한도(GB, 0=자동)")
args = ap.parse_args()
import tempfile  # noqa: E402

os.environ.setdefault("ONEVIEW_SETTINGS_DIR", tempfile.mkdtemp(prefix="oneview-cfg-"))   # 사용자 설정을 건드리지 않게
os.environ.setdefault("ONEVIEW_CACHE_DIR", tempfile.mkdtemp(prefix="oneview-seqcache-"))
if args.opts:
    os.environ["ONEVIEW_MPVOPTS"] = args.opts
if os.environ.get("CMV_TEST_HIDE") not in ("screen", "0"):
    os.environ["CMV_TEST_HIDE"] = "1"

from oneview.__main__ import make_app  # noqa: E402
from oneview.media import detect_sequence  # noqa: E402

app = make_app()
from oneview.ui.main_window import MainWindow  # noqa: E402

win = MainWindow()
win.resize(1600, 900)
win.show()
cv, sync = win.canvas, win.sync
win.seqcache.set_mode("always" if args.cache == "always" else "off")
win.seqcache.set_limit_gb(args.limit_gb)


def pump(ms):
    end = time.time() + ms / 1000
    while time.time() < end:
        app.processEvents()
        time.sleep(0.002)


def wait(cond, timeout=20.0):
    t0 = time.time()
    while time.time() - t0 < timeout:
        app.processEvents()
        if cond():
            return time.time() - t0
        time.sleep(0.001)
    return None


def counters():
    m = cv.player(0).m
    return (m.frame_drop_count or 0) + (m.decoder_frame_drop_count or 0), m.vo_delayed_frame_count or 0


def first_file(d: Path):
    return sorted(p for p in d.iterdir() if p.is_file())[0]


def run(d: Path, fps: float):
    sq = detect_sequence(first_file(d))
    if sq is None:
        return dict(dir=d.name, fps=fps, error="시퀀스 인식 실패")
    sync.pause()
    ev = [0]
    cv.load(0, sq, fps)
    p = cv.player(0)
    p.m.event_callback("playback-restart")(lambda e: ev.__setitem__(0, ev[0] + 1))
    t0 = time.time()
    if wait(lambda: ev[0] > 0 and cv._slots[0].w and not cv._slots[0].dirty, 60) is None:
        return dict(dir=d.name, fps=fps, error="첫 프레임 없음")
    open_s = time.time() - t0
    cache_s = lvl = None
    if args.cache == "always":
        tc = time.time()
        if wait(lambda: p.cache_view or (win.seqcache.state_of(p) and win.seqcache.state_of(p).reason), 300) is None or not p.cache_view:
            return dict(dir=d.name, fps=fps, error="캐시 교체 안 됨: " + str(win.seqcache.status(p)[0]))
        cache_s, lvl = round(time.time() - tc, 2), win.seqcache.cache_of(p).level
        pump(500)
    sync.seek_frame(0)
    pump(300)
    n = sq.length
    drop0, delay0 = counters()
    painted0 = cv.frames_painted
    samples = []  # (벽시계, time-pos)
    t_play = time.time()
    sync.play()
    first_move = None
    api = []  # Player.measured_fps / SyncController.measured_fps 를 재생 중 주기적으로 읽어 본다
    while time.time() - t_play < args.max:
        app.processEvents()
        tp = p.time_pos
        now = time.time()
        if first_move is None and tp > 0:
            first_move = now - t_play
        samples.append((now, tp))
        if tp > 0.3 * (n - 1) / fps and sync.measured_fps is not None:
            api.append(sync.measured_fps)
        if p.eof or tp >= (n - 1) / fps - 1e-6:
            break
        time.sleep(0.004)
    wall = time.time() - t_play
    painted = cv.frames_painted - painted0
    sync.pause()
    drop1, delay1 = counters()
    pos = [s for s in samples if s[1] > 0]
    end = pos[-1][1] if pos else 0
    lo, hi = 0.1 * end, 0.9 * end
    mid = [s for s in pos if lo <= s[1] <= hi]
    if len(mid) >= 2 and mid[-1][0] > mid[0][0]:
        speed = (mid[-1][1] - mid[0][1]) / (mid[-1][0] - mid[0][0])
    else:
        speed = (end / wall) if wall else 0
    return dict(dir=d.name, size=f"{sq.count}장", target=fps, actual=round(speed * fps, 1), painted_fps=round(painted / wall, 1),
                drop=drop1 - drop0, delayed=delay1 - delay0, start_s=round(first_move or -1, 2), open_s=round(open_s, 2),
                reached=round(end * fps), of=n,
                api_fps=round(sum(api) / len(api), 1) if api else None, api_drop=sync.dropped_frames,
                cache_build_s=cache_s, cache_level=lvl)


rows = []
for d in args.dirs:
    for f in args.fps:
        r = run(Path(d), f)
        r["opts"] = args.opts
        r["cache"] = args.cache
        rows.append(r)
        cv.clear(0)
        pump(300)
        print(json.dumps(r, ensure_ascii=False), flush=True)
if args.json:
    Path(args.json).write_text(json.dumps(rows, ensure_ascii=False, indent=1))
os._exit(0)
