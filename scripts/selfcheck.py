"""자가 점검: 실제 창을 띄워 레이아웃별 캡처·동기·시퀀스·확대·4슬롯 재생을 자동 확인한다.
사용: ONEVIEW_NOAUDIO=1 uv run python scripts/selfcheck.py <테스트 미디어 폴더> [출력 폴더]
미디어는 scripts/make_testmedia.py 로 만든다."""
import os
import sys
import time
from pathlib import Path

import numpy as np
from PIL import Image
from PySide6.QtCore import QPointF, QTimer
from PySide6.QtGui import QImage

os.environ.setdefault("ONEVIEW_NOAUDIO", "1")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
from oneview.__main__ import make_app  # noqa: E402
from oneview.media import detect_sequence  # noqa: E402

MEDIA = Path(sys.argv[1])
OUT = Path(sys.argv[2]) if len(sys.argv) > 2 else Path("selfcheck_out")
OUT.mkdir(parents=True, exist_ok=True)
app = make_app()
from oneview.ui.main_window import MainWindow  # noqa: E402

results: list[tuple[str, bool, str]] = []


def check(name, ok, detail=""):
    results.append((name, bool(ok), detail))
    print(("PASS" if ok else "FAIL"), name, detail, flush=True)


def pump(ms):
    end = time.time() + ms / 1000
    while time.time() < end:
        app.processEvents()
        time.sleep(0.005)


def wait(cond, timeout=10.0):
    end = time.time() + timeout
    while time.time() < end:
        app.processEvents()
        if cond():
            return True
        time.sleep(0.01)
    return False


win = MainWindow()
win.resize(1200, 760)
win.show()
win.raise_()
pump(600)
cv, sync = win.canvas, win.sync


def grab(name):
    img = cv.grabFramebuffer().convertToFormat(QImage.Format_RGBA8888)
    img.save(str(OUT / f"{name}.png"))
    w, h = img.width(), img.height()
    a = np.frombuffer(img.constBits(), np.uint8).reshape(h, img.bytesPerLine())[:, : w * 4].reshape(h, w, 4)
    return a[..., :3].astype(np.float32)


def nonblack(arr, region=None):
    if region:
        y0, y1, x0, x1 = region
        arr = arr[int(y0 * arr.shape[0]): int(y1 * arr.shape[0]), int(x0 * arr.shape[1]): int(x1 * arr.shape[1])]
    return float(arr.std()), float(arr.mean())


def ready(slots):
    return wait(lambda: all(cv.player(i) and cv.player(i).size != (0, 0) and cv._slots[i].w for i in slots), 10)


def frame_diff_zero(slots, target, timeout=6.0):
    def ok():
        fs = [cv.player(i).frame for i in slots]
        return all(f == target for f in fs)
    wait(ok, timeout)
    fs = [cv.player(i).frame for i in slots]
    return fs


VA, VB = MEDIA / "a_1280x720.mp4", MEDIA / "b_640x480.mp4"
SEQ0 = MEDIA / "seq" / "seq_0001.png"

# ---------- 1. 영상 2개 불러오기 + 레이아웃별 캡처 ----------
cv.load(0, VA)
cv.load(1, VB)
check("영상 2개 불러오기", ready([0, 1]), f"sizes={[cv.player(i).size for i in (0, 1)]}")
pump(500)
cv.set_layout("side")
pump(300)
img = grab("layout_side")
sl, sr = nonblack(img, (0, 1, 0, 0.48)), nonblack(img, (0, 1, 0.52, 1))
check("좌우: 왼쪽 반 렌더", sl[0] > 20, f"std={sl[0]:.1f}")
check("좌우: 오른쪽 반 렌더", sr[0] > 20, f"std={sr[0]:.1f}")
for lay in ("stack", "wipe", "diff", "overlay", "single"):
    cv.set_layout(lay)
    pump(300)
    img = grab(f"layout_{lay}")
    s = nonblack(img)
    check(f"{lay} 레이아웃 비검정", s[0] > 5 or lay == "diff", f"std={s[0]:.1f} mean={s[1]:.1f}")
cv.set_layout("stack")
pump(300)
img = grab("layout_stack")
check("상하: 위 반", nonblack(img, (0, 0.48, 0, 1))[0] > 20)
check("상하: 아래 반", nonblack(img, (0.52, 1, 0, 1))[0] > 20)

# 와이프 분할선 이동
cv.set_layout("wipe")
cv.set_wipe(0.3, True)
pump(300)
grab("layout_wipe_30")
# 차이: 같은 영상끼리는 검정, 다른 영상이면 밝음
cv.load(1, VA)
ready([1])
pump(600)
cv.set_layout("diff")
cv.set_diff_gain(1.0)
pump(300)
same = grab("diff_same")
check("차이(동일 영상) 거의 검정", same.mean() < 14, f"mean={same.mean():.2f}")
cv.load(1, VB)
ready([1])
pump(600)
diff = grab("diff_different")
check("차이(다른 영상) 밝음", diff.mean() > same.mean() + 5, f"mean={diff.mean():.2f}")

# ---------- 2. 영상 2개 동기 탐색 ----------
cv.set_layout("side")
sync.pause()
ok_all = True
for target in (30, 10, 55, 0, 71):
    sync.seek_frame(target)
    fs = frame_diff_zero([0, 1], target)
    ok_all &= (fs[0] - fs[1] == 0)
    check(f"동기 탐색 프레임 {target}", fs[0] == fs[1] == target, f"슬롯 프레임={fs}")
sync.seek_frame(20)
frame_diff_zero([0, 1], 20)
for _ in range(5):
    sync.step(1)
fs = frame_diff_zero([0, 1], 25)
check("프레임 스텝 +5 후 일치", fs[0] == fs[1] == 25, f"{fs}")
sync.step(-1)
fs = frame_diff_zero([0, 1], 24)
check("프레임 스텝 -1 후 일치", fs[0] == fs[1] == 24, f"{fs}")
pump(300)
grab("sync_frame24_side")
# 오프셋 +3
sync.set_offset(1, 3)
fs = frame_diff_zero([0], 24)
pump(800)
f0, f1 = cv.player(0).frame, cv.player(1).frame
check("슬롯 오프셋 +3", f1 - f0 == 3, f"{f0},{f1}")
sync.set_offset(1, 0)
pump(500)

# ---------- 3. 시퀀스 ----------
seq = detect_sequence(SEQ0)
check("시퀀스 30프레임 인식", seq is not None and seq.length == 30, f"length={seq and seq.length}")
cv.load(0, seq, 24.0)
ready([0])
pump(500)
p0 = cv.player(0)
check("시퀀스 mpv 프레임 수", wait(lambda: p0.frame_count == 30), f"frame_count={p0.frame_count} duration={p0.duration:.3f}")
cv.set_layout("single")
sync.pause()
sync.seek_frame(12)
frame_diff_zero([0], 12)
check("시퀀스 프레임 탐색", p0.frame == 12, f"frame={p0.frame}")
pump(300)
img = grab("seq_frame12")
check("시퀀스 비검정", nonblack(img)[0] > 20)
# 픽셀 값 비교(원본 PNG 와)
ref = np.asarray(Image.open(MEDIA / "seq" / "seq_0013.png").convert("RGB"))


def pixel_check(label, pos, expect_xy=None):
    info = cv.pixel_at(pos)
    if not info:
        check(label, False, "pixel_at None")
        return
    x, y = info["x"], info["y"]
    got = np.array(info["rgba"][:3]) * 255
    exp = ref[y, x].astype(float)
    err = float(np.abs(got - exp).max())
    check(label, err <= 8, f"({x},{y}) got={got.round()} exp={exp} err={err:.1f}")


cv.fit()
pump(200)
dpr = cv.devicePixelRatio()
for fx, fy in ((0.5, 0.5), (0.3, 0.4), (0.7, 0.6)):
    pixel_check(f"픽셀 값(맞춤 {fx},{fy})", QPointF(cv.width() * fx, cv.height() * fy))
# ---------- 4. 400% 확대 ----------
cv.set_zoom_percent(400)
pump(300)
check("확대 400%", abs(cv.zoom_percent - 400) < 1, f"{cv.zoom_percent:.1f}%")
grab("zoom_400_center")
cv.zoom_by(1.0)
# 커서 기준 확대: 왼쪽 위 쪽 점 아래 픽셀이 확대 전후 같아야 함
cv.fit()
pump(200)
anchor = QPointF(cv.width() * 0.4, cv.height() * 0.45)
before = cv.pixel_at(anchor)
cv.zoom_by(3.0, anchor)
pump(200)
after = cv.pixel_at(anchor)
check("커서 기준 확대(고정점 유지)", abs(before["x"] - after["x"]) <= 3 and abs(before["y"] - after["y"]) <= 3,
      f"{before['x']},{before['y']} -> {after['x']},{after['y']}")
cv.zoom_by(1.3, anchor)
pump(200)
check("확대 시 최근접 필터", cv._slots[0].filter_nearest is True or cv.zoom_percent < 400, f"{cv.zoom_percent:.0f}%")
cv.fit()
cv.set_zoom_percent(1600)
pan_before = cv.pixel_at(QPointF(cv.width() / 2, cv.height() / 2))
cv.pan_by(-40, -30, QPointF(cv.width() / 2, cv.height() / 2))
pan_after = cv.pixel_at(QPointF(cv.width() / 2, cv.height() / 2))
check("이동(드래그)", pan_before and pan_after and (pan_before["x"], pan_before["y"]) != (pan_after["x"], pan_after["y"]),
      f"{pan_before['x'],pan_before['y']} -> {pan_after['x'],pan_after['y']}")
pump(300)
grab("zoom_400_panned")
pixel_check("픽셀 값(400%·이동)", QPointF(cv.width() / 2, cv.height() / 2))
cv.set_zoom_percent(6400)
check("최대 확대 6400%", abs(cv.zoom_percent - 6400) < 1, f"{cv.zoom_percent:.0f}%")
cv.set_zoom_percent(100)
check("100%", abs(cv.zoom_percent - 100) < 0.5, f"{cv.zoom_percent:.1f}%")
pump(200)
grab("zoom_100")

# ---------- 5. 회전·뒤집기·채널·노출 ----------
cv.fit()
cv.rotate(1)
pump(300)
img = grab("rot90")
pixel_check("픽셀 값(회전 90)", QPointF(cv.width() * 0.5, cv.height() * 0.4))
cv.flip_horizontal()
pump(300)
grab("rot90_flipH")
pixel_check("픽셀 값(회전 90+좌우 뒤집기)", QPointF(cv.width() * 0.45, cv.height() * 0.55))
cv.set_rotation(0)
cv.flip_horizontal()
cv.flip_vertical()
pump(300)
grab("flipV")
pixel_check("픽셀 값(상하 뒤집기)", QPointF(cv.width() * 0.5, cv.height() * 0.35))
cv.flip_vertical()
cv.set_channel("r")
pump(300)
r_img = grab("channel_R")
check("채널 R: G=B", np.allclose(r_img[..., 0], r_img[..., 1], atol=1) and np.allclose(r_img[..., 1], r_img[..., 2], atol=1))
cv.reset_color()
cv.set_exposure(1.5)
pump(300)
ex = grab("exposure_1_5")
cv.reset_color()
pump(300)
base = grab("color_reset")
check("노출 +1.5 밝아짐", ex.mean() > base.mean() + 5, f"{base.mean():.1f} -> {ex.mean():.1f}")

# ---------- 6. 큰 JPG, EXR ----------
cv.load(0, MEDIA / "big_6000x4000.jpg")
ok = wait(lambda: cv.source_size(0) == (6000, 4000), 15)
pump(800)
cv.fit()
pump(300)
img = grab("big_jpg")
check("큰 JPG 6000x4000", ok and nonblack(img)[0] > 20, f"size={cv.source_size(0)}")
cv.load(0, MEDIA / "still.exr")
ok = wait(lambda: cv.source_size(0) == (400, 300), 15)
pump(800)
cv.fit()
img = grab("exr")
check("EXR 1장", ok and nonblack(img)[0] > 20, f"size={cv.source_size(0)}")

# ---------- 7. 4슬롯 동시 재생 ----------
srcs = [VA, VB, VA, VB]
for i, s in enumerate(srcs):
    cv.load(i, s)
ready([0, 1, 2, 3])
cv.set_layout("quad")
sync.set_speed(1.0)
sync.seek_frame(0)
frame_diff_zero([0, 1, 2, 3], 0)
pump(500)
grab("quad_paused")
n0 = cv.frames_painted
t0 = [cv.player(i).time_pos for i in range(4)]
sync.play()
pump(1200)
img = grab("quad_playing")
sync.pause()
pump(300)
t1 = [cv.player(i).time_pos for i in range(4)]
adv = [b - a for a, b in zip(t0, t1)]
check("4슬롯 동시 재생(모두 진행)", all(a > 0.8 for a in adv), f"진행(초)={[round(a, 2) for a in adv]}")
check("4슬롯 화면 갱신", cv.frames_painted - n0 > 20, f"paint={cv.frames_painted - n0}회/1.5초")
check("4분면 모두 비검정", all(nonblack(img, r)[0] > 15 for r in
                       ((0, .48, 0, .48), (0, .48, .52, 1), (.52, 1, 0, .48), (.52, 1, .52, 1))))
# 재생 중 드리프트 후 맞춰 정지하면 프레임 번호 같아야 함
sync.seek_frame(40)
fs = frame_diff_zero([0, 1, 2, 3], 40)
check("4슬롯 탐색 후 프레임 일치", len(set(fs)) == 1 and fs[0] == 40, f"{fs}")
sync.play()
pump(1000)
fa = [cv.player(i).frame for i in range(4)]
spread = max(fa) - min(fa)
check("4슬롯 재생 중 프레임 편차 ≤3", spread <= 3, f"프레임={fa}")
sync.pause()

# ---------- 8. 시퀀스 + 영상 혼합 비교 ----------
cv.load(0, seq, 24.0)
cv.load(1, VA)
cv.set_layout("side")
ready([0, 1])
pump(600)
grab("mixed_seq_video")

# ---------- 9. 종횡비 회귀: 해상도·종횡비가 크게 다른 두 장(2688x1520 JPG, 3840x329 PNG) ----------
AR_A, AR_B = OUT / "ar_a_2688x1520.jpg", OUT / "ar_b_3840x329.png"
for (w_, h_), path in (((2688, 1520), AR_A), ((3840, 329), AR_B)):
    gx = np.linspace(0, 255, w_, dtype=np.uint8)[None, :].repeat(h_, 0)
    gy = np.linspace(0, 255, h_, dtype=np.uint8)[:, None].repeat(w_, 1)
    Image.fromarray(np.stack([gx, gy, np.full((h_, w_), 90, np.uint8)], -1)).save(path)
cv.load(0, AR_A)
cv.load(1, AR_B)
cv.clear(2)
cv.clear(3)
wait(lambda: cv.source_size(0) == (2688, 1520) and cv.source_size(1) == (3840, 329), 10)
pump(800)
RATIO = {0: 2688 / 1520, 1: 3840 / 329}
cv.set_rotation(0)
cv.fit()


def bbox_ratio(img, region):
    """BG(26/255)가 아닌 픽셀의 bbox 가로/세로. region=(x0,y0,x1,y1) 장치 픽셀"""
    x0, y0, x1, y1 = (int(v) for v in region)
    m = (np.abs(img[y0:y1, x0:x1] - BG255).max(axis=2) > 8)
    ys, xs = np.where(m)
    if len(xs) == 0:
        return None
    return (xs.max() - xs.min() + 1) / (ys.max() - ys.min() + 1)


BG255 = 0.10 * 255
def ar_ok(label, got, slot):
    ok = got is not None and abs(got / RATIO[slot] - 1) <= 0.02
    check(f"종횡비 {label}", ok, f"그려진 비={got and round(got, 3)} 원본={RATIO[slot]:.3f}")


def geometry_ok(label):
    rects = cv.source_rects()
    ok = set(rects) >= {0, 1} and all(abs(r[2] / r[3] / RATIO[i] - 1) <= 0.02 for i, r in rects.items())
    check(f"종횡비(기하) {label}", ok, f"{ {i: round(r[2] / r[3], 3) for i, r in rects.items()} }")


for lay in ("side", "stack", "quad"):
    cv.set_layout(lay)
    pump(300)
    img = grab(f"ar_{lay}")
    for slot, (_a, _b, rect) in zip((0, 1), [c for c in cv._cells() if c[0] in (0, 1)]):
        ar_ok(f"{lay} 슬롯{slot}", bbox_ratio(img, (rect[0], rect[1], rect[0] + rect[2], rect[1] + rect[3])), slot)
    geometry_ok(lay)
H_, W_ = img.shape[:2]
full = (0, 0, W_, H_)
cv.set_layout("wipe")
for pos, slot in ((1.0, 0), (0.0, 1)):
    cv.set_wipe(pos, True)
    pump(300)
    img = grab(f"ar_wipe_{slot}")
    ar_ok(f"wipe 슬롯{slot}", bbox_ratio(img, (4, 0, W_ - 4, H_)), slot)
geometry_ok("wipe")
cv.set_layout("overlay")
for slot in (0, 1):
    cv.set_active_slot(slot)
    pump(300)
    img = grab(f"ar_overlay_{slot}")
    ar_ok(f"overlay 슬롯{slot}", bbox_ratio(img, full), slot)
cv.set_active_slot(0)
cv.set_layout("diff")
pump(300)
img = grab("ar_diff")
ar_ok("diff 큰 쪽(한쪽만 있는 영역은 어둡게 표시)", bbox_ratio(img, full), 0)
geometry_ok("diff")
# 확대·이동은 화면 기준으로 동기: 같은 배율로 확대되고 가운데가 같은 점에 놓인다
for lay in ("wipe", "diff", "overlay"):
    cv.set_layout(lay)
    cv.fit()
    cv.zoom_by(3.0, QPointF(cv.width() * 0.6, cv.height() * 0.5))
    pump(200)
    r = cv.source_rects()
    cell = cv._cells()[0][2]
    z = [r[i][2] / (cv._fit(cv._slots[i], cell) * cv._osize(cv._slots[i])[0]) for i in r]
    cx = [r[i][0] + r[i][2] / 2 for i in r]
    same = cv._views[0] == cv._views[1]  # 겹치기는 한 번에 한 소스만 보이므로 뷰 동일성으로 확인
    check(f"확대 동기 {lay}", same and max(cx) - min(cx) < 1e-3 and all(abs(v - 3.0) < 1e-6 for v in z),
          f"배율={z} 중심x={cx}")
    if lay != "overlay":
        geometry_ok(f"{lay} 확대 후")
cv.fit()
cv.set_active_slot(1)
cv.set_layout("side")
cv.actual_size()
check("100%는 선택 슬롯 기준", abs(cv.zoom_percent - 100) < 0.5 and abs(cv.source_rects()[1][2] / 3840 - 1.0) < 0.01,
      f"{cv.zoom_percent:.1f}%")
cv.set_active_slot(0)
cv.fit()

# ---------- 12. 4K 초과: 8K·16K·파노라마 이미지, 4K 영상, GL 한계, FBO 축소 ----------
import subprocess  # noqa: E402

cv.set_layout("single")
cv.clear(1)
rng = np.random.default_rng(7)


def big_png(name, w_, h_):
    path = OUT / name
    gx = np.linspace(0, 255, w_, dtype=np.uint8)[None, :].repeat(h_, 0)
    gy = np.linspace(0, 255, h_, dtype=np.uint8)[:, None].repeat(w_, 1)
    noise = rng.integers(0, 256, (h_, w_), dtype=np.uint8)
    arr = np.stack([gx, gy, noise], -1)
    Image.fromarray(arr).save(path)
    return path, arr


P8, A8 = big_png("big_8k.png", 7680, 4320)
cv.load(0, P8)
ok = wait(lambda: cv.source_size(0) == (7680, 4320), 30)
pump(1200)
cv.fit()
pump(500)
img = grab("big_8k_fit")
w_, h_ = cv.display_size(0)
check("8K 이미지 열림·비검정", ok and nonblack(img)[0] > 20, f"source={cv.source_size(0)}")
check("8K 맞춤 보기: FBO 축소(메모리 절약)", cv.is_reduced(0) and w_ * h_ < 7680 * 4320 / 3 and abs(w_ / h_ - 7680 / 4320) < 0.01,
      f"display={(w_, h_)}")
check("GL 한계 읽음", cv.gl_limit >= 4096, f"limit={cv.gl_limit}")
cv.actual_size()
pump(800)
check("8K 100%: 원본 해상도로 올림", cv.display_size(0) == cv.source_size(0) or cv.is_limited(0), f"display={cv.display_size(0)}")
bad = 0
cw, ch = cv.width(), cv.height()
for fx, fy in ((0.5, 0.5), (0.3, 0.4), (0.7, 0.6), (0.45, 0.55)):
    pos = QPointF(cw * fx, ch * fy)
    r = cv.pixel_at(pos)
    if not r:
        bad += 1
        continue
    exp = A8[r["y"], r["x"]].astype(float)
    got = np.array(r["rgba"][:3]) * 255
    if np.abs(exp - got).max() > 2.5:
        bad += 1
check("8K 100% 픽셀 값 = 원본 픽셀", bad == 0, f"불일치 {bad}/4")
cv.set_zoom_percent(400)
pump(800)
bad = 0
for fx, fy in ((0.5, 0.5), (0.4, 0.45), (0.6, 0.55)):
    r = cv.pixel_at(QPointF(cw * fx, ch * fy))
    if not r:
        bad += 1
        continue
    exp = A8[r["y"], r["x"]].astype(float)
    got = np.array(r["rgba"][:3]) * 255
    if np.abs(exp - got).max() > 2.5:
        bad += 1
check("8K 400% 픽셀 값 = 원본 픽셀", bad == 0 and cv.display_size(0) == cv.source_size(0), f"불일치 {bad}/3")
cv.fit()
pump(300)

P16, _ = big_png("big_16k.png", 15360, 8640)
cv.load(0, P16)
ok = wait(lambda: cv.source_size(0) == (15360, 8640), 60)
pump(1500)
cv.fit()
pump(500)
img = grab("big_16k_fit")
check("16K 이미지 열림·비검정", ok and nonblack(img)[0] > 20, f"source={cv.source_size(0)} display={cv.display_size(0)}")
cv.actual_size()
pump(1500)
dw, dh = cv.display_size(0)
img = grab("big_16k_100")
check("16K 100%: GL 한계 안으로 줄여 렌더(종횡비 유지·검은 화면 아님)",
      max(dw, dh) <= cv.gl_limit and abs(dw / dh - 15360 / 8640) < 0.01 and nonblack(img)[0] > 20,
      f"display={(dw, dh)} limit={cv.gl_limit} limited={cv.is_limited(0)}")
cv.fit()

PP, _ = big_png("pano_30000x2000.png", 30000, 2000)
cv.load(0, PP)
ok = wait(lambda: cv.source_size(0) == (30000, 2000) and max(cv.player(0).size) <= cv.gl_limit, 60)
pump(2500)
cv.fit()
pump(500)
img = grab("pano")
dw, dh = cv.display_size(0)
check("파노라마 30000x2000 열림·한계 안", ok and max(dw, dh) <= cv.gl_limit and nonblack(img)[0] > 20, f"display={(dw, dh)}")

V4K = OUT / "v4k.mp4"
subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=size=3840x2160:rate=24:duration=3",
                "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(V4K)], check=True)
cv.load(0, V4K)
ok = wait(lambda: cv.source_size(0) == (3840, 2160), 20)
pump(600)
sync.pause()
sync.seek_time(1.0)
pump(600)
f1 = cv.player(0).frame
sync.step(1)
pump(300)
f2 = cv.player(0).frame
sync.play()
pump(1000)
t_play = sync.time
sync.pause()
check("4K 영상: 열기·탐색·프레임 이동·재생", ok and f1 == 24 and f2 == 25 and t_play > 1.5, f"frames={f1},{f2} t={t_play:.2f} hwdec={cv.player(0).m.hwdec_current}")
img = grab("v4k")
check("4K 영상 비검정", nonblack(img)[0] > 20)
# ---------- 화면비 강제·자르기·칸 맞바꾸기·재생 묶기(엔진) ----------
cv.clear(0)
cv.load(0, VA); cv.load(1, VB)
ready([0, 1]); cv.set_layout("single"); cv.set_active_slot(0); cv.set_rotation(0); cv.fit(); sync.pause(); pump(500)
W_, H_ = cv.width() * cv.devicePixelRatio(), cv.height() * cv.devicePixelRatio()


def drawn_ratio():
    img = grab("aspect_probe")
    return bbox_ratio(img, (0, 0, img.shape[1], img.shape[0]))


r0 = drawn_ratio()
check("화면비/자르기 기준: 원본 16:9", r0 is not None and abs(r0 - 16 / 9) < 0.03, f"{r0}")
cv.set_aspect("4:3"); pump(400)
r1 = drawn_ratio()
check("화면비 강제 4:3: 실제 그려진 비율", r1 is not None and abs(r1 - 4 / 3) < 0.03, f"{r1}")
cv.set_aspect("9:16"); pump(400)
r2 = drawn_ratio()
check("화면비 강제 9:16", r2 is not None and abs(r2 - 9 / 16) < 0.03, f"{r2}")
cv.set_aspect("source")
cv.set_crop("1:1"); pump(400)
r3 = drawn_ratio()
check("자르기 1:1: 가운데만 정사각형으로", r3 is not None and abs(r3 - 1.0) < 0.03, f"{r3}")
a = grab("crop_sq")
mid = a[a.shape[0] // 2, a.shape[1] // 2]
cv.set_crop("none"); pump(400)
b0 = grab("crop_none")
check("자르기 중앙 픽셀 = 자르지 않은 화면의 중앙 픽셀(가운데를 자름)", np.abs(mid - b0[b0.shape[0] // 2, b0.shape[1] // 2]).max() < 12, f"{mid} {b0[b0.shape[0] // 2, b0.shape[1] // 2]}")
cv.set_crop("2.35:1"); pump(400)
r4 = drawn_ratio()
check("자르기 2.35:1", r4 is not None and abs(r4 - 2.35) < 0.06, f"{r4}")
cv.set_crop("none")
px = cv.pixel_at(QPointF(cv.width() / 2, cv.height() / 2))
cv.set_crop("1:1"); pump(300)
px2 = cv.pixel_at(QPointF(cv.width() / 2, cv.height() / 2))
check("자르기 중에도 중앙 픽셀 좌표가 같음", px and px2 and abs(px["x"] - px2["x"]) <= 2 and abs(px["y"] - px2["y"]) <= 2, f"{px and (px['x'], px['y'])} {px2 and (px2['x'], px2['y'])}")
cv.set_crop("none")
# 슬롯별 독립(선택 슬롯 기준)
cv.set_layout("side"); cv.set_active_slot(1); cv.fit(); cv.set_aspect("1:1"); pump(300)
rr = cv.source_rects()
check("화면비는 선택 슬롯에만", abs(rr[1][2] / rr[1][3] - 1.0) < 0.02 and abs(rr[0][2] / rr[0][3] - 16 / 9) < 0.02, f"{ {i: round(r[2] / r[3], 3) for i, r in rr.items()} }")
cv.set_aspect("source")
# 칸 맞바꾸기: Player 가 그대로(mpv 재로드 없음)
sync.pause(); sync.seek_frame(15); pump(500)
p0, p1 = cv.player(0), cv.player(1)
f0, f1_ = p0.frame, p1.frame
n_painted = cv.frames_painted
cv.swap_slots(0, 1); pump(400)
check("칸 맞바꾸기: Player 객체 교환·재로드 없음·위치 유지", cv.player(0) is p1 and cv.player(1) is p0 and p0.frame == f0 and p1.frame == f1_ and p0.source == VA and p1.source == VB)
img = grab("swapped")
l_, r_ = nonblack(img, (0, 1, 0, 0.48)), nonblack(img, (0, 1, 0.52, 1))
check("칸 맞바꾸기 후 양쪽 렌더", l_[0] > 15 and r_[0] > 15, f"{l_[0]:.1f} {r_[0]:.1f}")
cv.swap_slots(0, 1)
# 재생 묶기
sync.set_offset(1, 0)
sync.set_linked(False); cv.set_active_slot(0); pump(200)
t1_before = cv.player(1).time_pos
sync.seek_time(1.5); pump(600)
check("묶기 끔: 선택 슬롯만 탐색", abs(cv.player(0).time_pos - 1.5) < 0.1 and abs(cv.player(1).time_pos - t1_before) < 0.1, f"{cv.player(0).time_pos} {cv.player(1).time_pos}")
cv.set_active_slot(1); pump(100)
sync.seek_time(0.5); pump(600)
check("묶기 끔: 다른 슬롯 선택 후 그 슬롯만", abs(cv.player(1).time_pos - 0.5) < 0.1 and abs(cv.player(0).time_pos - 1.5) < 0.1)
sync.set_linked(True); pump(200)
want = round((cv.player(1).time_pos - (cv.player(0).time_pos - sync.offsets[0] / cv.player(0).fps)) * cv.player(1).fps)
check("다시 묶기: 위치 차이가 슬롯 오프셋으로", sync.offsets[1] == want and sync.offsets[1] != 0, f"{sync.offsets}")
sync.seek_time(1.0); pump(600)
check("다시 묶은 뒤 차이를 유지하며 함께 이동", abs((cv.player(1).time_pos - cv.player(0).time_pos) - sync.offsets[1] / cv.player(1).fps) < 0.1,
      f"{cv.player(0).time_pos} {cv.player(1).time_pos}")
sync.set_offset(1, 0)
cv.set_layout("single"); cv.set_active_slot(0)
cv.clear(1)

cv.clear(0)

win.close()
pump(200)
fails = [r for r in results if not r[1]]
print(f"\n합계 {len(results)}건 중 통과 {len(results) - len(fails)}, 실패 {len(fails)}")
for n, _, d in fails:
    print("  FAIL:", n, d)
sys.exit(1 if fails else 0)
