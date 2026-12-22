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
ok = wait(lambda: cv._slots[0].w == 6000 and cv._slots[0].h == 4000, 15)
pump(800)
cv.fit()
pump(300)
img = grab("big_jpg")
check("큰 JPG 6000x4000", ok and nonblack(img)[0] > 20, f"size={(cv._slots[0].w, cv._slots[0].h)}")
cv.load(0, MEDIA / "still.exr")
ok = wait(lambda: (cv._slots[0].w, cv._slots[0].h) == (400, 300), 15)
pump(800)
cv.fit()
img = grab("exr")
check("EXR 1장", ok and nonblack(img)[0] > 20, f"size={(cv._slots[0].w, cv._slots[0].h)}")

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

win.close()
pump(200)
fails = [r for r in results if not r[1]]
print(f"\n합계 {len(results)}건 중 통과 {len(results) - len(fails)}, 실패 {len(fails)}")
for n, _, d in fails:
    print("  FAIL:", n, d)
sys.exit(1 if fails else 0)
