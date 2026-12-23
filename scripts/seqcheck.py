"""이미지 시퀀스 점검: 이름 변형 인식, 24fps 재생 진행·드롭, fps 12/30/60 실제 속도, 임의 탐색 정확도(번호를 색으로 심은 프레임),
프레임 이동, 역재생, 반복, A-B, 누락 프레임, 메모리, 시퀀스+영상/와이프/차이/4K 2개 동시 재생.
사용: ONEVIEW_NOAUDIO=1 uv run python scripts/seqcheck.py <생성 폴더> [--json 출력.json] [--quick]
생성 폴더에 시퀀스가 없으면 만든다(1080p 240장 PNG, 4K 120장 PNG, 2K 16bit TIFF·float EXR 120장, 이름 변형들)."""
import argparse
import json
import os
import random
import subprocess
import sys
import time
from pathlib import Path

import numpy as np
from PIL import Image
from PySide6.QtCore import QPointF

os.environ.setdefault("ONEVIEW_NOAUDIO", "1")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
from oneview.__main__ import make_app  # noqa: E402
from oneview.media import detect_sequence  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("root")
ap.add_argument("--json")
ap.add_argument("--quick", action="store_true", help="4K·float 대형 세트를 건너뛴다")
args = ap.parse_args()
ROOT = Path(args.root)
ROOT.mkdir(parents=True, exist_ok=True)


# ---------------- 생성 ----------------
def code_color(n):
    """프레임 번호 -> 색(16 단위로 벌려 ±1 오차에 안전). 0 이상 4095."""
    return (n % 16) * 16, ((n // 16) % 16) * 16, ((n // 256) % 16) * 16


def decode_color(rgb):
    r, g, b = (int(round(v / 16.0)) for v in rgb)
    return r + g * 16 + b * 256


def gen_code_seq(folder, pattern, numbers, size=(640, 360)):
    """pattern 예: '결전_{n:04d}.png'. 프레임 내용 = 번호 색."""
    folder.mkdir(parents=True, exist_ok=True)
    if any(folder.iterdir()):
        return
    for n in numbers:
        r, g, b = code_color(n)
        Image.new("RGB", size, (r, g, b)).save(folder / pattern.format(n=n))


def gen_load_seq(folder, w, h, count, ext="png"):
    """재생 부하용: 번호 색 블록 + 그라디언트·약한 노이즈(실제 PNG 처럼 압축이 안 되게)."""
    folder.mkdir(parents=True, exist_ok=True)
    if len(list(folder.iterdir())) >= count:
        return
    rng = np.random.default_rng(1)
    gx = np.linspace(0, 255, w, dtype=np.uint8)[None, :].repeat(h, 0)
    for n in range(1, count + 1):
        noise = rng.integers(0, 24, (h, w), dtype=np.uint8)
        arr = np.stack([gx, np.roll(gx, n * 7, 1), noise], -1)
        r, g, b = code_color(n)
        arr[h // 2 - 40: h // 2 + 40, w // 2 - 40: w // 2 + 40] = (r, g, b)
        Image.fromarray(arr).save(folder / f"fr_{n:04d}.{ext}", compress_level=1)


def gen_ffmpeg_seq(folder, size, count, pix, ext):
    folder.mkdir(parents=True, exist_ok=True)
    if len(list(folder.iterdir())) >= count:
        return
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc2=size={size}:rate=24",
                    "-frames:v", str(count), "-pix_fmt", pix, str(folder / f"fr_%04d.{ext}")], check=True)


SETS = {}  # 이름 -> (폴더, 첫 파일 이름, 기대 시작, 기대 끝, 기대 개수, 기대 누락)
S = ROOT
gen_load_seq(S / "p1080", 1920, 1080, 240)
if not args.quick:
    gen_load_seq(S / "p4k", 3840, 2160, 120)
    gen_ffmpeg_seq(S / "tif16_2k", "2048x1080", 48, "rgb48le", "tif")
    gen_ffmpeg_seq(S / "exr_2k", "2048x1080", 48, "gbrpf32le", "exr")
VARIANTS = {
    "hangul": ("결전_{n:04d}.png", range(1, 31), "결전_0001.png"),
    "dot": ("name.{n:04d}.png", range(1, 31), "name.0001.png"),
    "underscore": ("name_{n:04d}.png", range(1, 31), "name_0001.png"),
    "nosep": ("name{n:04d}.png", range(1, 31), "name0001.png"),
    "dash": ("name-{n:04d}.png", range(1, 31), "name-0001.png"),
    "start1001": ("s_{n:04d}.png", range(1001, 1031), "s_1001.png"),
    "missing": ("g_{n:04d}.png", [n for n in range(1, 41) if n not in (10, 11, 20, 21, 35)], "g_0001.png"),
    "varlen": ("v{n}.png", range(1, 101), "v1.png"),
}
for name, (pat, nums, first) in VARIANTS.items():
    gen_code_seq(S / name, pat, nums)

if os.environ.get("CMV_TEST_HIDE") not in ("screen", "0"):  # 점검은 화면에 창을 띄우지 않는다(숨김 모드)
    os.environ["CMV_TEST_HIDE"] = "1"
app = make_app()
from oneview.ui.main_window import MainWindow  # noqa: E402

win = MainWindow()
win.resize(1600, 900)
win.show()
win.raise_()
cv, sync = win.canvas, win.sync
events: dict[int, int] = {}
res: dict = {"detect": {}, "play": {}, "fps": {}, "seek": {}, "step": {}, "misc": {}, "multi": {}}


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
    return round(int(out.strip() or 0) / 1024)


def unload():
    sync.pause()
    sync.set_loop(False)
    sync.clear_ab()
    for i in range(4):
        if cv.player(i):
            cv.clear(i)
    pump(200)


def load(slot, src, fps=24.0):
    cv.load(slot, src, fps)
    p = cv.player(slot)
    events[slot] = 0
    p.m.event_callback("playback-restart")(lambda ev, s=slot: events.__setitem__(s, events.get(s, 0) + 1))
    t0 = time.time()
    ok = wait(lambda: events.get(slot, 0) > 0 and cv._slots[slot].w and not cv._slots[slot].dirty, 60.0)
    pump(150)
    return None if ok is None else round(time.time() - t0, 2)


def seq_of(folder, first):
    return detect_sequence(folder / first)


def shown_number(slot=0):
    """화면(FBO)에 실제로 그려진 프레임 번호(색 해독). 해독 불가면 None"""
    pos = QPointF(cv.width() / 2, cv.height() / 2)
    r = cv.pixel_at(pos)
    if not r:
        return None
    return decode_color(tuple(v * 255 for v in r["rgba"][:3]))


def seek_wait(n):
    base = events.get(0, 0)
    f0 = cv.frames_painted
    t0 = time.time()
    sync.seek_frame(n)
    ok = wait(lambda: events.get(0, 0) > base and cv.frames_painted > f0, 10.0)
    pump(60)
    return None if ok is None else (time.time() - t0) * 1000


def counters():
    m = cv.player(0).m
    return (m.frame_drop_count or 0, m.decoder_frame_drop_count or 0)


def seek_until_correct(n, want, timeout=2.0):
    """seek 후 번호 색이 want 가 될 때까지(ms). 끝내 안 맞으면 (None, 마지막 표시 번호)"""
    f0 = cv.frames_painted
    t0 = time.time()
    sync.seek_frame(n)
    got = [None]

    def ok():
        got[0] = shown_number()
        return cv.frames_painted > f0 and got[0] == want
    r = wait(ok, timeout)
    return (None if r is None else (time.time() - t0) * 1000), got[0]


def play_run(seconds, warm=0.8):
    """재생 후 (진행 프레임/초, 드롭). 기준: sync.frame 증가량 / 걸린 시간"""
    c0 = counters()
    sync.play()
    pump(int(warm * 1000))
    f0, t0 = sync.frame, time.time()
    pump(int(seconds * 1000))
    f1, t1 = sync.frame, time.time()
    c1 = counters()
    sync.pause()
    return round((f1 - f0) / (t1 - t0), 2), max(0, c1[0] - c0[0]), max(0, c1[1] - c0[1])


# ---------------- 1. 이름 변형 인식 ----------------
for name, (pat, nums, first) in VARIANTS.items():
    sq = seq_of(S / name, first)
    if sq is None:
        res["detect"][name] = "인식 실패"
        continue
    res["detect"][name] = dict(first=sq.first, last=sq.last, count=sq.count, length=sq.length, missing=sq.missing, label=sq.label)
    print("detect", name, res["detect"][name], flush=True)

# ---------------- 2. 변형별 재생·탐색 정확도 ----------------
for name in ("hangul", "start1001", "missing", "varlen", "dot", "underscore", "nosep", "dash"):
    unload()
    sq = seq_of(S / name, VARIANTS[name][2])
    op = load(0, sq, 24)
    first = sq.first
    out = dict(open_s=op)
    # 임의 탐색 20회: 표시 번호 == 기대 번호(누락이면 직전 존재 번호)
    rng = random.Random(3)
    have = set(sq.numbers)
    okc = 0
    for _ in range(20):
        n = rng.randrange(sq.length)
        seek_wait(n)
        want = first + n
        while want not in have:
            want -= 1
        got = shown_number()
        okc += int(got == want)
    out["seek_ok"] = f"{okc}/20"
    # 프레임 앞/뒤 이동
    seek_wait(10)
    f0 = sync.frame
    for _ in range(5):
        sync.step(1)
        pump(120)
    fwd = sync.frame - f0
    for _ in range(5):
        sync.step(-1)
        pump(120)
    out["step"] = f"+5 -> {fwd}, -5 -> {sync.frame - f0}"
    res["seek"][name] = out
    print("seek", name, out, flush=True)

# 누락 프레임: 직전 프레임 유지
unload()
sq = seq_of(S / "missing", "g_0001.png")
load(0, sq, 24)
seq_hold = []
for n in (9, 10, 11, 12, 19, 20, 21, 22, 34, 35, 36):  # 0 기준 인덱스 = 번호-1
    seek_wait(n - 1 + 0)
    seq_hold.append((n, shown_number()))
res["misc"]["missing_hold"] = seq_hold
res["misc"]["missing_timeline"] = dict(missing=sq.missing, length=sq.length)
print("missing hold (프레임번호, 표시번호)", seq_hold, flush=True)

# ---------------- 3. 부하 세트: 1080p / 4K / 16bit TIFF / EXR ----------------
loads = [("p1080", "fr_0001.png", "1080p PNG 240")]
if not args.quick:
    loads += [("p4k", "fr_0001.png", "4K PNG 120"), ("tif16_2k", "fr_0001.tif", "2K 16bit TIFF 48"), ("exr_2k", "fr_0001.exr", "2K float EXR 48")]
for folder, first, label in loads:
    unload()
    sq = seq_of(S / folder, first)
    if sq is None:
        res["play"][label] = "인식 실패"
        continue
    out = dict(frames=f"{sq.first}-{sq.last} ({sq.count})")
    out["open_s"] = load(0, sq, 24)
    out["rss_open_mb"] = rss_mb()
    out["fbo"] = f"{cv.display_size(0)} src={cv.source_size(0)}"
    out["fmt"] = cv.player(0).m.video_params.get("pixelformat") if cv.player(0).m.video_params else None
    sync.seek_frame(0)
    pump(400)
    short = sq.length < 100  # 짧은 세트는 3초가 안 돼서 끝에 닿는다 -> 창을 줄여 잰다
    fps_done, d1, d2 = play_run(1.2 if short else 3.0, 0.3 if short else 0.8)
    out["fps24"] = fps_done
    out["drop"] = d1 + d2
    out["progress"] = round(fps_done / 24.0, 3)
    # fps 변경: 다시 불러와 실제 속도(프레임/초)
    for f in (12, 30, 60):
        if sq.length / f < 1.6:
            out[f"fps{f}"] = "n/a(프레임 부족)"
            continue
        load(0, sq, f)
        sync.seek_frame(0)
        pump(300)
        got, _, _ = play_run(2.0)
        out[f"fps{f}"] = got
    load(0, sq, 24)
    # 임의 탐색 20회(번호 해독) + 이동 지연
    rng = random.Random(5)
    ok_n, lat = 0, []
    for _ in range(20):
        n = rng.randrange(sq.length)
        if folder in ("p1080", "p4k"):
            t, got = seek_until_correct(n, sq.first + n)
            ok_n += int(t is not None)
            lat.append(t if t is not None else 9999)
        else:
            t = seek_wait(n)
            lat.append(t if t is not None else 9999)
            ok_n += 1
    out["seek_ok"] = f"{ok_n}/20" if folder in ("p1080", "p4k") else "(번호 색 없음)"
    out["seek_ms_avg"] = round(sum(lat) / len(lat))
    seek_wait(20)
    lat = []
    for _ in range(20):
        base, f0 = events.get(0, 0), cv.frames_painted
        t0 = time.time()
        sync.step(1)
        wait(lambda: cv.frames_painted > f0, 3.0)
        lat.append((time.time() - t0) * 1000)
    out["step_fwd_ms"] = round(sum(lat) / len(lat))
    lat = []
    for _ in range(20):
        f0 = cv.frames_painted
        t0 = time.time()
        sync.step(-1)
        wait(lambda: cv.frames_painted > f0, 3.0)
        lat.append((time.time() - t0) * 1000)
    out["step_back_ms"] = round(sum(lat) / len(lat))
    # 역재생
    seek_wait(sq.length - 20)
    f0 = sync.frame
    t0 = time.time()
    sync.play_reverse()
    pump(2000)
    out["reverse_fps"] = round((f0 - sync.frame) / (time.time() - t0), 1)
    sync.pause()
    # 반복: 끝 근처에서 재생
    sync.set_loop(True)
    seek_wait(sq.length - 12)
    sync.play()
    pump(1500)
    out["loop"] = f"재생 중={sync.playing} frame={sync.frame}"
    sync.pause()
    sync.set_loop(False)
    # A-B: 1.0~2.0초 구간 반복
    sync.set_ab(1.0, 2.0)
    sync.set_loop(True)
    seek_wait(int(0.5 * 24))
    sync.play()
    seen = []
    for _ in range(25):
        pump(200)
        seen.append(sync.time)
    sync.pause()
    sync.clear_ab()
    sync.set_loop(False)
    out["ab"] = f"time 범위 {min(seen):.2f}~{max(seen):.2f} (기대 0.5 시작 후 1.0~2.0 반복)"
    out["rss_end_mb"] = rss_mb()
    res["play"][label] = out
    print("play", label, json.dumps(out, ensure_ascii=False), flush=True)

# ---------------- 4. 조합 ----------------
unload()
sq = seq_of(S / "p1080", "fr_0001.png")
VID = None
_big = Path(os.environ.get("CMV_BIG_DIR") or "")   # 큰 영상 파일 또는 폴더. 없으면 이 구간 건너뜀
for cand in ([_big] if _big.is_file() else sorted(p for p in _big.iterdir() if p.suffix.lower() in (".mov", ".mp4"))[:2] if os.environ.get("CMV_BIG_DIR") and _big.is_dir() else []):
    if Path(cand).is_file():
        VID = Path(cand)
        break
cv.set_layout("side")
combos = []
if VID:
    load(0, sq, 24)
    load(1, VID)
    sync.seek_time(0)
    pump(500)
    c0 = counters()
    t0, tp0 = time.time(), sync.time
    sync.play()
    pump(3000)
    dt = time.time() - t0
    res["multi"]["seq+video side"] = dict(progress=round((sync.time - tp0) / dt, 3), rss=rss_mb())
    sync.pause()
    print("multi seq+video", res["multi"]["seq+video side"], flush=True)
for lay in ("wipe", "diff"):
    unload()
    cv.set_layout(lay)
    load(0, sq, 24)
    load(1, sq, 24)
    sync.seek_time(0)
    pump(500)
    t0, tp0 = time.time(), sync.time
    sync.play()
    pump(3000)
    prog = round((sync.time - tp0) / (time.time() - t0), 3)
    sync.pause()
    img = cv.grabFramebuffer()
    mean = sum(img.pixelColor(int(img.width() * x), int(img.height() * 0.5)).red() for x in (0.2, 0.5, 0.8)) / 3
    res["multi"][f"seq2 {lay}"] = dict(progress=prog, center_red=round(mean, 1), rss=rss_mb())
    print("multi", lay, res["multi"][f"seq2 {lay}"], flush=True)
if not args.quick:
    unload()
    cv.set_layout("side")
    sq4 = seq_of(S / "p4k", "fr_0001.png")
    load(0, sq4, 24)
    load(1, sq4, 24)
    sync.seek_time(0)
    pump(500)
    t0, tp0 = time.time(), sync.time
    sync.play()
    pump(3000)
    res["multi"]["4K seq x2 side"] = dict(progress=round((sync.time - tp0) / (time.time() - t0), 3), rss=rss_mb(), fbo=[cv.display_size(0), cv.display_size(1)])
    sync.pause()
    print("multi 4Kx2", res["multi"]["4K seq x2 side"], flush=True)

if args.json:
    Path(args.json).write_text(json.dumps(res, ensure_ascii=False, indent=1, default=str))
unload()
win.close()
os._exit(0)
