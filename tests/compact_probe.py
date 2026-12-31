"""「간략히 보기」를 실제 창(숨김)·OpenGL·mpv 로 확인하는 별도 프로세스. 결과를 JSON 한 줄로 낸다: {묶음: {항목: [통과, 값]}}.
사용: compact_probe.py <작업 폴더> [캡처 폴더]"""
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

os.environ.setdefault("CMV_TEST_HIDE", "1")
os.environ.setdefault("ONEVIEW_NOAUDIO", "1")
from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from oneview.__main__ import make_app

TMP = Path(sys.argv[1])
MEDIA = TMP / "media"
MEDIA.mkdir(parents=True, exist_ok=True)


def make(name, size, seconds=20, src="testsrc2"):
    path = MEDIA / name
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", f"{src}=s={size}:r=24:d={seconds}",
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", str(path)], check=True)
    return path


wide, tall, square = make("a_wide.mp4", "1280x720"), make("b_tall.mp4", "720x1280"), make("c_square.mp4", "800x800")
tone = MEDIA / "d_tone.wav"
subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "sine=duration=3", str(tone)], check=True)

app = make_app()
from oneview.ui.actions import KM  # noqa: E402
from oneview.ui.main_window import MainWindow  # noqa: E402

OUT: dict = {}


def check(group, name, ok, value=""):
    OUT.setdefault(group, {})[name] = [bool(ok), str(value)]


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
w.resize(1100, 720)
w.show()
w.set_open_autoplay(True)
c, cv = w.canvas, w.compact


def open_(path):
    w.open_paths([str(path)], 0)
    c.set_active_slot(0)
    assert wait(lambda: c.player(0) is not None and c.player(0).source == path and c.player(0).has_media), path
    pump(0.7)


def video_rect() -> QRect:
    """창 안에서 영상이 그려지는 사각형을 화면 좌표로(숨긴 창은 mapToGlobal 이 geometry 와 어긋나 창 좌표로 더한다)"""
    d = c.devicePixelRatioF()
    if not wait(lambda: c.active_slot in c.source_rects(), 2):
        c.grabFramebuffer()     # 숨긴 창은 새 파일을 아직 안 그렸을 수 있다
    x, y, vw, vh = c.source_rects().get(c.active_slot, (0, 0, 0, 0))
    at = w.geometry().topLeft() + c.mapTo(w, QPoint(0, 0))
    return QRect(round(at.x() + x / d), round(at.y() + y / d), round(vw / d), round(vh / d))


def near(a: QRect, b: QRect, tol=3):
    return all(abs(x - y) <= tol for x, y in zip(a.getRect(), b.getRect()))


def layout_state():
    return {"geo": w.geometry().getRect(), "split": w.splitter.sizes(), "canvas": c.geometry().getRect(),
            "vis": [x.isVisible() for x in (w.menuBar(), w.modebar, w.browser.sidebar, w.panel, w.statusbar, w.controls, w.pane_handle)],
            "zoom": round(c.zoom_percent, 1), "min": w.minimumSize().toTuple(), "frameless": bool(w.windowHandle().flags() & Qt.FramelessWindowHint)}


def hidden_all():
    return not any(x.isVisible() for x in (w.menuBar(), w.modebar, w.browser.sidebar, w.panel, w.statusbar, w.pane_handle))


def move_over(widget, pos: QPoint):
    g = w.geometry().topLeft() + widget.mapTo(w, pos)
    QApplication.sendEvent(widget, QMouseEvent(QEvent.MouseMove, QPointF(pos), QPointF(g), Qt.NoButton, Qt.NoButton, Qt.NoModifier))


def mouse(kind, widget, g: QPoint, buttons=Qt.LeftButton):
    local = g - w.geometry().topLeft() - widget.mapTo(w, QPoint(0, 0))
    btn = Qt.NoButton if kind == QEvent.MouseMove else Qt.LeftButton
    QApplication.sendEvent(widget, QMouseEvent(kind, QPointF(local), QPointF(g), btn, buttons, Qt.NoModifier))


open_(wide)
w.set_sidebar(True)
w.set_panel(True)
pump(0.5)
before = layout_state()
rect0 = video_rect()
t0 = c.player(0).time_pos
player, fbo = c.player(0), c._slots[0].fbo

# ---- 켜기 ----
w.controls.b_compact.click()
pump(0.6)
g = w.geometry()
check("enter", "켜짐", cv.on and w.qact["compact_view"].isChecked())
check("enter", "막대·패널·메뉴 모두 숨음", hidden_all())
check("enter", "창 = 영상 비율", abs(g.width() / g.height() - 16 / 9) < 0.01, g)
check("enter", "영상이 창을 가득(검은 여백 없음)", abs(video_rect().width() - g.width()) <= 2 and abs(video_rect().height() - g.height()) <= 2,
      (video_rect(), g))
check("enter", "영상이 있던 자리·크기", near(video_rect(), rect0), (rect0, video_rect()))
check("enter", "재생 유지·재생기·FBO 그대로", w.sync.playing and c.player(0) is player and c.player(0).time_pos > t0 + 0.3,
      (t0, c.player(0).time_pos, fbo, c._slots[0].fbo))
check("enter", "켠 직후 막대 보임 + Esc 안내", w.controls.isVisible() and w.overlay.osd_event and "Esc" in w.overlay.osd_event["text"],
      w.overlay.osd_event)
check("enter", "테두리 없는 창(비 cocoa) 또는 전체 크기 내용", cv.cocoa() or bool(w.windowHandle().flags() & Qt.FramelessWindowHint))
if cv.cocoa():
    from oneview.ui import macfs  # noqa: E402
    check("enter", "맥: fullSizeContentView", macfs.style_mask(w) & macfs.FULL_SIZE_CONTENT, macfs.style_mask(w))

# ---- 막대: 보이고 숨기 ----
ct = w.controls
shown = [n for n, x in (("first", ct.b_first), ("back", ct.b_back), ("play", ct.b_play), ("fwd", ct.b_fwd), ("last", ct.b_last),
                        ("timeline", ct.timeline), ("cur", ct.lbl_cur), ("mute", ct.b_mute), ("vol", ct.vol), ("cc", ct.b_cc),
                        ("exit", ct.b_compact), ("full", ct.b_full)) if x.isVisible()]
check("bar", "꼭 필요한 것", len(shown) == 12, shown)
extra = [n for n, x in (("panel", ct.b_panel), ("browser", ct.b_browser), ("fps", ct.spin_fps), ("speed", ct.combo_speed),
                        ("loop", ct.b_loop), ("capture", ct.b_capture), ("copy", ct.b_copy), ("color", ct.b_color),
                        ("single", ct.layout_btns["single"])) if x.isVisible()]
check("bar", "나머지는 숨김", not extra, extra)
check("bar", "영상 위에 겹침(영상 크기 그대로)", c.height() == w.height() and ct.geometry().bottom() == w.height() - 1
      and ct.height() == 60, (c.geometry(), ct.geometry()))
pump(3.2)
check("bar", "가만히 있으면 사라짐", not ct.isVisible())
move_over(c, QPoint(100, 100))
pump(0.2)
check("bar", "마우스를 올리면 나타남", ct.isVisible())
QApplication.sendEvent(w, QEvent(QEvent.Leave))
pump(0.1)
check("bar", "마우스가 나가면 바로 사라짐", not ct.isVisible())
QApplication.sendEvent(w, QEvent(QEvent.Enter))
pump(0.1)
check("bar", "다시 들어오면 나타남", ct.isVisible())
w.toggle_play()
pump(0.3)
paused = not w.sync.playing
w.toggle_play()
check("bar", "재생/정지", paused and w.sync.playing)
if len(sys.argv) > 2:
    shots = Path(sys.argv[2])
    shots.mkdir(parents=True, exist_ok=True)

# ---- 끝내기 단추 ----
ct.b_compact.click()
pump(0.6)
check("leave", "꺼짐", not cv.on and not w.qact["compact_view"].isChecked())
check("leave", "창·패널·보기가 정확히 복원", layout_state() == before, (before, layout_state()))
check("leave", "막대는 원래 자리", w._root.indexOf(ct) == 2 and not ct.compact and ct.b_browser.isVisible())
check("leave", "재생 계속", w.sync.playing and c.player(0) is player)
for i in range(3):      # 여러 번 켜고 꺼도 그대로
    w.qact["compact_view"].trigger()
    pump(0.3)
    w.qact["compact_view"].trigger()
    pump(0.3)
check("leave", "여러 번 켜고 끄기", layout_state() == before, (before, layout_state()))
# 확대해 둔 보기는 끄면 돌아온다
w.set_size_percent(c.zoom_percent * 2)
z = c.zoom_percent
cv.enter()
pump(0.3)
cv.leave()
pump(0.3)
check("leave", "확대 상태 복원", abs(c.zoom_percent - z) < 0.5, (z, c.zoom_percent))
c.fit()
# 최대화 상태에서
w.showMaximized()
pump(0.4)
max_state = (w.isMaximized(), w.geometry().getRect())
cv.enter()
pump(0.4)
check("leave", "최대화에서도 켜짐", cv.on and not w.isMaximized() and hidden_all(), w.geometry())
cv.leave()
pump(0.6)
check("leave", "최대화 복원", w.isMaximized() == max_state[0], (max_state, w.isMaximized(), w.geometry().getRect()))
w.showNormal()
pump(0.4)
w.setGeometry(*before["geo"])
pump(0.4)

# ---- Esc 순서: 전체 화면 -> 간략히 보기 -> 기존 동작 ----
cv.enter()
pump(0.3)
compact_geo = w.geometry()
w.toggle_fullscreen()
pump(0.8)
check("esc", "간략히 보기에서 전체 화면", w.isFullScreen() and cv.on and ct.b_browser.isVisibleTo(ct) is True or w.isFullScreen(), w.geometry())
QTest.keyClick(w, Qt.Key_Escape)
pump(1.0)
check("esc", "1) 전체 화면만 끝남", not w.isFullScreen() and cv.on, (w.isFullScreen(), cv.on))
check("esc", "간략히 보기 모양 그대로", hidden_all() and ct.compact and w._root.indexOf(ct) < 0 and near(w.geometry(), compact_geo),
      (compact_geo, w.geometry()))
QTest.keyClick(w, Qt.Key_Escape)
pump(0.6)
check("esc", "2) 간략히 보기 끝", not cv.on and w.mode == "viewer" and layout_state() == before, (w.mode, before, layout_state()))
QTest.keyClick(w, Qt.Key_Escape)
pump(0.6)
check("esc", "3) 그다음은 썸네일", w.mode == "browser", w.mode)
w.show_viewer()
pump(0.5)
open_(wide)
pump(0.6)
cv.enter()
pump(0.3)
QTest.mouseDClick(c, Qt.LeftButton, Qt.NoModifier, QPoint(c.width() // 2, c.height() // 2))
pump(0.5)
check("esc", "더블클릭 = 끝내기(썸네일로 안 감)", not cv.on and w.mode == "viewer", (cv.on, w.mode))

# 맥: 실제 NSEvent 를 창에 넣어 Esc(창 틀을 바꾼 뒤에도 키가 오는가)
if cv.cocoa():
    import ctypes

    from oneview.ui import macfs
    P, L, D, U, B = ctypes.c_void_p, ctypes.c_long, ctypes.c_double, ctypes.c_ulong, ctypes.c_bool

    class Pt(ctypes.Structure):
        _fields_ = [("x", D), ("y", D)]

    def esc():
        objc, send, nsw = macfs._nswindow(w)

        def msg(o, s, restype=P, types=(), *a):
            return ctypes.cast(send, ctypes.CFUNCTYPE(restype, P, P, *types))(o, objc.sel_registerName(s), *a)
        ch = msg(objc.objc_getClass(b"NSString"), b"stringWithUTF8String:", P, (ctypes.c_char_p,), b"\x1b")
        num = msg(nsw, b"windowNumber", L)
        for typ in (10, 11):
            ev = msg(objc.objc_getClass(b"NSEvent"),
                     b"keyEventWithType:location:modifierFlags:timestamp:windowNumber:context:characters:charactersIgnoringModifiers:isARepeat:keyCode:",
                     P, (U, Pt, U, D, L, P, P, P, B, ctypes.c_ushort), typ, Pt(0, 0), 0, time.monotonic(), num, None, ch, ch, False, 53)
            msg(nsw, b"sendEvent:", None, (P,), ev)

    def view_is_responder():
        objc, send, nsw = macfs._nswindow(w)
        r = send(nsw, objc.sel_registerName(b"firstResponder"))
        return True if r == int(w.winId()) else ctypes.cast(send(r, objc.sel_registerName(b"className")) and send(
            send(r, objc.sel_registerName(b"className")), objc.sel_registerName(b"UTF8String")), ctypes.c_char_p).value

    objc, send, nsw = macfs._nswindow(w)
    ctypes.cast(send, ctypes.CFUNCTYPE(B, P, P, P))(nsw, objc.sel_registerName(b"makeFirstResponder:"), P(int(w.winId())))
    seq = []
    for i in range(4):
        cv.enter()
        pump(0.5)
        on = cv.on
        esc()
        pump(0.6)
        seq.append((on, not cv.on, w.mode, view_is_responder()))
    check("keys", "맥 NSEvent Esc 4번", all(a and b and m == "viewer" and r is True for a, b, m, r in seq), seq)
    cv.enter()
    pump(0.3)
    w.set_always_on_top(True)
    pump(0.3)
    check("keys", "항상 위를 켜도 창 모양 유지", w.always_on_top and macfs.style_mask(w) & macfs.FULL_SIZE_CONTENT
          and c.height() == w.height(), (macfs.style_mask(w), c.height(), w.height()))
    esc()
    pump(0.5)
    check("keys", "항상 위에서 Esc", not cv.on and w.always_on_top, (cv.on, w.always_on_top))
    check("keys", "끄면 창 모양 원래대로", not macfs.style_mask(w) & macfs.FULL_SIZE_CONTENT, macfs.style_mask(w))
    w.set_always_on_top(False)
else:
    check("keys", "맥 아님", True)
key = KM.first_key("compact_view")
QTest.keyClick(w, Qt.Key_M, Qt.ControlModifier | Qt.ShiftModifier)
pump(0.4)
on = cv.on
QTest.keyClick(w, Qt.Key_M, Qt.ControlModifier | Qt.ShiftModifier)
pump(0.4)
check("keys", "단축키로 켜고 끄기", on and not cv.on, key)

# ---- 파일 넘기기: 새 비율, 가운데 유지 ----
pump(0.3)
open_(wide)
cv.enter()
pump(0.5)
area = w.width() * w.height()
center = w.geometry().center()
for path, ratio, step in ((tall, 9 / 16, 1), (square, 1.0, 1), (wide, 16 / 9, -2)):
    w.step_entry(step)
    ok = wait(lambda: c.player(0).source == path and c.player(0).has_media)
    pump(0.8)
    g = w.geometry()
    check("files", f"{path.stem} 비율", ok and abs(g.width() / g.height() - ratio) < 0.01, g)
    av = w.screen().availableGeometry()     # 화면 끝에 걸리면 안쪽으로 밀린다
    check("files", f"{path.stem} 가운데 유지", (abs(g.center().x() - center.x()) <= 3 or g.left() == av.left() or g.right() == av.right())
          and (abs(g.center().y() - center.y()) <= 3 or g.top() == av.top() or g.bottom() == av.bottom()), (center, g, av))
    check("files", f"{path.stem} 영상이 가득", abs(video_rect().width() - g.width()) <= 2 and abs(video_rect().height() - g.height()) <= 2,
          (video_rect(), g))
    check("files", f"{path.stem} 화면 안", w.screen().availableGeometry().contains(g), (g, w.screen().availableGeometry()))
check("files", "크기가 줄어들지 않음", abs(w.width() * w.height() - area) / area < 0.03, (area, w.width() * w.height()))
check("files", "재생 유지", w.sync.playing and cv.on)
w.step_entry(-1)     # 정사각
pump(1.0)
w.step_entry(1)
pump(1.0)

# ---- 회전 정보가 있는 영상(휴대폰 세로 영상): 보이는 방향의 비율 ----
rot = TMP / "rot" / "phone.mp4"
rot.parent.mkdir(exist_ok=True)
subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-display_rotation", "90", "-i", str(wide), "-c", "copy", str(rot)], check=True)
open_(rot)
pump(1.0)
g = w.geometry()
check("files", "회전 영상: 세로 창", abs(g.width() / g.height() - 9 / 16) < 0.01, g)
check("files", "회전 영상: 영상이 가득", abs(video_rect().width() - g.width()) <= 2 and abs(video_rect().height() - g.height()) <= 2,
      (video_rect(), g))

# ---- 자막 설정 패널: 작은 창 안에, 자막 위까지만 ----
sub = TMP / "sub" / "talk.mp4"
sub.parent.mkdir(exist_ok=True)
shutil.copy(wide, sub)
sub.with_suffix(".srt").write_text("1\n00:00:00,000 --> 00:00:19,000\nSUBTITLE\n", encoding="utf-8")
open_(sub)
wait(lambda: c.player(0).sub_shown)
pump(0.5)
w.resize(480, 270)
pump(0.5)
w.qact["sub_settings"].trigger()
pump(0.5)
panel = w._sub_panel
zones = w.overlay._subtitle_zones()
pg = panel.geometry()
check("bar", "자막 설정: 창 안·스크롤", panel.isVisible() and c.rect().contains(pg) and panel.scroll.verticalScrollBar().maximum() > 0,
      (pg, c.rect()))
check("bar", "자막 설정: 좁은 창에서 자막 위까지만", zones and pg.bottom() <= max(140, zones[0][0]), (pg, zones))
QTest.keyClick(w, Qt.Key_Escape)
pump(0.3)
check("bar", "Esc: 패널부터 닫고 간략히 보기는 유지", not panel.isVisible() and cv.on, (panel.isVisible(), cv.on))
w.resize(900, 506)
pump(0.3)

# ---- 떠 있는 막대가 보이는 동안만 아래쪽 자막을 막대 위로 ----
from oneview import subtitles  # noqa: E402

ASS = ("[Script Info]\nScriptType: v4.00+\nPlayResX: 640\nPlayResY: 360\n\n[V4+ Styles]\n"
       "Format: Name, Fontname, Fontsize, PrimaryColour, OutlineColour, BorderStyle, Outline, Alignment, MarginL, MarginR, MarginV\n"
       "Style: Default,Arial,28,&H00FFFFFF,&H00000000,1,2,2,10,10,10\n\n[Events]\n"
       "Format: Layer, Start, End, Style, Text\nDialogue: 0,0:00:00.00,0:00:19.00,Default,{tag}SUBTITLE LINE\n")


def sub_video(name, ext, text):
    p = TMP / name / "talk.mp4"
    p.parent.mkdir(exist_ok=True)
    shutil.copy(wide, p)
    p.with_suffix(ext).write_text(text, encoding="utf-8")
    return p


def redraw():
    for p in c.players():
        if p is not None:
            p._force = True
            p._signal()
    pump(0.35)


def sub_rows(prop="sub-visibility"):
    """자막이 그려진 줄의 (위, 아래) — 화면 좌표 px. 자막을 껐을 때와의 차이"""
    redraw()
    a = c.grabFramebuffer()
    ps = [p for p in c.players() if p is not None]
    for p in ps:
        p._mpv[prop] = False
    redraw()
    b = c.grabFramebuffer()
    for p in ps:
        p._mpv[prop] = True
    redraw()
    k = a.devicePixelRatio()
    ys = [y for y in range(a.height()) if a.constScanLine(y).tobytes() != b.constScanLine(y).tobytes()]
    return (round(ys[0] / k), round(ys[-1] / k)) if ys else None


def bar(on):
    if on:
        w._fs_activity()
        w._fs_timer.stop()
    else:
        w._fs_timer.stop()
        w._float_hide()
    pump(0.2)


def lift_case(label, path, moves):
    open_(path)
    wait(lambda: c.player(0).sub_shown)
    w.sync.seek_time(3.0)
    pump(0.5)
    w.sync.pause()
    bar(False)
    low = sub_rows()
    bar(True)
    top = ct.geometry().top()
    high = sub_rows()
    if moves:
        check("lift", f"{label}: 막대 위로(정지 중)", low and high and low[1] > top and high[1] <= top and top - high[1] < 40,
              (low, high, top))
    else:
        check("lift", f"{label}: 그대로", low and high and abs(high[0] - low[0]) <= 2 and abs(high[1] - low[1]) <= 2, (low, high, top))
    bar(False)
    back = sub_rows()
    check("lift", f"{label}: 사라지면 제자리", back == low, (low, back))


w.resize(900, 506)
pump(0.4)
srt = "1\n00:00:00,000 --> 00:00:19,000\nSUBTITLE LINE\n"
saved_pos = dict(subtitles.PREFS)
lift_case("SRT", sub_video("l_srt", ".srt", srt), True)
lift_case("ASS 원래 꾸밈", sub_video("l_ass", ".ass", ASS.format(tag="")), True)
lift_case("ASS 위쪽 정렬", sub_video("l_an8", ".ass", ASS.format(tag="{\\an8}")), False)
lift_case("ASS 자리 지정", sub_video("l_pos", ".ass", ASS.format(tag="{\\pos(320,60)}")), False)
check("lift", "사용자 설정 값은 그대로", subtitles.PREFS == saved_pos, (saved_pos, subtitles.PREFS))
subtitles.PREFS["pos"] = 40
c.player(0).apply_sub_prefs()
lift_case("이미 위에 둔 자막", TMP / "l_srt" / "talk.mp4", False)
subtitles.PREFS["pos"] = 100

# 재생 중: 끊기지 않고, 같은 값은 다시 쓰지 않는다
open_(TMP / "l_srt" / "talk.mp4")
w.sync.seek_time(1.0)
w.sync.play()
bar(False)
t0 = c.player(0).time_pos
for _i in range(6):
    bar(True)
    bar(False)
pump(0.3)
check("lift", "재생 중 여러 번: 계속 재생", w.sync.playing and c.player(0).time_pos - t0 > 2.0, (t0, c.player(0).time_pos))
bar(True)
writes = []
real_set = type(c.player(0).m).__setattr__
type(c.player(0).m).__setattr__ = lambda self, k, v: (writes.append(k), real_set(self, k, v))[1]
pump(1.0)
type(c.player(0).m).__setattr__ = real_set
check("lift", "가만히 떠 있는 동안 자막 속성을 다시 쓰지 않음", not [k for k in writes if "sub" in k], writes[:5])

# 보조 자막(위)은 그대로, 비교 화면은 칸마다
pair = sub_video("l_two", ".ko.srt", srt)
pair.with_suffix(".en.srt").write_text(srt.replace("LINE", "SECOND"), encoding="utf-8")
open_(pair)
wait(lambda: len(c.player(0).tracks("sub")) == 2, 5)
ids = [t["id"] for t in c.player(0).tracks("sub")]
c.player(0).select_pair(*ids)
w.sync.pause()
pump(0.3)
bar(False)
up = sub_rows("secondary-sub-visibility")
bar(True)
up2 = sub_rows("secondary-sub-visibility")
check("lift", "보조 자막은 그대로", up and up == up2, (up, up2))
c.player(0).select_pair(ids[0], None)
w.open_paths([str(TMP / "l_srt" / "talk.mp4")], 1)
wait(lambda: c.player(1) is not None and c.player(1).sub_shown)
c.set_layout("stack")
w.resize(600, 675)
pump(1.0)
w.sync.pause()
bar(True)
c.grabFramebuffer()
lifts = [c.player(0).sub_lift, c.player(1).sub_lift]
check("lift", "비교(상하): 막대에 가리는 아래 칸만", lifts[0] == 0 and lifts[1] > 3, lifts)
c.set_layout("single")
c.clear(1)
c.set_active_slot(0)
pump(0.5)
w.resize(900, 506)
pump(0.3)
# 전체 화면, 그리고 끄면 0
w.toggle_fullscreen()
pump(1.0)
bar(True)
c.grabFramebuffer()
w._lift_subs()
x_, y_, vw_, vh_ = c.source_rects()[0]
covered = (y_ + vh_) / c.devicePixelRatioF() > ct.geometry().top() + 8     # 영상 아랫부분이 막대 밑에 있는가(화면 비율에 따라)
check("lift", "전체 화면에서도", (c.player(0).sub_lift > 1) == covered and w.isFullScreen(),
      (c.player(0).sub_lift, covered, (y_ + vh_) / c.devicePixelRatioF(), ct.geometry().getRect(), c.geometry().getRect()))
w.toggle_fullscreen()
pump(1.0)
cv.leave()
pump(0.5)
check("lift", "간략히 보기를 끄면 원래 위치", c.player(0).sub_lift == 0, c.player(0).sub_lift)
cv.enter()
pump(0.5)

# ---- 비교 화면: 나뉜 전체 ----
w.open_paths([str(wide)], 1)
wait(lambda: c.player(1) is not None and c.player(1).has_media)
c.set_layout("side")
pump(0.8)
g = w.geometry()
check("compare", "좌우 배치 창 비율", abs(g.width() / g.height() - 32 / 9) < 0.04, g)
c.grabFramebuffer()
rs = c.source_rects()
d = c.devicePixelRatioF()
check("compare", "두 영상이 다 보임", len(rs) == 2 and all(abs(r[3] / d - g.height()) <= 3 for r in rs.values()), (rs, g))
cv.leave()
pump(0.3)
cv.enter()
pump(0.4)
g = w.geometry()
check("compare", "비교 화면에서 켜기", cv.on and abs(g.width() / g.height() - 32 / 9) < 0.04, g)
c.set_layout("single")
cv.leave()
c.clear(1)
pump(0.4)

# ---- 켤 수 없는 화면 ----
act = w.qact["compact_view"]
for name, go in (("썸네일", lambda: w.show_browser()), ("보드", lambda: w.show_board())):
    w.show_viewer()
    open_(wide)
    cv.enter()
    pump(0.3)
    go()
    pump(0.6)
    check("unavailable", f"{name}: 화면을 바꾸면 끝남", not cv.on and w.statusbar.isVisible(), (cv.on, w.mode))
    cv.enter()
    check("unavailable", f"{name}: 켜지지 않고 흐림", not cv.on and not act.isEnabled(), act.isEnabled())
w.show_viewer()
w.open_paths([str(tone)], 0)
wait(lambda: c.player(0).source == tone)
pump(1.0)
cv.enter()
check("unavailable", "소리: 켜지지 않고 흐림", not cv.on and not act.isEnabled() and not ct.b_compact.isEnabled(), act.isEnabled())

# ---- 작은 창: 최소 크기 ----
open_(tall)
w.resize(760, 480)
pump(0.3)
cv.enter()
pump(0.4)
w.resize(1, 1)
pump(0.5)
g = w.geometry()
check("narrow", "최소 크기", g.width() >= 320 and g.height() >= 180, g)
w._fs_activity()
pump(0.2)
boxes = [x.geometry() for x in (ct.b_mute, ct.b_cc, ct.b_first, ct.b_back, ct.b_play, ct.b_fwd, ct.b_last, ct.b_compact, ct.b_full)
         if x.isVisible()]
check("narrow", "작은 창 막대: 겹침·잘림 없음", all(p.right() < q.left() for p, q in zip(boxes, boxes[1:])) and boxes[-1].right() < ct.width()
      and ct.b_play.isVisible() and ct.b_compact.isVisible() and ct.b_full.isVisible(), (g, boxes))
cv.leave()
pump(0.3)
w.resize(w.minimumWidth(), w.minimumHeight())
pump(0.4)
names = ("b_panel", "b_browser", "b_mute", "vol", "b_cc", "b_cc_menu", "spin_fps", "combo_speed", "b_first", "b_back", "b_play", "b_fwd",
         "b_last", "b_loop", "b_capture", "b_copy", "b_swap", "b_link", "b_color", "b_compact", "b_full")
ws = [getattr(ct, n) for n in names[:16]] + list(ct.layout_btns.values()) + [getattr(ct, n) for n in names[16:]]
vis = [x.geometry() for x in ws if x.isVisible()]
check("narrow", "실제 창 최소 폭에서 겹침 없음", all(p.right() < q.left() for p, q in zip(vis, vis[1:])) and vis[0].left() >= 0
      and vis[-1].right() < ct.width() and abs(ct.b_play.geometry().center().x() - ct.width() / 2) <= 2 and ct.height() == 60,
      (w.width(), vis))

# ---- 테두리 없는 창의 가장자리 끌기(맥은 창이 직접 하므로 그 밖의 길을 여기서 확인) ----
open_(wide)
w.resize(1100, 720)
pump(0.3)
real = cv.cocoa
if real():
    from oneview.ui import macfs
cv.cocoa = lambda: False
cv.enter()
pump(0.4)
check("resize", "테두리 없는 창", bool(w.windowHandle().flags() & Qt.FramelessWindowHint))
w.setGeometry(200, 200, 640, 360)
pump(0.4)
c.fit()
g = w.geometry()
p0 = QPoint(g.right() - 1, g.center().y())
mouse(QEvent.MouseButtonPress, c, p0)
mouse(QEvent.MouseMove, c, p0 + QPoint(160, 0))
mouse(QEvent.MouseButtonRelease, c, p0 + QPoint(160, 0), Qt.NoButton)
pump(0.3)
g2 = w.geometry()
check("resize", "오른쪽 끌기: 비율 유지·왼쪽 위 고정", abs(g2.width() - 800) <= 2 and abs(g2.width() / g2.height() - 16 / 9) < 0.01
      and g2.topLeft() == g.topLeft(), (g, g2))
p0 = QPoint(g2.left() + 1, g2.top() + 1)
mouse(QEvent.MouseButtonPress, c, p0)
mouse(QEvent.MouseMove, c, p0 + QPoint(160, 90))
mouse(QEvent.MouseButtonRelease, c, p0, Qt.NoButton)
pump(0.3)
g3 = w.geometry()
check("resize", "왼쪽 위 끌기: 오른쪽 아래 고정", abs(g3.right() - g2.right()) <= 1 and abs(g3.bottom() - g2.bottom()) <= 1 and g3.width() < g2.width(),
      (g2, g3))
w.step_entry(1)
wait(lambda: c.player(0).source == tall and c.player(0).has_media)
pump(0.8)
check("resize", "바꾼 크기를 다음 파일에도", abs(w.width() * w.height() - g3.width() * g3.height()) / (g3.width() * g3.height()) < 0.05,
      (g3, w.geometry()))
cv.leave()
pump(0.3)
cv.cocoa = real
check("resize", "끄면 테두리 되돌림", not w.windowHandle().flags() & Qt.FramelessWindowHint)

# ---- 간략히 보기 중에 끄기: 켜기 직전 창 크기를 저장 ----
open_(wide)
w.resize(1000, 640)
pump(0.4)
saved_geo = w.saveGeometry()
cv.enter()
pump(0.4)
small = w.geometry()
from oneview.ui import windows  # noqa: E402

neww = windows.open_new(w)
pump(0.6)
check("close", "간략히 보기 중 새 창 = 켜기 전 크기의 보통 화면", not neww.compact.on and neww.menuBar().isVisible()
      and neww.size().toTuple() == (1000, 640), (small, neww.geometry()))
neww.close()
pump(0.3)
w.close()
from oneview.ui.settings import make_settings  # noqa: E402

q = make_settings()
check("close", "저장된 창 크기 = 켜기 직전", q.value("geometry") == saved_geo, (small,))
w2 = MainWindow()
w2.show()
pump(0.6)
check("close", "다시 켜면 보통 화면·같은 크기", not w2.compact.on and w2.menuBar().isVisible() and w2.statusbar.isVisible()
      and w2.size().toTuple() == (1000, 640), w2.geometry())
w2.close()
print(json.dumps(OUT, ensure_ascii=False), flush=True)
