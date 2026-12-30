"""프레임 캡처·복사를 실제 창(숨김)·OpenGL·mpv 로 확인하는 별도 프로세스. 결과를 JSON 한 줄로 낸다.

시험 영상은 프레임 번호를 흑백 칸 10개(윗쪽 1/3, 왼쪽이 낮은 자리)로 새기고 아래 절반에 색 칸 8개를 둔다.
클립보드는 가짜로 갈아 끼운다(시스템 클립보드에 쓰지 않는다). 사용: framegrab_probe.py <작업 폴더>"""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

os.environ.setdefault("CMV_TEST_HIDE", "1")
os.environ.setdefault("ONEVIEW_NOAUDIO", "1")
import numpy as np
from PySide6.QtCore import Qt
from PySide6.QtGui import QImage
from PySide6.QtTest import QTest

from oneview.__main__ import make_app

TMP = Path(sys.argv[1])
MEDIA, SHOTS = TMP / "media", TMP / "shots"
MEDIA.mkdir(parents=True, exist_ok=True)
COLORS = [(235, 40, 40), (40, 200, 60), (40, 70, 230), (128, 128, 128), (240, 200, 30), (20, 20, 20), (230, 230, 230), (200, 80, 180)]


# ---------------- 시험 영상 ----------------
def frame(n, W, H):
    a = np.full((H, W, 3), 90, np.uint8)
    for i in range(10):
        a[:H // 3, W * i // 10:W * (i + 1) // 10] = 255 if n >> i & 1 else 0
    for i, c in enumerate(COLORS):
        a[H // 2:, W * i // 8:W * (i + 1) // 8] = c
    return a


def make(name, W, H, fps, N, enc, vf=None, first=0):
    path = MEDIA / name
    f = "scale=out_color_matrix=bt709:out_range=tv" + ("," + vf if vf else "")
    extra = ["-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709"]
    if "%" in name:     # 시퀀스: RGB 그대로
        f, extra = vf or "null", ["-start_number", str(first)]
        path.parent.mkdir(exist_ok=True)
    p = subprocess.Popen(["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(fps),
                          "-i", "-", "-vf", f, *enc, *extra, str(path)], stdin=subprocess.PIPE)
    for n in range(N):
        p.stdin.write(frame(n + first, W, H).tobytes())
    p.stdin.close()
    assert p.wait() == 0, name
    return path


H264 = ["-c:v", "libx264", "-pix_fmt", "yuv420p", "-bf", "3", "-g", "48", "-crf", "14"]
HEVC10 = ["-c:v", "libx265", "-pix_fmt", "yuv420p10le", "-x265-params", "log-level=error", "-crf", "14", "-tag:v", "hvc1"]
PRORES = ["-c:v", "prores_ks", "-profile:v", "3", "-pix_fmt", "yuv422p10le"]


def num(a):
    h, w = a.shape[:2]
    return sum(1 << i for i in range(10) if a[h // 6, int(w * (i + 0.5) / 10), 0] > 128)


def patches(a):
    h, w = a.shape[:2]
    return [a[h * 3 // 4, int(w * (i + 0.5) / 8), :3].astype(int) for i in range(8)]


def arr(img: QImage):
    q = img.convertToFormat(QImage.Format_RGBA8888)
    return np.frombuffer(q.constBits(), np.uint8).reshape(q.height(), q.width(), 4).copy()


# ---------------- 창 ----------------
app = make_app()
from oneview.ui import framegrab  # noqa: E402
from oneview.ui.main_window import MainWindow  # noqa: E402

CLIP = []
framegrab.set_clipboard = lambda img: CLIP.append(img.copy())


def pump(s):
    end = time.monotonic() + s
    while time.monotonic() < end:
        app.processEvents()
        time.sleep(0.004)


def wait(cond, t=10.0):
    end = time.monotonic() + t
    while time.monotonic() < end:
        app.processEvents()
        if cond():
            return True
        time.sleep(0.004)
    return False


w = MainWindow()
w.resize(1000, 640)
w.show()
w.set_open_autoplay(False)
w.cfg.setValue("screenshot_dir", str(SHOTS))
c = w.canvas
DONE = []
w.framegrab.saved.connect(lambda path, err, n: DONE.append((path, err, n)))


def open_(path, slot=0):
    w.open_paths([str(path)], slot)
    assert wait(lambda: c.player(slot) is not None and c.player(slot).has_media), path
    pump(0.6)
    w.sync.pause()
    pump(0.2)


def open_seq(path):
    assert w.open_sequence(path), path
    assert wait(lambda: c.player(0) is not None and not c.player(0).is_still and c.player(0).source.folder == path.parent and c.player(0).has_media), path
    pump(0.6)
    w.sync.pause()
    pump(0.2)


def seek(n):
    w.sync.seek_frame(n)
    pump(0.4)


def capture():
    """(저장 경로, 그림 배열, 화면 번호, 걸린 ms)"""
    k, t = len(DONE), time.monotonic()
    w.framegrab.capture()
    assert wait(lambda: len(DONE) > k), "저장 신호 없음"
    ms = (time.monotonic() - t) * 1000
    path, err, n = DONE[-1]
    assert err is None, err
    return path, arr(QImage(str(path))), n, ms


def screen_patches(rot=False):
    """같은 프레임의 화면 값: 합성 화면에서 색 칸 가운데를 읽는다. rot: 16:9 상자 안에 세로로 보이는 회전 영상"""
    c.fit()
    pump(0.15)
    shot = arr(c.grabFramebuffer())
    x, y, sw, sh = c.source_rects()[c.active_slot]
    part = shot[round(y):round(y + sh), round(x):round(x + sw)]
    if not rot:
        return patches(part), part
    cw = round(part.shape[0] * part.shape[0] / part.shape[1])
    x0 = (part.shape[1] - cw) // 2
    return None, part[:, x0:x0 + cw]


def diff(p, q):
    return int(max(np.abs(a - b).max() for a, b in zip(p, q)))


OUT = {"cases": {}}

# ---- 형식별: 번호·해상도·색 ----
videos = {
    "h264_bframes_24": (make("h264.mp4", 640, 360, 24, 96, H264), (640, 360)),
    "hevc10_30": (make("hevc.mp4", 640, 360, 30, 96, HEVC10), (640, 360)),
    "prores_60": (make("prores.mov", 640, 360, 60, 96, PRORES), (640, 360)),
    "sar_4_3": (make("sar.mp4", 480, 360, 24, 48, H264, "setsar=4/3"), (640, 360)),
    "uhd_30": (make("uhd.mp4", 3840, 2160, 30, 48, H264 + ["-preset", "ultrafast"]), (3840, 2160)),
}
for name, (path, size) in videos.items():
    open_(path)
    r = {"size": [], "want_size": list(size), "frames": [], "color_vs_screen": 0, "color_vs_source": 0, "ms": []}
    for n in (0, 1, 17, 29, 30, 41):
        seek(n)
        out, a, shown, ms = capture()
        r["frames"].append([n, num(a), shown - 1, int(out.stem.split("_f")[1].split("_")[0]) - 1])
        r["size"] = [a.shape[1], a.shape[0]]
        r["ms"].append(ms)
        sp, _ = screen_patches()
        r["color_vs_screen"] = max(r["color_vs_screen"], diff(patches(a), sp))
        r["color_vs_source"] = max(r["color_vs_source"], diff(patches(a), [np.array(x) for x in COLORS]))
    OUT["cases"][name] = r

# ---- 회전 정보 90·180·270 (휴대폰 세로 영상): 화면·해상도·픽셀 값·확대·비교·사용자 회전·캡처 ----
from PySide6.QtCore import QPointF  # noqa: E402
from PySide6.QtWidgets import QLabel  # noqa: E402

base = make("base_rot.mp4", 640, 360, 24, 48, H264)


def screen_rect():
    pump(0.25)
    return c.source_rects()[c.active_slot]


def shape(r):
    """(가로/세로, 칸을 꽉 채우는가)"""
    x, y, sw, sh = r
    d = c.devicePixelRatio()
    cw, ch = next((q.width() * d, q.height() * d) for a_, _b, q in c.cell_rects() if a_ == c.active_slot)
    return [round(sw / sh, 3), bool(abs(sw - cw) < 2 or abs(sh - ch) < 2)]


for deg in (90, 180, 270):
    f = MEDIA / f"rot{deg}.mp4"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-display_rotation", str(deg), "-i", str(base), "-c", "copy", str(f)], check=True)
    open_(f)
    seek(19)
    c.fit()
    p, turn = c.player(0), deg // 90
    r = {"size": list(p.size), "fbo_portrait": c._slots[0].h > c._slots[0].w, "screen": shape(screen_rect()), "hw": p._mpv.hwdec_current}
    r["labels"] = sorted({t for lb in w.findChildren(QLabel) for t in [lb.text()] if "\u00d7" in t and t[:1].isdigit()})
    r["badge"] = w.overlay.slot_text(0)
    out, a, shown, ms = capture()
    upright = np.rot90(a, -turn)
    r["capture"] = [a.shape[1], a.shape[0]]
    r["frame"] = [19, num(upright), shown - 1]
    r["color_vs_source"] = diff(patches(upright), [np.array(x) for x in COLORS])
    _, part = screen_patches()
    small = arr(QImage(str(out)).scaled(part.shape[1], part.shape[0], Qt.IgnoreAspectRatio, Qt.SmoothTransformation))
    r["screen_mean_diff"] = float(np.abs(small[..., :3].astype(int) - part[..., :3].astype(int)).mean())
    # 픽셀 값: 화면의 한 점 -> 돌린 뒤 좌표와 그 자리의 색
    x, y, sw, sh = screen_rect()
    d = c.devicePixelRatio()
    pix = c.pixel_at(QPointF((x + sw * 0.3) / d, (y + sh * 0.8) / d))
    want = a[pix["y"], pix["x"], :3]
    r["pixel"] = [list(pix["size"]), int(np.abs(np.array(pix["rgba"][:3]) * 255 - want).max()),
                  abs(pix["x"] / pix["size"][0] - 0.3) < 0.01 and abs(pix["y"] / pix["size"][1] - 0.8) < 0.01]
    # 100%: 영상 1픽셀 = 화면 1픽셀, 확대 뒤 끌기
    c.actual_size()
    rc = screen_rect()
    r["actual"] = [round(rc[2]), round(rc[3])]
    c.set_zoom_percent(800)      # 세로 영상도 칸보다 커져 양쪽으로 끌리게
    before = screen_rect()
    c.pan_by(-40, -30)
    after = screen_rect()
    r["pan"] = [round(after[0] - before[0]), round(after[1] - before[1])]
    c.fit()
    # 사용자가 누르는 회전은 그 위에 더해진다
    c.rotate(1)
    r["user_rotate"] = shape(screen_rect())
    c.rotate(-1)
    OUT[f"rot{deg}"] = r

# 비교 화면(좌우)에서 세로·가로 영상
open_(MEDIA / "rot90.mp4", 0)
open_(videos["h264_bframes_24"][0], 1)
c.set_layout("side")
c.set_active_slot(0)
left = shape(screen_rect())
c.set_active_slot(1)
OUT["rot_compare"] = [left, shape(screen_rect())]
c.set_layout("single")
c.set_active_slot(0)
pump(0.3)

# 창 크기 맞춤·GPU 한계를 넘어 줄여 읽기
c.fit()
w.fit_window()
pump(0.5)
OUT["rot_fit_window"] = shape(screen_rect())
w.resize(1000, 640)
limit, c.gl_limit = c.gl_limit, 320
open_(MEDIA / "rot90.mp4")
pump(1.0)
OUT["rot_capped"] = {"fbo": [c._slots[0].w, c._slots[0].h], "native": list(c.player(0).native_size), "screen": shape(screen_rect())}
c.gl_limit = limit

# 썸네일·보드용 한 장, 보드 팝업 재생
from oneview.ui import thumbs  # noqa: E402

g = thumbs.grab_frame(MEDIA / "rot90.mp4", "video", 640)
OUT["rot_thumb"] = [g.width(), g.height()]
w.show_board()
pump(0.3)
item = w.board.add_paths([MEDIA / "rot90.mp4"])[0]
pump(1.0)
w.board.open_popup(item)
assert wait(lambda: w.board.popup.vid is not None and w.board.popup.vid.player(0) is not None and w.board.popup.vid.source_rects())
pump(0.8)
rr = w.board.popup.vid.source_rects()[0]
pr = w.board.popup.image_rect()
OUT["rot_popup"] = {"item": round(item.sceneBoundingRect().width() / item.sceneBoundingRect().height(), 2),
                    "video": round(rr[2] / rr[3], 2), "frame": round(pr.width() / pr.height(), 2)}
w.board.popup.close_popup()
w.show_viewer()
pump(0.3)

# 회전 정보(EXIF)가 있는 세로 사진
from PIL import Image  # noqa: E402

photo = Image.fromarray(frame(5, 640, 360))
exif = Image.Exif()
exif[0x0112] = 6        # 시계 방향 90도
photo.save(MEDIA / "exif.jpg", quality=95, exif=exif)
open_(MEDIA / "exif.jpg")
CLIP.clear()
w.framegrab.copy()
assert wait(lambda: CLIP)
a = arr(CLIP[-1])
OUT["rot_exif"] = {"size": list(c.player(0).size), "copy": [a.shape[1], a.shape[0]], "number": num(np.rot90(a, 1)),
                   "screen": shape(screen_rect())}

# ---- 시퀀스(png·exr) ----
make("seq_png/shot.%04d.png", 640, 360, 24, 30, [], first=101)
make("seq_exr/beauty_%04d.exr", 640, 360, 24, 30, [], vf="format=gbrpf32le", first=101)
for key, first_file in (("seq_png", "seq_png/shot.0101.png"), ("seq_exr", "seq_exr/beauty_0101.exr")):
    open_seq(MEDIA / first_file)
    r = {"frames": [], "color_vs_screen": 0, "names": [], "ms": []}
    for n in (0, 7, 23):
        seek(n)
        out, a, shown, ms = capture()
        r["frames"].append([101 + n, num(a), shown])
        r["names"].append(out.name)
        r["size"] = [a.shape[1], a.shape[0]]
        r["ms"].append(ms)
        sp, _ = screen_patches()
        r["color_vs_screen"] = max(r["color_vs_screen"], diff(patches(a), sp))
    OUT[key] = r

# 줄여 만든 캐시를 보는 중이어도 원본 해상도
open_seq(MEDIA / "seq_png/shot.0101.png")
half = []
for i, f in enumerate(c.player(0).source.frame_files()):
    q = MEDIA / f"half_{i:04d}.png"
    QImage(str(f)).scaled(320, 180).save(str(q))
    half.append(str(q))
(MEDIA / "half.txt").write_text("\n".join(half) + "\n", encoding="utf-8")
seek(11)
c.player(0).swap_list(MEDIA / "half.txt", (640, 360))
pump(1.0)
out, a, shown, ms = capture()
OUT["cache"] = {"size": [a.shape[1], a.shape[0]], "frame": [112, num(a), shown], "view_kept": c.player(0).cache_view, "ms": ms}

# ---- 화면에서 바꾼 것(확대·회전·뒤집기·채널·노출·창 크기)은 안 들어간다 ----
open_(videos["h264_bframes_24"][0])
seek(33)
base_a = capture()[1]
w.canvas.set_zoom_percent(350)
w.canvas.rotate(1)
w.canvas.flip_horizontal()
w.set_channel("r")
w.canvas.set_exposure(1.5)
w.resize(700, 500)
pump(0.4)
again = capture()
OUT["view_ignored"] = bool(np.array_equal(base_a, again[1]))
OUT["collision"] = [again[0].name]
w.canvas.rotate(-1)
w.canvas.flip_horizontal()
w.reset_color()
w.canvas.fit()
w.resize(1000, 640)
pump(0.3)

# ---- 끌기 직후·한 프레임 이동 직후(기다리지 않고 누른다) ----
ct = w.controls
just = []
for n in (52, 11, 70, 3, 64):
    ct._scrub_start()
    for m in (n - 2, n + 5, n):
        ct._scrub_frame(max(0, m))
        pump(0.02)
    ct._scrub_end(n)
    _o, a, shown, _ms = capture()
    just.append(["drag", n, num(a), shown - 1])
seek(40)
at = 40
for d in (1, 1, 1, -1, -1, 1, -1):
    w.sync.step(d)
    at += d
    _o, a, shown, ms = capture()
    just.append(["step", at, num(a), shown - 1])
for k in range(5):
    w.sync.play()
    pump(0.11 + 0.037 * k)
    w.sync.pause()
    _o, a, shown, ms = capture()
    just.append(["pause", shown - 1, num(a), c.player(0).frame])
OUT["just"] = just

# ---- 재생 중 ----
for key in ("h264_bframes_24", "hevc10_30", "prores_60"):
    open_(videos[key][0])
    w.sync.play()
    r = {"diff": [], "kept_playing": True, "ms": []}
    pump(0.2)
    for _k in range(8):
        pump(0.06)
        if c.player(0).eof:
            break
        _o, a, shown, ms = capture()
        r["diff"].append(num(a) - (shown - 1))
        r["ms"].append(ms)
        r["kept_playing"] &= w.sync.playing and (not c.player(0).paused or c.player(0).eof)
    w.sync.pause()
    OUT.setdefault("playing", {})[key] = r

# ---- 비교 화면·복사 ----
open_(videos["h264_bframes_24"][0], 0)
open_(videos["sar_4_3"][0], 1)
c.set_layout("side")
c.set_active_slot(1)
seek(9)
out, a, shown, _ms = capture()
OUT["compare"] = {"name": out.name, "size": [a.shape[1], a.shape[0]], "frame": [9, num(a), shown - 1]}

from PIL import Image  # noqa: E402

still = Image.new("RGBA", (300, 200), (200, 40, 40, 255))
still.paste((0, 0, 0, 0), (0, 0, 100, 200))
still.paste((40, 200, 40, 128), (100, 0, 200, 200))
still.save(MEDIA / "alpha.png")
open_(MEDIA / "alpha.png", 1)
c.set_active_slot(1)
pump(0.3)
out, a, shown, _ms = capture()      # 선택 칸이 이미지, 다른 칸에 영상
OUT["still_and_video"] = {"name": out.name, "size": [a.shape[1], a.shape[0]]}

c.set_layout("single")
pump(0.3)
files = len(list(SHOTS.iterdir()))
w.framegrab.copy()
assert wait(lambda: CLIP)
a = arr(CLIP[-1])
OUT["still_copy"] = {"size": [a.shape[1], a.shape[0]], "alpha": CLIP[-1].hasAlphaChannel(),
                     "px": [a[100, x].tolist() for x in (50, 150, 250)], "osd": w.overlay.osd_event["text"],
                     "capture_enabled": ct.b_capture.isEnabled(), "copy_enabled": ct.b_copy.isEnabled()}
k = len(DONE)
w.framegrab.capture()
pump(0.3)
OUT["still_capture"] = {"saved": len(DONE) - k, "osd": w.overlay.osd_event["text"]}

c.set_active_slot(0)
seek(21)
CLIP.clear()
w.framegrab.copy()
assert wait(lambda: CLIP)
a = arr(CLIP[-1])
OUT["copy"] = {"size": [a.shape[1], a.shape[0]], "frame": [21, num(a)], "alpha": CLIP[-1].hasAlphaChannel(),
               "osd": w.overlay.osd_event["text"], "new_files": len(list(SHOTS.iterdir())) - files}

# ---- 단축키 ----
CLIP.clear()
k = len(DONE)
w.canvas.setFocus()
QTest.keyClick(w, Qt.Key_C, Qt.ControlModifier)
wait(lambda: CLIP, 3)
QTest.keyClick(w, Qt.Key_E, Qt.ControlModifier)
wait(lambda: len(DONE) > k, 3)
keys = {"copy": len(CLIP), "save": len(DONE) - k}
w.show_browser()
pump(0.3)
CLIP.clear()
w.overlay.hide_osd()
QTest.keyClick(w, Qt.Key_C, Qt.ControlModifier)
pump(0.4)
keys["browser_copy"] = len(CLIP)
keys["browser_osd"] = w.overlay.osd_event is not None
w.show_viewer()
pump(0.3)
OUT["keys"] = keys

# ---- 왼쪽 파일 목록·검색칸·썸네일·보드에 포커스가 있을 때의 복사 키(실제 키 이벤트) ----
from PySide6.QtCore import QEvent, QObject  # noqa: E402
from PySide6.QtWidgets import QApplication, QLineEdit  # noqa: E402

from oneview.ui.browser import GridView  # noqa: E402


class _Trap(QObject):
    """복사 키가 위젯까지 내려왔는지 적고 거기서 삼킨다 — 목록의 기본 복사가 시스템 클립보드에 쓰지 않게"""
    hits = 0

    def eventFilter(self, obj, ev):
        if ev.type() == QEvent.KeyPress and ev.key() == Qt.Key_C and ev.modifiers() & Qt.ControlModifier:
            self.hits += 1
            return True
        return False


def press_copy(widget):
    """widget 에 포커스를 두고 창(QWindow)으로 키를 보낸다 -> (프레임 복사 횟수, 위젯까지 내려간 횟수)"""
    trap = _Trap()
    widget.setFocus()
    pump(0.1)
    assert w.focusWidget() is widget, (w.focusWidget(), widget)
    widget.installEventFilter(trap)
    CLIP.clear()
    QTest.keyClick(w.windowHandle(), Qt.Key_C, Qt.ControlModifier)
    wait(lambda: CLIP, 1.0)
    widget.removeEventFilter(trap)
    return [len(CLIP), trap.hits]


open_(videos["h264_bframes_24"][0])
w.set_panel(True)
pump(1.5)
w.activateWindow()
view = next(v for v in w.panel.findChildren(GridView) if v.isVisible())
model = view.model()
row = next(r for r in range(model.rowCount()) if model.index(r, 0).data() == "hevc.mp4")
view.scrollTo(model.index(row, 0))
pump(0.3)
QTest.mouseClick(view.viewport(), Qt.LeftButton, Qt.NoModifier, view.visualRect(model.index(row, 0)).center())
assert wait(lambda: c.player(c.active_slot).source.name == "hevc.mp4" and c.player(c.active_slot).has_media)
pump(0.6)
w.sync.pause()
pump(0.2)
focus = {"clicked_list_has_focus": w.focusWidget() is view, "list": press_copy(view)}
search = next(e for e in w.panel.findChildren(QLineEdit) if e.isVisible())
focus["search"] = press_copy(search)
w.show_browser()
pump(0.8)
focus["browser"] = press_copy(next(v for v in w.browser.findChildren(GridView) if v.isVisible()))
w.show_board()
pump(0.5)
focus["board"] = press_copy(w.board)
w.show_viewer()
w.set_panel(False)
pump(0.3)
OUT["focus"] = focus

# ---- 이름·실패 ----
import shutil  # noqa: E402

# ---- 자막이 떠 있어도 캡처에는 원본 프레임만 ----
(MEDIA / "sub").mkdir(exist_ok=True)
shutil.copy(videos["h264_bframes_24"][0], MEDIA / "sub" / "clip.mp4")
(MEDIA / "sub" / "clip.srt").write_text("1\n00:00:00,000 --> 00:00:04,000\nSUBTITLE SUBTITLE\nSUBTITLE SUBTITLE\n", encoding="utf-8")
open_(videos["h264_bframes_24"][0])
seek(20)
clean = capture()[1]
open_(MEDIA / "sub" / "clip.mp4")
assert wait(lambda: c.player(0).sub_shown), "자막이 안 붙음"
seek(20)
pump(0.3)


def screen():
    return arr(c.grabFramebuffer())


before = screen()
got = capture()[1]
pump(0.3)
after = screen()
c.player(0)._mpv["sub-visibility"] = False
c.player(0)._force = True
c.player(0)._signal()
pump(0.4)
hidden = screen()
c.player(0)._mpv["sub-visibility"] = True
OUT["subs"] = {"capture_vs_clean": int(np.abs(got.astype(int) - clean).max()), "screen_has_subs": int(np.abs(before.astype(int) - hidden).max()),
               "screen_kept": int(np.abs(before.astype(int) - after).max())}

uni = MEDIA / ("한글 映像テスト " + "가" * 60 + ".mp4")
shutil.copy(videos["h264_bframes_24"][0], uni)
open_(uni)
seek(5)
first, second = capture()[0], capture()[0]
OUT["names"] = [first.name, second.name, len(first.name.encode())]
(TMP / "blocked").write_text("x")
w.cfg.setValue("screenshot_dir", str(TMP / "blocked"))
k = len(DONE)
w.framegrab.capture()
wait(lambda: len(DONE) > k)
OUT["fail"] = {"error": type(DONE[-1][1]).__name__, "osd": w.overlay.osd_event["text"], "status": w.st_msg.text()}
w.cfg.setValue("screenshot_dir", str(SHOTS))
OUT["leftover_tmp"] = [p.name for p in SHOTS.iterdir() if p.suffix != ".png"]

subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "sine=duration=2", str(MEDIA / "tone.wav")], check=True)
w.open_paths([str(MEDIA / "tone.wav")], 0)
pump(1.0)
OUT["audio"] = {"capture_enabled": ct.b_capture.isEnabled(), "copy_enabled": ct.b_copy.isEnabled()}

print(json.dumps(OUT, ensure_ascii=False, default=float), flush=True)
from oneview.ui import windows  # noqa: E402

windows.confirmed = True      # 보드에 올린 것을 저장할지 묻는 창(숨김이라 누를 수 없다)을 건너뛴다
w.close()
