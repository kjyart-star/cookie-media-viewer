"""성능 측정: 실제 창 + Canvas 로 대용량 영상의 열기·재생·탐색·프레임 이동·역재생·2/4개 동시 재생을 잰다.
사용: ONEVIEW_NOAUDIO=1 uv run python scripts/perfcheck.py [--dir 폴더] [--files a.mov b.mp4 ...] [--only single|multi] [--json 출력.json]
기본은 --dir 의 큰 파일 5개(코덱별) 단일 측정 + 큰 2개 좌우 + 4개 2x2. 판정 기준은 맨 아래 verdict()."""
import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

os.environ.setdefault("ONEVIEW_NOAUDIO", "1")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
from oneview.__main__ import make_app  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("--dir", default=os.environ.get("CMV_BIG_DIR", ""))
ap.add_argument("--files", nargs="*")
ap.add_argument("--only", choices=["single", "multi"])
ap.add_argument("--json")
ap.add_argument("--play", type=float, default=3.0)
args = ap.parse_args()
if not args.dir and not args.files:
    print("안내: --dir, --files 또는 환경변수 CMV_BIG_DIR 로 큰 영상 폴더를 지정하세요. 건너뜀.")
    sys.exit(0)

if os.environ.get("CMV_TEST_HIDE") not in ("screen", "0"):  # 점검은 화면에 창을 띄우지 않는다(숨김 모드)
    os.environ["CMV_TEST_HIDE"] = "1"
app = make_app()
from oneview.ui.main_window import MainWindow  # noqa: E402

VEXT = (".mov", ".mp4", ".mkv", ".m4v", ".webm")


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


def rss_mb():
    out = subprocess.run(["ps", "-o", "rss=", "-p", str(os.getpid())], capture_output=True, text=True).stdout
    return int(out.strip() or 0) / 1024


def probe(p):
    o = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                        "stream=codec_name,pix_fmt,width,height", "-of", "csv=p=0", str(p)],
                       capture_output=True, text=True).stdout.strip()
    return o.replace(",", " ")


def pick_files():
    if args.files:
        return [Path(f) for f in args.files]
    fs = sorted((p for p in Path(args.dir).rglob("*") if p.suffix.lower() in VEXT),
                key=lambda p: p.stat().st_size, reverse=True)
    return fs


win = MainWindow()
win.resize(1600, 900)
win.show()
win.raise_()
pump(600)
cv, sync = win.canvas, win.sync
events: dict[int, int] = {}  # 슬롯별 playback-restart 횟수


def counters(i):
    m = cv.player(i).m
    return dict(drop=m.frame_drop_count or 0, ddrop=m.decoder_frame_drop_count or 0,
                delayed=m.vo_delayed_frame_count or 0)


def unload_all():
    sync.pause()
    for i in range(4):
        if cv.player(i):
            cv.clear(i)
    pump(300)


def load(slot, path):
    """슬롯에 불러오고 첫 프레임이 나올 때까지(초). 못 나오면 None."""
    cv.load(slot, path)
    p = cv.player(slot)
    events[slot] = 0
    p.m.event_callback("playback-restart")(lambda ev, s=slot: events.__setitem__(s, events.get(s, 0) + 1))
    t0 = time.time()
    ok = wait(lambda: events.get(slot, 0) > 0 and cv._slots[slot].w and not cv._slots[slot].dirty, 60.0)
    return None if ok is None else time.time() - t0


def seek_time_to(t):
    """sync.seek_time 후 모든 슬롯이 탐색을 마칠 때까지(초)"""
    ps = [i for i in range(4) if cv.player(i)]
    base = {i: events.get(i, 0) for i in ps}
    f0 = cv.frames_painted
    t0 = time.time()
    sync.seek_time(t)
    ok = wait(lambda: all(events.get(i, 0) > base[i] for i in ps) and cv.frames_painted > f0, 20.0)
    return None if ok is None else time.time() - t0


def step_loop(delta, n=20):
    """frame-step n 번 각각의 지연 평균·최대(ms). 한 단계의 완료 = 프레임 번호 변화 + 화면 갱신."""
    p = cv.player(0)
    lat = []
    for _ in range(n):
        f = p.frame
        f0 = cv.frames_painted
        t0 = time.time()
        sync.step(delta)
        ok = wait(lambda: p.frame != f and cv.frames_painted > f0, 5.0)
        if ok is None:
            lat.append(5000.0)
            break
        lat.append((time.time() - t0) * 1000)
    return sum(lat) / len(lat), max(lat)


def play_measure(seconds):
    """재생 seconds 초. ratio = 호출 직후부터(시작 지연 포함), steady = 0.8초 뒤부터의 정상 상태 진행 비율."""
    ps = [i for i in range(4) if cv.player(i)]
    c0 = {i: counters(i) for i in ps}
    tp0 = {i: cv.player(i).time_pos for i in ps}
    painted0 = cv.frames_painted
    t0 = time.time()
    sync.play()
    t_start = time.time() - t0
    pump(800)
    tpw = {i: cv.player(i).time_pos for i in ps}
    tw = time.time()
    pump(int(seconds * 1000))
    dt = time.time() - t0
    tp1 = {i: cv.player(i).time_pos for i in ps}
    t1 = time.time()
    painted = cv.frames_painted - painted0
    c1 = {i: counters(i) for i in ps}
    sync.pause()
    return dict(
        ratio=[round((tp1[i] - tp0[i]) / dt, 3) for i in ps],
        steady=[round((tp1[i] - tpw[i]) / (t1 - tw), 3) for i in ps],
        drop=max(0, sum(c1[i]["drop"] - c0[i]["drop"] for i in ps)),
        ddrop=max(0, sum(c1[i]["ddrop"] - c0[i]["ddrop"] for i in ps)),
        delayed=max(0, sum(c1[i]["delayed"] - c0[i]["delayed"] for i in ps)),
        paint_fps=round(painted / dt, 1),
    )


def reverse_measure():
    """역재생: (첫 움직임까지 초, 이후 2초 진행 비율). 안 움직이면 (None, 0)"""
    p = cv.player(0)
    t = min(p.duration * 0.5, p.duration - 3)
    seek_time_to(t)
    tp0 = p.time_pos
    t0 = time.time()
    sync.play_reverse()
    first = wait(lambda: p.time_pos < tp0 - 0.05, 6.0)
    if first is None:
        sync.pause()
        return None, 0.0
    tpa, ta = p.time_pos, time.time()
    pump(2000)
    ratio = (tpa - p.time_pos) / (time.time() - ta)
    sync.pause()
    return round(first, 2), round(ratio, 3)


def fbo_mb(slots):
    return sum(cv._slots[i].w * cv._slots[i].h * 8 for i in slots if cv._slots[i]) / 1e6


results = {"single": [], "multi": []}
files = pick_files()
big = files[:12]

if args.only != "multi":
    # 코덱 종류별로 큰 순서 최소 5개: 큰 파일 5개 + 작은 hf 하나
    singles = list(big[:5]) if not args.files else big
    if not args.files and len(files) > 5:
        singles.append(files[5])
    cv.set_layout("single")
    for f in singles:
        unload_all()
        r = dict(file=f.name[:28], size_mb=round(f.stat().st_size / 1e6), fmt=probe(f))
        r["open_s"] = load(0, f)
        if r["open_s"] is None:
            r["error"] = "첫 프레임 없음"
            results["single"].append(r)
            print(json.dumps(r, ensure_ascii=False), flush=True)
            continue
        m = cv.player(0).m
        r["hwdec"] = m.hwdec_current
        r["fbo_mb"] = round(fbo_mb([0]))
        pump(300)
        r["play"] = play_measure(args.play)
        d = cv.player(0).duration
        r["seek_mid_s"] = seek_time_to(d * 0.5)
        r["seek_end_s"] = seek_time_to(max(0.0, d - 1.0))
        seek_time_to(d * 0.3)
        r["step_fwd_ms"], r["step_fwd_max"] = step_loop(1)
        r["step_back_ms"], r["step_back_max"] = step_loop(-1)
        r["reverse_first_s"], r["reverse_ratio"] = reverse_measure()
        r["rss_mb"] = round(rss_mb())
        results["single"].append(r)
        print(json.dumps(r, ensure_ascii=False, default=str), flush=True)

if args.only != "single":
    for n, lay in ((2, "side"), (4, "quad")):
        unload_all()
        fs = big[:n]
        r = dict(layout=lay, files=[f.name[:20] for f in fs])
        cv.set_layout(lay)
        t0 = time.time()
        r["open_s"] = [load(i, f) for i, f in enumerate(fs)]
        r["open_total_s"] = round(time.time() - t0, 2)
        r["hwdec"] = [cv.player(i).m.hwdec_current for i in range(n)]
        r["fbo_mb"] = round(fbo_mb(range(n)))
        pump(300)
        r["play"] = play_measure(args.play)
        d = min(cv.player(i).duration for i in range(n))
        r["seek_mid_s"] = seek_time_to(d * 0.5)
        r["rss_mb"] = round(rss_mb())
        results["multi"].append(r)
        print(json.dumps(r, ensure_ascii=False, default=str), flush=True)


def verdict():
    print("\n=== 판정 ===")
    for r in results["single"]:
        if "error" in r:
            print("FAIL", r["file"], r["error"])
            continue
        long_gop_4k = "3840" in r["fmt"] and "h264" in r["fmt"]
        lim = 2.0 if long_gop_4k else 1.0
        ratio = min(r["play"]["steady"])
        checks = [("진행비율>=0.95", ratio >= 0.95), ("드롭<=2", r["play"]["drop"] + r["play"]["ddrop"] <= 2),
                  (f"탐색<={lim}s", max(r["seek_mid_s"] or 99, r["seek_end_s"] or 99) <= lim),
                  ("스텝앞<=100ms", r["step_fwd_ms"] <= 100), ("역재생 진행", r["reverse_ratio"] > 0.5)]
        bad = [n for n, ok in checks if not ok]
        print("PASS" if not bad else "FAIL", r["file"], "미달: " + ",".join(bad) if bad else "")
    for r in results["multi"]:
        ratio = min(r["play"]["steady"])
        need = 0.9
        print("PASS" if ratio >= need else "FAIL", r["layout"], f"min ratio={ratio} (기준 {need})")


verdict()
if args.json:
    Path(args.json).write_text(json.dumps(results, ensure_ascii=False, indent=1, default=str))
unload_all()
win.close()
os._exit(0)
