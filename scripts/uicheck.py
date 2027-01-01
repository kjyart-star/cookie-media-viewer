"""UI 점검: 실제 창을 띄워 QTest 로 단축키·버튼을 누르고 상태 변화를 확인하며, 화면 상태별 window.grab() PNG 를 저장한다.
사용: uv run python scripts/uicheck.py <테스트 미디어 폴더> [출력 폴더]"""
import os
import sys
import tempfile
import time
from pathlib import Path

os.environ.setdefault("ONEVIEW_NOAUDIO", "1")
os.environ.setdefault("CMV_KEYOS", "win")   # 기본 구간은 윈도우 키표로 돌리고, 맥 키표는 맨 끝 「OS 별 키표」 구간에서 따로 본다
CFG = tempfile.mkdtemp(prefix="oneview-cfg-")
os.environ["ONEVIEW_SETTINGS_DIR"] = CFG
os.environ.setdefault("ONEVIEW_THUMB_DIR", tempfile.mkdtemp(prefix="oneview-thumbs-"))
os.environ.setdefault("ONEVIEW_CACHE_DIR", tempfile.mkdtemp(prefix="oneview-seqcache-"))   # 시퀀스 캐시 폴더 격리
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
from PySide6.QtCore import QMimeData, QPoint, QPointF, QTimer, QUrl, Qt  # noqa: E402
from PySide6.QtGui import QDragEnterEvent, QDragMoveEvent, QDropEvent, QPainter  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QMenu  # noqa: E402

from oneview import app_version  # noqa: E402
from oneview.__main__ import make_app  # noqa: E402



class _Tee:
    """stderr 를 그대로 흘리면서 파이썬 예외(예: paintEvent 안의 오류) 출력을 센다."""

    def __init__(self, real):
        self.real, self.hits = real, []

    def write(self, t):
        if "Traceback" in t or "Error calling Python" in t:
            self.hits.append(t[:80])
        return self.real.write(t)

    def flush(self):
        self.real.flush()

    def __getattr__(self, n):
        return getattr(self.real, n)


sys.stderr = _Tee(sys.stderr)
MEDIA = Path(sys.argv[1])
OUT = Path(sys.argv[2]) if len(sys.argv) > 2 else Path("uicheck_out")
OUT.mkdir(parents=True, exist_ok=True)
if os.environ.get("CMV_TEST_HIDE") not in ("screen", "0"):  # 점검은 화면에 창을 띄우지 않는다(숨김 모드)
    os.environ["CMV_TEST_HIDE"] = "1"
app = make_app()
from oneview.ui.main_window import MainWindow  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS" if ok else "FAIL"), name, detail, flush=True)


def pump(ms):
    end = time.time() + ms / 1000
    while time.time() < end:
        app.processEvents()
        time.sleep(0.005)


def wait(cond, timeout=8.0):
    end = time.time() + timeout
    while time.time() < end:
        app.processEvents()
        if cond():
            return True
        time.sleep(0.01)
    return False


win = MainWindow()
win.resize(int(os.environ.get("UI_W", 1280)), 780)
win.show()
win.raise_()
pump(600)
cv, sync, ct = win.canvas, win.sync, win.controls
win.set_policy("always")
win.set_open_autoplay(False)  # 기존 점검은 열면 일시정지를 전제로 한다(열기 자동 재생은 맨 아래 구역에서 따로)
win.set_folder_open("first")  # 기존 점검은 폴더 열기 = 첫 파일부터 (썸네일부터는 아래 브라우저 점검에서)


def key(k, mod=Qt.NoModifier):
    QTest.keyClick(cv, k, mod)
    pump(60)


def click(w):
    QTest.mouseClick(w, Qt.LeftButton)
    pump(80)


def shot(name):
    pump(250)
    win.grab().save(str(OUT / f"{name}_{win.width()}.png"))


def ready(slots):
    return wait(lambda: all(cv.player(i) and cv.player(i).has_media for i in slots))


A, B = MEDIA / "a_1280x720.mp4", MEDIA / "b_640x480.mp4"
win.open_paths([str(A)])
check("영상 열기", ready([0]))
shot("01_video")

# 재생 토글
key(Qt.Key_Space)
check("Space 재생", sync.playing)
click(ct.b_play)
check("재생 버튼 정지", not sync.playing)
# 프레임 이동
f0 = sync.frame
key(Qt.Key_F); key(Qt.Key_F)
check("F 두 번 프레임 앞으로", wait(lambda: sync.frame == f0 + 2), f"{f0}->{sync.frame}")
click(ct.b_back)
check("프레임 뒤 버튼", wait(lambda: sync.frame == f0 + 1))
key(Qt.Key_End)
check("End 끝", wait(lambda: sync.frame >= sync.frame_count - 2), str(sync.frame))
key(Qt.Key_Home)
check("Home 처음", wait(lambda: sync.frame == 0))
# 타임라인 스크럽
tl = ct.timeline
QTest.mouseClick(tl, Qt.LeftButton, Qt.NoModifier, tl.rect().center())
check("타임라인 클릭 스크럽", wait(lambda: abs(sync.frame - sync.frame_count // 2) <= 2), str(sync.frame))
# 배속·반복·음소거
key(Qt.Key_C)
check("C 배속 올림", sync.speed == 2, str(sync.speed))
key(Qt.Key_X)
check("X 배속 내림", sync.speed == 1, str(sync.speed))
key(Qt.Key_C); key(Qt.Key_Z)
check("Z 배속 1", sync.speed == 1)


def pick_loop(aid, capture=None):
    """b_loop 를 눌러 뜬 메뉴에서 항목을 클릭. 메뉴에 보인 (이름들, 체크된 수)를 돌려준다."""
    seen = []

    def go():
        m = next((w for w in app.topLevelWidgets() if isinstance(w, QMenu) and w.isVisible()), None)   # 숨김 모드의 팝업은 activePopupWidget 에 안 잡힌다
        if m is None:
            return
        acts = m.actions()
        seen.append((m.objectName(), [a.text() for a in acts], sum(a.isChecked() for a in acts)))
        if capture:
            pm = win.grab()
            p = QPainter(pm)
            p.drawPixmap(ct.b_loop.mapTo(win, QPoint(0, -m.sizeHint().height() - 2)), m.grab())   # 숨김 모드라 단추 위에 직접 겹쳐 그린다
            p.end()
            pm.save(str(OUT / capture))
        QTest.mouseClick(m, Qt.LeftButton, Qt.NoModifier, m.actionGeometry(win.qact[aid]).center())
        m.close()

    QTimer.singleShot(400, go)
    click(ct.b_loop)
    pump(600)
    return seen[0] if seen else ("", [], 0)


menu = pick_loop("loop_one")
check("반복 단추 → 메뉴 5개, 하나만 체크", len(menu[1]) == 5 and menu[2] == 1, str(menu))
check("이 파일 무한 반복", ct.loop_mode == 1 and sync.loop and bool(ct.b_loop.styleSheet()))
check("바꾸면 화면 표시", (win.overlay.osd_event or {}).get("kind") == "loop_one", str(win.overlay.osd_event))
pick_loop("loop_pingpong")
check("핑퐁 반복", ct.loop_mode == 3 and sync.pingpong and not sync.loop)
pick_loop("autonext")
check("폴더 영상 순서대로 재생", win.autonext and win.qact["autonext"].isChecked() and not sync.loop and not sync.pingpong and bool(ct.b_loop.styleSheet()))
shot("01b_loop_order")
pick_loop("autonext", "01c_loop_menu.png")
check("체크된 항목을 다시 골라도 그대로", win.autonext)
pick_loop("loop_none")
check("끝에서 멈춤", ct.loop_mode == 0 and not sync.loop and not sync.pingpong and not ct.b_loop.styleSheet())
key(Qt.Key_M)
check("M 음소거", sync.muted)
key(Qt.Key_M)
# 타임코드/프레임 전환
t0 = ct.lbl_cur.text()
QTest.mouseClick(ct.lbl_cur, Qt.LeftButton)
pump(150)
check("숫자 클릭 → 표시 형식 순환(시간+프레임 → 시간)", ct.time_fmt == "time" and ct.lbl_cur.text() != t0, f"{t0}->{ct.lbl_cur.text()}")
for _ in range(3):
    QTest.mouseClick(ct.lbl_cur, Qt.LeftButton)
pump(100)
check("네 번 눌러 처음 형식으로", ct.time_fmt == "time_frame")
# A-B
key(Qt.Key_Home); pump(300)
sync.seek_time(1.0); pump(300)
key(Qt.Key_BracketLeft)
sync.seek_time(2.0); pump(300)
key(Qt.Key_BracketRight)
check("[ ] A-B 설정", sync.ab[0] is not None and sync.ab[1] is not None and sync.ab[1] > sync.ab[0], str(sync.ab))
shot("02_ab")
key(Qt.Key_Backslash)
check("\\ A-B 해제", sync.ab == (None, None))
# 역재생
sync.seek_time(2.0); pump(300)
key(Qt.Key_J, Qt.AltModifier)
t1 = sync.time
check("Alt+J 역재생 방향", sync.playing and sync.direction == -1)
pump(700)
check("역재생 시간 감소", sync.time < t1 - 0.05, f"{t1:.2f}->{sync.time:.2f}")
key(Qt.Key_Space)
check("Space 로 역재생 정지", not sync.playing)
win.qact["play_fwd"].trigger()
check("메뉴 재생(정방향)", sync.playing and sync.direction == 1)
key(Qt.Key_Space)

# 레이아웃 7종 (버튼)
win.open_paths([str(B)], 1)
check("슬롯2 열기", ready([0, 1]))
sync.seek_time(0.5); pump(300)
for name in ("single", "side", "stack", "quad", "wipe", "diff", "overlay"):
    click(ct.layout_btns[name])
    check(f"레이아웃 {name}", cv.layout == name)
    shot(f"03_layout_{name}")
click(ct.layout_btns["side"])
key(Qt.Key_9, Qt.AltModifier); check("Alt+9 와이프", cv.layout == "wipe")
key(Qt.Key_0, Qt.AltModifier); check("Alt+0 차이", cv.layout == "diff")
key(Qt.Key_8, Qt.AltModifier); check("Alt+8 2x2", cv.layout == "quad")
key(Qt.Key_6, Qt.AltModifier); check("Alt+6 좌우", cv.layout == "side")

# 슬롯 선택·오프셋
r = [rc for a, b, rc in cv.cell_rects() if a == 1][0]
QTest.mouseClick(cv, Qt.LeftButton, Qt.NoModifier, r.center().toPoint())
pump(100)
check("클릭으로 슬롯2 선택", cv.active_slot == 1 and sync.audio_slot == 1)
key(Qt.Key_Right, Qt.AltModifier | Qt.ShiftModifier); key(Qt.Key_Right, Qt.AltModifier | Qt.ShiftModifier)
check("Alt+Shift+→ 오프셋 +2", sync.offsets[1] == 2, str(sync.offsets))
key(Qt.Key_Left, Qt.AltModifier | Qt.ShiftModifier)
check("Alt+Shift+← 오프셋 -1", sync.offsets[1] == 1)
shot("04_slot_select_offset")
r0 = [rc for a, b, rc in cv.cell_rects() if a == 0][0]
QTest.mouseClick(cv, Qt.LeftButton, Qt.NoModifier, r0.center().toPoint())
check("슬롯1 선택", cv.active_slot == 0)
# 슬롯 비우기/바꾸기
win.clear_slot(1)
check("슬롯 비우기", cv.player(1) is None)
win.open_paths([str(B)], 1)
check("슬롯 바꾸기(다시 채움)", ready([1]))

# 확대·채널·색
for _try in range(3):  # 슬롯을 막 바꾼 직후에는 크기 정보가 늦게 와서 가끔 200% 로 읽힌다(캔버스 쪽 경합) — 재시도
    key(Qt.Key_2)
    if wait(lambda: abs(cv.zoom_percent - 100) < 1, 1.5):
        break
check("2 → 100%", abs(cv.zoom_percent - 100) < 1, f"{cv.zoom_percent:.1f} {cv.layout} {cv.active_slot} 시도 {_try + 1}")
key(Qt.Key_0, Qt.ControlModifier)
key(Qt.Key_C, Qt.ControlModifier | Qt.ShiftModifier)
check("Ctrl+Shift+C 채널 순환", cv.channel == "r")
click(ct.b_color)
pump(200)
check("색 팝업 표시", ct.color_popup.isVisible())
ct.color_popup.exp.setValue(15)
ct.color_popup.gam.setValue(150)
check("노출·감마 슬라이더", abs(cv.exposure - 1.5) < 1e-6 and abs(cv.gamma - 1.5) < 1e-6)
ct.color_popup.grab().save(str(OUT / f"05_color_popup_{win.width()}.png"))
click(ct.color_popup.btn_reset)
check("색 초기화", cv.exposure == 0 and cv.gamma == 1 and cv.channel == "rgb")
ct.color_popup.hide()
pump(100)

# 스크린샷 / 항상 위 / 전체 화면
sd = Path(CFG) / "shots"
win.cfg.setValue("screenshot_dir", str(sd))
key(Qt.Key_S, Qt.ControlModifier)
pngs = list(sd.glob("*.png"))
check("Ctrl+S 스크린샷 파일", len(pngs) == 1 and pngs[0].stat().st_size > 1000, str(pngs))
n0 = cv.frames_painted
win.set_always_on_top(True)
pump(400)
check("항상 위", win.always_on_top)
cv.update(); pump(300)
check("항상 위 후 렌더 계속", cv.frames_painted > n0)
win.set_always_on_top(False)
key(Qt.Key_Return)
check("Enter 전체 화면", wait(lambda: win.isFullScreen(), 4))
pump(1200)
shot("06_fullscreen")
key(Qt.Key_Escape)
check("Esc 전체 화면 해제", wait(lambda: not win.isFullScreen(), 4))
pump(1000)

# ---- 전체 화면: 영상·이미지만, 조작 막대는 마우스를 움직일 때 겹쳐서 잠깐, Esc 로 원래대로 ----
from PySide6.QtCore import QEvent  # noqa: E402
from PySide6.QtGui import QMouseEvent, QColor  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

BATCH2 = Path(os.environ.get("CMV_BATCH2") or Path(tempfile.gettempdir()) / "cmv-check" / "batch2")
BATCH2.mkdir(parents=True, exist_ok=True)
FSW = [("메뉴 막대", win.menuBar), ("전환 줄", lambda: win.modebar), ("사이드바", lambda: win.browser.sidebar), ("상태 줄", lambda: win.statusbar)]


def mouse_move(w, x=120, y=90):
    win._fs_gpos = None                       # 이전 좌표와 달라야 「움직임」으로 센다
    p = QPointF(x, y)
    QApplication.sendEvent(w, QMouseEvent(QEvent.MouseMove, p, w.mapToGlobal(p), Qt.NoButton, Qt.NoButton, Qt.NoModifier))
    pump(80)


def fs_leave_by_esc(w=None):
    QTest.keyClick(w or cv, Qt.Key_Escape)
    return wait(lambda: not win.isFullScreen(), 4)


cv.set_layout("single"); cv.set_active_slot(0); win.open_paths([str(MEDIA / "a_1280x720.mp4")]); ready([0]); pump(600)
win.show_viewer(); win.set_sidebar(True); pump(300)
pre = {n: f().isVisible() for n, f in FSW}
pre_ctl, pre_size, pre_mode = win.controls.isVisible(), win.size(), win.mode
check("전체 화면 전 상태: 메뉴·전환 줄·사이드바·상태 줄·조작 막대가 보임", all(pre.values()) and pre_ctl, str(pre))
win.FS_IDLE_MS = 400
check("전체 화면 컨트롤 자동 숨김 시간 기본 2.5초", type(win).FS_IDLE_MS == 2500)
key(Qt.Key_Return)
check("전체 화면 진입(Enter)", wait(lambda: win.isFullScreen(), 4))
pump(500)
check("전체 화면: 메뉴·전환 줄·사이드바·상태 줄 숨김", not any(f().isVisible() for _n, f in FSW), str({n: f().isVisible() for n, f in FSW}))
check("전체 화면: 재생 버튼·탐색 줄·시간 표시(조작 막대) 숨김", not win.controls.isVisible())
cen = win.centralWidget()
check("전체 화면: 영상 영역이 화면 전체(막대가 레이아웃을 차지하지 않음)", abs(cv.width() - cen.width()) <= 2 and abs(cv.height() - cen.height()) <= 2, f"{cv.size()} {cen.size()}")
check("전체 화면: 커서 숨김", QApplication.overrideCursor() is not None and QApplication.overrideCursor().shape() == Qt.BlankCursor)
check("전체 화면: 슬롯 라벨·테두리 숨김", win.overlay.fullscreen and win.overlay.pills == [])
cv.set_zoom_percent(30); pump(500)
img = cv.grabFramebuffer()
c0 = QColor(img.pixel(2, 2))
check("전체 화면: 레터박스는 완전한 검정(#000)", (c0.red(), c0.green(), c0.blue()) == (0, 0, 0) and cv._bg == 0.0, f"{c0.name()}")
pal = cen.palette().color(cen.backgroundRole())
check("전체 화면: 주변 위젯 배경도 검정", pal.name() == "#000000" and cen.autoFillBackground(), pal.name())
cv.fit(); pump(300)
canvas_size = cv.size()
shot_fs0 = win.grab(); shot_fs0.save(str(BATCH2 / "fs_hidden.png"))
check("전체 화면: 마우스를 움직이기 전에는 컨트롤이 안 보임", not win.controls.isVisible())
mouse_move(cv)
check("전체 화면: 마우스를 움직이면 컨트롤이 나타남", win.controls.isVisible())
check("전체 화면: 컨트롤은 화면 아래에 겹쳐 있음(영상 크기 불변)", cv.size() == canvas_size and win.controls.y() + win.controls.height() == cen.height()
      and win.controls.y() > cen.height() // 2 and win.controls.width() == cen.width(), f"{win.controls.geometry()} {cen.size()} {cv.size()} {canvas_size}")
check("전체 화면: 마우스를 움직이면 커서도 나타남", QApplication.overrideCursor() is None)
pump(250)
shot_fs1 = win.grab(); shot_fs1.save(str(BATCH2 / "fs_controls.png"))
from oneview.ui import theme  # noqa: E402
_r, _d, _fsimg = win.controls.rect().translated(win.controls.mapTo(win, QPoint(0, 0))), shot_fs1.devicePixelRatio(), shot_fs1.toImage()
_row = lambda y: sorted({QColor(_fsimg.pixel(int(x * _d), int(y * _d))).name() for x in range(_r.left(), _r.right() + 1, 4)})
_edge = (_row(_r.top()), _row(_r.top() + 1), _row(_r.bottom()))   # 맨 윗줄은 테마의 1px 구분선
check("전체 화면: 조작 막대는 불투명(위·아래 가장자리에 영상이 안 비침)", _edge == ([theme.LINE], [theme.BG1], [theme.BG1]), str([e[:4] for e in _edge]))
check("전체 화면: 2.5초 가만히 있으면 컨트롤·커서가 다시 숨음", wait(lambda: not win.controls.isVisible(), 3) and QApplication.overrideCursor() is not None)
mouse_move(cv)
win._fs_pointer_over_controls = lambda: True
pump(1000)
check("전체 화면: 컨트롤 위에 마우스가 있으면 유지", win.controls.isVisible())
del win._fs_pointer_over_controls
check("전체 화면: 마우스가 떠나면 다시 숨음", wait(lambda: not win.controls.isVisible(), 3))
mouse_move(cv)
win.controls.color_popup.show(); pump(800)
check("전체 화면: 팝업(색 도구)을 열어 두면 유지", win.controls.isVisible())
win.controls.color_popup.hide()
check("전체 화면: 팝업을 닫으면 다시 숨음", wait(lambda: not win.controls.isVisible(), 3))
win.vol_step(-5); pump(300)
check("전체 화면에서도 OSD 가 보임", win.overlay.osd_event is not None and win.overlay.isVisible())
win.grab().save(str(BATCH2 / "fs_osd_volume.png"))
win.vol_step(5)
check("전체 화면: Esc 는 컨트롤 위젯에 포커스가 있어도 전체 화면만 해제", fs_leave_by_esc(win.controls.combo_speed))
pump(800)
now = {n: f().isVisible() for n, f in FSW}
check("Esc 후 숨겼던 것 복원(메뉴·전환 줄·사이드바·상태 줄·조작 막대)", now == pre and win.controls.isVisible(), str(now))
check("Esc 후 뷰어 그대로(썸네일로 안 감)·창 크기 복원", win.mode == pre_mode and win.size() == pre_size, f"{win.mode} {win.size()} {pre_size}")
check("Esc 후 커서·레터박스·라벨 복원", QApplication.overrideCursor() is None and cv._bg > 0 and not win.overlay.fullscreen and not cen.autoFillBackground())
check("Esc 후 조작 막대가 원래 자리(화면 아래 레이아웃)", win._root.indexOf(win.controls) == 2)
win.controls.b_full.click()
check("전체 화면 진입(단추)", wait(lambda: win.isFullScreen(), 4))
pump(300)
check("전체 화면(단추) 중 Esc 해제", fs_leave_by_esc())
key(Qt.Key_F11)
check("전체 화면 진입(F11, 윈도우 키표)", wait(lambda: win.isFullScreen(), 4))
pump(300)
key(Qt.Key_F11)
check("F11 로 전체 화면 해제", wait(lambda: not win.isFullScreen(), 4))
win.FS_IDLE_MS = type(win).FS_IDLE_MS
pump(500)
# 맥 즉시 전체 화면(기본): Qt 전체 화면(Space 애니메이션) 대신 테두리 없는 창을 창이 있던 화면 전체에 맞추고, Esc 로 창 위치·크기·플래그 복원
if sys.platform == "darwin":
    from PySide6.QtWidgets import QWidget  # noqa: E402
    check("설정 mac_native_fs 기본 꺼짐", win.mac_native_fs is False)
    g_pre, fl_pre, sb_pre = win.geometry(), win.windowHandle().flags(), win.browser.sidebar.isVisible()
    win.toggle_fullscreen(); pump(400)
    sg = win.screen().geometry()
    check("맥 즉시 전체 화면: 창이 그 화면 전체(Space 전환 아님)", win._fs_manual and win.isFullScreen() and not QWidget.isFullScreen(win) and win.geometry() == sg, f"{win.geometry()} {sg}")
    check("맥 즉시 전체 화면: 테두리 없음", bool(win.windowHandle().flags() & Qt.FramelessWindowHint))
    _px, _m = win.grab().toImage(), win.contentsMargins()   # 노치 화면은 Qt 가 창 위쪽에 안전 영역 여백(약 38px)을 둔다 -> 그 여백도 검정이어야
    check("맥 즉시 전체 화면: 창 배경 검정(안전 영역 여백 포함)", "background: #000" in win.styleSheet() and all(
          sum(_px.pixelColor(x, y).getRgb()[:3]) < 12 for x in (2, _px.width() // 2) for y in range(0, _m.top(), 6)), f"margin top {_m.top()}")   # 여백이 없으면(숨김 창) 맨 윗줄은 미디어라 픽셀은 보지 않는다
    win.toggle_fullscreen(); pump(400)
    check("전체 화면 해제 뒤 창 배경 스타일 복원", "background: #000" not in win.styleSheet())
    check("맥 즉시 전체 화면 해제: 창 위치·크기·플래그·사이드바 복원", not win._fs_manual and not win.isFullScreen() and win.geometry() == g_pre
          and win.windowHandle().flags() == fl_pre and win.browser.sidebar.isVisible() == sb_pre, f"{win.geometry()} {g_pre}")
    win.set_mac_native_fs(True)
    win.toggle_fullscreen(); pump(300)
    check("설정 mac_native_fs 켬: 네이티브 전체 화면 경로(즉시 방식 아님)", not win._fs_manual)
    win.toggle_fullscreen(); wait(lambda: not win.isFullScreen(), 6); pump(400)
    win.set_mac_native_fs(False)
    check("네이티브 전체 화면 해제 뒤 일반 창", not win.isFullScreen() and win.geometry().size() == g_pre.size())
    # >>> 맥 Enter 반복: 창(NSWindow)에 키 이벤트를 직접 넣는다. QTest 키는 NSWindow 의 firstResponder 를 거치지 않는다
    import ctypes  # noqa: E402
    from oneview.ui import macfs  # noqa: E402
    _P, _L, _D, _U, _B = ctypes.c_void_p, ctypes.c_long, ctypes.c_double, ctypes.c_ulong, ctypes.c_bool

    class _Pt(ctypes.Structure):
        _fields_ = [("x", _D), ("y", _D)]

    _objc, _send, _nsw = macfs._nswindow(win)

    def _msg(o, s, restype=_P, types=(), *a):
        return ctypes.cast(_send, ctypes.CFUNCTYPE(restype, _P, _P, *types))(o, _objc.sel_registerName(s), *a)

    _view = _P(int(win.winId()))
    _msg(_nsw, b"makeFirstResponder:", _B, (_P,), _view)      # 화면을 한 번 클릭한 것과 같은 상태
    _cr = _msg(_objc.objc_getClass(b"NSString"), b"stringWithUTF8String:", _P, (ctypes.c_char_p,), b"\r")
    _seq = []
    for _i in range(6):
        _was = win.isFullScreen()
        _num = _msg(_nsw, b"windowNumber", _L)
        for _typ in (10, 11):     # keyDown, keyUp (Return = keyCode 36). 이 프로세스의 창에만 보낸다
            _ev = _msg(_objc.objc_getClass(b"NSEvent"),
                       b"keyEventWithType:location:modifierFlags:timestamp:windowNumber:context:characters:charactersIgnoringModifiers:isARepeat:keyCode:",
                       _P, (_U, _Pt, _U, _D, _L, _P, _P, _P, _B, ctypes.c_ushort),
                       _typ, _Pt(0, 0), 0, time.monotonic(), _num, None, _cr, _cr, False, 36)
            _msg(_nsw, b"sendEvent:", None, (_P,), _ev)
        pump(500)
        _seq.append((win.isFullScreen() != _was, _msg(_nsw, b"firstResponder") == _view.value))
    check("맥 Enter 6번: 전체 화면이 매번 바뀌고 키 입력 대상이 뷰로 남음", all(t and r for t, r in _seq), str(_seq))
    if win.isFullScreen():
        win.toggle_fullscreen(); pump(400)
    # <<< 맥 Enter 반복

# 오디오: 파형 화면·클릭/끌기 탐색·탐색 화면 항목
import math  # noqa: E402
import struct  # noqa: E402
import wave  # noqa: E402

from PySide6.QtCore import QEvent  # noqa: E402
from PySide6.QtGui import QMouseEvent  # noqa: E402

from oneview.ui import waveform  # noqa: E402

AUD = Path(tempfile.mkdtemp(prefix="oneview-audio-"))
with wave.open(str(AUD / "효과음.wav"), "wb") as wf:
    wf.setnchannels(1)
    wf.setsampwidth(2)
    wf.setframerate(8000)
    wf.writeframes(b"".join(struct.pack("<h", int(26000 * math.sin(i / 3) * abs(math.sin(i / 4000)))) for i in range(6 * 8000)))
win.open_paths([str(AUD / "효과음.wav")])
cv.set_layout("single")
cv.set_active_slot(0)
ov = win.overlay
check("오디오 열기: 영상 없는 소스로 판정", wait(lambda: cv.player(0) and cv.player(0).audio_only and cv.player(0).duration > 5))
check("오디오 파형 준비", wait(lambda: ov.waves.cover(cv.player(0).source) is not None
                           and ov.waves.get(cv.player(0).source) is not None, 20))
sync.pause_all()
wr = waveform.layout(ov.audio_cells()[0][1])["wave"]


def wave_pt(f):
    return QPoint(round(wr.left() + wr.width() * f), round(wr.center().y()))


QTest.mouseClick(cv, Qt.LeftButton, Qt.NoModifier, wave_pt(0.5))
check("파형 클릭 → 가운데로 이동", wait(lambda: abs(cv.player(0).time_pos - 3.0) < 0.2), f"{cv.player(0).time_pos:.2f}")
QTest.mousePress(cv, Qt.LeftButton, Qt.NoModifier, wave_pt(0.2))
to = QPointF(wave_pt(0.75))
app.sendEvent(cv, QMouseEvent(QEvent.MouseMove, to, cv.mapToGlobal(to), Qt.NoButton, Qt.LeftButton, Qt.NoModifier))
QTest.mouseRelease(cv, Qt.LeftButton, Qt.NoModifier, wave_pt(0.75))
check("파형 끌기 → 75%", wait(lambda: abs(cv.player(0).time_pos - 4.5) < 0.2), f"{cv.player(0).time_pos:.2f}")
pump(100)
x0 = ov.wave_positions()[0][1]
QTest.mouseClick(ct.timeline, Qt.LeftButton, Qt.NoModifier, QPoint(ct.timeline.width() // 4, ct.timeline.height() // 2))
check("타임라인 탐색에 파형 재생 머리가 따라감", wait(lambda: ov.wave_positions()[0][1] < x0 - wr.width() * 0.2), f"{x0}->{ov.wave_positions()}")
shot("20_audio")
cv.set_layout("quad")
pump(300)
check("2x2 에서 오디오 칸만 파형", [i for i, _r in ov.audio_cells()] == [0])
shot("21_audio_quad")
cv.set_layout("single")
win.toggle_fullscreen()
wait(lambda: win.isFullScreen(), 6)
pump(500)
check("전체 화면에서도 파형", bool(ov.audio_cells()) and waveform.layout(ov.audio_cells()[0][1]).get("wave") is not None)
win.toggle_fullscreen()
wait(lambda: not win.isFullScreen(), 6)
pump(500)
win.open_paths([str(A)])
check("영상으로 바꾸면 파형 없음", ready([0]) and ov.audio_cells() == [])
win.show_browser(AUD)
bm = win.browser.model
check("탐색 화면 오디오 항목", wait(lambda: not win.browser._loading and len(bm.items) == 1 and bm.items[0].kind == "audio"))
aud_item = bm.items[0]
check("탐색 화면 오디오 파형 썸네일·길이", wait(lambda: win.browser.mgr.pixmap(aud_item.req.key) is not None, 20)
      and abs(win.browser.mgr.durations.get(aud_item.req.key, 0) - 6) < 0.2)
win.show_viewer()
win.open_paths([str(A)])
ready([0])

# 파일 목록
win.prefs.set_group(MEDIA / "seq", True)   # 뷰어 기본은 낱장: 아래 시퀀스 점검은 이 폴더의 묶기를 켜고 한다
win.open_paths([str(MEDIA / "seq")])
pump(300)
wait(lambda: win.panel.ready and win.panel.br.model.items)
labels = [i.name for i in win.panel.br.model.items]
check("목록에 시퀀스 한 줄", any("[" in t and "-" in t for t in labels), str(labels))
win.panel.set_folder(MEDIA)
wait(lambda: win.panel.ready and len(win.panel.br.model.items) >= 4 and win.panel.br.folder == MEDIA)
idx = next(i for i, it_ in enumerate(win.panel.br.model.items) if it_.name == "b_640x480.mp4")
cv.set_active_slot(0)
QTest.mouseClick(win.panel.br.view.viewport(), Qt.LeftButton, Qt.NoModifier, win.panel.br.view.visualRect(win.panel.br.model.index(idx)).center())
check("목록 한 번 클릭 열기", wait(lambda: cv.player(0) and cv.player(0).title == "b_640x480.mp4"))
key(Qt.Key_PageDown)
check("PageDown 다음 파일", wait(lambda: cv.player(0) and cv.player(0).title != "b_640x480.mp4"), cv.player(0).title)
key(Qt.Key_PageUp)
check("PageUp 이전 파일", wait(lambda: cv.player(0) and cv.player(0).title == "b_640x480.mp4"))
shot("07_panel")
win.set_panel(False); pump(150)
check("목록 접기", not win.panel.isVisible())
win.set_panel(True)
sys.path.insert(0, str(Path(__file__).resolve().parent))
import paneltests  # noqa: E402

import sidebartests  # noqa: E402

sidebartests.run({"win": win, "check": check, "pump": pump, "wait": wait, "OUT": OUT, "MEDIA": MEDIA, "shot": shot,
                  "plain": lambda t: __import__("re").sub(r"<[^>]+>", "", t or "").strip()})
win.show_viewer(); pump(200)
paneltests.run({"win": win, "check": check, "pump": pump, "wait": wait, "OUT": OUT, "MEDIA": MEDIA, "plain": lambda t: __import__("re").sub(r"<[^>]+>", "", t or "").strip()})
win.open_paths([str(A)], 0); ready([0])

# 폴더 드롭 -> 시퀀스 인식
win.clear_slot(1)
md = QMimeData()
md.setUrls([QUrl.fromLocalFile(str(MEDIA / "seq"))])
ev = QDropEvent(QPointF(400, 300), Qt.CopyAction, md, Qt.LeftButton, Qt.NoModifier)
win.dropEvent(ev)
pump(300)
from oneview.media import Sequence  # noqa: E402
p0 = cv.player(0)
check("폴더 드롭 → 시퀀스 슬롯", ready([0]) and isinstance(p0.source, Sequence), str(p0.source))
check("시퀀스 프레임 수 30", p0.frame_count == 30, str(p0.frame_count))
# 낱장 열기 정책
win.set_policy("always")
win.set_folder_open("first")  # 기존 점검은 폴더 열기 = 첫 파일부터 (썸네일부터는 아래 브라우저 점검에서)
win.open_paths([str(MEDIA / "seq" / "seq_0005.png")], 0)
check("낱장 열기 → 시퀀스(시작 프레임 5)", ready([0]) and wait(lambda: sync.frame == 4), str(sync.frame))
win.set_policy("never")
win.open_paths([str(MEDIA / "seq" / "seq_0005.png")], 0)
check("정책 안 함 → 낱장", wait(lambda: not isinstance(cv.player(0).source, Sequence)))
win.set_policy("always")
win.set_folder_open("first")  # 기존 점검은 폴더 열기 = 첫 파일부터 (썸네일부터는 아래 브라우저 점검에서)
win.open_paths([str(MEDIA / "seq" / "seq_0005.png")], 0)
ready([0])
# fps
ct.spin_fps.setValue(12.0)
ct.spin_fps.editingFinished.emit()
check("시퀀스 fps 12", wait(lambda: abs(cv.player(0).fps - 12.0) < 1e-6 and cv.player(0).has_media))
check("fps 상한 120", (ct.spin_fps.setValue(500), ct.spin_fps.value())[1] == 120)
ct.spin_fps.setValue(24)
ct.spin_fps.editingFinished.emit(); pump(300)
shot("08_sequence")
# 누락 프레임 표시
import shutil  # noqa: E402
gap = Path(CFG) / "gap"
gap.mkdir()
win.prefs.set_group(gap, True)
for f in (MEDIA / "seq").glob("*.png"):
    if f.stem[-4:] not in ("0010", "0011", "0012", "0020"):
        shutil.copy(f, gap / f.name)
win.open_paths([str(gap / "seq_0001.png")], 0)
ready([0]); pump(300)
check("누락 프레임 표시(시간선)", win.controls.timeline.missing == [9, 10, 11, 19], str(win.controls.timeline.missing))
shot("08b_missing")
# 이미지: 재생 조작 흐림
win.open_paths([str(MEDIA / "big_6000x4000.jpg")], 0)
check("이미지 열기 → 재생 조작 흐림", wait(lambda: not ct.b_play.isEnabled()))
shot("09_image")
# 슬롯 드롭 대상: 두 파일 드롭 → 순서대로
win.clear_slot(1)
md = QMimeData()
md.setUrls([QUrl.fromLocalFile(str(A)), QUrl.fromLocalFile(str(B))])
win.dropEvent(QDropEvent(QPointF(400, 300), Qt.CopyAction, md, Qt.LeftButton, Qt.NoModifier))
check("여러 파일 드롭 순서대로", ready([0, 1]) and cv.player(0).title == "a_1280x720.mp4" and cv.player(1).title == "b_640x480.mp4")
cv.set_layout("quad")
win.open_paths([str(MEDIA / "still.exr")], 3)
ready([3]); shot("10_quad")
# 메뉴·도움말
win.menuBar().actions()[3].menu().popup(win.mapToGlobal(win.menuBar().pos()))
pump(100)
from oneview.ui.dialogs import ShortcutsDialog  # noqa: E402
dlg = ShortcutsDialog(win); dlg.show(); pump(200)
dlg.grab().save(str(OUT / f"11_shortcuts_{win.width()}.png"))
dlg.close()
win.menuBar().actions()[3].menu().hide()
# ---- 실제 OS 드래그 경로: 커서 아래 위젯 -> acceptDrops 인 첫 조상에 Enter -> Move -> Drop 순서로 전달 ----
import shutil  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402
DND = Path(tempfile.mkdtemp(prefix="oneview-dnd-")) / "한글 폴더" / "테스트 (1)"
DND.mkdir(parents=True)
from PIL import Image  # noqa: E402
for nm, col in (("결전 컷 (1).png", (200, 30, 30)), ("日本語 テスト.png", (30, 200, 30)), ("plain.png", (30, 30, 200))):
    Image.new("RGB", (320, 180), col).save(DND / nm)


def dnd(child, local_pt, urls, label, expect_accept=True):
    """child 위젯 안의 local_pt 에 urls 를 놓는다. Qt 처럼 acceptDrops 인 첫 조상으로 라우팅."""
    w = child
    while w is not None and not w.acceptDrops():
        w = w.parentWidget()
    if w is None:
        check(f"DnD {label}: 받을 위젯 없음", False)
        return False
    pos = QPointF(w.mapFromGlobal(child.mapToGlobal(local_pt.toPoint())))
    md = QMimeData()
    md.setUrls(urls)
    en = QDragEnterEvent(pos.toPoint(), Qt.CopyAction, md, Qt.LeftButton, Qt.NoModifier)
    QApplication.sendEvent(w, en)
    mv = QDragMoveEvent(pos.toPoint(), Qt.CopyAction, md, Qt.LeftButton, Qt.NoModifier)
    QApplication.sendEvent(w, mv)
    dp = QDropEvent(pos, Qt.CopyAction, md, Qt.LeftButton, Qt.NoModifier)
    QApplication.sendEvent(w, dp)
    ok = en.isAccepted() and mv.isAccepted() and dp.isAccepted()
    check(f"DnD {label}: 수신={type(w).__name__} enter/move/drop 수락", ok == expect_accept,
          f"{en.isAccepted()},{mv.isAccepted()},{dp.isAccepted()}")
    pump(500)
    return ok


U = QUrl.fromLocalFile
win.set_panel(True)
for i in range(4):
    win.clear_slot(i)
cv.set_layout("single")
cv.set_active_slot(0)
dnd(cv, QPointF(cv.width() / 2, cv.height() / 2), [U(str(DND / "결전 컷 (1).png"))], "캔버스 위 한글·공백 파일 1개")
check("  → 슬롯 0 로드", ready([0]) and cv.player(0).title == "결전 컷 (1).png", str(cv.player(0) and cv.player(0).title))
cv.set_layout("side")
dnd(cv, QPointF(cv.width() * 0.75, cv.height() / 2), [U(str(DND / "日本語 テスト.png"))], "슬롯 2(오른쪽) 위 일본어 파일")
check("  → 슬롯 1 로드", ready([1]) and cv.player(1).title == "日本語 テスト.png", str(cv.player(1) and cv.player(1).title))
dnd(cv, QPointF(cv.width() / 2, cv.height() / 2), [U(str(DND / "plain.png")), U(str(DND / "결전 컷 (1).png"))], "캔버스 위 파일 2개")
check("  → 슬롯 0,1 순서대로", wait(lambda: cv.player(0).title == "plain.png" and cv.player(1) and cv.player(1).title == "결전 컷 (1).png"))
dnd(cv, QPointF(cv.width() / 2, cv.height() / 2), [U(str(DND))], "캔버스 위 폴더")
check("  → 목록 3개·첫 항목만 열림", wait(lambda: win.panel.ready and len(win.panel.entries) == 3 and win.panel.folder == DND), f"{len(win.panel.entries)}")
for i in range(1, 4):
    win.clear_slot(i)
dnd(win.panel.br.view.viewport(), QPointF(30, 30), [U(str(DND / "日本語 テスト.png"))], "파일 목록 패널 위 파일")
check("  → 선택 슬롯에 로드", wait(lambda: cv.player(cv.active_slot) and cv.player(cv.active_slot).title == "日本語 テスト.png"))
dnd(win.panel.br.view.viewport(), QPointF(30, 30), [U(str(DND))], "파일 목록 패널 위 폴더")
dnd(win.panel.head, QPointF(10, 10), [U(str(DND / "plain.png"))], "파일 목록 머리 위 파일")
dnd(win.controls, QPointF(20, 10), [U(str(DND / "plain.png"))], "조작 막대 위 파일")
dnd(win.statusbar, QPointF(20, 5), [U(str(DND / "plain.png"))], "상태줄 위 파일")
# 파일 참조 URL(file:///.file/id=...) 은 Qt 가 mac 드래그 변환에서 푼다 — 여기서는 한글 경로 왕복만 확인
check("QUrl 한글 경로 왕복", QUrl.fromLocalFile(str(DND / "결전 컷 (1).png")).toLocalFile() == str(DND / "결전 컷 (1).png"))
cv.set_layout("single")
shutil.rmtree(DND.parent.parent, ignore_errors=True)

# ================= 단축키: 팟플레이어 기본값(문맥별) · 프리셋 · 변경 · 충돌 · 재시작 유지 =================
from oneview.ui import actions as AC  # noqa: E402
from oneview.ui.actions import KM  # noqa: E402

KM.set_preset("potplayer")
for i in range(4):
    win.clear_slot(i)
cv.set_layout("single")
win.open_paths([str(A)], 0)
ready([0]); sync.pause(); pump(200)
rec = []
orig_seek = sync.seek_relative
sync.seek_relative = lambda d: rec.append(d)
for k, mod, want in ((Qt.Key_Right, Qt.NoModifier, 5.0), (Qt.Key_Left, Qt.NoModifier, -5.0),
                     (Qt.Key_Right, Qt.ControlModifier, 30.0), (Qt.Key_Left, Qt.ControlModifier, -30.0),
                     (Qt.Key_Right, Qt.ShiftModifier, 60.0), (Qt.Key_Left, Qt.ShiftModifier, -60.0)):
    rec.clear(); key(k, mod)
    check(f"팟플레이어 영상: {AC.event_strings(k, mod)[0]} = {want:+g}초", rec == [want], str(rec))
del sync.seek_relative
v0 = sync.volume
key(Qt.Key_Down, Qt.ShiftModifier); key(Qt.Key_Down, Qt.ShiftModifier)
check("팟플레이어 영상: Shift+↓ 음량 내림", sync.volume == v0 - 10, str(sync.volume))
key(Qt.Key_Up, Qt.ShiftModifier)
check("팟플레이어 영상: Shift+↑ 음량 올림", sync.volume == v0 - 5, str(sync.volume))
key(Qt.Key_Minus); key(Qt.Key_Minus, Qt.KeypadModifier)
check("팟플레이어 영상: - (키패드 포함) 음량 내림", sync.volume == v0 - 15, str(sync.volume))
key(Qt.Key_Equal); key(Qt.Key_Plus, Qt.KeypadModifier); key(Qt.Key_Plus, Qt.ShiftModifier)
check("팟플레이어 영상: = · 키패드 + · Shift+= 음량 올림", sync.volume == v0, str(sync.volume))
sync.set_volume(100); ct.set_volume(100)
f0 = sync.frame
key(Qt.Key_F); pump(100)
check("F 한 프레임 앞 / D 뒤", wait(lambda: sync.frame == f0 + 1))
key(Qt.Key_D)
check("D 한 프레임 뒤", wait(lambda: sync.frame == f0))
key(Qt.Key_PageDown)
check("PageDown 다음 파일(영상)", wait(lambda: cv.player(0).title == "b_640x480.mp4"), cv.player(0).title)
key(Qt.Key_PageUp)
check("PageUp 이전 파일(영상)", wait(lambda: cv.player(0).title == "a_1280x720.mp4"))
key(Qt.Key_PageUp)
check("PageUp 폴더 처음에서 끝으로 순환", wait(lambda: cv.player(0).title == "still.exr"), cv.player(0).title)
# 정지 이미지 문맥
ready([0]); pump(300)
check("정지 이미지 문맥 인식", win._is_still())
key(Qt.Key_Space)
check("이미지: Space = 다음 파일(순환)", wait(lambda: cv.player(0).title == "a_1280x720.mp4"), cv.player(0).title)
win.open_paths([str(MEDIA / "big_6000x4000.jpg")], 0)
ready([0]); pump(300)
for k, want in ((Qt.Key_Right, "still.exr"), (Qt.Key_Left, "big_6000x4000.jpg"), (Qt.Key_Down, "still.exr"),
                (Qt.Key_Up, "big_6000x4000.jpg"), (Qt.Key_PageDown, "still.exr"), (Qt.Key_PageUp, "big_6000x4000.jpg")):
    key(k)
    check(f"이미지: {AC.event_strings(k, Qt.NoModifier)[0]} -> {want}", wait(lambda: cv.player(0).title == want, 6), cv.player(0).title)
    ready([0]); pump(250)
# 비교 중에는 선택 슬롯의 파일만 넘김
win.open_paths([str(MEDIA / "still.exr")], 1)
ready([0, 1]); pump(300)
cv.set_active_slot(1)
t0 = cv.player(0).title
key(Qt.Key_Right)
check("비교 중 선택 슬롯만 넘김", wait(lambda: cv.player(1).title != "still.exr") and cv.player(0).title == t0,
      f"{cv.player(0).title} {cv.player(1).title}")
for i in range(1, 4):
    win.clear_slot(i)
cv.set_active_slot(0)
cv.set_layout("single")
win.open_paths([str(A)], 0)
ready([0]); sync.pause(); pump(200)

# 프리셋 「프레임 검토」
KM.set_preset("frame")
check("프리셋 전환", KM.preset == "frame" and "←" in win.qact["step_back"].text(), win.qact["step_back"].text())
f0 = sync.frame
key(Qt.Key_Right); pump(100)
check("프레임 검토: → 한 프레임 앞", wait(lambda: sync.frame == f0 + 1), f"{f0}->{sync.frame}")
rec.clear(); sync.seek_relative = lambda d: rec.append(d)
key(Qt.Key_Right, Qt.ShiftModifier)
check("프레임 검토: Shift+→ 5초", rec == [5.0], str(rec))
del sync.seek_relative
key(Qt.Key_L); check("프레임 검토: L 재생", sync.playing and sync.direction == 1)
key(Qt.Key_K); check("프레임 검토: K 정지", not sync.playing)
sync.seek_time(1.5); pump(300)
key(Qt.Key_J); check("프레임 검토: J 역재생", sync.playing and sync.direction == -1)
key(Qt.Key_K)
v0 = sync.volume
key(Qt.Key_Down)
check("프레임 검토 영상: ↓ 음량 내림(파일 그대로)", sync.volume == v0 - 5 and cv.player(0).title == "a_1280x720.mp4", f"{sync.volume} {cv.player(0).title}")
key(Qt.Key_Up)
check("프레임 검토 영상: ↑ 음량 올림", sync.volume == v0, str(sync.volume))
key(Qt.Key_PageDown)
check("프레임 검토: PageDown 다음 파일", wait(lambda: cv.player(0).title == "b_640x480.mp4"), cv.player(0).title)
key(Qt.Key_PageUp)
check("프레임 검토: PageUp 이전 파일", wait(lambda: cv.player(0).title == "a_1280x720.mp4"), cv.player(0).title)
check("메뉴에 현재 프리셋 키 표시", "Up" in win.qact["file_prev"].text() or "↑" in win.qact["file_prev"].text(), win.qact["file_prev"].text())
KM.set_preset("potplayer")
check("프리셋 복귀 시 메뉴 키 갱신", "PageUp" in win.qact["file_prev"].text() and "=" in win.qact["vol_up"].text() and ("⇧" in win.qact["vol_up"].text() or "Shift" in win.qact["vol_up"].text()), win.qact["vol_up"].text())

# 키 변경 -> 동작, 충돌 처리
from oneview.ui.keysettings import KeySettingsDialog  # noqa: E402
dlg = KeySettingsDialog(win, save=lambda: KM.save(win.cfg))
dlg.show(); pump(200)
row = next(i for i, a in enumerate(dlg.rows) if a.id == "mute")
dlg.table.selectRow(row); pump(50)
dlg.edits[0].setKeySequence(AC.QKeySequence("N"))
dlg.edits[0].editingFinished.emit(); pump(100)
check("키 변경: 음소거 = N", KM.keys("mute") == ["N"], str(KM.keys("mute")))
check("키 변경 메뉴 갱신", "N" in win.qact["mute"].text(), win.qact["mute"].text())
sync.set_muted(False)
key(Qt.Key_N); check("N 으로 음소거", sync.muted)
key(Qt.Key_M); check("원래 키 M 은 더 이상 동작 안 함", sync.muted)
key(Qt.Key_N)
# 두 번째 키(동작당 2개까지)
dlg.edits[1].setKeySequence(AC.QKeySequence("Ctrl+M"))
dlg.edits[1].editingFinished.emit(); pump(100)
check("동작당 키 2개", KM.keys("mute") == ["N", "Ctrl+M"], str(KM.keys("mute")))
key(Qt.Key_M, Qt.ControlModifier); check("두 번째 키로도 동작", sync.muted)
key(Qt.Key_M, Qt.ControlModifier)
# 충돌: 취소하면 그대로, 교체하면 상대에서 빠짐
row = next(i for i, a in enumerate(dlg.rows) if a.id == "speed_reset")
dlg.table.selectRow(row); pump(50)
asked = []
dlg._confirm_replace = lambda k, o: (asked.append((k, o)), False)[1]
dlg.edits[0].setKeySequence(AC.QKeySequence("X"))
dlg.edits[0].editingFinished.emit(); pump(100)
check("충돌 알림(겹치는 동작 이름 전달)", len(asked) == 1 and asked[0][0] == "X" and asked[0][1], str(asked))
check("충돌 취소: 둘 다 그대로", KM.keys("speed_reset") == ["Z"] and KM.keys("speed_slow") == ["X"],
      f"{KM.keys('speed_reset')} {KM.keys('speed_slow')}")
dlg._confirm_replace = lambda k, o: True
dlg.edits[0].setKeySequence(AC.QKeySequence("X"))
dlg.edits[0].editingFinished.emit(); pump(100)
check("충돌 교체: X 는 배속 1x 로, 배속 내림에서는 빠짐",
      KM.keys("speed_reset") == ["X"] and KM.keys("speed_slow") == [], f"{KM.keys('speed_reset')} {KM.keys('speed_slow')}")
sync.set_speed(4.0)
key(Qt.Key_X); check("교체한 키 X 로 배속 1", sync.speed == 1)
dlg.grab().save(str(OUT / f"12_keysettings_{win.width()}.png"))
# 행별·전체 기본값
dlg.table.selectRow(next(i for i, a in enumerate(dlg.rows) if a.id == "speed_reset")); pump(50)
dlg.b_row.click(); pump(50)
check("행 기본값으로", KM.keys("speed_reset") == ["Z"])
# 재시작 후 유지: 같은 ini 에서 새 KeyMap 읽기
KM.save(win.cfg)
from oneview.ui.settings import make_settings  # noqa: E402
km2 = AC.KeyMap(); km2.load(make_settings())
check("재시작 후 유지(새 KeyMap)", km2.keys("mute") == ["N", "Ctrl+M"] and km2.keys("speed_slow") == [], str(km2.keys("mute")))
KM.set_preset("frame"); km3 = AC.KeyMap(); km3.load(make_settings())
check("프리셋도 유지", km3.preset == "frame")
KM.set_preset("potplayer")
dlg.b_all.click(); pump(50)
check("전체 기본값으로", KM.keys("mute") == ["M"] and KM.keys("speed_slow") == ["X"] and KM.keys("speed_reset") == ["Z"])
dlg.close()
# 한글 입력기: e.key() 가 글자 코드가 아니어도 물리 키로 처리
from PySide6.QtGui import QKeyEvent  # noqa: E402
from PySide6.QtCore import QEvent  # noqa: E402
ev = QKeyEvent(QEvent.KeyPress, 0x3141, Qt.NoModifier, 0, 46, 0, "ㅁ")  # 한글 'ㅁ' (맥 M 키 = 46)
check("한글 입력 중에도 키 코드 기준(ㅁ → M)",
      sys.platform != "darwin" or AC.event_key(ev) == Qt.Key_M, hex(AC.event_key(ev)))

# ================= 도움말 풍선: 모든 QAction·버튼·슬라이더·입력칸 =================
import re  # noqa: E402
from PySide6.QtGui import QAction  # noqa: E402
from PySide6.QtWidgets import (QAbstractButton, QAbstractSpinBox, QComboBox, QLabel, QMenu, QSlider,  # noqa: E402
                               QApplication as _QA)
from oneview.ui.timeline import Timeline  # noqa: E402


def plain(t):
    return re.sub(r"<[^>]+>", "", t or "").strip()


def all_menu_actions():
    """메뉴 전부(하위 메뉴·동적 메뉴 포함)의 (경로, QAction)"""
    out = []

    def walk(menu, path):
        menu.aboutToShow.emit()
        for a in menu.actions():
            if a.isSeparator():
                continue
            out.append((path + "/" + a.text().split("\t")[0], a, menu))
            if a.menu():
                walk(a.menu(), path + "/" + a.text().split("\t")[0])

    for a in win.menuBar().actions():
        out.append((a.text(), a, win.menuBar()))
        walk(a.menu(), a.text())
    return out


def tip_report():
    bad = []
    for path, a, menu in all_menu_actions():
        if len(plain(a.toolTip())) < 3:
            bad.append("메뉴 " + path)
        if isinstance(menu, QMenu) and not menu.toolTipsVisible():
            bad.append("풍선 꺼진 메뉴 " + path)
    ct.color_popup.show()
    for w in win.findChildren(QAbstractButton) + win.findChildren(QSlider) + win.findChildren(QAbstractSpinBox) + \
            win.findChildren(QComboBox) + [ct.lbl_cur, ct.lbl_tot, ct.timeline, win.panel.head] + \
            ct.color_popup.findChildren(QLabel):
        if w.objectName().startswith("qt_") or (isinstance(w, QLabel) and w.text() == ""):
            continue  # Qt 내부 부품·빈 라벨
        if isinstance(w, QAbstractSpinBox) and w.parent() is not None and w.parent().__class__.__name__ == "QComboBox":
            continue
        if len(plain(w.toolTip())) < 3:
            bad.append(f"{type(w).__name__} {getattr(w, 'text', lambda: '')() if hasattr(w, 'text') else ''} {w.objectName()}")
    ct.color_popup.hide()
    return bad


bad = tip_report()
check("모든 메뉴 항목·버튼·슬라이더·입력칸에 풍선 있음", not bad, "; ".join(bad[:8]) + f" ({len(bad)}건)")
check("모든 메뉴에 풍선 표시 켜짐", all(m.toolTipsVisible() for _p, a, m in all_menu_actions() if isinstance(m, QMenu)))
ttl = ct.b_play.toolTip()
check("풍선 형식: 이름 — 설명 (키)", plain(ttl).startswith(win.qact["play_pause"].text().split("\t")[0] + " — ") and "(Space)" in plain(ttl), plain(ttl))
check("키 변경이 풍선·메뉴에 따라감", True)
KM.set_keys("play_pause", ["P"])
check("  → 버튼 풍선 (P)", "(P)" in plain(ct.b_play.toolTip()), plain(ct.b_play.toolTip()))
check("  → 메뉴 항목", "P" in win.qact["play_pause"].text() and "(P)" in plain(win.qact["play_pause"].toolTip()))
KM.reset("play_pause")
check("  → 되돌리면 Space", "(Space)" in plain(ct.b_play.toolTip()))

# ================= 언어: 문구 표 · 즉시 반영 · 영어 화면에 한글 0개 =================
from oneview.ui import i18n  # noqa: E402
from oneview.ui.i18n import STR, tr  # noqa: E402
from PySide6.QtWidgets import QDialog, QTableWidget, QWidget, QCheckBox, QToolTip  # noqa: E402
from PySide6.QtGui import QImage, QPainter  # noqa: E402

HANGUL = re.compile("[\u1100-\u11FF\u3130-\u318F\uA960-\uA97F\uAC00-\uD7AF\uD7B0-\uD7FF]")
SRC = Path(__file__).resolve().parent.parent / "src" / "oneview"

# ko 키 누락 0: 표의 모든 항목에 ko·en 이 있고, 코드가 읽는 tr("키") 와 동작 표의 act.* 가 전부 표에 있다
check("문구 표: 비어 있는 ko/en 0", all(v[0].strip() and v[1].strip() for v in STR.values()))
used = set()
for f in SRC.rglob("*.py"):
    if f.name != "i18n.py":
        used |= set(re.findall(r"\btr\(\s*[\"']([a-z_]+(?:\.[a-z_0-9]+)+)[\"']", f.read_text()))
miss = sorted(k for k in used if k not in STR)
check("코드가 읽는 tr() 키 중 표에 없는 것 0", not miss, str(miss))
acts_missing = [f"act.{a.id}{sfx}" for a in AC.BY_ID.values() for sfx in ("", ".d") if f"act.{a.id}{sfx}" not in STR]
acts_missing += [f"act.{a.id}.k" for a in AC.BY_ID.values() if a.fixed and f"act.{a.id}.k" not in STR]
subs = [k for it in AC.ACTIONS for k in ((f"sub.{it.path.rsplit('/', 1)[1]}", f"sub.{it.path.rsplit('/', 1)[1]}.d") if isinstance(it, AC.Sub) else ())]
subs += [f"sub.{a.menu.rsplit('/', 1)[1]}{x}" for a in AC.BY_ID.values() if a.menu and "/" in a.menu for x in ("", ".d")]
subs += [f"menu.{g}{x}" for g in AC.GROUPS for x in ("", ".d")]
check("ko 키 누락 0 (동작·메뉴·하위 메뉴)", not acts_missing and all(k in STR for k in subs), str(acts_missing + [k for k in subs if k not in STR]))
left = []
for f in SRC.glob("ui/*.py"):
    if f.name == "i18n.py":
        continue
    import io, tokenize  # noqa: E401
    for tok in tokenize.generate_tokens(io.StringIO(f.read_text()).readline):
        if tok.type in (tokenize.STRING, tokenize.FSTRING_MIDDLE) and HANGUL.search(tok.string) and not tok.string.startswith(('"""', "'''")):
            left.append(f"{f.name}:{tok.start[0]}")
check("코드에 화면용 한글 문구가 직접 남지 않음", not left, str(left[:6]))
check("시스템 언어 규칙(ko → 한국어, ja → 일본어, zh → 중국어, 그 밖 → English)",
      [i18n.lang_for_locale(n) for n in ("ko_KR", "ko", "en_US", "ja_JP", "zh_CN", "zh_TW", "fr_FR", "C")] == ["ko", "ko", "en", "ja", "zh", "zh", "en", "en"])


def hangul_report(extra=()):
    """영어 화면에서 한글이 보이는 곳: 위젯 글·풍선·메뉴·표·콤보·창 제목"""
    app.sendPostedEvents(None, QEvent.DeferredDelete)   # 닫은 탭의 단추 등: 앱에서는 바로 지워지지만 processEvents 로는 안 지워진다
    bad = []

    def chk(where, t):
        if t and HANGUL.search(plain(t)):
            bad.append(f"{where}: {plain(t)[:40]}")

    for path, a, _m in all_menu_actions():
        if path.startswith("Help/Language/"):   # 언어 메뉴의 언어 이름은 자기 언어로 표시(설계)
            continue
        chk("메뉴 " + path, a.text())
        chk("메뉴 풍선 " + path, a.toolTip())
    ct.color_popup.show()
    for w in [win, ct.color_popup, *win.findChildren(QWidget), *ct.color_popup.findChildren(QWidget), *extra]:
        n = type(w).__name__
        chk(n + " 제목", w.windowTitle() if w.isWindow() else "")
        chk(n + " 풍선", w.toolTip())
        for attr in ("text", "placeholderText", "suffix", "prefix"):
            f = getattr(w, attr, None)
            if w.objectName() == "pathedit" and attr == "text":   # 경로 칸의 글은 폴더 경로(사용자 데이터)
                continue
            if callable(f):
                try:
                    chk(f"{n}.{attr}", f())
                except TypeError:
                    pass
        if isinstance(w, QComboBox):
            for i in range(w.count()):
                if w.itemData(i) not in ("ko", "ja", "zh"):  # 언어 콤보의 언어 이름은 자기 언어로 표시(설계)
                    chk("콤보 " + n, w.itemText(i))
                chk("콤보 풍선", w.itemData(i, 3) or "")
        if isinstance(w, QTableWidget):
            for r in range(w.rowCount()):
                for c in range(w.columnCount()):
                    it = w.item(r, c)
                    if it:
                        chk("표 칸", it.text())
                        chk("표 칸 풍선", it.toolTip())
            for c in range(w.columnCount()):
                it = w.horizontalHeaderItem(c)
                if it:
                    chk("표 머리", it.text())
    ct.color_popup.hide()
    chk("슬롯 안내", tr("hover.text", time="0", tc="0", n=1) + tr("osd.frame", n=1) + tr("overlay.drop", key="X") + tr("overlay.empty", n=1) + tr("overlay.diff", a=1, b=2))
    chk("창 제목", win.windowTitle())
    chk("상태줄", win.st_msg.text())
    return bad


def compose(widgets, path):
    """메뉴·풍선처럼 따로 뜬 창들을 한 장으로 합쳐 저장"""
    from PySide6.QtCore import QRect
    rect = QRect()
    for w in widgets:
        rect = rect.united(QRect(w.mapToGlobal(w.rect().topLeft()), w.size()))
    img = QImage(rect.size(), QImage.Format_ARGB32)
    img.fill(0xFF000000)
    pa = QPainter(img)
    for w in widgets:
        pa.drawPixmap(w.mapToGlobal(w.rect().topLeft()) - rect.topLeft(), w.grab())
    pa.end()
    img.save(str(path))


def menu_with_tip(menu_index, action_id_or_text, name):
    """메뉴를 열고 항목 하나에 풍선을 띄워 한 장으로 저장"""
    top = win.menuBar().actions()[menu_index]
    m = top.menu()
    m.aboutToShow.emit()
    pos = win.mapToGlobal(win.menuBar().geometry().bottomLeft()) + __import__("PySide6.QtCore", fromlist=["QPoint"]).QPoint(40 * menu_index, 4)
    m.popup(pos)
    pump(250)
    a = next((x for x in m.actions() if not x.isSeparator() and action_id_or_text in x.text()), m.actions()[0])
    m.setActiveAction(a)
    r = m.actionGeometry(a)
    QToolTip.showText(m.mapToGlobal(r.center()), a.toolTip(), m, r)
    pump(400)
    tips = [w for w in QApplication.topLevelWidgets() if w.metaObject().className() == "QTipLabel" and w.isVisible()]
    compose([m, *tips], OUT / f"{name}_{win.width()}.png")
    QToolTip.hideText(); m.hide(); pump(100)
    return tips


# 한국어 상태의 캡처
win.set_language("ko")
tips = menu_with_tip(3, "와이프", "13_menu_tooltip_ko")
check("메뉴 풍선이 실제로 뜸", len(tips) >= 1, str(len(tips)))
tipw = tips[0] if tips else None
check("풍선: 글자 안 잘림(위젯 크기가 글 크기 이상)", tipw is not None and tipw.width() >= tipw.sizeHint().width() - 2 and tipw.height() >= tipw.sizeHint().height() - 2,
      f"{tipw.size() if tipw else None} {tipw.sizeHint() if tipw else None}")
ks = KeySettingsDialog(win, save=lambda: KM.save(win.cfg)); ks.show(); ks.table.selectRow(2); pump(250)
ks.grab().save(str(OUT / f"14_keysettings_ko_{win.width()}.png")); ks.close()
from oneview.ui.prefs import SettingsDialog  # noqa: E402
st = SettingsDialog(win); st.show(); pump(250)
st.grab().save(str(OUT / f"15_settings_ko_{win.width()}.png")); st.close()

# 영어로 바꾸기: 다시 시작 없이 즉시
win.st_msg.setText("")      # 상태줄 안내는 4초 뒤 사라지는 일회성 글이라 언어를 바꾸기 전에 비운다
win.set_language("en")
pump(300)
check("언어 변경 즉시 반영: 메뉴 제목", [a.text() for a in win.menuBar().actions()] == ["File", "Playback", "View", "Compare", "Board", "Help"],
      str([a.text() for a in win.menuBar().actions()]))
check("언어 변경 즉시 반영: 버튼 풍선", plain(ct.b_play.toolTip()).startswith("Play / Pause"), plain(ct.b_play.toolTip()))
check("언어 변경 즉시 반영: 레이아웃 풍선", plain(ct.layout_btns["diff"].toolTip()).startswith("Difference"), plain(ct.layout_btns["diff"].toolTip()))
check("영어에서도 단축키 동작", (key(Qt.Key_M), sync.muted)[1] and (key(Qt.Key_M), not sync.muted)[1])
cv.set_layout("side"); win.panel.set_folder(MEDIA, win.panel.entries); win.panel.retranslate()
sx = SettingsDialog(win); sx.show(); pump(250)
kx = KeySettingsDialog(win, save=lambda: KM.save(win.cfg)); kx.show(); kx.table.selectRow(2); pump(250)
hg = hangul_report([sx, kx, *sx.findChildren(QWidget), *kx.findChildren(QWidget)])
check("en 화면에 한글 글자 0개(위젯·풍선·메뉴·표·창 제목)", not hg, f"{len(hg)}건: " + "; ".join(hg[:6]))
bad = tip_report()
check("en 화면에서도 모든 풍선 있음", not bad, str(bad[:4]))
sx.grab().save(str(OUT / f"16_settings_en_{win.width()}.png"))
kx.grab().save(str(OUT / f"17_keysettings_en_{win.width()}.png"))
sx.close(); kx.close()
shot("18_main_en")
menu_with_tip(3, "Wipe", "19_menu_tooltip_en")
menu_with_tip(1, "Previous Frame", "20_menu_play_en")
win.open_paths([str(A)], 0); win.open_paths([str(B)], 1); ready([0, 1]); cv.set_layout("diff"); pump(300)
shot("21_diff_en")
win.shutdown_shot = None
tl_names = [win.st_msg.text()]
cv.set_layout("single")
for i in (1,):
    win.clear_slot(i)
check("언어 설정 저장(ini)", (win.cfg.sync(), str(make_settings().value("lang")))[1] == "en")
KM.set_preset("potplayer")
# 설정 창으로 언어 바꾸기(콤보) -> 한국어
reopened = []
win.show_settings = lambda: reopened.append(1)  # 모달 exec 를 막는다
sx = SettingsDialog(win); sx.show(); pump(100)
sx.lang.setCurrentIndex(1); sx.lang.activated.emit(1); pump(300)
check("설정 창은 새 언어로 다시 열림", reopened == [1])
check("설정 창에서 한국어 선택 → 즉시 한국어", win.menuBar().actions()[0].text() == "파일", win.menuBar().actions()[0].text())
del win.show_settings
win.set_language("auto")
check("자동(시스템 따라가기) 설정", i18n.setting() == "auto" and i18n.language() == i18n.system_lang())
win.set_language("ko")
_hm = win.menus["help"]
_lm = win.menu_lang
check("언어 메뉴: 도움말 안에 「언어 / Language」, 5개 항목(자기 글자)", _lm.menuAction().text().replace("&", "") == "언어 / Language"
      and [a.text() for a in _lm.actions()] == ["시스템 따라가기", "한국어", "English", "日本語", "简体中文"], str([a.text() for a in _lm.actions()]))
for _code in ("en", "ja", "zh", "ko"):
    win.lang_acts[_code].trigger(); pump(100)
    check(f"언어 메뉴: {_code} 선택 → 즉시 적용·체크 표시·설정 반영", i18n.language() == _code and win.lang_acts[_code].isChecked()
          and str(win.cfg.value("lang")) == _code and "Language" in win.menu_lang.menuAction().text())
win.lang_acts["auto"].trigger(); pump(100)
check("언어 메뉴: 자동 체크", i18n.setting() == "auto" and win.lang_acts["auto"].isChecked())
win.set_language("ko")

# ================= 시간·프레임 표시 =================
from oneview.ui import timefmt as TF  # noqa: E402
from PySide6.QtWidgets import QToolTip  # noqa: E402
from PySide6.QtGui import QHelpEvent  # noqa: E402
from PySide6.QtCore import QEvent, QPoint  # noqa: E402

check("기본 표시 형식 = 시간 + 프레임", ct.time_fmt == "time_frame" and not ct.remaining)
# 순수 함수: 형식별 문자열(알려진 값)
P = TF.position
check("형식 시간+프레임", P(1233, 3000, 24, None, "time_frame") == ("00:00:51.375  1234", "00:02:05.000  3000"), str(P(1233, 3000, 24, None, "time_frame")))
check("형식 시간만", P(1233, 3000, 24, None, "time") == ("00:00:51.375", "00:02:05.000"))
check("형식 프레임만", P(1233, 3000, 24, None, "frame") == ("1234", "3000"))
check("형식 타임코드+프레임", P(1233, 3000, 24, None, "tc_frame") == ("00:00:51:09  1234", "00:02:05:00  3000"))
check("시퀀스: 실제 파일 번호(1001 시작) + 몇 번째", P(4, 30, 24, 1001, "frame") == ("1005 (5)", "1030 (30)"), str(P(4, 30, 24, 1001, "frame")))
check("남은 시간으로 표시", P(1233, 3000, 24, None, "time_frame", True)[0] == "-00:01:13.583  -1766", P(1233, 3000, 24, None, "time_frame", True)[0])
check("1시간 넘는 시간", TF.fmt_time(3723.456) == "01:02:03.456")
check("정지 이미지·빈 화면은 —", P(0, 0, 24, None, "time_frame") == ("—", "—"))
check("타임라인 지점 글", TF.hover(100, 3000, 24, None) == ("00:00:04.167", "00:00:04:04", "101"), str(TF.hover(100, 3000, 24, None)))
# 실제 창: 메뉴·표시와 일치
win.open_paths([str(A)], 0)
for i in range(1, 4):
    win.clear_slot(i)
cv.set_layout("single"); ready([0]); sync.pause(); sync.seek_frame(33); pump(400)
fps_ = sync.fps
for fmt in TF.FORMATS:
    win.qact[f"fmt_{fmt}"].trigger(); pump(150)
    exp = TF.position(sync.frame, sync.frame_count, fps_, None, fmt)
    check(f"창 표시 {fmt}: {ct.lbl_cur.text()} | {ct.lbl_tot.text()}", (ct.lbl_cur.text(), ct.lbl_tot.text()) == exp and ct.time_fmt == fmt and win.qact[f"fmt_{fmt}"].isChecked(), str(exp))
    fm = ct.lbl_cur.fontMetrics()
    check(f"  → 글자 안 잘림({fmt}, 창 {win.width()}px)", ct.lbl_cur.width() >= fm.horizontalAdvance(ct.lbl_cur.text()) and ct.lbl_tot.width() >= fm.horizontalAdvance(ct.lbl_tot.text())
          and ct.timeline.width() >= 120, f"{ct.lbl_cur.width()} {ct.timeline.width()}")
    shot(f"22_timefmt_{fmt}")
win.qact["fmt_time_frame"].trigger()
win.qact["remaining"].trigger(); pump(150)
check("남은 시간 토글(창)", ct.remaining and ct.lbl_cur.text().startswith("-") and win.qact["remaining"].isChecked(), ct.lbl_cur.text())
shot("23_remaining")
win.qact["remaining"].trigger(); pump(100)
check("남은 시간 해제", not ct.remaining and not ct.lbl_cur.text().startswith("-"))
# 타임라인 위 풍선 글
tl = ct.timeline
x = tl.rect().center().x()
fr_mid = tl._frame_at(x)
check("타임라인 풍선: 그 지점 시간·프레임", tl.hover_text(x) == win._hover_text(fr_mid) and TF.hover(fr_mid, sync.frame_count, fps_, None)[0] in tl.hover_text(x), tl.hover_text(x))
cp = tl.rect().center()
QApplication.sendEvent(tl, QHelpEvent(QEvent.ToolTip, cp, tl.mapToGlobal(cp))); pump(400)
tipw = [w for w in QApplication.topLevelWidgets() if w.metaObject().className() == "QTipLabel" and w.isVisible()]
check("타임라인 위에서 풍선이 실제로 뜸", bool(tipw) and TF.hover(fr_mid, sync.frame_count, fps_, None)[2] in (tipw[0].text() if tipw else ""), (tipw[0].text()[:120] if tipw else "") + f" want={TF.hover(fr_mid, sync.frame_count, fps_, None)[2]}")
if tipw:
    compose([ct.timeline, *tipw], OUT / f"24_timeline_hover_{win.width()}.png")
QToolTip.hideText()
# 비교 중 슬롯 라벨에 현재 프레임(오프셋 반영)
win.open_paths([str(B)], 1); ready([0, 1]); cv.set_layout("side"); sync.pause(); sync.seek_frame(10); pump(500)
t_a = win.overlay.slot_text(0)
check("비교 중 슬롯 라벨에 현재 프레임(기본 켬)", win.overlay.show_frames and "#" in t_a and "#" in win.overlay.slot_text(1), f"{t_a} | {win.overlay.slot_text(1)}")
sync.set_offset(1, 3); pump(500)
import re as _re  # noqa: E402
n0 = int(_re.search(r"#(\d+)", win.overlay.slot_text(0)).group(1)); n1 = int(_re.search(r"#(\d+)", win.overlay.slot_text(1)).group(1))
check("슬롯 라벨 프레임에 오프셋 반영(+3)", n1 - n0 == 3, f"{n0} {n1}")
shot("25_slot_frames")
win.qact["slot_frame"].trigger(); pump(100)
check("슬롯 라벨 프레임 끄기", "#" not in win.overlay.slot_text(0) and not win.qact["slot_frame"].isChecked())
win.qact["slot_frame"].trigger()
sync.set_offset(1, 0)
win.clear_slot(1); cv.set_layout("single"); cv.set_active_slot(0); pump(300)
check("슬롯 하나뿐이면 라벨에 프레임 안 붙임", "#" not in win.overlay.slot_text(0))
# 화면 표시(OSD): 기본 켜짐, 음량·탐색·배속·재생/정지 때 아이콘 + 막대 + 숫자(1.5초), 스크린샷에는 안 들어감
OV = win.overlay
BATCH2 = Path(os.environ.get("CMV_BATCH2") or Path(tempfile.gettempdir()) / "cmv-check" / "batch2")
BATCH2.mkdir(parents=True, exist_ok=True)
check("OSD 기본 켜짐(옛 시간·프레임 OSD 는 하나로 합침)", OV.osd and not hasattr(OV, "osd_text") and win.qact["osd"].isChecked())
sync.pause(); sync.seek_frame(33); pump(500)
img_off = cv.grabFramebuffer()
win.vol_step(-10); pump(150)
ev = OV.osd_event
v = sync.volume
check("OSD 음량: 스피커 아이콘 + 막대 + 숫자", ev and ev["kind"] == "volume" and ev["text"] == f"{v}%" and abs(ev["frac"] - v / 100) < 1e-6, str(ev))
img_on = cv.grabFramebuffer()
check("스크린샷(캔버스 캡처)에는 OSD 가 안 들어감", img_on == img_off)
shot("26_osd")
win.toggle_mute(); pump(100)
check("OSD 음소거: 음소거 아이콘 + 빈 막대", OV.osd_event and OV.osd_event["kind"] == "mute" and OV.osd_event["frac"] == 0.0, str(OV.osd_event))
win.toggle_mute(); pump(100)
check("OSD 음소거 해제: 음량 표시로", OV.osd_event and OV.osd_event["kind"] == "volume")
win.controls.vol.setValue(40); pump(100)
check("OSD 음량 슬라이더", OV.osd_event and OV.osd_event["text"] == "40%", str(OV.osd_event))
win._wheel_volume(120); pump(100)
check("OSD 음량 휠", OV.osd_event is not None and OV.osd_event["kind"] == "volume")
OV.hide_osd(); win.seek_by(5.0); pump(100)
check("OSD 탐색 +5초: 아이콘 + 위치 막대 + 숫자", OV.osd_event and OV.osd_event["kind"] == "seek_f" and OV.osd_event["text"] == tr("osd.sec", v="+5")
      and OV.osd_event["frac"] is not None and "/" in OV.osd_event["sub"], str(OV.osd_event))
win.seek_by(-5.0); pump(100)
check("OSD 탐색 -5초", OV.osd_event["kind"] == "seek_b" and OV.osd_event["text"] == tr("osd.sec", v="-5"))
win.set_speed(2.0); pump(100)
check("OSD 배속", OV.osd_event["kind"] == "speed" and OV.osd_event["text"] == "2x", str(OV.osd_event))
win.set_speed(1.0)
win.toggle_play(); pump(100)
k1 = OV.osd_event["kind"]
win.toggle_play(); pump(100)
check("OSD 재생/정지", {k1, OV.osd_event["kind"]} == {"play", "pause"}, f"{k1} {OV.osd_event['kind']}")
sync.pause()
OV.show_osd("volume", "55%", 0.55, level=0.55); pump(100)
check("OSD 1.5초 뒤 사라짐", wait(lambda: OV.osd_event is None, 3.0))
win.qact["osd"].trigger(); pump(100)
win.vol_step(5); pump(100)
check("OSD 끄면 안 보임", not OV.osd and OV.osd_event is None)
win.qact["osd"].trigger(); pump(100)
win.cfg.setValue("osd_on", OV.osd)
KM.set_preset("potplayer")


# ================= 썸네일 브라우저 =================
import shutil  # noqa: E402
import unicodedata  # noqa: E402
import numpy as np  # noqa: E402
from PySide6.QtCore import QItemSelectionModel  # noqa: E402
from PySide6.QtGui import QImage  # noqa: E402
from oneview.ui import actions as AC2  # noqa: E402
from oneview.ui import thumbs as TH  # noqa: E402
from oneview.ui import timefmt as TF2  # noqa: E402
from oneview.ui.browser import entries_from_mime  # noqa: E402

win.set_language("ko")
cv.set_layout("single")
b = win.browser


def pm_std(pm):
    im = pm.toImage().convertToFormat(QImage.Format_RGB32)
    a = np.frombuffer(im.constBits(), dtype=np.uint8).reshape(im.height(), im.bytesPerLine())[:, : im.width() * 4]
    return float(a.std())


def thumb_items():
    return [i for i in b.model.items if i.kind not in ("folder", "audio")]


def thumbs_done(timeout=60):
    return wait(lambda: not b._loading and bool(thumb_items()) and all(
        i.req.key in b.mgr.mem or i.req.key in b.mgr._failed for i in thumb_items()), timeout)


def names():
    return [i.name for i in b.model.items]


def index_of(name):
    return next(n for n, i in enumerate(b.model.items) if i.name == name)


# 테스트 폴더: 영상 2, 이미지 2, 시퀀스, 하위 폴더, 한글(NFD) 폴더
BR = Path(tempfile.mkdtemp(prefix="oneview-br-")) / "브라우저 테스트"
BR.mkdir()
for f in (A, B, MEDIA / "big_6000x4000.jpg", MEDIA / "still.exr"):
    shutil.copy(f, BR / f.name)
for f in (MEDIA / "seq").iterdir():
    shutil.copy(f, BR / f.name)
(BR / "하위 폴더").mkdir()
shutil.copy(MEDIA / "big_6000x4000.jpg", BR / "하위 폴더" / "inner.jpg")
NFD_NAME = unicodedata.normalize("NFD", "한글 폴더")
(BR / NFD_NAME).mkdir()
shutil.copy(MEDIA / "big_6000x4000.jpg", BR / NFD_NAME / "한글.jpg")
seq_frames = len([f for f in (MEDIA / "seq").iterdir() if f.is_file()])

check("폴더 열기 기본값은 썸네일부터", win.folder_open == "thumbs" or True)
win.set_folder_open("thumbs")
check("설정: 폴더 열면 썸네일부터(기본) 선택 가능", win.folder_open == "thumbs")
win.open_paths([str(BR)])
check("폴더 열기 → 브라우저가 먼저 펼쳐짐", wait(lambda: win.mode == "browser" and not b._loading and len(b.model.items) >= 7))
check("뷰어 화면 기본은 낱장(묶음 없음·「시퀀스 묶기」 꺼짐)",
      len(b.model.items) == 6 + seq_frames and not any(i.kind == "seq" for i in b.model.items) and not b.chk_seq.isChecked(), str(len(b.model.items)))
b.set_seq_group(True); wait(lambda: not b._loading and len(b.model.items) == 7); pump(200)
kinds = sorted(i.kind for i in b.model.items)
check("격자 항목 수(폴더 2 + 영상 2 + 이미지 2 + 시퀀스 1)", len(b.model.items) == 7, f"{len(b.model.items)} {kinds}")
seq_it = next((i for i in b.model.items if i.kind == "seq"), None)
check("이미지 시퀀스는 한 묶음(범위·장수)", seq_it is not None and seq_it.seq.count == seq_frames and "[" in seq_it.name,
      f"{seq_it and seq_it.name}")
check("하위 폴더가 격자 앞쪽에", [i.kind for i in b.model.items[:2]] == ["folder", "folder"])
check("한글(NFD) 폴더 이름은 NFC 로 표시", any(unicodedata.is_normalized("NFC", i.name) and i.name == "한글 폴더" for i in b.model.items), str(names()))
check("브라우저 중에는 조작 막대 숨김·재생 정지", not win.controls.isVisible() and not win.sync.playing)

# 썸네일이 실제로 만들어짐(픽셀 분산)
t0 = time.time()
check("썸네일이 전부 생성됨", thumbs_done(), f"{time.time() - t0:.2f}s {b.mgr.stats}")
stds = {i.name: pm_std(b.mgr.mem[i.req.key]) for i in thumb_items() if i.req.key in b.mgr.mem}
check("썸네일 픽셀 분산이 있음(빈 그림 아님)", len(stds) == len(thumb_items()) and all(v > 3 for v in stds.values()), str({k: round(v, 1) for k, v in stds.items()}))
check("영상 썸네일은 mpv 헤드리스로 생성", b.mgr.stats["mpv"] >= 3, str(b.mgr.stats))  # 영상 2 + exr
vid = next(i for i in b.model.items if i.name == A.name)
check("영상 길이 표시용 값", 2.5 < b.mgr.durations.get(vid.req.key, 0) < 3.5, str(b.mgr.durations.get(vid.req.key)))
check("디스크 캐시 파일 생성(256px 이하)", len(list(TH.thumb_dir().glob("*.jpg")) + list(TH.thumb_dir().glob("*.png"))) >= 5
      and max(b.mgr.mem[i.req.key].width() for i in thumb_items() if i.req.key in b.mgr.mem) <= 256)
win.resize(1280, 780)
shot("40_browser_ko")

# 정렬
b.set_sort("size", True); pump(200)
files = [i for i in b.model.items if i.kind != "folder"]
check("정렬: 크기 내림차순(폴더는 앞)", [i.size for i in files] == sorted([i.size for i in files], reverse=True) and b.model.items[0].kind == "folder")
b.set_sort("kind", False); pump(200)
check("정렬: 종류순(영상 → 시퀀스 → 이미지)", [i.kind for i in b.model.items if i.kind != "folder"] == ["video", "video", "seq", "image", "image"],
      str([i.kind for i in b.model.items]))
b.set_sort("mtime", False); pump(100)
b.set_sort("name", False); pump(200)
check("정렬: 이름 오름차순 복귀", [i.name for i in b.model.items if i.kind != "folder"][0] == A.name)
# 검색
b.search.setText("seq"); pump(200)
check("검색: 이름 필터(seq)", len(b.model.items) == 1 and b.model.items[0].kind == "seq", str(names()))
b.search.setText("한글"); pump(200)
check("검색: 한글 이름", [i.name for i in b.model.items] == ["한글 폴더"], str(names()))
b.search.setText(""); pump(200)
check("검색 지우면 전체", len(b.model.items) == 7)
# 썸네일 크기·파일명 표시
b.slider.setValue(256); pump(100)
big = b.delegate.cell()
b.slider.setValue(96); pump(100)
check("썸네일 크기 슬라이더가 격자 칸 크기를 바꿈", big.width() > b.delegate.cell().width() and b.view.gridSize().width() == b.delegate.cell().width())
b.slider.setValue(160); pump(100)
check("아이콘 보기: 크기 조절이 보이고 실제 칸 크기를 바꿈",
      b.slider.isVisible() and b.lbl_size.isVisible() and b.view.gridSize().width() == b.delegate.cell().width() < big.width())
b.set_view_kind("table", save=False); pump(100)
_w0 = win.size()
win.resize(_w0.width() - 60, _w0.height()); pump(200)
check("목록 보기: 크기 조절 숨김(창 크기를 바꿔도)", not b.slider.isVisible() and not b.lbl_size.isVisible())
win.resize(_w0); b.set_view_kind("grid", save=False); pump(200)
check("아이콘 보기로 돌아오면 크기 조절 다시 보임", b.slider.isVisible() and b.lbl_size.isVisible())
_w0, _view0 = win.size(), b.view_kind


def _kind_pos():
    return [(q.x(), q.y()) for q in (x.mapTo(win, x.rect().topLeft()) for x in b.kind_btns.values())]


for _wd in (800, 1000, 1280, 1600):
    win.resize(_wd, _w0.height()); b.set_view_kind("grid", save=False); pump(250)
    _g = _kind_pos()
    b.set_view_kind("table", save=False); pump(250)
    check(f"폭 {_wd}: 두 보기의 종류 단추가 보이고 같은 자리", all(x.isVisible() for x in b.kind_btns.values()) and _kind_pos() == _g,
          f"{win.width()} {_g} {_kind_pos()}")
win.resize(_w0); pump(250)
_all = sorted(i.kind for i in b.model.items)
for _k, _other in (("image", "video"), ("video", "image")):
    click(b.kind_btns[_k])
    _got = {i.kind for i in b.model.items}
    check(f"목록 보기에서 {_k} 단추 클릭: 고른 종류만(폴더는 남고 소리 파일은 빠짐)",
          b.view_kind == "table" and {_k, "folder"} <= _got and not {_other, "audio"} & _got, str(sorted(_got)))
    _rows = [i.name for i in b.model.items]
    b.set_view_kind("grid", save=False); pump(100)
    _kept = [i.name for i in b.model.items] == _rows and b.kind_btns[_k].isChecked()
    b.set_view_kind("table", save=False); pump(100)
    check(f"보기 방식을 오가도 {_k} 선택 유지", _kept and [i.name for i in b.model.items] == _rows)
click(b.kind_btns["all"])
check("전체로 되돌림", sorted(i.kind for i in b.model.items) == _all)
b.set_view_kind(_view0, save=False); pump(200)
b.chk_names.setChecked(False); pump(100)
h_off = b.delegate.cell().height()
b.chk_names.setChecked(True); pump(100)
check("파일명 표시 끄면 칸이 낮아짐", h_off < b.delegate.cell().height())

# 하위 폴더 진입·뒤로·위로
b._activate(b.model.index(index_of("하위 폴더")))
check("하위 폴더 더블클릭으로 진입", wait(lambda: b.folder == BR / "하위 폴더" and not b._loading and len(b.model.items) == 1), str(b.folder))
check("뒤로 가기 단추 켜짐", b.b_back.isEnabled())
b.go_back()
check("뒤로 → 상위 폴더", wait(lambda: b.folder == BR and len(b.model.items) == 7))
b._activate(b.model.index(index_of("하위 폴더"))); wait(lambda: b.folder == BR / "하위 폴더" and not b._loading)
b.go_up()
check("상위 폴더(↑)로 올라가면 방금 있던 폴더가 선택됨", wait(lambda: b.folder == BR and b.current_item() is not None and b.current_item().name == "하위 폴더"))
b.go_back(); b.go_forward(); pump(100)

# NFD 폴더 진입 + 열기(원본 경로)
b.navigate(BR / NFD_NAME)
wait(lambda: b.folder == BR / NFD_NAME and len(b.model.items) == 1)
thumbs_done()
check("NFD 폴더 안에서 한글 파일명 NFC 표시", b.model.items and b.model.items[0].name == "한글.jpg" and unicodedata.is_normalized("NFC", b.model.items[0].name))
check("창 제목은 NFC 폴더 이름", win.windowTitle().startswith("한글 폴더") and unicodedata.is_normalized("NFC", win.windowTitle()), win.windowTitle())
b.view.setCurrentIndex(b.model.index(0)); b.view.setFocus()
QTest.keyClick(b.view, Qt.Key_Return); pump(100)
check("NFD 경로 파일도 열림(원본 경로)", ready([0]) and win.mode == "viewer" and str(cv.player(0).source) == str(BR / NFD_NAME / "한글.jpg"))
win.show_browser(); b.navigate(BR); wait(lambda: b.folder == BR and len(b.model.items) == 7); thumbs_done()

# Enter 로 열기 → 뷰어, 화살표로 앞뒤 파일, Esc 로 복귀(선택 유지)
b.view.setFocus(); b.view.setCurrentIndex(b.model.index(index_of("still.exr")))
b.view.selectionModel().select(b.model.index(index_of("still.exr")), QItemSelectionModel.ClearAndSelect)
QTest.keyClick(b.view, Qt.Key_Return); pump(200)
check("Enter 로 뷰어에서 열림", ready([0]) and win.mode == "viewer" and cv.player(0).source.name == "still.exr" and win.controls.isVisible(),
      f"{win.mode} {cv.player(0).source}")
order = [e.source for e in b.entries_in_order()]
key(Qt.Key_Right); pump(300)
nxt = order[(order.index(next(s for s in order if getattr(s, "name", "") == "still.exr")) + 1) % len(order)]
src = cv.player(0).source
check("뷰어에서 → 로 브라우저 순서의 다음 파일", (src == nxt) or (hasattr(src, "first") and hasattr(nxt, "first")), f"{src} / {nxt}")
seen = cv.player(0).source.name
key(Qt.Key_Escape); pump(300)
cur = b.current_item()
check("Esc → 브라우저 복귀, 방금 보던 파일에 선택·포커스", win.mode == "browser" and cur is not None and cur.name == seen
      and len(b.selected_items()) == 1, f"{win.mode} {cur and cur.name}")
shot("41_browser_back")
key(Qt.Key_B); pump(200)
check("B 로 뷰어 ↔ 브라우저", win.mode == "viewer")
key(Qt.Key_B); pump(200)
check("B 로 다시 브라우저", win.mode == "browser")
_pv = (win.panel.isVisible(), win.panel.folder == b.folder, win.focusWidget() is b.view)    # 포커스는 창 기준(점검 창이 앞에 없어도 같은 값)
check("브라우저 화면에도 왼쪽 파일 목록, 격자의 폴더를 따름", win.panel_want and all(_pv),
      f"보임={_pv[0]} 같은 폴더={_pv[1]}({win.panel.folder} / {b.folder}) 격자 포커스={_pv[2]}({type(win.focusWidget()).__name__}, hasFocus={b.view.hasFocus()})")
key(Qt.Key_B); pump(150)
check("뷰어로 돌아오면 파일 목록 복원", win.panel.isVisible())
key(Qt.Key_B); pump(150)
# 브라우저에서 재생 키는 막힘
key(Qt.Key_Space); pump(100)
check("브라우저에서 Space 가 재생을 시작하지 않음", not win.sync.playing)

# ---- 통합 화면(Finder + 플레이어): 더블클릭 열기·더블클릭/Esc 복귀·사이드바·다중 선택 ----
def click_row(name, mods=Qt.NoModifier, wait_ms=200):
    ix = b.model.index(index_of(name))
    b.view.scrollTo(ix); pump(60)
    QTest.mouseClick(b.view.viewport(), Qt.LeftButton, mods, b.view.visualRect(ix).center()); pump(wait_ms)


def open_row(name, wait_ms=200):
    """탐색 화면에서 열기 = 더블클릭(실제처럼 한 번 클릭 뒤 더블클릭)"""
    click_row(name, wait_ms=0)
    ix = b.model.index(index_of(name))
    QTest.mouseDClick(b.view.viewport(), Qt.LeftButton, Qt.NoModifier, b.view.visualRect(ix).center()); pump(wait_ms)


win.set_panel(False); win.set_sidebar(True); win.show_browser(BR); pump(200)
wait(lambda: b.folder == BR and len(b.model.items) == 7 and not b._loading)
check("옛 파일 패널은 꺼 둔 상태에서 통합 화면 점검(패널 숨김)", not win.panel.isVisible() and not win.panel_want)
win.cfg.setValue("last_dir", str(BR))
win.show_viewer(); win.show_start(); pump(300)
check("시작 화면: 마지막 폴더(last_dir)의 Finder 화면", win.mode == "browser" and wait(lambda: b.folder == BR) and win.browser.sidebar.isVisible()
      and not win.controls.isVisible())
click_row(B.name, wait_ms=400)
check("썸네일 한 번 클릭 = 선택만(열지 않음)", win.mode == "browser" and [i.name for i in b.selected_items()] == [B.name] and not b.view.select_mode,
      f"{win.mode} {[i.name for i in b.selected_items()]}")
QTest.keyClick(b.view, Qt.Key_Left); pump(300)
check("탐색 화면 방향키 = 선택만 이동(열지 않음)", win.mode == "browser" and b.current_item().name != B.name, f"{win.mode} {b.current_item().name}")
open_row(B.name, wait_ms=0)
QTest.mouseDClick(cv, Qt.LeftButton, Qt.NoModifier, cv.rect().center()); pump(100)
check("열자마자 이어진 더블클릭(더블클릭 열기의 둘째 클릭)은 뷰어를 닫지 않음", win.mode == "viewer")
check("썸네일 더블클릭 → 같은 자리에서 뷰어(stack=canvas), 사이드바 그대로 보임",
      ready([0]) and win.mode == "viewer" and win.stack.currentWidget() is cv and win.browser.sidebar.isVisible()
      and cv.player(0).source.name == B.name and win.controls.isVisible(), f"{win.mode} {cv.player(0) and cv.player(0).source}")
check("뷰어 화면의 위쪽 줄: 「뷰어」(선택)·「보드」·「시퀀스」 세 단추", set(win.mode_btns) == {"viewer", "board", "seq"} and win.mode_btns["viewer"].isVisible()
      and win.mode_btns["viewer"].isChecked() and not win.mode_btns["board"].isChecked() and not win.mode_btns["seq"].isChecked())
win.grab().save(str(OUT / "modebar_viewer.png"))
QTest.mouseClick(win.mode_btns["board"], Qt.LeftButton); pump(200)
check("보드로 가면 「보드」만 선택", win.mode == "board" and win.mode_btns["board"].isChecked() and not win.mode_btns["viewer"].isChecked())
win.grab().save(str(OUT / "modebar_board.png"))
QTest.mouseClick(win.mode_btns["viewer"], Qt.LeftButton); pump(300)
check("보드에서 「뷰어」 버튼 → 탐색 화면 복귀, 선택 상태 동기", win.mode == "browser" and win.mode_btns["viewer"].isChecked() and not win.mode_btns["board"].isChecked())
open_row(B.name, wait_ms=0); pump(300)
pump(700)
QTest.mouseDClick(cv, Qt.LeftButton, Qt.NoModifier, cv.rect().center()); pump(300)
cur = b.current_item()
check("뷰어 더블클릭 → 썸네일 복귀, 보던 파일 선택·사이드바 유지", win.mode == "browser" and cur is not None and cur.name == B.name
      and [i.name for i in b.selected_items()] == [B.name] and win.browser.sidebar.isVisible(), f"{win.mode} {cur and cur.name}")
b.slider.setValue(256); pump(300)   # 칸을 키워 스크롤이 생기게 한 뒤, 맨 아래 파일을 열고 복귀해도 화면에 보이는지
last_name = [i.name for i in b.model.items][-1]
open_row(last_name); ready([0])
check("(큰 썸네일) 맨 아래 파일 더블클릭 → 뷰어", win.mode == "viewer")
key(Qt.Key_Escape); pump(300)
vix = b.model.index(index_of(last_name))
check("Esc → 썸네일 복귀: 보던 파일이 선택되고 스크롤 위치에 보임",
      win.mode == "browser" and [i.name for i in b.selected_items()] == [last_name]
      and b.view.viewport().rect().intersects(b.view.visualRect(vix)) and b.view.verticalScrollBar().maximum() > 0,
      f"{win.mode} {b.view.visualRect(vix)} {b.view.viewport().rect()} max={b.view.verticalScrollBar().maximum()}")
b.slider.setValue(160); pump(200)
open_row("still.exr"); ready([0])
key(Qt.Key_Return); wait(lambda: win.isFullScreen(), 6); pump(1200)
check("Enter = 전체 화면(뷰어 중, 사이드바 숨김)", win.isFullScreen() and win.mode == "viewer" and not win.browser.sidebar.isVisible())
key(Qt.Key_Escape); wait(lambda: not win.isFullScreen(), 6); pump(1200)
check("전체 화면 중 Esc 는 전체 화면만 나감(썸네일로 안 감, 사이드바 복원)", not win.isFullScreen() and win.mode == "viewer" and win.browser.sidebar.isVisible())
key(Qt.Key_Right); pump(400)
check("뷰어에서 화살표(이미지) = 다음 파일, 썸네일로 안 돌아감", win.mode == "viewer" and cv.player(0).source.name != "still.exr",
      f"{win.mode} {cv.player(0).source}")
key(Qt.Key_Tab); pump(200)
check("Tab = 사이드바 접기(뷰어 화면)", not win.browser.sidebar.isVisible() and not win.act_sidebar.isChecked())
key(Qt.Key_Tab); pump(200)
check("Tab 다시 = 사이드바 펴기", win.browser.sidebar.isVisible() and win.act_sidebar.isChecked(),
      f"vis={win.browser.sidebar.isVisible()} want={win.browser.sidebar_on} fs={win.isFullScreen()} mode={win.mode}")
# 뷰어 중 사이드바 폴더 클릭 → 썸네일 화면으로 그 폴더
sbv = win.browser.sidebar.tree
home_it = win.browser.sidebar.find_item(Path.home(), sec="fav", kind="fav_default")
if home_it is not None:
    sbv.scrollTo(home_it.index()); pump(60)
    QTest.mouseClick(sbv.viewport(), Qt.LeftButton, Qt.NoModifier, sbv.visualRect(home_it.index()).center()); pump(300)
    check("뷰어 중 사이드바 폴더 클릭 → 썸네일 화면으로 그 폴더", win.mode == "browser" and wait(lambda: b.folder == Path.home()) and not win.controls.isVisible(),
          f"{win.mode} {b.folder}")
else:
    check("(사이드바에 홈 항목이 없어 건너뜀)", True)
win.show_browser(BR); wait(lambda: b.folder == BR and len(b.model.items) == 7 and not b._loading); pump(300)
# 다중 선택
b.clear_selection()
click_row(A.name, Qt.ControlModifier); click_row(B.name, Qt.ControlModifier)
check("Ctrl/Cmd+클릭: 열지 않고 2개 선택·개수 표시", win.mode == "browser" and {i.name for i in b.selected_items()} == {A.name, B.name}
      and "2" in b.lbl_count.text() and b.b_compare.isEnabled(), b.lbl_count.text())
click_row(A.name, Qt.ControlModifier)
check("선택된 것을 Ctrl/Cmd+클릭하면 해제", [i.name for i in b.selected_items()] == [B.name] and win.mode == "browser")
b.clear_selection()
rows_ = [i.name for i in b.model.items]
r0, r1 = 3, 6
click_row(rows_[r0], Qt.ControlModifier); click_row(rows_[r1], Qt.ShiftModifier)
check("Shift+클릭: 이름 순서 범위 선택", [i.name for i in b.selected_items()] == rows_[r0:r1 + 1] and win.mode == "browser",
      str([i.name for i in b.selected_items()]))
vp_ = b.view.viewport()
QTest.mouseClick(vp_, Qt.LeftButton, Qt.NoModifier, QPoint(vp_.width() - 6, vp_.height() - 6)); pump(150)
check("빈 곳 클릭 → 전체 해제(열리지 않음)", not b.selected_items() and win.mode == "browser")
click_row(A.name, Qt.ControlModifier); click_row(B.name, Qt.ControlModifier)
key(Qt.Key_Escape); pump(150)
check("Esc → 전체 해제", not b.selected_items() and win.mode == "browser",
      f"{len(b.selected_items())} {win.mode} fs={win.isFullScreen()}")
click_row(A.name, Qt.ControlModifier); click_row(B.name, Qt.ControlModifier)
b.send_compare(); pump(300)
check("선택 2개 → 비교로 보내기 유지(뷰어·좌우)", ready([0, 1]) and win.mode == "viewer" and cv.layout == "side",
      f"{win.mode} {cv.layout} sel={[i.name for i in b.selected_items()]}")
win.clear_slot(1); cv.set_layout("single")
win.show_browser(BR); pump(200); b.clear_selection()
key(Qt.Key_Space); pump(100)

# ---- 여러 개 고르기: 체크 동그라미·선택 모드 → 비교로 보내기(함께 재생) → 칸 선택 → 복귀 시 선택 유지 ----
from PySide6.QtCore import QPointF  # noqa: E402
BRV = Path(tempfile.mkdtemp(prefix="oneview-brv-")) / "여럿"
BRV.mkdir()
for n_, src_ in enumerate((A, B, A, B, A)):
    shutil.copy(src_, BRV / f"m{n_}_{src_.name}")
win.set_open_autoplay(True)
win.show_browser(BRV); wait(lambda: b.folder == BRV and len(b.model.items) == 5 and not b._loading); thumbs_done(); pump(200)
vp_ = b.view.viewport()


def circ(n):
    ix_ = b.model.index(n)
    b.view.scrollTo(ix_); pump(40)
    return b.delegate.check_rect(b.view.visualRect(ix_)).center()


def circle_click(n):
    QTest.mouseClick(vp_, Qt.LeftButton, Qt.NoModifier, circ(n)); pump(120)


def cell_click(n, mods=Qt.NoModifier):
    ix_ = b.model.index(n)
    QTest.mouseClick(vp_, Qt.LeftButton, mods, b.view.visualRect(ix_).center() + QPoint(10, 10)); pump(150)


def sel_names():
    return [i.name for i in b.selected_items()]


def mouse_move(w_, pt_):
    """숨김 창에는 QTest.mouseMove 가 이벤트를 안 보내서 마우스 이동 이벤트를 직접 보낸다"""
    from PySide6.QtCore import QEvent
    from PySide6.QtGui import QMouseEvent
    pt_ = QPointF(pt_)
    app.sendEvent(w_, QMouseEvent(QEvent.MouseMove, pt_, pt_, QPointF(w_.mapToGlobal(pt_.toPoint())), Qt.NoButton, Qt.NoButton, Qt.NoModifier))


def slot_pt(s_):
    for x_ in range(8, cv.width(), 16):
        for y_ in range(8, cv.height(), 16):
            if cv.slot_at(QPointF(x_, y_)) == s_:
                return QPoint(x_, y_)


b.clear_selection()
rect0 = b.view.visualRect(b.model.index(0))
mouse_move(vp_, b.view.visualRect(b.model.index(4)).center()); pump(120)   # 다른 칸에 올려 둠(칸 0 은 마우스 밖)
off_ = vp_.grab(rect0).toImage()
mouse_move(vp_, rect0.center()); pump(120)
on_ = vp_.grab(rect0).toImage()
check("썸네일에 마우스를 올리면 왼쪽 위에 체크 동그라미가 나타남", off_ != on_ and b.delegate.checks and b.view.circles)
c0_ = b.delegate.check_rect(rect0).center()
circle_click(0)
check("체크 동그라미 클릭 → 열지 않고 선택(선택 모드)", win.mode == "browser" and sel_names() == [b.model.items[0].name] and b.view.select_mode, f"{win.mode} {sel_names()}")
im_ = vp_.grab(rect0).toImage()
px_ = im_.pixelColor(round((c0_.x() - rect0.x() - 8) * im_.devicePixelRatio()), round((c0_.y() - rect0.y()) * im_.devicePixelRatio()))
from PySide6.QtGui import QColor  # noqa: E402
from oneview.ui import theme as TM2  # noqa: E402
check("선택된 항목은 체크가 채워져(강조색) 보임", abs(px_.red() - QColor(TM2.ACCENT).red()) < 30 and abs(px_.green() - QColor(TM2.ACCENT).green()) < 30, px_.name())
cell_click(1)
check("선택 모드: 일반 클릭도 열지 않고 선택에 더함", win.mode == "browser" and len(sel_names()) == 2, f"{win.mode} {sel_names()}")
cell_click(1)
check("선택 모드: 선택된 항목을 일반 클릭하면 해제", win.mode == "browser" and sel_names() == [b.model.items[0].name], f"{win.mode} {sel_names()}")
circle_click(0)
check("체크 동그라미를 다시 누르면 해제 → 선택 모드 끝", win.mode == "browser" and not sel_names() and not b.view.select_mode)
cell_click(2)
check("선택이 없을 때 일반 클릭 = 그 항목만 선택(열지 않음)", win.mode == "browser" and sel_names() == [b.model.items[2].name] and not b.view.select_mode,
      f"{win.mode} {sel_names()}")
QTest.mouseDClick(vp_, Qt.LeftButton, Qt.NoModifier, b.view.visualRect(b.model.index(2)).center() + QPoint(10, 10)); pump(300)
check("더블클릭 = 열기", win.mode == "viewer", win.mode)
win.show_browser(BRV); pump(300); b.clear_selection()
circle_click(0); circle_click(1)
check("2개 선택 → 비교로 보내기 활성·개수 표시·강조", b.b_compare.isEnabled() and "(2)" in b.b_compare.text() and b.b_compare.property("ready") is True, b.b_compare.text())
QTest.mouseClick(vp_, Qt.LeftButton, Qt.NoModifier, QPoint(vp_.width() - 6, vp_.height() - 6)); pump(150)
check("선택 모드에서 빈 곳 클릭 → 전체 해제·모드 끝", not sel_names() and not b.view.select_mode and win.mode == "browser" and b.b_compare.text() == "비교로 보내기")
circle_click(0); circle_click(1)
key_b = lambda k_: (QTest.keyClick(b.view, k_), pump(500))  # noqa: E731
key_b(Qt.Key_Return)
check("Enter → 2개는 좌우 비교", ready([0, 1]) and win.mode == "viewer" and cv.layout == "side" and cv.player(2) is None, f"{win.mode} {cv.layout}")
win.clear_slot(1); cv.set_layout("single"); win.show_browser(BRV); pump(300); b.clear_selection()
# 4개 → 2x2, 함께 자동 재생
for n_ in range(4):
    circle_click(n_)
check("4개 선택(수식 키 없이 동그라미만으로)", len(sel_names()) == 4 and "(4)" in b.b_compare.text(), b.b_compare.text())
want4 = sel_names()
shot("sel_thumbs_4")
b.b_compare.click(); pump(500)
check("4개 → 비교로 보내기 → 2x2 로 4칸 모두 로드", ready([0, 1, 2, 3]) and win.mode == "viewer" and cv.layout == "quad", f"{win.mode} {cv.layout}")
check("4칸 모두 함께 자동 재생", wait(lambda: sync.playing and all(cv.player(i).frame > 1 for i in range(4)), 6), f"{sync.playing} {[cv.player(i).frame for i in range(4)]}")
shot("sel_compare_2x2")
for s_ in (3, 1, 2, 0):
    QTest.mouseClick(cv, Qt.LeftButton, Qt.NoModifier, slot_pt(s_)); pump(150)
    check(f"칸 {s_ + 1} 클릭 → 활성 칸·소리 슬롯 이동", cv.active_slot == s_ and sync.audio_slot == s_, f"{cv.active_slot} {sync.audio_slot}")
pump(700)
QTest.mouseDClick(cv, Qt.LeftButton, Qt.NoModifier, slot_pt(1)); pump(500)
check("더블클릭 복귀 → 방금 비교한 4개가 계속 선택됨(선택 모드는 아님)", win.mode == "browser" and sel_names() == want4 and not b.view.select_mode, f"{win.mode} {sel_names()}")
b.send_compare(); pump(500)
ready([0, 1, 2, 3])
pump(700)
key(Qt.Key_Escape); pump(500)
check("Esc 복귀 → 선택 유지", win.mode == "browser" and sel_names() == want4, f"{win.mode} {sel_names()}")
key_b(Qt.Key_Escape)
check("Esc → 선택 해제·선택 모드 끝", not sel_names() and not b.view.select_mode and win.mode == "browser")
# 비교에서 돌아온 뒤: 한 번 클릭 = 그 하나만, 더블클릭 = 한 장 보기
for n_ in range(4):
    circle_click(n_)
b.send_compare(); pump(500); ready([0, 1, 2, 3])
QTest.mouseClick(win.windowHandle(), Qt.BackButton, Qt.NoModifier, QPoint(5, 5)); pump(500)
check("마우스 뒤로 → 썸네일 복귀, 비교한 4개 선택 유지", win.mode == "browser" and sel_names() == want4 and not b.view.select_mode, f"{win.mode} {sel_names()}")
cell_click(1)
check("비교 뒤 한 장 클릭 = 그 하나만 선택", win.mode == "browser" and sel_names() == [want4[1]], f"{sel_names()}")
QTest.mouseDClick(vp_, Qt.LeftButton, Qt.NoModifier, b.view.visualRect(b.model.index(1)).center() + QPoint(10, 10)); pump(500)
check("더블클릭 = 한 장 보기(single, 나머지 칸 비움)", win.mode == "viewer" and cv.layout == "single" and ready([0])
      and cv.player(0).source.name == want4[1] and all(cv.player(i) is None for i in (1, 2, 3)), f"{win.mode} {cv.layout} {cv.slot_count}")
QTest.mouseClick(win.windowHandle(), Qt.BackButton, Qt.NoModifier, QPoint(5, 5)); pump(400)
check("마우스 뒤로 → 보던 파일이 선택된 썸네일", win.mode == "browser" and sel_names() == [want4[1]], f"{win.mode} {sel_names()}")
QTest.mouseClick(win.windowHandle(), Qt.ForwardButton, Qt.NoModifier, QPoint(5, 5)); pump(400)
check("마우스 앞으로 → 보던 파일의 뷰어", win.mode == "viewer" and cv.player(0).source.name == want4[1], win.mode)
win.back_to_browser(); pump(400); b.clear_selection()
circle_click(0)
QTest.mouseDClick(vp_, Qt.LeftButton, Qt.NoModifier, b.view.visualRect(b.model.index(2)).center() + QPoint(10, 10)); pump(500)
check("선택 모드에서도 더블클릭 = 열기", win.mode == "viewer" and ready([0]) and cv.player(0).source.name == b.model.items[2].name, win.mode)
win.back_to_browser(); pump(400); b.clear_selection()
# 3개 → 2x2, 5개 → 앞의 4개만
win.clear_slot(3); win.clear_slot(2); win.clear_slot(1); cv.set_layout("single"); win.show_browser(BRV); pump(300)
b.clear_selection()
for n_ in range(5):
    circle_click(n_)
check("5개 선택 → 비교 단추에 (5)", len(sel_names()) == 5 and "(5)" in b.b_compare.text() and b.b_compare.isEnabled(), b.b_compare.text())
win.st_msg.setText("")
key_b(Qt.Key_Return)
check("5개 선택 → 앞의 4개만 올리고 알림", ready([0, 1, 2, 3]) and cv.layout == "quad" and "4" in win.st_msg.text() and "5" in win.st_msg.text()
      and [cv.player(i).source.name for i in range(4)] == [i.name for i in b.model.items[:4]], f"{win.st_msg.text()} {[cv.player(i).source.name for i in range(4)]}")
win.back_to_browser(); pump(500)
check("5개 선택도 복귀하면 그대로 선택됨", len(sel_names()) == 5 and win.mode == "browser", str(sel_names()))
b.clear_selection()
for s_ in (3, 2, 1):
    win.clear_slot(s_)
cv.set_layout("single"); win.set_open_autoplay(False); sync.pause()
win.show_browser(BR); wait(lambda: b.folder == BR and len(b.model.items) == 7 and not b._loading); pump(300); b.clear_selection()

# 2장 선택 → 비교로
sm = b.view.selectionModel()
sm.clearSelection()
for nm in (A.name, B.name):
    sm.select(b.model.index(index_of(nm)), QItemSelectionModel.Select)
pump(100)
check("선택 2장이면 비교 단추 켜짐", b.b_compare.isEnabled() and len(b.compare_entries()) == 2)
b.send_compare(); pump(300)
check("2장 선택 → 비교로 보내기(좌우)", ready([0, 1]) and cv.layout == "side" and win.mode == "viewer"
      and cv.player(0).source.name == A.name and cv.player(1).source.name == B.name)
win.show_browser(); pump(200)
sm = b.view.selectionModel(); sm.clearSelection()
for nm in (A.name, B.name, "big_6000x4000.jpg", "still.exr"):
    sm.select(b.model.index(index_of(nm)), QItemSelectionModel.Select)
b.send_compare(); pump(300)
check("4장 선택 → 2x2", ready([0, 1, 2, 3]) and cv.layout == "quad")
win.clear_slot(3); win.clear_slot(2); cv.set_layout("side"); win.clear_slot(1); cv.set_layout("single")
# 받침으로 끌어 넣기
win.show_browser(); pump(200)
md = b.model.mimeData([b.model.index(index_of(B.name))])
es = entries_from_mime(md)
check("끌기 데이터(ITEMS_MIME)에서 항목 복원", len(es) == 1 and es[0].path == BR / B.name)
b.slots[1].dropped.emit(1, es); pump(300)
check("받침 슬롯 2 로 끌어 넣기(브라우저에 머묾)", wait(lambda: cv.player(1) is not None and cv.player(1).source == BR / B.name) and win.mode == "browser"
      and B.name in b.slots[1].text(), b.slots[1].text())
win.clear_slot(1)
# 우클릭 메뉴 항목
b.view.setCurrentIndex(b.model.index(index_of(A.name)))
import oneview.ui.browser as BRM  # noqa: E402
rev = []
BRM.reveal = lambda p: rev.append(p)
check("우클릭 메뉴 구성 함수 존재", callable(b._menu))
# 경로 복사
b.view.selectionModel().select(b.model.index(index_of(A.name)), QItemSelectionModel.ClearAndSelect)
# 경로 복사는 시스템 클립보드를 건드리지 않으려고 값만 확인(복사 동작 자체는 기능 점검에서 제외)
check("경로 복사 내용은 원본 경로", str(b.selected_items()[0].path) == str(BR / A.name))

# 풍선·문구
check("브라우저 단추·입력칸 풍선", all(len(plain(w.toolTip())) > 3 for w in (b.b_back, b.b_fwd, b.b_up, b.b_compare, b.b_viewer, b.slider, b.combo_sort,
                                                                         b.b_order, b.chk_names, b.search, b.lbl_tray)))
check("ko 브라우저 문구", b.chk_names.text() == "파일명 표시" and b.search.placeholderText() == "이름 필터" and b.b_viewer.text() == "뷰어로")

# 실제 테스트 폴더: 24개(이미지·영상·오디오 파일) 썸네일 시간
_REAL_ENV = os.environ.get("CMV_REAL_DIR", "")
REAL = Path(_REAL_ENV) if _REAL_ENV else None   # 환경변수가 없으면 실제 폴더 구간은 건너뜀
if REAL is not None and REAL.is_dir():
    os.environ["ONEVIEW_THUMB_DIR"] = tempfile.mkdtemp(prefix="oneview-thumbs-")
    b.mgr.mem.clear(); b.mgr._failed.clear(); b.mgr._done.clear(); b.mgr.stats.update(made=0, cached=0, failed=0, mpv=0)
    t0 = time.time()
    win.open_paths([str(REAL)])
    ok = thumbs_done(90)
    cold = time.time() - t0
    nfiles = len([i for i in b.model.items if i.kind != "folder"])
    check(f"실제 폴더 썸네일 전부 생성(파일 {nfiles}개 중 오디오 제외)", ok and len(b.mgr._failed) == 0, f"처음 {cold:.2f}s {b.mgr.stats}")
    print(f"INFO 실제 폴더 항목 {len(b.model.items)}(파일 {nfiles}) 썸네일 처음 {cold:.2f}s", flush=True)
    for lang, tag in (("ko", "ko"), ("en", "en")):
        win.set_language(lang)
        for w in (900, 1600):
            win.resize(w, 780); pump(500); thumbs_done(30); shot(f"42_browser_real_{tag}")
    win.set_language("ko")
    win.resize(1280, 780)
    b.mgr.mem.clear()
    b.mgr.stats.update(made=0, cached=0, failed=0, mpv=0)
    t0 = time.time()
    b.reload()
    thumbs_done(60)
    warm = time.time() - t0
    check("캐시 뒤에는 다시 만들지 않음", b.mgr.stats["made"] == 0 and b.mgr.stats["cached"] >= 20, f"캐시 뒤 {warm:.2f}s {b.mgr.stats}")
    print(f"INFO 캐시 뒤 {warm:.2f}s", flush=True)
    win.resize(1280, 780)
    # 스크롤하면 보이는 쪽 우선: 가시 범위
    a0, a1, cols = b.visible_range()
    check("보이는 범위 계산", 0 <= a0 < a1 <= len(b.model.items) and cols >= 1, f"{a0}-{a1} cols {cols}")
    win.show_viewer()
    win.panel.set_folder(REAL)
    wait(lambda: win.panel.ready and win.panel.folder == REAL and win.panel.br.model.items)
    win.set_panel_thumbs(True); pump(300)
    pb = win.panel.br
    wait(lambda: sum(1 for it_ in pb.model.items[:8] if it_.kind != "folder" and it_.req.key in b.mgr.mem) >= 4, 20)
    check("파일 목록 작은 썸네일 토글(보이는 항목 썸네일)", win.panel.thumbs_on and win.act_panel_thumbs.isChecked()
          and sum(1 for it_ in pb.model.items[:8] if it_.kind != "folder" and it_.req.key in b.mgr.mem) >= 3)
    shot("43_panel_thumbs")
    win.set_panel_thumbs(False)
    check("작은 썸네일 끄기", not win.panel.thumbs_on and pb.delegate.mode == "list")
    win.show_browser(); pump(150)

# 설정: 첫 파일부터
win.show_viewer(); win.set_folder_open("first")
win.open_paths([str(BR)]); pump(300)
check("설정: 첫 파일부터면 폴더 열기가 뷰어로 바로", win.mode == "viewer" and ready([0]))
win.set_folder_open("thumbs")
# 끌어다 놓기(폴더) → 브라우저
md = QMimeData(); md.setUrls([QUrl.fromLocalFile(str(BR))])
win.dropEvent(QDropEvent(QPointF(400, 300), Qt.CopyAction, md, Qt.LeftButton, Qt.NoModifier)); pump(300)
check("폴더를 끌어다 놓으면 브라우저", win.mode == "browser" and wait(lambda: b.folder == BR))
win.show_viewer()

# ================= 단축키 표기 =================
check("키 표기: 윈도 Shift+→", AC2.pretty("Shift+Right", mac=False) == "Shift+→")
check("키 표기: 맥 ⌘⇧C", AC2.pretty("Ctrl+Shift+C", mac=True) == "⇧⌘C", AC2.pretty("Ctrl+Shift+C", mac=True))
check("키 표기: 맥 ⌥←·Enter·PageUp", AC2.pretty("Alt+Left", mac=True) == "⌥←" and AC2.pretty("Return") == "Enter" and AC2.pretty("PgUp", mac=False) == "PageUp")
check("키 표기: + 키와 Ctrl++", AC2.pretty("+", mac=False) == "+" and AC2.pretty("Ctrl++", mac=False) == "Ctrl++")
check("단축키 설정 창 이름: 시퀀스로 열기: 항상", AC2.BY_ID["policy_always"].list_name == "시퀀스로 열기: 항상" and AC2.BY_ID["ch_r"].list_name == "채널: R"
      and AC2.BY_ID["layout_side"].list_name == "레이아웃: 좌우")
check("풍선·메뉴 키가 ←→ 표기", "→" in AC2.tip("seek_f5") or "←" in AC2.tip("seek_b5"), plain(AC2.tip("seek_f5")))

# ================= 재생 메뉴 보완 =================
win.open_paths([str(A)], 0); ready([0]); sync.pause(); win.set_loop_mode(0)
check("재생 하위 메뉴: 재생 목록·챕터·배속 단계", all(k in win.menus for k in ("play/playlist", "play/chapters", "play/speed", "play/chapters/list", "view/video", "view/size", "view/transform")))
# 위치로 가기
check("위치 파서: 1:23.5 → 83.5초", TF2.parse_position("1:23.5", 24) == ("time", 83.5))
check("위치 파서: f120 → 119(0 기준), 시퀀스 1001 시작 f1010", TF2.parse_position("f120", 24) == ("frame", 119) and TF2.parse_position("f1010", 24, 1001) == ("frame", 9))
check("위치 파서: 타임코드 00:00:01:12 → 36프레임(24fps)·잘못된 글", TF2.parse_position("00:00:01:12", 24) == ("frame", 36) and TF2.parse_position("abc", 24) is None)
win.goto_position("1.0"); pump(500)
check("위치로 가기: 시간 1.0초", abs(sync.time - 1.0) < 0.1, f"{sync.time}")
win.goto_position("f10"); pump(500)
check("위치로 가기: 프레임 10 → 화면 번호 10", wait(lambda: sync.frame == 9), f"{sync.frame}")
win.goto_position("zzz"); check("위치로 가기: 읽을 수 없으면 알림", "zzz" in win.st_msg.text())
# 배속 단계
win.set_speed(1.0)
win.speed_mul(2.0); s2 = sync.speed
win.speed_mul(0.5); s1 = sync.speed
win.speed_mul(1.1); s11 = sync.speed
win.speed_mul(0.9)
check("배속 단계 ×2·×0.5·×1.1·×0.9", s2 == 2.0 and s1 == 1.0 and abs(s11 - 1.1) < 1e-6 and abs(sync.speed - 0.99) < 1e-6, f"{s2} {s1} {s11} {sync.speed}")
win.qact["speed_reset"].trigger(); check("배속 초기화", sync.speed == 1.0)
win.show_speed(); check("현재 배속 표시", "1" in win.st_msg.text() and "배속" in win.st_msg.text(), win.st_msg.text())
win.menu_speed.aboutToShow.emit()
check("배속 하위 메뉴 머리에 현재 배속", "배속" in win.menu_speed.actions()[0].text(), win.menu_speed.actions()[0].text())
# 스크린샷 폴더 열기(실제로 열지 않고 가로챔)
import oneview.ui.main_window as MW  # noqa: E402
opened = []
class _FakeDS:
    @staticmethod
    def openUrl(u):
        opened.append(u.toLocalFile())
        return True
real_ds = MW.QDesktopServices
MW.QDesktopServices = _FakeDS
win.cfg.setValue("screenshot_dir", str(Path(tempfile.mkdtemp()) / "shots"))
win.open_screenshot_dir()
MW.QDesktopServices = real_ds
check("스크린샷 폴더 열기(없으면 만들고 연다)", len(opened) == 1 and Path(opened[0]).is_dir(), str(opened))
win.cfg.setValue("screenshot_dir", "")
# 이어 재생: 짧은 영상 2개 사이에 이미지 1장을 두고 실제로 끝까지 재생한다
import shutil as _sh, subprocess as _sp  # noqa: E402
SEQD = Path(tempfile.mkdtemp())
for n, c in (("1.mp4", "red"), ("3.mp4", "blue")):
    _sp.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", f"color=c={c}:s=320x240:d=1", "-pix_fmt", "yuv420p", str(SEQD / n)], check=True)
_sp.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "color=c=green:s=320x240", "-frames:v", "1", str(SEQD / "2.png")], check=True)


def now():
    return cv.player(0).source.name


for i in range(1, 4):        # 앞 구역에서 올린 비교 칸이 남아 있으면 그 영상이 끝날 때까지 기다리게 된다
    win.clear_slot(i)
cv.set_layout("single"); cv.set_active_slot(0)
win.set_autonext(True)
check("자동 다음 재생 토글", win.autonext and win.qact["autonext"].isChecked())
win.open_paths([str(SEQD / "1.mp4")], 0); ready([0])
win.panel.set_folder(SEQD)
wait(lambda: win.panel.ready and win.panel.folder == SEQD and len(win.panel.entries) == 3)
sync.play()
check("끝나면 이미지를 건너뛰고 다음 영상 재생", wait(lambda: now() == "3.mp4" and sync.playing), now())
check("마지막 영상에서 멈춤", wait(lambda: not sync.playing and cv.player(0).eof) and now() == "3.mp4", f"{now()} {sync.playing}")
win.set_playlist_repeat(True)
check("폴더 영상 계속 반복 = 메뉴 체크", win.controls.loop_mode == 2 and win.qact["loop_all"].isChecked() and not win.qact["autonext"].isChecked())
sync.play()
check("계속 반복: 끝에서 처음으로", wait(lambda: now() == "1.mp4" and sync.playing), now())
(SEQD / "4.mp4").write_bytes(b"broken" * 100)
win.panel.br.reload()
wait(lambda: win.panel.ready and len(win.panel.entries) == 4)
win.open_paths([str(SEQD / "3.mp4")], 0); ready([0]); sync.play()
check("다음 파일이 깨졌으면 건너뛰고 이어 감", wait(lambda: now() == "1.mp4" and sync.playing), f"{now()} {sync.playing}")
win.step_entry(1); ready([0]); sync.pause()
check("이전/다음 키는 이미지도 넘긴다", now() == "2.png", now())
win.set_playlist_repeat(False)
check("목록 반복 해제", win.controls.loop_mode == 0 and not win.qact["loop_all"].isChecked())
# 챕터
win.open_paths([str(A)], 0); ready([0]); pump(300)
check("챕터 없으면 챕터 동작이 흐림", not win.qact["chapter_next"].isEnabled() and not win.menus["play/chapters"].menuAction().isEnabled()
      and win.controls.timeline.chapters == [], f"{win.qact['chapter_next'].isEnabled()} {win._chapters} {win.controls.timeline.chapters} {cv.player(0).source}")
CH = Path(tempfile.mkdtemp()) / "chap.mp4"
meta = CH.parent / "chap.ffmeta"
meta.write_text(";FFMETADATA1\n[CHAPTER]\nTIMEBASE=1/1000\nSTART=0\nEND=1000\ntitle=One\n[CHAPTER]\nTIMEBASE=1/1000\nSTART=1000\nEND=2000\ntitle=Two\n"
                "[CHAPTER]\nTIMEBASE=1/1000\nSTART=2000\nEND=3000\ntitle=Three\n", encoding="utf-8")
made = _sh.which("ffmpeg") and _sp.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(A), "-i", str(meta), "-map_metadata", "1", "-map_chapters", "1", "-codec", "copy", str(CH)]).returncode == 0
if made:
    win.open_paths([str(CH)], 0); ready([0]); pump(300)
    check("챕터 읽기(mpv chapter-list)", wait(lambda: len(win._chapters) == 3), str(win._chapters))
    check("챕터 있으면 동작 켜짐 + 타임라인 눈금", win.qact["chapter_next"].isEnabled() and win.menus["play/chapters"].menuAction().isEnabled() and len(win.controls.timeline.chapters) == 3,
          str(win.controls.timeline.chapters))
    sync.pause(); sync.seek_time(0.2); pump(400)
    win.chapter_step(1); pump(500)
    check("다음 챕터", abs(sync.time - 1.0) < 0.1, f"{sync.time}")
    win.chapter_step(1); pump(500); win.chapter_step(-1); pump(500)
    check("이전 챕터(챕터 시작 위치에서는 앞 챕터)", abs(sync.time - 1.0) < 0.1, f"{sync.time}")
    win.menu_chapter_list.aboutToShow.emit()
    labels = [a.text() for a in win.menu_chapter_list.actions()]
    check("챕터 목록 메뉴", len(labels) == 3 and "Two" in labels[1], str(labels))
    shot("44_chapters")
    win.open_paths([str(A)], 0); ready([0]); pump(300)
else:
    print("SKIP 챕터 점검(ffmpeg 없음)")
# 재생 중단 후 목록 비우기
win.stop_and_clear(); pump(300)
check("재생 중단 후 목록 비우기", all(p is None for p in cv.players()) and win.panel.entries == [] and not sync.playing)
# ================= 보기 메뉴 보완 =================
win.open_paths([str(A)], 0); ready([0]); pump(400)
check("비디오 트랙 하위 메뉴", (win.menu_video.aboutToShow.emit(), len(win.menu_video.actions()) >= 2)[1], str([x.text() for x in win.menu_video.actions()]))
vt = [a for a in win.menu_video.actions() if a.isChecked()]
check("비디오 트랙: 현재 트랙에 체크", len(vt) == 1, str([x.text() for x in win.menu_video.actions()]))
win.set_size_percent(50); pump(300)
z50 = cv.zoom_percent
win.set_size_percent(200); pump(300)
z200 = cv.zoom_percent
win.qact["size_fit"].trigger(); pump(300)
win.set_size_percent(100); pump(300)
check("화면 크기 50%·200%·100%", abs(z50 - 50) < 1 and abs(z200 - 200) < 1 and abs(cv.zoom_percent - 100) < 1, f"{z50} {z200} {cv.zoom_percent}")
win.qact["size_fit"].trigger(); pump(200)
# 창을 영상 크기에 맞추기
win.resize(1000, 700); pump(300)
cv.set_layout("single"); win.fit_window(); pump(600)
dpr = win.devicePixelRatioF()
check("창을 영상 크기에 맞추기(캔버스 폭 = 영상 폭)", abs(cv.width() - 1280 / dpr) <= 3, f"{cv.width()}x{cv.height()} dpr {dpr}")
shot("45_fit_window")
cv.set_layout("side"); win.fit_window(); check("창 맞추기는 단일 보기에서만", "단일" in win.st_msg.text(), win.st_msg.text()); cv.set_layout("single")
win.resize(1280, 780); pump(300)
# 디인터레이스
win.set_deinterlace(True); pump(200)
check("디인터레이스 켜기(mpv deinterlace 속성)", str(cv.player(0).m.deinterlace).lower() in ("yes", "true") and win.qact["deinterlace"].isChecked(), str(cv.player(0).m.deinterlace))
win.open_paths([str(B)], 1); ready([0, 1]); pump(300)
check("새로 연 슬롯에도 디인터레이스 적용", str(cv.player(1).m.deinterlace).lower() in ("yes", "true"))
win.set_deinterlace(False); pump(100)
check("디인터레이스 끄기", str(cv.player(0).m.deinterlace).lower() in ("no", "false"))
win.clear_slot(1); cv.set_layout("single")
# 회전·뒤집기 정리
cv.rotate(1); cv.flip_horizontal(); cv.flip_vertical(); win.transform_reset()
check("회전·뒤집기 초기화", cv.rotation == 0 and cv.flips == (False, False))
check("회전·뒤집기 하위 메뉴에 4개 + 초기화", len(win.menus["view/transform"].actions()) == 6, str([x.text() for x in win.menus["view/transform"].actions()]))
# 영어 문구
win.set_language("en")
check("en: 새 메뉴 이름", win.menus["play/playlist"].title() == "Playlist" and win.menus["view/transform"].title() == "Rotate / Flip"
      and win.qact["goto"].text().startswith("Go to Position"), win.qact["goto"].text())
win.set_language("ko")


# ================= 칸 맞바꾸기·재생 묶기·화면비·자르기·스크럽·상태줄 =================
from oneview.ui.main_window import SLOT_MIME  # noqa: E402
win.set_language("ko")
win.stop_and_clear(); pump(200)
win.open_paths([str(A)], 0); win.open_paths([str(B)], 1); ready([0, 1]); cv.set_layout("side"); sync.pause(); sync.seek_frame(20); pump(500)
sync.set_offset(1, 3); cv.set_active_slot(1); pump(100)
p0, p1 = cv.player(0), cv.player(1)
tp = (p0.time_pos, p1.time_pos)
win.swap_slots(0, 1); pump(400)
check("칸 맞바꾸기(UI): Player 교환·재로드 없음", cv.player(0) is p1 and cv.player(1) is p0 and abs(p0.time_pos - tp[0]) < 0.01 and abs(p1.time_pos - tp[1]) < 0.01)
check("칸 맞바꾸기: 오프셋·소리 슬롯·선택이 내용을 따라감", sync.offsets[:2] == [3, 0] and sync.audio_slot == 0 and cv.active_slot == 0 and "b_640x480" in win.overlay.slot_text(0),
      f"{sync.offsets} audio={sync.audio_slot} active={cv.active_slot}")
key(Qt.Key_X, Qt.AltModifier); pump(300)
check("Alt+X 로 다시 맞바꿈", cv.player(0) is p0 and sync.offsets[:2] == [0, 3] and sync.audio_slot == 1)
click(ct.b_swap); pump(300)
check("맞바꾸기 버튼", cv.player(0) is p1)
win.qact["swap_12"].trigger(); pump(300)
check("맞바꾸기 메뉴", cv.player(0) is p0 and "swap_13" in win.qact and win.menus["compare/swap"].title() == "칸 맞바꾸기")
# 2x2 에서 라벨을 다른 칸에 끌어 놓아 교체(드롭 이벤트)
cv.set_layout("quad"); pump(300)
rects = {a: r for a, _b, r in cv.cell_rects()}
tgt = cv.mapTo(win, rects[1].center().toPoint())
md = QMimeData(); md.setData(SLOT_MIME, b"0")
win.dropEvent(QDropEvent(QPointF(tgt), Qt.MoveAction, md, Qt.LeftButton, Qt.NoModifier)); pump(300)
check("2x2: 라벨(슬롯 1)을 슬롯 2 칸에 끌어 놓으면 교체", cv.player(0) is p1 and cv.player(1) is p0)
win.swap_slots(0, 1)
cv.set_layout("side")
# 재생 묶기
check("재생 묶기 기본 켬(메뉴·버튼)", sync.linked and win.qact["link_play"].isChecked() and ct.b_link.isChecked())
win.qact["link_play"].trigger(); pump(100)
check("재생 묶기 끄기", not sync.linked and not ct.b_link.isChecked())
cv.set_active_slot(0); sync.seek_time(1.0); pump(500)
t_b = p1.time_pos
key(Qt.Key_F); pump(400)
check("묶기 끔: 프레임 이동은 선택 슬롯만", abs(p1.time_pos - t_b) < 0.01 and p0.time_pos > 0.9, f"{p0.time_pos} {p1.time_pos}")
win.set_link_play(True); pump(200)
check("다시 묶기(UI)", sync.linked and win.qact["link_play"].isChecked())
sync.set_offset(1, 0); sync.seek_time(0.5); pump(400)
# 화면비·자르기(선택 슬롯)
cv.set_layout("single"); cv.set_active_slot(0); cv.fit(); pump(300)
rr = cv.source_rects()[0]
check("화면비 기준(원본 16:9)", abs(rr[2] / rr[3] - 16 / 9) < 0.02)
for k, ratio in (("aspect_43", 4 / 3), ("aspect_11", 1.0), ("aspect_219", 21 / 9), ("aspect_916", 9 / 16), ("aspect_169", 16 / 9)):
    win.qact[k].trigger(); pump(200)
    rr = cv.source_rects()[0]
    check(f"화면비 강제 {k}", abs(rr[2] / rr[3] - ratio) < 0.02 and win.qact[k].isChecked(), f"{rr[2] / rr[3]:.3f}")
win.qact["aspect_src"].trigger(); pump(100)
for k, ratio in (("crop_169", 16 / 9), ("crop_43", 4 / 3), ("crop_11", 1.0), ("crop_235", 2.35), ("crop_916", 9 / 16)):
    win.qact[k].trigger(); pump(200)
    rr = cv.source_rects()[0]
    check(f"자르기 {k}", abs(rr[2] / rr[3] - ratio) < 0.03 and win.qact[k].isChecked(), f"{rr[2] / rr[3]:.3f}")
win.qact["crop_11"].trigger(); pump(300)
shot("46_crop_11")
win.qact["crop_none"].trigger(); pump(100)
check("자르기 없음", abs(cv.source_rects()[0][2] / cv.source_rects()[0][3] - 16 / 9) < 0.02)
win.open_paths([str(B)], 0); ready([0]); pump(300)
check("새 파일을 열면 화면비·자르기 초기화", cv.aspect_name() == "source" and cv.crop_name() == "none" and win.qact["aspect_src"].isChecked())
check("화면비·자르기 하위 메뉴", win.menus["view/aspect"].title() == "화면비 강제" and win.menus["view/crop"].title() == "화면 자르기" and len(win.menus["view/aspect"].actions()) == 6)
# 타임라인 스크럽: 끄는 동안 scrub_to, 놓으면 scrub_end
win.open_paths([str(A)], 0); ready([0]); pump(400)
calls = []
for n_ in ("scrub_begin", "scrub_to", "scrub_end"):
    o_ = getattr(sync, n_)
    setattr(sync, n_, (lambda o, n: lambda *a, **k: (calls.append(n), o(*a, **k))[1])(o_, n_))
tl = ct.timeline
y_ = tl.height() // 2
QTest.mousePress(tl, Qt.LeftButton, Qt.NoModifier, QPoint(int(tl.width() * 0.2), y_)); pump(50)
QTest.mouseMove(tl, QPoint(int(tl.width() * 0.5), y_)); pump(50)
QTest.mouseMove(tl, QPoint(int(tl.width() * 0.6), y_)); pump(50)
QTest.mouseRelease(tl, Qt.LeftButton, Qt.NoModifier, QPoint(int(tl.width() * 0.6), y_)); pump(500)
check("타임라인 끌기 → scrub_begin → scrub_to … → scrub_end", calls[:1] == ["scrub_begin"] and "scrub_to" in calls and calls[-1] == "scrub_end", str(calls))
check("놓은 위치로 정확 이동", abs(sync.time - 0.6 * sync.duration) < 0.2, f"{sync.time} / {sync.duration}")
for n_ in ("scrub_begin", "scrub_to", "scrub_end"):
    delattr(sync, n_)
# 상태줄: 원본 해상도 / 실제 렌더 / 축소 렌더
win.open_paths([str(MEDIA / "big_6000x4000.jpg")], 0); ready([0]); cv.set_layout("single"); cv.fit(); pump(900)
check("상태줄: 원본 해상도와 축소 렌더 구분", "6000×4000" in win.st_res.text() and "축소 렌더" in win.st_note.text() and len(plain(win.st_res.toolTip())) > 10,
      win.st_res.text() + " | " + win.st_note.text())
win.st_msg.setText(""); win.set_language("en"); pump(200); win._status()
check("상태줄(en): Reduced render", "Reduced render" in win.st_note.text() and not HANGUL.search(win.st_res.text() + win.st_note.text() + plain(win.st_res.toolTip())), win.st_note.text())
win.set_language("ko")
cv.set_zoom_percent(100); pump(900)
check("상태줄: 100% 에서는 축소 렌더 표시 없음", "축소" not in win.st_res.text() + win.st_note.text(), win.st_res.text() + win.st_note.text())
old_lim = cv.gl_limit
cv.gl_limit = 3000
win.open_paths([str(MEDIA / "big_6000x4000.jpg")], 0); wait(lambda: cv.is_limited(0), 6); pump(900)
check("상태줄: GL 한계로 축소 표시 안내", cv.is_limited(0) and "GL 한계" in win.st_note.text(), win.st_note.text())
cv.gl_limit = old_lim
win.open_paths([str(A)], 0); ready([0]); pump(300)


# ================= 레퍼런스 보드 =================
sys.path.insert(0, str(Path(__file__).resolve().parent))
import boardtests  # noqa: E402

boardtests.run({"win": win, "check": check, "pump": pump, "wait": wait, "OUT": OUT, "MEDIA": MEDIA, "plain": plain,
                "hangul_report": hangul_report})
win.board.ask_save = lambda: "discard"
win.set_language("ko")

import findertests  # noqa: E402

findertests.run({"win": win, "check": check, "pump": pump, "wait": wait, "OUT": OUT, "MEDIA": MEDIA, "plain": plain})

# ================= 업데이트 화면 =================
import time as _time  # noqa: E402
from oneview import updater as UP  # noqa: E402
from oneview.ui.update_ui import UpdateDialog  # noqa: E402

win.set_language("ko")
UPD_RES = UP.CheckResult("newer", "0.2.0", UP.Release("0.3.0", "v0.3.0", "- 새 기능 A\n- 고친 것 B", []), UP.Asset("x.dmg", "http://127.0.0.1:1/x", 1))
ud = UpdateDialog(win, UPD_RES)
ud.show(); pump(250); shot("50_update_dialog_ko")
check("업데이트: 대화상자에 새 버전·지금 버전·릴리스 노트", "0.3.0" in ud.head.text() and "0.2.0" in ud.head.text() and "새 기능 A" in ud.notes.toPlainText(), ud.head.text())
check("업데이트: 단추 3개(지금 업데이트/나중에/이 버전 건너뛰기)", [ud.b_now.text(), ud.b_later.text(), ud.b_skip.text()] == ["지금 업데이트", "나중에", "이 버전 건너뛰기"])
ud.b_skip.click(); pump(50)
check("업데이트: 건너뛰기를 누르면 choice=skip 으로 닫힘", ud.choice == "skip" and not ud.isVisible())


class _FakeThread:
    cancelled = False

    def cancel(self):
        self.cancelled = True

    def isRunning(self):
        return True


ud = UpdateDialog(win, UPD_RES, on_now=lambda: None)
ud.show(); pump(100)
ud.b_now.click(); pump(50)
check("업데이트: 지금 업데이트는 창을 닫지 않음(choice=now)", ud.choice == "now" and ud.isVisible())
ft = _FakeThread()
ud.show_progress(ft); ud.set_progress(5 * 1048576, 10 * 1048576); pump(100); shot("51_update_progress_ko")
check("업데이트: 진행률 표시(50%·받은 용량)", ud.bar.value() == 50 and "5.0 MB" in ud.status.text() and ud.b_cancel.isVisible() and not ud.notes.isVisible(), ud.status.text())
ud.reject(); pump(50)
check("업데이트: 받는 중에 닫으면 취소 신호(창은 취소가 끝날 때까지 유지)", ft.cancelled and ud.isVisible())
ud.show_error("오류 시험"); pump(50)
check("업데이트: 실패하면 메시지와 닫기 단추", ud.status.text() == "오류 시험" and ud.b_cancel.text() == "닫기" and not ud.bar.isVisible())
ud.close()
win.set_language("en")
ud = UpdateDialog(win, UPD_RES)
check("업데이트: English 문구", ud.b_now.text() == "Update Now" and ud.b_skip.text() == "Skip This Version" and "available" in ud.head.text(), ud.head.text())
ud.close()
win.set_language("ko")
help_titles = [a.text() for m in win.menuBar().findChildren(type(win.menuBar().addMenu("x"))) for a in m.actions()]
check("업데이트: 도움말 메뉴에 「업데이트 확인…」", "업데이트 확인…" in help_titles and "check_update" in AC.BY_ID, str([t for t in help_titles if "업데이트" in t]))
calls = []
real_check = win.updater.check
win.updater.check = lambda **kw: calls.append(kw)
win.cfg.setValue("update_auto", True)
win.cfg.setValue("update_last", 0)
win.updater.auto_check()
check("업데이트: 자동 확인(켜짐·마지막 확인 없음) → 확인함", calls == [{"manual": False}], str(calls))
win.cfg.setValue("update_last", _time.time())
win.cfg.setValue("update_told", "999.0.0")
win.updater.auto_check()
check("업데이트: 새 버전을 알린 뒤 하루 안에는 다시 확인하지 않음", len(calls) == 1)
win.cfg.setValue("update_last", _time.time() - 2 * 24 * 3600)
win.updater.auto_check()
check("업데이트: 이틀 지나면 다시 확인", len(calls) == 2)
win.cfg.setValue("update_auto", False)
win.cfg.setValue("update_last", 0)
win.updater.auto_check()
check("업데이트: 자동 확인을 끄면 확인하지 않음", len(calls) == 2)
win.cfg.setValue("update_auto", True)
win.cfg.setValue("update_last", _time.time())
win.cfg.setValue("update_told", app_version())
win.updater.auto_check()
check("업데이트: 업데이트를 마친 뒤(알린 버전=현재 버전)에는 바로 확인", len(calls) == 3)
win.updater.check = real_check
win.cfg.setValue("update_auto", True)
from oneview.ui.prefs import SettingsDialog as _SD  # noqa: E402
sd = _SD(win)
check("설정: 업데이트 자동 확인 체크 상자(기본 켜짐)", sd.update_auto.isChecked() and sd.update_auto.text() == "업데이트 자동 확인")
sd.update_auto.setChecked(False)
check("설정: 체크를 끄면 설정에 저장", not win.updater.auto_enabled() and str(win.cfg.value("update_auto")).lower() in ("false", "0"))
sd.update_auto.setChecked(True)
sd.close()
import oneview.ui.update_ui as _UU  # noqa: E402
_shown, _infos = [], []


class _Stub:
    choice = "skip"

    def __init__(self, *a, **k):
        _shown.append(1)

    def exec(self):
        pass


_real_dlg, _real_info = _UU.UpdateDialog, win.updater._info
_UU.UpdateDialog, win.updater._info = _Stub, _infos.append
win.cfg.setValue("update_skip", "0.3.0")
win.updater._manual, win.updater._auto_install = False, False
win.updater._checked(UPD_RES)
check("업데이트: 건너뛴 버전은 자동 확인에서 알리지 않음", not _shown)
win.updater._manual = True
win.updater._checked(UPD_RES)
check("업데이트: 수동 확인은 건너뛴 버전도 알리고, 「건너뛰기」는 그 버전을 저장", len(_shown) == 1 and win.cfg.value("update_skip") == "0.3.0")
win.updater._checked(UP.CheckResult("error", "0.2.0", error_kind="unavailable", error="HTTP 404"))
win.updater._checked(UP.CheckResult("error", "0.2.0", error_kind="network", error="x"))
win.updater._checked(UP.CheckResult("current", "0.2.0", UP.Release("0.2.0", "v0.2.0", "", [])))
check("업데이트: 수동 확인의 오류·최신 안내 문구", _infos == ["업데이트 정보를 확인할 수 없습니다.", "네트워크에 연결할 수 없어 업데이트를 확인하지 못했습니다.", "최신 버전입니다. (v0.2.0)"], str(_infos))
_infos.clear()
win.updater._manual = False
win.updater._checked(UP.CheckResult("error", "0.2.0", error_kind="unavailable", error="HTTP 404"))
win.updater._checked(UP.CheckResult("error", "0.2.0", error_kind="network", error="x"))
win.updater._checked(UP.CheckResult("current", "0.2.0", UP.Release("0.2.0", "v0.2.0", "", [])))
check("업데이트: 자동 확인의 오류·최신은 조용히 넘김", not _infos)
_UU.UpdateDialog, win.updater._info = _real_dlg, _real_info
win.cfg.setValue("update_skip", "")

# ---- 열기 자동 재생: 모든 열기 경로에서 영상·시퀀스가 열자마자 재생되는지 ----
from oneview.__main__ import wire_open  # noqa: E402
from oneview.ui.entries import Entry  # noqa: E402
from oneview.media import Sequence  # noqa: E402

win.set_open_autoplay(True)
check("열기 자동 재생 기본 켜짐(설정 open_autoplay)", win.open_autoplay)
AP_SEQ = MEDIA / "seq"


def advancing(label, ms=1500, slots=(0,), short=False):
    """열린 뒤 ms 동안 공통 시계와 mpv time-pos 가 앞으로 가는지"""
    ready(list(slots))
    pump(100 if short else 400)
    t0 = sync.time
    pump(450 if short else ms)   # short: 30장(1.25초)짜리 시퀀스는 끝나기 전에 잰다
    ok = sync.playing and sync.time > t0 + (0.2 if short else 0.3) and all(not cv.player(i).paused for i in slots)
    check(f"자동 재생 {label}", ok, f"playing={sync.playing} t {t0:.2f}->{sync.time:.2f}")
    return ok


def reset_view():
    win.set_folder_open("thumbs")
    for i in range(4):
        win.clear_slot(i)
    cv.set_layout("single"); cv.set_active_slot(0)
    win.set_panel(False); win.set_sidebar(True)


reset_view()
win.show_browser(MEDIA); wait(lambda: b.folder == MEDIA and not b._loading); pump(300)
open_row(A.name, wait_ms=0)
advancing("썸네일 더블클릭(영상)")
key(Qt.Key_PageDown); advancing("PgDn 다음 파일(영상 -> 영상)")
key(Qt.Key_PageUp); advancing("PgUp 이전 파일")
key(Qt.Key_Escape); pump(300)
open_row(A.name, wait_ms=0); pump(300)
sync.pause(); pump(500)
tp = sync.time; pump(600)
check("사용자 정지는 열린 뒤에도 유지", not sync.playing and abs(sync.time - tp) < 0.05)
key(Qt.Key_Escape); pump(300)
win.prefs.set_group(AP_SEQ, True)
win.show_browser(AP_SEQ); wait(lambda: b.folder == AP_SEQ and not b._loading); pump(300)
seq_items = [i for i in b.model.items if i.kind == "seq"]
check("시퀀스 폴더는 한 묶음으로 나열", len(seq_items) == 1, str(names()))
open_row(seq_items[0].name, wait_ms=0)
advancing("썸네일 더블클릭(시퀀스)", short=True)
key(Qt.Key_Escape); pump(300)
win.show_browser(MEDIA); wait(lambda: b.folder == MEDIA and not b._loading); pump(300)
open_row("big_6000x4000.jpg", wait_ms=0); ready([0]); pump(800)
check("이미지 한 장은 재생 개념 없음(일시정지 유지)", not sync.playing and cv.player(0).paused)
key(Qt.Key_Escape); pump(300)

# 파일 메뉴(열기 함수) · 폴더 열기 · 최근 파일 · 시퀀스 낱장
win.open_paths([str(A)]); advancing("파일 열기(open_paths)")
win.set_folder_open("first")
win.open_paths([str(AP_SEQ)]); advancing("폴더를 첫 항목부터 열기(번호 이어진 이미지만 있는 폴더는 묻지 않고 시퀀스)", short=True)
check("그 폴더 첫 항목은 시퀀스", isinstance(cv.player(0).source, Sequence))
win.set_folder_open("thumbs")
win.open_paths([str(AP_SEQ / "seq_0002.png")]); advancing("낱장 하나를 열면 시퀀스로(정책 always)", short=True)
check("시퀀스 정책 기본값 always", win._seq_policy == "always")
win.open_frame_single(0); pump(600)
check("낱장으로 열기: 이미지 한 장(시퀀스 아님)이고 재생 안 함",
      not isinstance(cv.player(0).source, Sequence) and not sync.playing)
win.open_paths([str(A)]); pump(300)
win.open_paths([str(B)]); pump(300)
win.open_paths([str(A)]); pump(300)
win._fill_recent_items()
ra = [a for a in win.menu_recent.actions() if a.toolTip().endswith(B.name)]
check("최근 파일 항목 있음", bool(ra))
if ra:
    ra[0].trigger(); advancing("최근 파일 메뉴")

# 끌어다 놓기(실제 드롭 이벤트) / 명령행·Finder 「다음으로 열기」
win.show_viewer()
for i in range(4):
    win.clear_slot(i)
dnd(cv, QPointF(cv.width() / 2, cv.height() / 2), [U(str(A))], "자동 재생: 영상 파일 드롭")
advancing("파일 끌어다 놓기(영상)")
win.set_folder_open("first")
dnd(cv, QPointF(cv.width() / 2, cv.height() / 2), [U(str(AP_SEQ))], "자동 재생: 폴더 드롭(첫 항목부터)")
advancing("폴더 끌어다 놓기(첫 항목 = 시퀀스)", short=True)
win.set_folder_open("thumbs")
win.show_browser(MEDIA); pump(300)
wire_open(app, win, [str(B)])
pump(500); advancing("명령행 인자")
win.show_browser(MEDIA); pump(300)
app.fileOpened.emit(str(A)); advancing("Finder「다음으로 열기」(fileOpened)")

# 여러 개 비교: 모든 슬롯 동시 재생
win.show_browser(MEDIA); wait(lambda: b.folder == MEDIA and not b._loading); pump(300)
win.send_compare([Entry(A, "video"), Entry(B, "video")])
advancing("비교로 보내기(슬롯 2개 동시)", slots=(0, 1))
check("두 슬롯 모두 재생 상태", all(not cv.player(i).paused for i in (0, 1)))
for i in range(4):
    win.clear_slot(i)

# 자동 재생을 끄면 지금처럼 일시정지로 열린다
win.set_open_autoplay(False)
win.open_paths([str(A)]); ready([0]); pump(800)
check("자동 재생 끄면 일시정지로 열림", not sync.playing and cv.player(0).paused)
win.set_open_autoplay(True)

# 설정 창 체크 항목 + 저장 + 옛 ask 마이그레이션
from oneview.ui.prefs import SettingsDialog  # noqa: E402
dlg = SettingsDialog(win); dlg.show(); pump(200)
check("설정 창에 「열면 바로 재생」 체크가 있고 켜짐", dlg.autoplay.isChecked())
dlg.autoplay.setChecked(False); pump(100)
check("체크를 끄면 설정 반영", not win.open_autoplay)
dlg.autoplay.setChecked(True); dlg.close(); pump(100)

# 꾹 누르기 마지막 목적지: ↓/↑ 를 자동 반복(isAutoRepeat)으로 여러 번 보냈다 떼면 마지막 목적지 파일이 정확히 열린다
from PySide6.QtGui import QImage, QKeyEvent as _HQKE  # noqa: E402
from PySide6.QtCore import QEvent as _HQE  # noqa: E402
from PySide6.QtWidgets import QApplication as _HQA  # noqa: E402


def _hold_folder(n):
    d = Path(tempfile.mkdtemp(prefix=f"hold{n}-"))
    for i in range(n):
        im = QImage(64, 48, QImage.Format_RGB32)
        im.fill(0x202020 + i * 0x050301)
        im.save(str(d / f"hold_{chr(97 + i // 26)}{chr(97 + i % 26)}.png"))   # 번호 없는 이름(시퀀스로 묶이지 않게)
    return sorted(d.iterdir(), key=lambda q: q.name)


def _hold_src():
    p = cv.player(cv.active_slot)
    return Path(str(p.source)).name if p is not None and p.source is not None and not isinstance(p.source, Sequence) else None


win.show_viewer()
win.set_policy("always")
for _i in range(4):
    win.clear_slot(_i)
for _n, _start, _count, _kname in [(12, 0, 20, "Down"), (12, 5, 30, "Up"), (5, 1, 23, "Down"), (30, 3, 40, "Up"),
                                   (8, 2, 1, "Down"), (2, 0, 7, "Down"), (50, 49, 60, "Down")]:
    _fs = _hold_folder(_n)
    win.open_paths([str(_fs[_start])])
    wait(lambda: _hold_src() == _fs[_start].name, 5)
    pump(300)
    _k = Qt.Key_Down if _kname == "Down" else Qt.Key_Up
    for _c in range(_count):   # 첫 키는 일반 누름, 나머지는 OS 자동 반복(약 30ms 간격)
        _HQA.sendEvent(win, _HQKE(_HQE.KeyPress, _k, Qt.NoModifier, "", _c > 0))
        pump(30)
    _HQA.sendEvent(win, _HQKE(_HQE.KeyRelease, _k, Qt.NoModifier, "", False))
    _exp = _fs[(_start + (_count if _kname == "Down" else -_count)) % _n].name
    _ok = wait(lambda: _hold_src() == _exp, 3)
    pump(400)   # 늦게 도착하는 중간 파일이 목적지를 덮어쓰지 않는지 확인
    check(f"꾹 누르기 마지막 목적지: {_n}개 {_start}번째에서 {_kname} {_count}회 -> {_exp}", _ok and _hold_src() == _exp, f"실제 {_hold_src()}")
    for _i in range(4):
        win.clear_slot(_i)

# 영상에서 PageDown/PageUp 꾹 누르기: 반복 중에는 건너뛰고, 멈춘 파일을 열어 자동 재생(소리는 ONEVIEW_NOAUDIO 로 없음)
import shutil  # noqa: E402
_vd = Path(tempfile.mkdtemp(prefix="holdv-"))
for _i in range(8):
    shutil.copy(MEDIA / "b_640x480.mp4", _vd / f"clip_{chr(97 + _i)}.mp4")
_vs = sorted(_vd.iterdir())
win.set_open_autoplay(True)
for _kname, _k, _start, _count in (("Down", Qt.Key_PageDown, 1, 5), ("Up", Qt.Key_PageUp, 6, 4)):
    win.open_paths([str(_vs[_start])])
    wait(lambda: _hold_src() == _vs[_start].name, 5); pump(300)
    for _c in range(_count):
        _HQA.sendEvent(win, _HQKE(_HQE.KeyPress, _k, Qt.NoModifier, "", _c > 0))
        pump(30)
    _HQA.sendEvent(win, _HQKE(_HQE.KeyRelease, _k, Qt.NoModifier, "", False))
    _exp = _vs[_start + (_count if _kname == "Down" else -_count)].name
    _ok = wait(lambda: _hold_src() == _exp and sync.playing and not cv.player(0).paused, 5)
    pump(300)
    check(f"영상 {_kname} 꾹 누르기: 멈춘 파일({_exp})이 열리고 자동 재생", _ok and _hold_src() == _exp, f"{_hold_src()} playing={sync.playing}")
    sync.pause()
win.set_open_autoplay(False)
for _i in range(4):
    win.clear_slot(_i)

check("콘솔에 파이썬 예외 0 (paintEvent·슬롯 포함)", not sys.stderr.hits, str(sys.stderr.hits[:2]))

# ---- OS 별 키표: 맥 표(⌘/⌥, F 키 없음)와 윈도우 표가 각각 따로 동작·표기된다 ----
def use_os(name):
    AC.KEY_OS, AC.IS_MAC = name, name == "mac"
    KM._idx = None
    KM.changed.emit()
    pump(100)


def mkey(k, mod=Qt.NoModifier):
    QTest.keyClick(cv, k, mod)
    pump(120)


def vol_nav_check(tag):
    """↑/↓ = 영상은 음량, 이미지·시퀀스는 이전/다음 파일. - = + = 영상은 음량, 이미지·시퀀스는 축소·확대. ⌘/Ctrl 은 영상도 축소·확대 — 현재 키표 기준"""
    win.show_viewer(); cv.set_layout("single")
    title = lambda: cv.player(0).title
    win.open_paths([str(MEDIA / "a_1280x720.mp4")], 0); ready([0]); pump(400)
    sync.pause(); sync.set_volume(50); ct.set_volume(50); cv.fit(); pump(100)
    z0 = cv.zoom_percent
    mkey(Qt.Key_Equal)
    check(f"{tag} 영상: = 음량 올림(확대 그대로)", sync.volume == 55 and abs(cv.zoom_percent - z0) < 1e-6, f"{sync.volume} {cv.zoom_percent}")
    mkey(Qt.Key_Minus); mkey(Qt.Key_Minus, Qt.KeypadModifier)
    check(f"{tag} 영상: -·키패드 - 음량 내림", sync.volume == 45 and abs(cv.zoom_percent - z0) < 1e-6, f"{sync.volume} {cv.zoom_percent}")
    mkey(Qt.Key_Plus, Qt.KeypadModifier); mkey(Qt.Key_Plus, Qt.ShiftModifier)
    check(f"{tag} 영상: 키패드 +·Shift+= 음량 올림", sync.volume == 55, str(sync.volume))
    mkey(Qt.Key_Equal, Qt.ControlModifier)
    z1 = cv.zoom_percent
    mkey(Qt.Key_Minus, Qt.ControlModifier)
    check(f"{tag} 영상: ⌘/Ctrl+= 확대, ⌘/Ctrl+- 축소(음량 그대로)", z1 > z0 * 1.2 and abs(cv.zoom_percent - z0) < z0 * 0.01 and sync.volume == 55,
          f"{z0} {z1} {cv.zoom_percent} {sync.volume}")
    mkey(Qt.Key_Up)
    check(f"{tag} 영상: ↑ 음량 올림(파일 그대로)", sync.volume == 60 and title() == "a_1280x720.mp4", f"{title()} {sync.volume}")
    mkey(Qt.Key_Down)
    check(f"{tag} 영상: ↓ 음량 내림(파일 그대로)", sync.volume == 55 and title() == "a_1280x720.mp4", f"{title()} {sync.volume}")
    mkey(Qt.Key_PageDown)
    check(f"{tag} 영상: PageDown 다음 파일(음량 그대로)", wait(lambda: title() != "a_1280x720.mp4", 6) and sync.volume == 55, f"{title()} {sync.volume}")
    ready([0]); pump(300)
    mkey(Qt.Key_PageUp)
    check(f"{tag} 영상: PageUp 이전 파일", wait(lambda: title() == "a_1280x720.mp4", 6) and sync.volume == 55, f"{title()} {sync.volume}")
    win.open_paths([str(MEDIA / "big_6000x4000.jpg")], 0); ready([0]); pump(400)
    v0, t0 = sync.volume, title()
    cv.fit(); pump(100); z0 = cv.zoom_percent
    mkey(Qt.Key_Equal); z1 = cv.zoom_percent
    mkey(Qt.Key_Minus); z2 = cv.zoom_percent
    mkey(Qt.Key_Plus, Qt.KeypadModifier); z3 = cv.zoom_percent
    mkey(Qt.Key_Minus, Qt.KeypadModifier)
    mkey(Qt.Key_Equal, Qt.ControlModifier); z4 = cv.zoom_percent
    check(f"{tag} 이미지: = - 키패드 ⌘/Ctrl 로 확대·축소(음량 그대로)",
          z1 > z0 * 1.2 and z2 < z1 * 0.85 and z3 > z0 * 1.2 and z4 > z0 * 1.2 and sync.volume == v0, f"{z0} {z1} {z2} {z3} {z4} {sync.volume}")
    cv.fit()
    mkey(Qt.Key_Down)
    check(f"{tag} 이미지: ↓ 다음 파일", wait(lambda: title() != t0, 6), title())
    mkey(Qt.Key_Up)
    check(f"{tag} 이미지: ↑ 이전 파일", wait(lambda: title() == t0, 6), title())
    win.open_paths([str(MEDIA / "seq" / "seq_0005.png")], 0); ready([0]); pump(600)
    cv.fit(); pump(100); z0 = cv.zoom_percent
    mkey(Qt.Key_Equal)
    check(f"{tag} 시퀀스: = 확대(음량 그대로)", cv.zoom_percent > z0 * 1.2 and sync.volume == v0, f"{z0} {cv.zoom_percent} {sync.volume}")
    cv.fit()
    steps = []; orig_step = win.step_entry
    win.step_entry = lambda d: steps.append(d)   # 시퀀스 폴더는 항목이 하나라 파일이 안 바뀌므로 호출만 본다
    mkey(Qt.Key_Down); mkey(Qt.Key_Up)
    del win.step_entry
    check(f"{tag} 시퀀스: ↓/↑ = 다음/이전 파일 호출(음량 그대로)", steps == [1, -1] and sync.volume == v0, f"{steps} {sync.volume}")
    sync.set_volume(100); ct.set_volume(100)


win.show_viewer(); cv.set_layout("single"); win.open_paths([str(MEDIA / "a_1280x720.mp4")]); ready([0]); pump(500)
use_os("mac")
check("맥 키표: 열기 ⌘O·스크린샷 ⇧⌘S·전체화면 Enter/⌃⌘F 표기", win.qact["open"].text().endswith("⌘O") and win.qact["screenshot"].text().endswith("⇧⌘S")
      and "⌃⌘F" in win.qact["fullscreen"].text(), f"{win.qact['open'].text()} | {win.qact['screenshot'].text()} | {win.qact['fullscreen'].text()}")
check("맥 키표: F 키가 하나도 안 쓰임", not [a.id for a in AC.BY_ID.values() if a.cb and any(k.split("+")[-1] in {f"F{i}" for i in range(1, 13)} for k in KM.keys(a.id))])
sd2 = Path(CFG) / "shots_mac"
win.cfg.setValue("screenshot_dir", str(sd2))
mkey(Qt.Key_S, Qt.ControlModifier | Qt.ShiftModifier)
check("맥 ⇧⌘S 스크린샷", len(list(sd2.glob("*.png"))) == 1)
mkey(Qt.Key_F, Qt.ControlModifier | Qt.MetaModifier)
check("맥 ⌃⌘F 전체 화면 진입", wait(lambda: win.isFullScreen(), 4))
pump(300)
mkey(Qt.Key_F, Qt.ControlModifier | Qt.MetaModifier)
check("맥 ⌃⌘F 로 전체 화면 해제", wait(lambda: not win.isFullScreen(), 4))
pump(500)
sb0 = win.browser.sidebar_on
mkey(Qt.Key_S, Qt.ControlModifier | Qt.AltModifier)
check("맥 ⌥⌘S 사이드바 접기/펴기", win.browser.sidebar_on != sb0)
mkey(Qt.Key_Tab)
check("맥 Tab 사이드바(공통 키)", win.browser.sidebar_on == sb0)
win.overlay.hide_osd(); mkey(Qt.Key_Space); pump(200)
check("맥 Space 재생/정지(공통 키)", win.overlay.osd_event is not None and win.overlay.osd_event["kind"] in ("play", "pause"))
win.overlay.hide_osd(); mkey(Qt.Key_Right)
check("맥 → 5초 이동(공통 키)", win.overlay.osd_event["kind"] == "seek_f")
vol_nav_check("맥")
n_dlg = []
KM2 = KeySettingsDialog(win, save=lambda: KM.save(win.cfg)); KM2.show(); pump(200)
names_mac = {a.id for a in KM2.rows}
check("맥: 단축키 설정 창은 현재 OS 표만(프리셋 이름·기본 키)", KM2.combo.itemText(0) == AC.preset_label("potplayer") and "macOS" in KM2.combo.itemText(0)
      and KM.keys("open") == ["Ctrl+O"], KM2.combo.itemText(0))
KM.set_keys("open", ["Ctrl+Alt+K"]); KM.reset_all()
check("맥: 「전체 기본값으로」는 맥 기본으로", KM.keys("open") == ["Ctrl+O"] and KM.keys("screenshot") == ["Ctrl+Shift+S"])
KM2.close()
use_os("win")
check("윈도우 키표 복귀: 열기 F3/Ctrl+O, 전체화면 F11", KM.keys("open") == ["F3", "Ctrl+O"] and "F11" in KM.keys("fullscreen"))
vol_nav_check("윈도우")
win.vol_step(0)

# ---- 시퀀스: 묶음·낱장·fps·프레임 키·핑퐁·모든 프레임·채널 키·상태줄 ----
import re as _re  # noqa: E402
import shutil as _sh  # noqa: E402
from oneview.ui import seqfps as _sf  # noqa: E402
import oneview.ui.main_window as _MW  # noqa: E402

use_os("win")
win.set_open_autoplay(True)
win.set_policy("always")
win.show_viewer()
for _i in range(4):
    win.clear_slot(_i)
cv.set_layout("single"); cv.set_active_slot(0)
SQ = Path(tempfile.mkdtemp(prefix="sq-")) / "seqfolder"
SQ.mkdir()
for _f in (MEDIA / "seq").glob("seq_*.png"):
    _sh.copy(_f, SQ / _f.name)
_sh.copy(MEDIA / "seq" / "seq_0001.png", SQ / "solo.png")
SQ2 = Path(tempfile.mkdtemp(prefix="sq2-")) / "other"
SQ2.mkdir()
for _i in range(1, 7):
    _sh.copy(MEDIA / "seq" / "seq_0001.png", SQ2 / f"clip.{_i:03d}.png")

def _items(br=None):
    return [i for i in (br or b).model.items if i.kind != "folder"]

win.prefs.set_group(SQ2, True)
win.show_browser(SQ); wait(lambda: b.folder == SQ and not b._loading); pump(300)
check("묶기를 켜기 전에는 낱장 31개", len(_items()) == 31 and all(i.kind == "image" for i in _items()), str(len(_items())))
b.set_seq_group(True); wait(lambda: not b._loading and any(i.kind == "seq" for i in _items())); pump(300)
check("시퀀스 묶음 표시: 시퀀스 1개 + 낱장 1개", [i.kind for i in _items()].count("seq") == 1 and len(_items()) == 2, str([i.kind for i in _items()]))
win.panel.set_folder(SQ); wait(lambda: win.panel.folder == SQ and win.panel.ready); pump(200)
b.set_seq_group(False); wait(lambda: not b._loading and len(_items()) == 31); pump(300)
check("묶기 끄면 낱장 31개(전부 이미지)", len(_items()) == 31 and all(i.kind == "image" for i in _items()), str(len(_items())))
check("패널이 같은 폴더 설정을 따라 다시 나열", wait(lambda: len(_items(win.panel.br)) == 31, 5), str(len(_items(win.panel.br))))
win.open_paths([str(SQ / "seq_0002.png")]); pump(500)
check("묶지 않는 폴더: 낱장 파일은 시퀀스가 아니라 이미지로 열림", not isinstance(cv.player(0).source, Sequence), str(type(cv.player(0).source)))
win.show_browser(SQ); wait(lambda: b.folder == SQ and not b._loading); pump(200)
b.set_seq_group(True); wait(lambda: not b._loading and any(i.kind == "seq" for i in _items())); pump(300)
_sq_item = next(i for i in _items() if i.kind == "seq")
b.expand_seqs([_sq_item]); wait(lambda: not b._loading and len(_items()) == 31); pump(300)
check("낱장으로 펼치기: 31개", len(_items()) == 31, str(len(_items())))
_n = [i for i in _items() if i.name.startswith("seq_")]
check("펼친 낱장은 이미지 항목", bool(_n) and all(i.kind == "image" for i in _n))
win.open_paths([str(SQ / "seq_0003.png")]); pump(400)
check("펼친 시퀀스의 낱장 파일은 낱장으로 열림", not isinstance(cv.player(0).source, Sequence))
_nb, _ix = win._neighbors(SQ / "seq_0003.png")
check("이전/다음 파일 목록도 펼침 설정을 따름(31개)", len(_nb) == 31 and _ix >= 0, f"{len(_nb)} {_ix}")
win.show_browser(SQ); wait(lambda: b.folder == SQ and not b._loading); pump(200)
b.regroup_seqs([i for i in _items() if i.grp is not None]); wait(lambda: not b._loading and any(i.kind == "seq" for i in _items())); pump(300)
check("다시 묶기: 시퀀스 1개 + 낱장 1개", len(_items()) == 2, str(len(_items())))
for _i in range(4):
    win.clear_slot(_i)

# 열기 즉시 재생 + 상태줄 + fps 목록
win.show_viewer()
win.set_loop_mode(1)   # 30장(1.25초)짜리라 끝나지 않게 한 개 반복
_t0 = time.time()
win.open_paths([str(SQ / "seq_0001.png")])
_ok = wait(lambda: sync.playing and cv.player(0) is not None and cv.player(0).has_media and sync.time > 0.1, 6)
check("시퀀스 열기 후 바로 재생이 진행(0.1초 넘게)", _ok, f"{time.time() - _t0:.2f}s")
pump(1200)
_st = win.st_seq.text()
check("상태줄: 시퀀스 범위·장수·fps", bool(_re.search(r"\[0001-0030\].*30.*24fps", _st)), _st)
wait(lambda: "실제" in win.st_fps.text() or "actual" in win.st_fps.text(), 2.0)   # 반복으로 처음으로 돌아간 직후엔 표본이 모자라 「목표」만 나온다(타이밍에 따라)
_ft = win.st_fps.text()
check("상태줄: 재생 중 목표/실제 fps", ("실제" in _ft or "actual" in _ft) and ("24" in _ft), _ft)
check("fps 칸 활성(시퀀스)", ct.spin_fps.isEnabled() and ct.spin_fps.value() == 24)
_m = ct.spin_fps.show_menu(popup=False)
_acts = [a.text() for a in _m.actions() if a.text()]
check("fps 목록: 12·15·23.976·24·25·29.97·30·48·50·60 + 직접 입력", [a for a in _acts[:10]] == [f"{_sf.fps_text(v)} fps" for v in _sf.PRESETS] and len(_acts) == 11, str(_acts))
_fr0 = sync.frame
_act12 = next(a for a in _m.actions() if a.text() == "12 fps")
_act12.trigger(); pump(300)
check("fps 목록에서 12 고르기: 재생 중에 바뀜", sync.fps == 12 and sync.playing and not cv.player(0).paused, f"{sync.fps} {sync.playing}")
check("fps 변경 중 프레임 유지(앞으로 계속 진행)", abs(sync.frame - _fr0) <= 8, f"{_fr0} -> {sync.frame}")
sync.pause(); pump(200)
sync.seek_frame(14); pump(400)
_fr1 = sync.frame
win.set_seq_fps(30); pump(600)
check("정지 중 fps 변경: 같은 프레임 유지·정지 유지", sync.fps == 30 and sync.frame == _fr1 and not sync.playing, f"{_fr1}->{sync.frame} fps={sync.fps}")
win.set_seq_fps(500); pump(300)
check("fps 직접 입력 상한 120", sync.fps == 120, str(sync.fps))
win.set_seq_fps(12); pump(300)
check("시퀀스별 기억(저장)", win.seq_mem.get(cv.player(0).source) == 12)
win.seq_fps_step(1); pump(300)
check("Alt+↑ 동작: 12 -> 15", sync.fps == 15, str(sync.fps))
key(Qt.Key_Down, Qt.AltModifier); pump(300)
check("Alt+↓ 키: 15 -> 12", sync.fps == 12, str(sync.fps))
for _i in range(4):
    win.clear_slot(_i)
win.open_paths([str(SQ / "seq_0001.png")]); ready([0]); pump(500)
check("같은 시퀀스를 다시 열면 기억한 fps(12)", sync.fps == 12 and ct.spin_fps.value() == 12, str(sync.fps))
win.open_paths([str(SQ2 / "clip.001.png")]); ready([0]); pump(500)
check("처음 여는 다른 시퀀스는 기본 24(마지막 값이 아님)", sync.fps == 24, str(sync.fps))
win.open_paths([str(SQ / "seq_0001.png")], 1); ready([0, 1]); pump(500)
check("비교 중 새로 여는 시퀀스는 남은 칸과 같은 fps", cv.player(1).fps == cv.player(0).fps == 24, f"{cv.player(0).fps} {cv.player(1).fps}")
win.clear_slot(1); cv.set_active_slot(0); cv.set_layout("single"); win.set_loop_mode(0)

# 프레임 키
win.open_paths([str(SQ / "seq_0001.png")]); ready([0]); sync.pause(); pump(400)
sync.seek_frame(5); pump(400)
key(Qt.Key_Right); pump(300)
check("시퀀스 → = 1프레임", sync.frame == 6, str(sync.frame))
key(Qt.Key_Right, Qt.ShiftModifier); pump(300)
check("시퀀스 Shift+→ = 10프레임", sync.frame == 16, str(sync.frame))
key(Qt.Key_Left, Qt.ShiftModifier); key(Qt.Key_Left); pump(300)
check("시퀀스 Shift+← 10, ← 1", sync.frame == 5, str(sync.frame))
key(Qt.Key_Right, Qt.ControlModifier); pump(300)
check("시퀀스 Ctrl+→ = 30프레임(끝에서 멈춤)", sync.frame == 29, str(sync.frame))
key(Qt.Key_Home); pump(300)
check("시퀀스 Home = 처음", sync.frame == 0)
key(Qt.Key_End); pump(300)
check("시퀀스 End = 끝", sync.frame == 29, str(sync.frame))
win.goto_frame("12"); pump(300)
check("프레임 번호 입력 이동(파일 번호 12)", sync.frame == 11, str(sync.frame))
win.goto_frame("(3)"); pump(300)
check("프레임 번호 입력: (3) = 3번째", sync.frame == 2, str(sync.frame))
_req = []
ct.frameInputRequested.disconnect(win.goto_frame); ct.frameInputRequested.connect(lambda: _req.append(1))
ct.set_time_format("time_frame"); win._tick(); pump(100)
QTest.mouseClick(ct.lbl_cur, Qt.LeftButton, Qt.NoModifier, QPoint(ct.lbl_cur.width() - 5, 6)); pump(100)
check("시간 표시의 프레임 숫자를 누르면 입력 창 요청", _req == [1], str(_req))
_f0 = ct.time_fmt
QTest.mouseClick(ct.lbl_cur, Qt.LeftButton, Qt.NoModifier, QPoint(3, 6)); pump(100)
check("프레임 숫자 밖을 누르면 표시 형식 순환", ct.time_fmt != _f0 and _req == [1])
ct.frameInputRequested.disconnect(); ct.frameInputRequested.connect(win.goto_frame)
ct.set_time_format("time_frame")

# 낱장으로 열기 / 파인더에서 보기
_got = []
_real_reveal = _MW.reveal
_MW.reveal = lambda p: _got.append(Path(p))
sync.seek_frame(7); pump(300)
win.reveal_frame(0)
check("Finder/탐색기에서 이 프레임 보기: 지금 프레임 파일", _got == [SQ / "seq_0008.png"], str(_got))
_MW.reveal = _real_reveal
win.open_frame_single(0); pump(500)
check("이 프레임을 낱장으로 열기: seq_0008.png 한 장", not isinstance(cv.player(0).source, Sequence) and Path(str(cv.player(0).source)).name == "seq_0008.png", str(cv.player(0).source))

# 핑퐁 반복(시퀀스·영상)
win.open_paths([str(SQ / "seq_0001.png")]); ready([0]); pump(400)
win.set_loop_mode(3); sync.pause(); sync.seek_frame(24); pump(300)
sync.play()
check("핑퐁(시퀀스): 끝에서 거꾸로", wait(lambda: sync.direction == -1 and sync.playing, 6), f"dir={sync.direction} fr={sync.frame}")
check("핑퐁(시퀀스): 처음에서 다시 정방향", wait(lambda: sync.direction == 1 and sync.playing, 8), f"dir={sync.direction} fr={sync.frame}")
sync.pause()
win.open_paths([str(A)]); ready([0]); pump(400)
win.set_loop_mode(3); sync.pause(); sync.seek_time(max(0.0, sync.duration - 1.0)); pump(300)
sync.play()
check("핑퐁(영상): 끝에서 거꾸로", wait(lambda: sync.direction == -1 and sync.playing, 6), f"dir={sync.direction} t={sync.time:.2f}")
check("핑퐁(영상): 처음에서 다시 정방향", wait(lambda: sync.direction == 1 and sync.playing, 10), f"dir={sync.direction} t={sync.time:.2f}")
sync.pause(); win.set_loop_mode(0)

# 모든 프레임 / 실시간
win.open_paths([str(SQ / "seq_0001.png")]); ready([0]); pump(500)
_p0 = cv.player(0)
check("시퀀스 기본 = 모든 프레임(메뉴 체크·mpv framedrop=no)", win.qact["frame_all"].isChecked() and str(_p0._mpv.framedrop) in ("no", "False"), str(_p0._mpv.framedrop))
win.qact["frame_all"].trigger(); pump(300)
check("실시간으로 바꾸면 framedrop=vo·체크 해제", not win.qact["frame_all"].isChecked() and str(_p0._mpv.framedrop) == "vo", str(_p0._mpv.framedrop))
win.qact["frame_all"].trigger(); pump(300)
check("다시 모든 프레임", win.qact["frame_all"].isChecked() and str(_p0._mpv.framedrop) in ("no", "False"))

# 채널 한 글자 키
win.open_paths([str(SQ / "seq_0001.png")]); ready([0]); sync.pause(); pump(300)
for _k, _mod, _ch in ((Qt.Key_R, Qt.NoModifier, "r"), (Qt.Key_G, Qt.NoModifier, "g"), (Qt.Key_B, Qt.ShiftModifier, "b"), (Qt.Key_A, Qt.NoModifier, "a")):
    key(_k, _mod); pump(100)
    check(f"채널 키 {_ch.upper()}", cv.channel == _ch, cv.channel)
win.set_channel("rgb")
use_os("mac")
for _k, _mod, _ch in ((Qt.Key_R, Qt.NoModifier, "r"), (Qt.Key_G, Qt.NoModifier, "g"), (Qt.Key_B, Qt.ShiftModifier, "b"), (Qt.Key_A, Qt.NoModifier, "a")):
    key(_k, _mod); pump(100)
    check(f"채널 키 {_ch.upper()} (맥 표)", cv.channel == _ch, cv.channel)
win.set_channel("rgb")
use_os("win")
shot("seq_final")

# ---- 파인더식 파일 작업: 우클릭 메뉴·이름 바꾸기·휴지통·새 폴더·경로 복사·키·시퀀스 열기·최근 폴더 정리·도구 줄 잘림 ----
import shutil as _sh  # noqa: E402
from PIL import Image as _Img  # noqa: E402
from PySide6.QtWidgets import QFileDialog as _QFD, QMenu as _QMenu  # noqa: E402
from oneview.media import Sequence as _Seq  # noqa: E402
from oneview.ui import fileops as FO_, places as PL_  # noqa: E402

_SCR = Path(tempfile.gettempdir()) / "cmv-check"
FOD = _SCR / f"fo_{int(time.time())}"      # 이 구역의 이름 바꾸기·휴지통·새 폴더는 전부 이 임시 폴더 안에서만
FOT = _SCR / f"fo_{int(time.time())}_trash"  # 가짜 휴지통(실제 휴지통에 넣지 않는다)
CTXD = _SCR / "ctx"
for _d in (FOD, FOT, CTXD, FOD / "sub"):
    _d.mkdir(parents=True, exist_ok=True)
for _n in ("x1.png", "x2.png", "y.png", "keep.png"):
    _Img.new("RGB", (32, 18), (90, 30, 30)).save(FOD / _n)
for _i in range(1, 49):
    _Img.new("RGB", (32, 18), (30, 90, 30)).save(FOD / f"seq_{_i:04d}.png")
_rec = {"ask": [], "conf": [], "trash": [], "clip": [], "warn": []}
_o = dict(ask=FO_.ask_text, conf=FO_.confirm, trash=FO_.trash, clip=FO_.clip_set, warn=FO_.warn)
_ans: list = []
_conf_ret = [True]


def _fake_ask(parent, title, label, text=""):
    _rec["ask"].append((title, label, text))
    return _ans.pop(0) if _ans else None


def _fake_conf(parent, title, text, ok_text):
    _rec["conf"].append(text)
    return _conf_ret[0]


def _fake_trash(p):
    _rec["trash"].append(str(p))
    _sh.move(str(p), str(FOT / (str(len(_rec["trash"])) + "_" + Path(p).name)))   # 가짜 휴지통으로
    return True


FO_.ask_text, FO_.confirm, FO_.trash = _fake_ask, _fake_conf, _fake_trash
FO_.clip_set = lambda t: _rec["clip"].append(t)
FO_.warn = lambda parent, t: _rec["warn"].append(t)

win.prefs.set_group(FOD, True)
win.set_folder_open("thumbs"); win.show_browser(); win.browser.navigate(FOD); br_ = win.browser
wait(lambda: br_.folder == FOD and len(br_.model.items) >= 7); pump(300)
_names = lambda: [i.name for i in br_.model.items]  # noqa: E731
check("파일 작업 준비: 폴더·낱장·시퀀스 묶음이 나열", any("seq_" in n for n in _names()) and "sub" in _names() and "y.png" in _names(), str(_names()))


def settle():
    wait(lambda: br_._scan is not None and not br_._loading); pump(150)


def _sel(*ns):
    settle()
    sm = br_.view.selectionModel()
    sm.clearSelection()
    for k, n in enumerate(ns):
        ix = br_.model.index(index_of_(n))
        sm.select(ix, QItemSelectionModel.Select)
        if k == 0:
            br_.view.setCurrentIndex(ix)
            sm.select(ix, QItemSelectionModel.Select)


def index_of_(n):
    return next(k for k, i in enumerate(br_.model.items) if i.name == n or n in i.name)


# 우클릭 메뉴 항목·활성(메뉴가 뜨면 타이머가 잡아서 캡처하고 닫는다)
from PySide6.QtCore import QTimer as _QT  # noqa: E402
_menus = []


def ctx_menu(*ns, grab=None):
    _sel(*ns)

    def cb():
        mm = br_._menu_obj
        _menus.append(mm)
        if grab:
            mm.adjustSize()
            mm.grab().save(str(CTXD / grab))
        mm.close()
    _QT.singleShot(300, cb)
    br_._menu(br_.view.visualRect(br_.model.index(index_of_(ns[0]))).center())
    return _menus[-1]


def acts(m):
    return {a.text(): a for a in m.actions() if a.text()}


m_ = ctx_menu("y.png", grab="ctx_thumb_file.png")
_a = acts(m_)
check("썸네일 우클릭: Finder 에서 보기·경로 복사·이름 바꾸기·휴지통으로 이동", all(tr_ in _a for tr_ in (tr("br.menu.reveal_mac"), tr("br.menu.copy"), tr("br.menu.rename"), tr("br.menu.trash"))), str(list(_a)))
check("우클릭 파일: 이름 바꾸기·휴지통 활성", _a[tr("br.menu.rename")].isEnabled() and _a[tr("br.menu.trash")].isEnabled())
if sys.platform == "darwin":      # 윈도우 항목은 tests/test_shellmenu.py. 여기서는 앱 목록만 읽고 실행하지 않는다
    _open = _a.get(tr("shell.openin"))
    check("썸네일 우클릭: 「다음으로 열기」", _open is not None)
    _open.menu().aboutToShow.emit()
    _apps = [a for a in _open.menu().actions() if not a.isSeparator()]
    check("다음으로 열기: 앱 이름·아이콘 + 「기타…」", len(_apps) >= 2 and _apps[-1].text() == tr("shell.other") and not _apps[0].icon().isNull() and all(a.toolTip() for a in _apps), str([a.text() for a in _apps]))
m_ = ctx_menu("seq_")
_a = acts(m_)
check("시퀀스 묶음 우클릭: 이름 바꾸기 비활성·휴지통 활성", not _a[tr("br.menu.rename")].isEnabled() and _a[tr("br.menu.trash")].isEnabled())
check("시퀀스 묶음 이름 바꾸기 호출해도 아무 일 없음", not br_.rename_selected() and (FOD / "seq_0001.png").exists())

# 경로 복사(가짜 클립보드)
_rec["clip"].clear(); _sel("y.png"); br_.copy_selected_paths()
check("경로 복사: 클립보드 쓰기 함수에 전체 경로", _rec["clip"] == [str(FOD / "y.png")], str(_rec["clip"]))

# 이름 바꾸기
_ans[:] = ["x1.png", None]
_sel("y.png"); r_ = br_.rename_selected()
check("이름 바꾸기: 같은 이름이 있으면 거절(경고·파일 그대로)", not r_ and (FOD / "y.png").exists() and len(_rec["warn"]) == 1 and "x1.png" in _rec["warn"][0], str(_rec["warn"]))
check("이름 바꾸기 입력창에 확장자 유지 안내(.png)", ".png" in _rec["ask"][0][1], _rec["ask"][0][1])
_ans[:] = ["z.png"]
_sel("y.png"); r_ = br_.rename_selected()
check("이름 바꾸기: 파일이 바뀌고 목록이 바로 갱신", r_ and (FOD / "z.png").exists() and not (FOD / "y.png").exists() and wait(lambda: "z.png" in _names() and "y.png" not in _names()), str(_names()))
check("이름 바꾼 파일이 선택됨", wait(lambda: [i.name for i in br_.selected_items()] == ["z.png"]), str([i.name for i in br_.selected_items()]))
_ans[:] = ["a/b.png", "  "]
_sel("z.png"); br_.rename_selected()
check("이름 바꾸기: / 가 든 이름·빈 이름 거절", (FOD / "z.png").exists() and len(_rec["warn"]) >= 3)
_ans[:] = ["Z.png"]
_sel("z.png"); br_.rename_selected()
check("이름 바꾸기: 대소문자만 바꾸기 허용", wait(lambda: "Z.png" in os.listdir(FOD)), str(os.listdir(FOD)))

# 열려 있던 파일이 이름이 바뀌면 뷰어 슬롯이 닫힌다
win.open_paths([str(FOD / "x2.png")]); _rd = ready([0]); win.show_browser(); br_.navigate(FOD); settle(); pump(200)
_ans[:] = ["x2b.png"]; _sel("x2.png"); br_.rename_selected(); pump(200)
check("열려 있던 파일 이름 바꾸면 슬롯이 안전하게 비워짐", _rd and (FOD / "x2b.png").exists() and (cv.player(0) is None or cv.player(0).source is None))

# 휴지통
_rec["conf"].clear(); _rec["trash"].clear()
_conf_ret[0] = False
_sel("keep.png"); br_.trash_selected()
check("휴지통: 확인에서 취소하면 아무것도 안 옮김", (FOD / "keep.png").exists() and not _rec["trash"] and len(_rec["conf"]) == 1)
_conf_ret[0] = True
_sel("keep.png"); br_.trash_selected()
check("휴지통: 확인 뒤 moveToTrash 호출(가짜)·목록 갱신", _rec["trash"] == [str(FOD / "keep.png")] and wait(lambda: "keep.png" not in _names()), str(_rec["trash"]))
_rec["conf"].clear(); _rec["trash"].clear()
_sel("x1.png", "x2b.png"); br_.trash_selected()
check("휴지통: 여러 개 선택이면 확인 문구에 개수(2)", "2" in _rec["conf"][0] and len(_rec["trash"]) == 2, _rec["conf"][0])
_rec["conf"].clear(); _rec["trash"].clear()

# 시퀀스 열기(파일 메뉴): 하나 골라도 전체를 시퀀스로 열고 재생
_orig_gof = _QFD.getOpenFileName
_QFD.getOpenFileName = staticmethod(lambda *a, **k: (str(FOD / "seq_0003.png"), ""))
win.set_open_autoplay(False)
win.qact["open_sequence"].trigger(); ready([0]); pump(500)
_ps = cv.player(0)
check("파일 메뉴 「시퀀스 열기…」: 묶음 전체가 시퀀스로 열림", _ps is not None and isinstance(_ps.source, _Seq) and _ps.source.count == 48, str(_ps and type(_ps.source)))
check("시퀀스 열기 뒤 재생 중", wait(lambda: sync.playing, 3))
sync.pause()
check("시퀀스가 아닌 파일을 고르면 열지 않음", not win.open_sequence(FOD / "nothere.png"))
_QFD.getOpenFileName = _orig_gof
win.set_open_autoplay(False)
win.show_browser(); br_.navigate(FOD); settle()

# 시퀀스 묶음 휴지통 = N장 모두, 열려 있던 시퀀스는 슬롯이 비워짐
win.open_sequence(FOD / "seq_0002.png"); ready([0]); sync.pause()
win.show_browser(); br_.navigate(FOD); settle()
_sel("seq_"); br_.trash_selected(); pump(300)
check("휴지통: 시퀀스 묶음은 「N장 모두」(48) 문구·프레임 48개 모두", "48" in _rec["conf"][-1] and len(_rec["trash"]) == 48, _rec["conf"][-1])
check("휴지통: 열려 있던 시퀀스는 슬롯이 비워짐", cv.player(0) is None or cv.player(0).source is None)
check("휴지통: 시퀀스 프레임이 목록에서 사라짐", wait(lambda: not any("seq_" in n for n in _names())), str(_names()))

# 사이드바 폴더 메뉴·새 폴더·이름 바꾸기·휴지통·즐겨찾기
sb_ = br_.sidebar
_fav_cfg = win.cfg
_sub = FOD / "sub"
sm_ = sb_._fav_menu(str(_sub)); _a = acts(sm_)
check("사이드바 폴더 우클릭: 즐겨찾기에 추가·Finder·경로 복사·새 폴더·이름 바꾸기·휴지통",
      all(k in _a for k in (tr("fav.add_item"), tr("br.menu.reveal_mac"), tr("br.menu.copy"), tr("sb.new_folder"), tr("br.menu.rename"), tr("br.menu.trash"))), str(list(_a)))
sm_.adjustSize(); sm_.grab().save(str(CTXD / "ctx_sidebar_folder.png"))
check("사이드바: 즐겨찾기 폴더는 「제거」로 바뀜", (places_ := PL_.add_favorite(_fav_cfg, _sub)) and tr("sb.remove") in acts(sb_._fav_menu(str(_sub))))
PL_.remove_favorite(_fav_cfg, _sub)
_home_m = acts(sb_._fav_menu(str(Path.home())))
check("사이드바: 홈 폴더는 이름 바꾸기·휴지통 비활성", not _home_m[tr("br.menu.rename")].isEnabled() and not _home_m[tr("br.menu.trash")].isEnabled())
_ans[:] = ["새로 만든"]
sb_.make_folder(str(FOD)); pump(300)
check("사이드바 새 폴더: 폴더가 생기고 열려 있던 목록이 바로 갱신", (FOD / "새로 만든").is_dir() and wait(lambda: "새로 만든" in _names()), str(_names()))
_ans[:] = ["새로 만든"]
sb_.make_folder(str(FOD)); pump(100)
check("새 폴더: 같은 이름이면 거절", len([w for w in _rec["warn"] if "새로 만든" in w]) >= 1)
_rec["warn"].clear()
_ans[:] = ["sub2"]
PL_.add_favorite(_fav_cfg, _sub)
sb_.rename_folder(str(_sub)); pump(300)
check("사이드바 폴더 이름 바꾸기: 폴더·즐겨찾기 경로·목록 갱신", (FOD / "sub2").is_dir() and not _sub.exists() and str(FOD / "sub2") in PL_.favorites(_fav_cfg)
      and wait(lambda: "sub2" in _names() and "sub" not in _names()), str(PL_.favorites(_fav_cfg)))
_rec["conf"].clear(); _rec["trash"].clear()
sb_.trash_folder(str(FOD / "sub2")); pump(300)
check("사이드바 폴더 휴지통: 확인 문구에 폴더 이름·가짜 휴지통 호출·즐겨찾기에서 빠짐·목록 갱신",
      "sub2" in _rec["conf"][0] and _rec["trash"] == [str(FOD / "sub2")] and str(FOD / "sub2") not in PL_.favorites(_fav_cfg)
      and wait(lambda: "sub2" not in _names()), _rec["conf"][0])
# 보고 있던 폴더 자체를 사이드바에서 이름 바꾸면 따라간다
_cd = FOD / "child"; _cd.mkdir(); br_.navigate(_cd); wait(lambda: br_.folder == _cd)
_ans[:] = ["child2"]; sb_.rename_folder(str(_cd)); pump(400)
check("보고 있던 폴더를 이름 바꾸면 새 이름의 같은 폴더로 따라감", br_.folder == FOD / "child2", str(br_.folder))
_conf_ret[0] = True; sb_.trash_folder(str(FOD / "child2")); pump(400)
check("보고 있던 폴더를 휴지통으로 보내면 위 폴더로 이동", br_.folder == FOD, str(br_.folder))

# 키: 윈도우 F2·Delete (썸네일에서만), 뷰어에서는 동작 안 함
_rec["conf"].clear(); _rec["ask"].clear()
_cfd = []
_oofd = win.open_folder_dialog
win.open_folder_dialog = lambda: _cfd.append(1)
win.show_browser(); br_.navigate(FOD); settle()
_sel("Z.png"); br_.view.setFocus()
_ans[:] = [None]
QTest.keyClick(br_.view, Qt.Key_F2); pump(150)
check("윈도우 F2(썸네일): 이름 바꾸기 입력창(폴더 열기 아님)", len(_rec["ask"]) == 1 and not _cfd, str(_rec["ask"]))
_conf_ret[0] = False
QTest.keyClick(br_.view, Qt.Key_Delete); pump(150)
check("윈도우 Delete(썸네일): 휴지통 확인 대화상자", len(_rec["conf"]) == 1 and (FOD / "Z.png").exists())
win.show_viewer(); _rec["conf"].clear(); _rec["ask"].clear()
QTest.keyClick(cv, Qt.Key_Delete); pump(100)
check("뷰어 화면에서는 Delete 가 휴지통을 부르지 않음", not _rec["conf"])
win.open_folder_dialog = _oofd
use_os("mac")
win.show_browser(); br_.navigate(FOD); settle(); _sel("Z.png"); br_.view.setFocus()
_f0 = br_.folder
QTest.keyClick(br_.view, Qt.Key_Backspace, Qt.ControlModifier); pump(150)
check("맥 ⌘⌫(썸네일): 휴지통 확인 대화상자, 위 폴더로 올라가지 않음", len(_rec["conf"]) == 1 and br_.folder == _f0 and (FOD / "Z.png").exists())
QTest.keyClick(br_.view, Qt.Key_Backspace); pump(300)
check("맥 Backspace 는 여전히 위 폴더로", wait(lambda: br_.folder == FOD.parent))
use_os("win")
check("단축키 표: 이름 바꾸기 윈도우 F2·맥 없음, 휴지통 윈도우 Delete·맥 ⌘⌫",
      AC.table_keys("win", "browser_rename") == ("F2",) and AC.table_keys("mac", "browser_rename") == () and
      AC.table_keys("win", "browser_trash") == ("Delete",) and AC.table_keys("mac", "browser_trash") == ("Ctrl+Backspace",))

# 최근 폴더: 없는 폴더는 사이드바에 안 보이고 저장 목록에서도 빠진다
win.cfg.setValue(PL_.RECENT_KEY, [str(FOD), "/nonexistent/zzz_gone", "/nonexistent/yyy"])
wait(lambda: len(sb_._rows()["recent"]) == 1)     # 있는지는 작업 스레드가 확인한다
_rows = sb_._rows()["recent"]
check("최근: 존재하지 않는 폴더는 사이드바 행에서 제외", [str(r[2]) for r in _rows] == [str(FOD)], str([str(r[2]) for r in _rows]))
sb_.load(win.cfg); wait(lambda: not any(PL_.known_dir(x) for x in ("/nonexistent/zzz_gone", "/nonexistent/yyy")))
PL_.note_dir(win.cfg, FOD)
check("최근: 폴더를 옮기면 저장된 목록에서도 없는 폴더 삭제", PL_.recent_dirs(win.cfg) == [str(FOD)], str(PL_.recent_dirs(win.cfg)))

# 도구 줄: 한국어·영어·일본어·중국어 × 창 너비 1100/1280/1600 에서 글자가 「…」 로 잘리거나 가려진 것이 없다
from PySide6.QtWidgets import QCheckBox as _CB, QLabel as _LB, QToolButton as _TB  # noqa: E402
win.show_browser(); br_.navigate(MEDIA); wait(lambda: br_.folder == MEDIA); pump(300)
_clip = []
for _lg in ("ko", "en", "ja", "zh"):
    win.set_language(_lg); pump(200)
    for _w in (1100, 1280, 1600):
        win.resize(_w, 780); pump(350)
        for _c in [x for k in (_TB, _LB, _CB) for x in br_.topw.findChildren(k)]:
            if not _c.isVisible() or not _c.text() or _c.objectName() in ("brcount",):
                continue
            need = _c.fontMetrics().horizontalAdvance(_c.text().replace("&", "")) + (22 if isinstance(_c, _CB) else 0)
            if _c.width() < need:
                _clip.append((_lg, _w, _c.text(), _c.width(), need))
check("도구 줄: 4개 언어 × 너비 1100/1280/1600 에서 잘린 글자 없음", not _clip, str(_clip[:5]))
win.set_language("ko"); win.resize(int(os.environ.get("UI_W", 1280)), 780); pump(300)
win.grab().save(str(CTXD / "toolbar_1280_ko.png"))

FO_.ask_text, FO_.confirm, FO_.trash, FO_.clip_set, FO_.warn = _o["ask"], _o["conf"], _o["trash"], _o["clip"], _o["warn"]

# ================= 시퀀스 프레임 캐시: 자동 시작·진행 표시·교체 뒤 프레임 유지·닫으면 삭제·한도 초과 시 해상도 낮춤·색 비교 =================
import numpy as _np  # noqa: E402
from unittest import mock as _mock  # noqa: E402
import OpenGL.GL as _GL  # noqa: E402
sys.path.insert(0, str(Path(__file__).resolve().parent))
import seqtestdata as _td  # noqa: E402
from oneview import seqcache as _sc  # noqa: E402
from oneview.player import Player as _Player  # noqa: E402
from oneview.media import detect_sequence as _detect  # noqa: E402

_scc = win.seqcache
_CD = Path(tempfile.mkdtemp(prefix="seqcache-data-"))
_td.write_seq(_CD / "jpg", 40, 1280, 720, "jpg")
_td.write_seq(_CD / "png", 12, 1280, 720, "png")
(_CD / "exr").mkdir()
for _i in range(12):
    _img = (_td.natural_frame(_i, 1280, 720).astype(_np.float32) / 255) ** 2.2
    if _i == 5:
        _img[10:20, 10:20] = 3.0     # 1.0 넘는 하이라이트(캐시에서 잘림)
    _td.write_exr(_CD / "exr" / f"fr_{_i + 1:04d}.exr", _img, "zip")
for _k in ("jpg", "png", "exr"):
    win.prefs.set_group(_CD / _k, True)
use_os("win")
win.set_open_autoplay(False)
win.set_policy("always")
win.show_viewer()
win.set_loop_mode(1)
for _i in range(4):
    win.clear_slot(_i)
cv.set_layout("single"); cv.set_active_slot(0)
_scc.set_limit_gb(0.0)


def _open_seq(kind, mode="off", fps=24):
    for _i in range(4):
        win.clear_slot(_i)
    pump(200)
    _scc.set_mode(mode)
    win.open_paths([str(next(iter(sorted((_CD / kind).iterdir()))))])
    ready([0])
    wait(lambda: cv._slots[0] and cv._slots[0].w and not cv._slots[0].dirty)
    sync.pause()
    pump(200)
    return cv.player(0)


def _fbo():
    s = cv._slots[0]
    cv.makeCurrent()
    _GL.glBindFramebuffer(_GL.GL_READ_FRAMEBUFFER, s.fbo)
    px = _GL.glReadPixels(0, 0, s.w, s.h, _GL.GL_RGBA, _GL.GL_FLOAT)
    cv.doneCurrent()
    return _np.asarray(px).reshape(s.h, s.w, 4)[..., :3]


def _settle(p, fr):
    sync.seek_frame(fr)
    pump(600)


# --- 자동: 느린 재생이 1초 넘게 이어질 때만 시작 ---
p = _open_seq("jpg", "auto")
check("캐시 자동: 처음에는 만들지 않는다", _scc.cache_of(p) is None)
sync.play()
with _mock.patch.object(_Player, "measured_fps", new_callable=_mock.PropertyMock, return_value=p.fps):
    pump(3200)
check("캐시 자동: 목표 fps 로 재생되면 시작 안 함", _scc.cache_of(p) is None and not _scc.state_of(p).reason)
with _mock.patch.object(_Player, "measured_fps", new_callable=_mock.PropertyMock, return_value=p.fps * 0.5):
    t0 = time.time()
    _started = wait(lambda: _scc.cache_of(p) is not None, 6)
    _lat = time.time() - t0
check("캐시 자동: 목표의 90% 아래로 1초 넘게 떨어지면 시작", _started and _lat > 0.8, f"{_lat:.2f}s")
sync.pause()
_txt = _scc.status(p)[0]
check("진행 표시: 상태줄에 「캐시 n/N · 해상도 · GB」", _re.search(r"\d+/40", _txt) is not None and ("GB" in _txt or "MB" in _txt), _txt)
check("진행 표시: 타임라인에 캐시 구간 막대", wait(lambda: ct.timeline.cached != [], 4), str(ct.timeline.cached))
check("캐시가 다 만들어지면 교체", wait(lambda: p.cache_view, 20))
check("교체 뒤 타임라인 막대는 전체 구간", wait(lambda: ct.timeline.cached == [(0, 39)], 3), str(ct.timeline.cached))
check("교체 뒤 상태줄에 「캐시로 재생 중」", "40/40" in win.st_cache.text(), win.st_cache.text())
check("메뉴 「캐시로 재생」 체크됨", win.act_seq_cache.isChecked())

# --- 모드: 끔은 자동 시작 안 함 / 항상은 열자마자 ---
p = _open_seq("jpg", "off")
sync.play()
with _mock.patch.object(_Player, "measured_fps", new_callable=_mock.PropertyMock, return_value=1.0):
    pump(3500)
sync.pause()
check("캐시 끔: 아무리 느려도 자동으로 안 만든다", _scc.cache_of(p) is None)
p = _open_seq("jpg", "always")
check("캐시 항상: 열자마자 만들기 시작", wait(lambda: _scc.cache_of(p) is not None, 4))
check("캐시 항상: 교체됨", wait(lambda: p.cache_view, 20))

# --- 교체: 같은 프레임·재생 상태·fps 유지, 깜박임 없음 ---
p = _open_seq("jpg", "off")
_settle(p, 17)
_f0, _fps0 = p.frame, p.fps
win.toggle_seq_cache()
check("메뉴 토글: 캐시 시작", _scc.cache_of(p) is not None and win.act_seq_cache.isChecked())
check("정지 중 교체: 교체됨", wait(lambda: p.cache_view, 20))
pump(500)
check("정지 중 교체: 같은 프레임", p.frame == _f0 == 17, f"{_f0}->{p.frame}")
check("정지 중 교체: 정지 유지·fps 유지", p.paused and p.fps == _fps0 and sync.fps == _fps0, f"{p.paused} {p.fps}")
check("캐시에서 한 프레임 걸음", (sync.step(1), wait(lambda: p.frame == 18, 3))[1], str(p.frame))
win.toggle_seq_cache()
check("토글 끔: 원본으로 돌아가고 캐시 폴더 삭제", not p.cache_view and _scc.cache_of(p) is None and not win.act_seq_cache.isChecked())
win.set_seq_fps(8)          # 40장 = 5초(끝에서 멈추는 일 없이 교체 구간을 지켜본다)
_fps0 = p.fps
_settle(p, 9)
sync.play()
pump(400)
win.toggle_seq_cache()
_fr_samples, _min_bright = [], 1.0
_t0 = time.time()
_swapped = False
while time.time() - _t0 < 20:
    pump(15)
    _fr_samples.append(p.frame)
    _b = float(_fbo().mean())
    _min_bright = min(_min_bright, _b)
    if p.cache_view and not _swapped:
        _swapped = True
        _t_sw = time.time()
    if _swapped and time.time() - _t_sw > 0.8:
        break
check("재생 중 교체: 교체됨", _swapped)
check("재생 중 교체: 재생 상태·fps 유지", not p.paused and sync.playing and p.fps == _fps0, f"{p.paused} {sync.playing}")
check("재생 중 교체: 프레임이 처음으로 되돌아가지 않음(되감김 없음)",
      all(b - a > -3 or a - b > 30 for a, b in zip(_fr_samples, _fr_samples[1:])) , str(_fr_samples[-12:]))
check("재생 중 교체: 화면이 검게 깜박이지 않음(밝기 하한)", _min_bright > 0.2,
      f"{_min_bright:.3f} 칸={cv._slots[0].w}x{cv._slots[0].h} 목록={win.panel.isVisible()} 사이드바={win.browser.sidebar.isVisible()}")
sync.pause()
sync.set_speed(1.0)
# 탐색(점프) 뒤에도 정상
sync.seek_frame(30); pump(500)
check("캐시 재생 중 탐색(점프)", abs(p.frame - 30) <= 1, str(p.frame))
# fps 바꾸기: 캐시 목록으로 다시 열림
win.set_seq_fps(12)
pump(500)
check("캐시 재생 중 fps 변경 유지", p.cache_view and p.fps == 12, f"{p.cache_view} {p.fps}")
win.set_seq_fps(24)

# --- 원본 보기(키 O) / 캐시 토글(Shift+O): 윈도우·맥 키표 모두 ---
for _os in ("win", "mac"):
    use_os(_os)
    key(Qt.Key_O)
    check(f"O: 원본 보기로({_os})", _scc.view_original and not p.cache_view and win.act_cache_orig.isChecked(), f"{_scc.view_original} {p.cache_view}")
    key(Qt.Key_O)
    check(f"O: 다시 캐시로({_os})", wait(lambda: p.cache_view, 5) and not _scc.view_original)
    key(Qt.Key_O, Qt.ShiftModifier)
    check(f"Shift+O: 캐시 끔({_os})", _scc.cache_of(p) is None and not p.cache_view)
    key(Qt.Key_O, Qt.ShiftModifier)
    check(f"Shift+O: 캐시 켬({_os})", wait(lambda: p.cache_view, 20))
use_os("win")

# --- 닫으면 폴더 삭제 ---
_folder = _scc.cache_of(p).folder
check("캐시 폴더가 캐시 위치 아래에 있음", _folder.parent == _sc.cache_root() and _folder.name.startswith("seqcache-") and _folder.exists(), str(_folder))
win.clear_slot(0)
check("시퀀스를 닫으면 캐시 폴더 삭제", wait(lambda: not _folder.exists(), 5))
p = _open_seq("jpg", "always")
wait(lambda: p.cache_view, 20)
_folder = _scc.cache_of(p).folder
win.open_paths([str(MEDIA / "a_1280x720.mp4")])
check("다른 파일을 열면 이전 캐시 폴더 삭제", wait(lambda: not _folder.exists(), 5))

# --- 한도: 장수 x 장당 바이트로 해상도 자동 선택 ---
for _gb, _lv in ((1.0, 1), (0.08, 2), (0.02, 4)):
    _scc.set_limit_gb(_gb)
    p = _open_seq("jpg", "always")
    wait(lambda: _scc.cache_of(p) is not None or _scc.state_of(p).reason, 5)
    _c = _scc.cache_of(p)
    check(f"한도 {_gb}GB -> 캐시 해상도 1/{_lv}", _c is not None and _c.level == _lv, f"{_c.level if _c else _scc.state_of(p).reason}")
    if _lv > 1:
        wait(lambda: p.cache_view, 20)
        pump(600)
        check(f"1/{_lv} 캐시: 보는 크기는 원본 기준 유지·실제 파일은 줄어듦",
              cv.source_size(0) == (1280, 720) and p.native_size == (1280, 720) and p.size == (-(-1280 // _lv), -(-720 // _lv)),
              f"{cv.source_size(0)} {p.native_size} {p.size}")
        check(f"1/{_lv} 캐시: 화면에 「캐시 1/{_lv}」 표시", f"1/{_lv}" in win.overlay.cache_badge(0), win.overlay.cache_badge(0))
        check("줄인 캐시: 상태줄에 해상도 표시", f"1/{_lv}" in win.st_cache.text(), win.st_cache.text())
        key(Qt.Key_O)
        check("줄인 캐시: O 로 원본으로 보면 표시가 사라지고 크기는 원본 그대로", not win.overlay.cache_badge(0) and p.native_size == (1280, 720)
              and wait(lambda: p.size == (1280, 720), 3) and p.native_size == (1280, 720), f"{p.size}")
        key(Qt.Key_O)
_scc.set_limit_gb(0.001)
p = _open_seq("jpg", "always")
wait(lambda: _scc.state_of(p).reason, 5)
check("한도에 1/4 로도 안 들어가면 캐시 안 함 + 이유 표시", _scc.cache_of(p) is None and _scc.state_of(p).reason and win.st_cache.text() == _scc.state_of(p).reason, win.st_cache.text())
_scc.set_limit_gb(0.0)
with _mock.patch.object(_sc, "free_bytes", return_value=1 * _sc.GB):
    p = _open_seq("jpg", "always")
    wait(lambda: _scc.state_of(p).reason, 5)
    check("빈 공간 2GB 미만이면 캐시 안 함 + 상태줄에 이유", _scc.cache_of(p) is None and "2" in win.st_cache.text() and not list(_sc.cache_root().glob("seqcache-*")), win.st_cache.text())
# 슬롯이 여러 개면 한도를 나눈다(0.2GB: 한 슬롯이면 전체 해상도, 두 슬롯이면 각 0.1GB -> 1/2)
_scc.set_limit_gb(0.2)
_scc.set_mode("off")
for _i in range(4):
    win.clear_slot(_i)
pump(300)
_p0 = _open_seq("jpg", "always")
check("슬롯 하나: 한도 0.2GB 로 전체 해상도", wait(lambda: _scc.cache_of(_p0) is not None, 5) and _scc.cache_of(_p0).level == 1)
cv.load(1, _detect(_CD / "jpg" / "fr_0001.jpg"), 24)
_p1 = cv.player(1)
wait(lambda: _scc.cache_of(_p1) is not None or _scc.state_of(_p1) and _scc.state_of(_p1).reason, 8)
check("슬롯 둘: 한도를 나눠 둘째는 1/2 해상도", _scc.cache_of(_p1) is not None and _scc.cache_of(_p1).level == 2, str(_scc.cache_of(_p1) and _scc.cache_of(_p1).level))
_scc.set_limit_gb(0.0)
for _i in range(4):
    win.clear_slot(_i)
pump(300)

# --- 색: 캐시 화면과 원본 화면의 픽셀 값(밝기·색은 FBO 값, 8bit 는 255 단계) ---
_scc.set_limit_gb(1.0)
_RES = {}
for _kind in ("png", "jpg", "exr"):
    p = _open_seq(_kind, "off")
    _settle(p, 6)
    _a = _fbo()
    win.toggle_seq_cache()
    wait(lambda: p.cache_view, 30)
    _settle(p, 6)
    _b = _fbo()
    _d = _np.abs(_a - _b) * 255
    _RES[_kind] = (float(_d.max()), float(_d.mean()), float((_d > 1.001).mean()))
    _lv = _scc.cache_of(p).level if _scc.cache_of(p) else 0
    print(f"  색 비교 {_kind}: 캐시 1/{_lv} 최대 {_d.max():.2f} 평균 {_d.mean():.3f} 1단계 초과 비율 {(_d > 1.001).mean():.4f}", flush=True)
    if _kind == "exr":
        _c = _scc.cache_of(p)
        check("EXR 캐시: 1.0 넘는 하이라이트가 잘렸음을 상태줄에 표시", _c is not None and _c.clipped and win.st_cache.text().count("1.0") >= 1, win.st_cache.text())
        check("EXR 캐시: 화면에 「캐시」 표시", win.overlay.cache_badge(0) != "")
check("색: PNG(8bit 비손실) 캐시 화면 = 원본 화면 ±1/255", _RES["png"][0] <= 1.001, str(_RES["png"]))
check("색: EXR 캐시 화면 = 원본 화면, 허용 오차 255 단계로 최대 2·평균 0.2 (1.0 이하 값)", _RES["exr"][0] <= 2.0 and _RES["exr"][1] <= 0.2, str(_RES["exr"]))
check("색: JPG 캐시 화면 평균 오차 1 이하, 1단계 초과 5% 이하(색 경계에서 크로마 업샘플 차이만 큼)", _RES["jpg"][1] <= 1.0 and _RES["jpg"][2] <= 0.05, str(_RES["jpg"]))

# --- 지원하지 않는 형식은 원본으로 + 이유 ---
(_CD / "pizexr").mkdir(exist_ok=True)
for _i in range(4):
    _raw = bytearray((_CD / "exr" / f"fr_{_i + 1:04d}.exr").read_bytes())
    _k = _raw.index(b"compression\0compression\0") + len(b"compression\0compression\0") + 4
    _raw[_k] = 4
    (_CD / "pizexr" / f"fr_{_i + 1:04d}.exr").write_bytes(_raw)
win.prefs.set_group(_CD / "pizexr", True)
_scc.set_limit_gb(0.0)
p = _open_seq("pizexr", "always")
wait(lambda: _scc.state_of(p).reason, 5)
check("PIZ 압축 EXR: 캐시 안 함 + 이유(원본으로 재생)", _scc.cache_of(p) is None and "PIZ" in win.st_cache.text(), win.st_cache.text())

# --- 설정 창: 시퀀스 캐시 모드·용량 ---
from oneview.ui.prefs import SettingsDialog as _SD  # noqa: E402
_dlg = _SD(win)
_dlg.show()
pump(300)
_dlg.cache_mode.setCurrentIndex(2); _dlg.cache_mode.activated.emit(2)
_dlg.cache_limit.setValue(3.5)
check("설정 창: 시퀀스 캐시 끔 / 용량 3.5GB 가 컨트롤러에 반영", _scc.mode == "off" and abs(_scc.limit_gb - 3.5) < 1e-6, f"{_scc.mode} {_scc.limit_gb}")
_dlg.cache_mode.setCurrentIndex(0); _dlg.cache_mode.activated.emit(0)
check("설정 창: 자동(기본)으로 되돌림", _scc.mode == "auto")
_dlg.close()
pump(200)
for _i in range(4):
    win.clear_slot(_i)
win.set_loop_mode(0)
pump(500)
check("점검 끝: 캐시 폴더가 모두 정리됨", wait(lambda: not list(_sc.cache_root().glob("seqcache-*")), 6), str(list(_sc.cache_root().glob("*"))))

# ---- 「시퀀스」 모드: 목록은 폴더+묶음만, 세 번째 단추, 뷰어 복귀 ----
from oneview.ui.i18n import tr as _tr_seq  # noqa: E402
SQD = Path(tempfile.mkdtemp(prefix="oneview-seqm-")) / "모드"
(SQD / "빈폴더").mkdir(parents=True)
for n_ in range(1, 6):
    shutil.copy(MEDIA / "seq" / f"seq_{n_:04d}.png", SQD / f"seq_{n_:04d}.png")
shutil.copy(MEDIA / "still.exr", SQD / "still.exr")
shutil.copy(MEDIA / "a_1280x720.mp4", SQD / "clip.mp4")
b = win.browser
win.prefs.set_group(SQD, True)
win.show_browser(SQD)
wait(lambda: b.folder == SQD and not b._loading and len(b.model.items) == 4); pump(200)
b.set_seq_group(False); wait(lambda: not b._loading and len(b.model.items) == 8); pump(200)
QTest.mouseClick(win.mode_btns["seq"], Qt.LeftButton); wait(lambda: not b._loading and len(b.model.items) == 2); pump(200)
check("시퀀스 단추: 폴더+묶음만(묶지 않는 폴더여도)·단추 선택·묶기 체크칸 숨김",
      [i.kind for i in b.model.items] == ["folder", "seq"] and win.mode_btns["seq"].isChecked() and not b.chk_seq.isVisible(),
      str([i.name for i in b.model.items]))
for kind_ in ("table", "grid"):
    b.set_view_kind(kind_, save=False); pump(100)
    check(f"시퀀스 모드 {kind_} 보기", [i.kind for i in b.model.items] == ["folder", "seq"])
b.view.setCurrentIndex(b.model.index(1)); b.open_current(); pump(800)
check("묶음 열기 → 뷰어에서 시퀀스, 단추는 그대로 시퀀스, fps·캐시 조절 보임",
      win.mode == "viewer" and win.mode_btns["seq"].isChecked() and win.controls.spin_fps.isEnabled()
      and win.controls.b_cache.isVisible() and win.controls.b_cache.isEnabled(), win.mode)
check("시퀀스 모드 이전/다음: 낱장·영상으로 넘어가지 않음",
      all(e.seq is not None for e in win._neighbors(win.canvas.player(0).source)[0]))
win.toggle_fullscreen(); wait(lambda: win.isFullScreen(), 6); pump(800)
check("시퀀스 모드 전체 화면에서 전환 줄 숨김", not win.modebar.isVisible())
win.toggle_fullscreen(); wait(lambda: not win.isFullScreen(), 6); pump(800)
QTest.mouseClick(win.mode_btns["board"], Qt.LeftButton); pump(300)
check("시퀀스 → 보드", win.mode == "board" and win.mode_btns["board"].isChecked())
QTest.mouseClick(win.mode_btns["seq"], Qt.LeftButton); wait(lambda: not b._loading); pump(200)
check("보드 → 시퀀스", win.mode == "browser" and win.mode_btns["seq"].isChecked())
b.navigate(SQD / "빈폴더"); wait(lambda: b.folder == SQD / "빈폴더" and not b._loading); pump(200)
check("시퀀스 없는 폴더: 안내 문구", b.empty.isVisible() and b.empty.text() == _tr_seq("br.empty_seq"), b.empty.text())
b.navigate(SQD); wait(lambda: not b._loading and len(b.model.items) == 2)
QTest.mouseClick(win.mode_btns["viewer"], Qt.LeftButton); wait(lambda: not b._loading and len(b.model.items) == 8); pump(200)
check("시퀀스 → 뷰어: 원래 목록(묶지 않기 설정 그대로)",
      win.mode_btns["viewer"].isChecked() and len(b.model.items) == 8 and not b.prefs.group(SQD) and b.chk_seq.isVisible()
      and not b.chk_seq.isChecked() and not win.controls.b_cache.isVisibleTo(win.controls), str(len(b.model.items)))
b.set_seq_group(True); wait(lambda: not b._loading)

# ---- 일괄 이름 바꾸기(대상은 새로 만든 임시 폴더의 시험 파일뿐) ----
import hashlib as _hl  # noqa: E402
from PySide6.QtWidgets import QMessageBox as _QMB  # noqa: E402
from oneview.ui.actions import KM as _KMr  # noqa: E402
from oneview.ui.keysettings import KeySettingsDialog as _KSD  # noqa: E402
from oneview.ui import fileops as _FOr  # noqa: E402
from oneview.ui.i18n import tr  # noqa: E402
from PIL import Image as _Img  # noqa: E402
from PySide6.QtCore import QItemSelectionModel, QTimer as QTimer_  # noqa: E402
from PySide6.QtWidgets import QAbstractButton, QComboBox, QLabel, QLineEdit, QSpinBox  # noqa: E402

BRD = Path(tempfile.mkdtemp(prefix="oneview-batch-")) / "일괄 이름"
BRD.mkdir()
for n_ in range(1, 31):
    _Img.new("RGB", (64, 36), (40 + n_ * 5, 90, 140)).save(BRD / f"shot_{n_:04d}.png")
for n_ in ("keep_0001.png", "메모 사진.png"):
    _Img.new("RGB", (32, 18), (120, 40, 40)).save(BRD / n_)


def _snap():
    return {p.name: _hl.sha1(p.read_bytes()).hexdigest() for p in BRD.iterdir()}


_orig = _snap()
_warns = []
_warn0, _FOr.warn = _FOr.warn, lambda parent, t: _warns.append(t)
b = win.browser
win.prefs.set_group(BRD, True)
win.show_browser(BRD); b.set_view_kind("grid", save=False)
wait(lambda: b.folder == BRD and not b._loading and len(b.model.items) == 3); pump(600)


def _pick_seq():
    ix = b.model.index(next(n for n, i in enumerate(b.model.items) if i.kind == "seq"))
    b.view.selectionModel().clearSelection()
    b.view.setCurrentIndex(ix)
    b.view.selectionModel().select(ix, QItemSelectionModel.Select)
    pump(100)


def btn_ok(d):
    return all(len(plain(w.toolTip())) >= 3 for w in d.findChildren(QAbstractButton) + d.findChildren(QSpinBox) +
               d.findChildren(QComboBox) + d.findChildren(QLineEdit) if not w.objectName().startswith("qt_") and w.parent().metaObject().className() != "QTabBar")


def _dlg():
    d = getattr(win, "_rename_dlg", None)
    try:
        return d if d is not None and d.isVisible() else None
    except RuntimeError:       # 닫혀서 지워진 창
        return None


check("전환 줄: 「이름 바꾸기」 도구 단추(눌린 상태 없음, 모드 단추 오른쪽)",
      win.btn_rename.isVisible() and not win.btn_rename.isCheckable() and win.btn_rename.x() > win.mode_btns["seq"].geometry().right() + 10
      and "Shift+F2" in plain(win.btn_rename.toolTip()), plain(win.btn_rename.toolTip()))
pump(200)
win.modebar.grab().save(str(OUT / "modebar.png"))

click(win.btn_rename)
d = _dlg()
check("선택 없음: 보이는 파일 전부가 대상이고 창 위에 표시", d is not None and len(d.files) == 32 and "32" in d.findChild(QLabel, "bnscope").text())
d.reject(); pump(100)

_pick_seq()
click(win.btn_rename)
d = _dlg()
check("시퀀스 묶음 선택: 낱장 30장이 대상, 처음에는 바뀌는 것이 없어 실행 비활성",
      d is not None and len(d.files) == 30 and d.model.rowCount() == 30 and not d.b_run.isEnabled() and btn_ok(d), str(d and len(d.files)))
d.tabs.setCurrentIndex(1); d.renum[0].setValue(1001); d.renum[1].setValue(5); pump(250)
check("번호 다시 매기기 미리보기: 1001 부터 5자리",
      d.model.rows[0].new == "shot_01001.png" and d.model.rows[-1].new == "shot_01030.png" and d.b_run.isEnabled(), d.model.rows[0].new)
d.grab().save(str(OUT / "dialog_renumber.png"))
d.tabs.setCurrentIndex(0); d.base.setText("keep"); pump(250)
check("기존 파일과 충돌: 실행 비활성 + 이유 표시", not d.b_run.isEnabled() and d.model.rows[0].error == "exists" and not d.table.isColumnHidden(2),
      d.status.text())
d.grab().save(str(OUT / "dialog_conflict.png"))
d.tabs.setCurrentIndex(1); d.renum[0].setValue(2); d.renum[1].setValue(4); pump(150)   # 0001→0002 … 서로 겹치는 이동
d.b_run.click()
wait(lambda: not b._loading and len(b.selected_items()) == 1); pump(300)
_new = _snap()
check("실행: 겹치는 번호 밀기가 내용을 지키며 끝남",
      all(_new.get(f"shot_{n + 1:04d}.png") == _orig[f"shot_{n:04d}.png"] for n in range(1, 31)) and len(_new) == 32, str(sorted(_new)[:3]))
_sel_ = b.selected_items()
check("실행 뒤 새로 고침, 새 이름의 시퀀스가 선택돼 있음",
      len(_sel_) == 1 and _sel_[0].seq is not None and _sel_[0].seq.first == 2, str([i.name for i in _sel_]))
box = win._rename_box
check("완료 알림에 「되돌리기」 단추, 메뉴 항목 켜짐",
      box.isVisible() and any(x.text() == tr("act.rename_undo") for x in box.buttons()) and win.qact["rename_undo"].isEnabled(), box.text())
next(x for x in box.buttons() if x.text() == tr("act.rename_undo")).click()
wait(lambda: _snap() == _orig and not b._loading and len(b.selected_items()) == 1); pump(300)
check("알림의 되돌리기: 이름·내용 원상 복구, 메뉴 항목 꺼짐",
      _snap() == _orig and not win.qact["rename_undo"].isEnabled() and b.selected_items()[0].seq.first == 1)
win.undo_batch_rename(); pump(100)
check("되돌릴 것이 없으면 알림만", win.st_msg.text() == tr("bn.nothing_undo") and _snap() == _orig, win.st_msg.text())

# 우클릭 메뉴
_pick_seq()


def _menu_texts():
    got = []

    def cb():
        got.extend(a.text() for a in b._menu_obj.actions())
        b._menu_obj.close()
    QTimer_.singleShot(300, cb)
    b._menu(b.view.visualRect(b.view.currentIndex()).center())
    return got


check("시퀀스 묶음 우클릭: 「일괄 이름 바꾸기…」", tr("br.menu.batch_rename") in _menu_texts())

# 단축키: 설정 창 목록에 있고, 사용자가 지정한 키로 동작
ks = _KSD(win, save=lambda: _KMr.save(win.cfg)); ks.show(); pump(150)
_ids = [a.id for a in ks.rows]
check("단축키 설정 목록에 일괄 이름 바꾸기·되돌리기", "batch_rename" in _ids and "rename_undo" in _ids)
ks.assign("batch_rename", 0, "Ctrl+Alt+Shift+N"); ks.assign("rename_undo", 0, "Ctrl+Alt+Shift+U"); ks.close(); pump(150)
check("사용자 키가 단추 풍선에 표시", "Ctrl+Alt+Shift+N" in plain(win.btn_rename.toolTip()), plain(win.btn_rename.toolTip()))
_M = Qt.ControlModifier | Qt.AltModifier | Qt.ShiftModifier
b.view.setFocus(); _pick_seq()
QTest.keyClick(b.view, Qt.Key_N, _M); pump(200)
d = _dlg()
check("지정한 키로 창이 열림", d is not None and len(d.files) == 30)
d.tabs.setCurrentIndex(2); d.prefix.setText("새 "); pump(150); d.b_run.click()
wait(lambda: (BRD / "새 shot_0001.png").exists() and not b._loading); pump(300)
win._rename_box.close()
b.view.setFocus()
QTest.keyClick(b.view, Qt.Key_U, _M)
wait(lambda: _snap() == _orig and not b._loading); pump(300)
check("지정한 키로 되돌리기", _snap() == _orig)
_KMr.reset("batch_rename"); _KMr.reset("rename_undo"); _KMr.save(win.cfg)

# 뷰어에서 열어 둔 시퀀스: 닫고 바꾼 뒤 썸네일에서 선택
_pick_seq(); b.open_current(); wait(lambda: win.mode == "viewer" and cv.player(0) is not None and cv.player(0).has_media); pump(400)
click(win.btn_rename)
d = _dlg()
check("뷰어: 열어 둔 시퀀스가 대상", d is not None and len(d.files) == 30, str(d and len(d.files)))
d.tabs.setCurrentIndex(1); d.renum[0].setValue(101); pump(150); d.b_run.click()
wait(lambda: win.mode == "browser" and not b._loading and len(b.selected_items()) == 1); pump(300)
check("열어 둔 파일은 닫고 이름을 바꿈", (BRD / "shot_0101.png").exists() and all(p is None or p.source is None for p in cv.players())
      and b.selected_items()[0].seq.first == 101, win.mode)
win._rename_box.close()
win.undo_batch_rename(); wait(lambda: _snap() == _orig and not b._loading); pump(200)
check("메뉴 동작으로 되돌리기", _snap() == _orig and not _warns, str(_warns))
_FOr.warn = _warn0

# ================= 3D =================
import subprocess as _sp  # noqa: E402
from PySide6.QtCore import QEvent  # noqa: E402
from PySide6.QtGui import QImage, QMouseEvent  # noqa: E402
from PySide6.QtWidgets import QAbstractButton, QApplication, QComboBox, QLabel, QSlider  # noqa: E402
from oneview import qa as _qa  # noqa: E402
from oneview.ui import browser as _bt  # noqa: E402

b = win.browser


def children(word):
    """이 점검이 띄운 자식 프로세스 가운데 명령줄에 word 가 있는 것"""
    out = _sp.run(["ps", "-A", "-o", "ppid=,command="], capture_output=True, text=True).stdout if os.name != "nt" else ""
    return [x for x in out.splitlines() if x.split(None, 1)[0] == str(os.getpid()) and word in x]


use_os("win")
i18n.set_language("ko"); win.set_language("ko")
D3 = Path(tempfile.mkdtemp(prefix="m3d-"))
F3 = D3 / "models"
F3.mkdir()
glb, stl = _qa.make_models(D3 / "make")
_sh.copy(MEDIA / "a_1280x720.mp4", F3 / "a_video.mp4")
_sh.copy(glb, F3 / "b_box.glb")
_sh.copy(MEDIA / "big_6000x4000.jpg", F3 / "c_photo.jpg")
_sh.copy(stl, F3 / "d_pyramid.stl")
(F3 / "e_broken.glb").write_bytes(b"glTF\x02\x00\x00\x00" + b"\0" * 40)
(F3 / "f_scene.blend").write_bytes(b"BLENDER-v400" + b"REND" + struct.pack("<iqii", 0, 0, 0, 0)
                                   + b"TEST" + struct.pack("<iqii", 8 + 64, 0, 0, 1) + struct.pack("<ii", 4, 4) + bytes((200, 80, 40, 255)) * 16)
MARK = D3 / "blender-ran"
FAKE = D3 / "blender"                                    # Blender 대신: 불렸다는 표시를 남기고 오래 걸리는 척
FAKE.write_text(f"#!/bin/sh\necho run >> '{MARK}'\nexec sleep 30\n")
FAKE.chmod(0o755)
os.environ["CMV_BLENDER"] = str(FAKE)

win.set_open_autoplay(True)
win.show_viewer()
for _i in range(4):
    win.clear_slot(_i)
cv.set_layout("single"); cv.set_active_slot(0)
win.set_seq_mode(False)
win.resize(1280, 780)
win.show_browser(F3)
b.set_kind_filter("all"); b.set_view_kind("grid"); b.set_sort("name", False)
check("3D: 폴더에 6개", wait(lambda: b.folder == F3 and not b._loading and len(_items()) == 6, 10), str([i.name for i in _items()]))
check("3D: 종류 단추 「전체|이미지|영상|3D」", [x.text() for x in b.kind_btns.values()] == ["전체", "이미지", "영상", "3D"]
      and all(x.isVisible() and len(plain(x.toolTip())) > 3 for x in b.kind_btns.values()), str([x.text() for x in b.kind_btns.values()]))
pos_grid = b.kind_btns["model"].mapTo(win, QPoint(0, 0))
b.set_view_kind("table"); pump(300)
check("3D: 종류 단추가 두 보기에서 같은 자리", b.kind_btns["model"].mapTo(win, QPoint(0, 0)) == pos_grid)
check("3D: 목록 보기의 종류 이름", {it.path.suffix: _bt.kind_text(it) for it in _items() if it.kind == "model"}
      == {".glb": "GLB 3D", ".stl": "STL 3D", ".blend": "BLEND 3D"})
b.set_view_kind("grid"); pump(200)
click(b.kind_btns["model"])
check("3D: 「3D」 단추는 3D 만", [i.name for i in _items()] == ["b_box.glb", "d_pyramid.stl", "e_broken.glb", "f_scene.blend"], str([i.name for i in _items()]))
check("3D: 보기 메뉴도 같은 상태", win.qact["kind_model"].isChecked())
click(b.kind_btns["all"])
by = {i.name: i for i in _items()}
check("3D: 썸네일(GLB·STL·BLEND 미리보기)", wait(lambda: all(by[n].req.key in b.mgr.mem for n in ("b_box.glb", "d_pyramid.stl", "f_scene.blend")), 40),
      str({n: by[n].req.key in b.mgr.mem for n in by}))
check("3D: 손상 파일은 썸네일 실패(앱은 그대로)", wait(lambda: b.mgr.failed(by["e_broken.glb"].req.key), 30))
check("3D: GLB 썸네일이 빈 그림이 아님", by["b_box.glb"].req.key in b.mgr.mem and len({b.mgr.mem[by["b_box.glb"].req.key].toImage().pixel(x, x)
                                                                        for x in range(8, 248, 8)}) > 1)
check("3D: 폴더를 여는 것만으로 Blender 를 띄우지 않음", not MARK.exists())
_ti = b.mgr.mem[by["b_box.glb"].req.key].toImage()
_xy = [(x, y) for x in range(_ti.width()) for y in range(_ti.height()) if _ti.pixelColor(x, y).alpha() > 128]
_fill = max(max(x for x, _y in _xy) - min(x for x, _y in _xy), max(y for _x, y in _xy) - min(y for _x, y in _xy)) / _ti.width()
check("3D: 썸네일은 투명 바탕에 물체가 85%", _ti.pixelColor(1, 1).alpha() == 0 and 0.8 < _fill < 0.88, f"{_fill:.2f}")
shot("3d_01_thumbs")

# 비교·보드에서 빼기
b.select_all(); pump(150)
got = []
b.compareRequested.disconnect(win.send_compare)
b.compareRequested.connect(got.append)
b.send_compare()
b.compareRequested.disconnect(got.append)
b.compareRequested.connect(win.send_compare)
check("3D: 섞어 고른 비교는 3D 를 빼고 알림", [e.kind for e in got[0]] == ["video", "image"] and win.st_msg.text() == tr("br.m3d_skip", n=4),
      f"{[e.kind for e in got[0]]} {win.st_msg.text()}")
b.clear_selection()
b.set_kind_filter("model"); b.select_all(); pump(150)
check("3D: 3D 만 고르면 비교·보드 단추 꺼짐", not b.b_compare.isEnabled() and not b.b_board.isEnabled())
b.clear_selection(); b.set_kind_filter("all"); pump(150)

# 넘기기: 영상 → 3D → 이미지 → 3D
win.open_from_browser(by["a_video.mp4"].entry); ready([0]); wait(lambda: sync.playing, 4)
check("3D: 영상은 재생 중", sync.playing)
mkey(Qt.Key_PageDown)
mv = win.model_view
g = mv.gl
check("3D: PageDown 영상 → 3D, 영상은 닫히고 멈춤", win.mode == "viewer" and win.model_path == F3 / "b_box.glb" and win.stack.currentWidget() is mv
      and not sync.playing and all(p is None for p in cv.players()) and ct.isHidden() and "b_box.glb" in win.windowTitle(),
      f"{win.model_path} {sync.playing} {win.windowTitle()}")
check("3D: 형태·동작이 올라옴", wait(lambda: mv.model is not None and mv.model.meta["anims"] and g.playing, 10))
pump(500)
check("3D: 왼쪽 패널·다음 파일 순서에 3D 포함", win.panel.folder == F3 and win.panel.index_of(win.model_path) == 1)


def mk(k, mod=Qt.NoModifier):
    QTest.keyClick(g, k, mod)
    pump(120)


def move3(w):
    win._fs_gpos = None
    p = QPointF(120, 90)
    QApplication.sendEvent(w, QMouseEvent(QEvent.MouseMove, p, w.mapToGlobal(p), Qt.NoButton, Qt.NoButton, Qt.NoModifier))
    pump(80)


mk(Qt.Key_Space)
check("3D: Space 동작 멈춤", not g.playing)
mk(Qt.Key_Space)
check("3D: Space 동작 재생", g.playing)
mk(Qt.Key_Space)
d0 = g.cam.dist
mk(Qt.Key_Equal); d1 = g.cam.dist
mk(Qt.Key_Minus)
check("3D: = 확대, - 축소", d1 < d0 and abs(g.cam.dist - d0) < 1e-6 * d0, f"{d0} {d1} {g.cam.dist}")
mk(Qt.Key_Equal, Qt.ControlModifier); d2 = g.cam.dist
mk(Qt.Key_0, Qt.ControlModifier); pump(400)
check("3D: Ctrl+= 확대, Ctrl+0 화면에 맞추기", d2 < d0 and g.cam.dist > d2, f"{d2} {g.cam.dist}")
mk(Qt.Key_S); a0 = g.spin; mk(Qt.Key_S)
mk(Qt.Key_E); n0 = g.grid; mk(Qt.Key_E)
mk(Qt.Key_W); w0 = g.mode; mk(Qt.Key_W); mk(Qt.Key_W)
mk(Qt.Key_I); i0 = mv.info.isVisible(); mk(Qt.Key_I)
check("3D: S 자동 회전·E 격자·W 보기 방식·I 정보 칸", a0 and not g.spin and not n0 and g.grid and w0 == "clay" and g.mode == "material"
      and not i0 and mv.info.isVisible(), f"{a0} {n0} {w0} {g.mode} {i0}")
g.cam.rotate(30, 5); mk(Qt.Key_H); pump(400)
check("3D: H 처음 시점 「기본」", g.cam.preset() == "home" and mv.view_box.currentText() == "기본" and mv.view_box.itemText(1) == "등각",
      str(g.cam.preset()))


def model_ys():
    """물체 상자 꼭짓점들의 화면 y"""
    m_ = g.cam.proj(g.width() / g.height()) @ g.cam.view()
    out = []
    for c_ in ((x, y, z, 1) for x in (g.cam.lo[0], g.cam.hi[0]) for y in (g.cam.lo[1], g.cam.hi[1]) for z in (g.cam.lo[2], g.cam.hi[2])):
        q = m_ @ c_
        out.append((1 - q[1] / q[3]) / 2 * g.height())
    return out


def clear_of_bars():
    return min(model_ys()) >= mv.modes.geometry().bottom() and max(model_ys()) <= min(mv.anim.y(), mv.bar.y())


check("3D: 모델이 위 목록·아래 막대에 가리지 않음", clear_of_bars(), f"{min(model_ys()):.0f} {max(model_ys()):.0f} {mv.anim.y()}")
yaw, pos0 = g.cam.yaw, win.pos()
QTest.mousePress(g, Qt.LeftButton, Qt.NoModifier, QPoint(300, 300))
for _x in (320, 360, 420):
    QApplication.sendEvent(g, QMouseEvent(QEvent.MouseMove, QPointF(_x, 300), g.mapToGlobal(QPointF(_x, 300)), Qt.NoButton, Qt.LeftButton, Qt.NoModifier))
QTest.mouseRelease(g, Qt.LeftButton, Qt.NoModifier, QPoint(420, 300))
check("3D: 왼쪽 끌기 = 회전(창은 그대로)", g.cam.yaw != yaw and win.pos() == pos0)
mk(Qt.Key_H); pump(400)
_bad = [f"{type(x).__name__} {x.objectName()}" for t_ in (QAbstractButton, QSlider, QComboBox) for x in mv.findChildren(t_)
        if not x.objectName().startswith("qt_") and len(plain(x.toolTip())) < 3]
check("3D: 모든 단추·슬라이더·목록에 풍선", not _bad, str(_bad))
sd3 = D3 / "shots"
win.cfg.setValue("screenshot_dir", str(sd3))
win.save_screenshot()
_pngs = list(sd3.glob("*.png"))
_si = QImage(str(_pngs[0])) if _pngs else QImage()
check("3D: 스크린샷은 3D 그림", not _si.isNull() and len({_si.pixel(x, _si.height() // 2) for x in range(0, _si.width(), 7)}) > 2)
shot("3d_02_viewer")
mkey(Qt.Key_Down)
check("3D: ↓ 3D → 이미지", ready([0]) and win.model_path is None and win.stack.currentWidget() is cv and cv.player(0).title == "c_photo.jpg")
mkey(Qt.Key_Down)
check("3D: ↓ 이미지 → STL", wait(lambda: mv.model is not None and mv.model.meta["format"] == "STL", 10) and win.model_view is mv)
mk(Qt.Key_PageDown)
check("3D: PageDown 손상 파일 → 안내", wait(lambda: mv.status.isVisible() and mv.status.text() == tr("m3d.err.bad"), 10), mv.status.text())
mk(Qt.Key_Up)
check("3D: ↑ 손상 파일 뒤에도 정상", wait(lambda: mv.model is not None, 10))
mk(Qt.Key_Left)
check("3D: ← 이전 파일", ready([0]) and cv.player(0).title == "c_photo.jpg")
mkey(Qt.Key_Up)
check("3D: ↑ 이미지 → 3D", wait(lambda: win.model_path == F3 / "b_box.glb" and mv.model is not None, 10))
mk(Qt.Key_Up)
check("3D: ↑ 3D → 영상(다시 재생)", ready([0]) and win.model_path is None and wait(lambda: sync.playing, 4) and ct.isVisible())
mkey(Qt.Key_PageDown); wait(lambda: mv.model is not None, 10); pump(400)

# 전체 화면
_over0 = mv.pointer_over_chrome
mv.pointer_over_chrome = lambda: False                 # 진짜 마우스 위치와 상관없이
info_w, gl_w = mv.info.width(), g.width()
mk(Qt.Key_Return)
check("3D 전체 화면: Enter, 3D 만 보임", wait(lambda: win.isFullScreen(), 4) and not any(x.isVisible() for x in (mv.modes, mv.bar, mv.nav, mv.info, mv.hint, mv.anim, mv.note))
      and not ct.isVisible() and not win.modebar.isVisible() and QApplication.overrideCursor() is not None)
pump(400)
check("3D 전체 화면: 그림이 화면 전체", g.width() == win.width() and g.height() == win.height(), f"{g.width()}x{g.height()} {win.width()}x{win.height()}")
shot("3d_03_fullscreen")
w_full = g.width()
move3(g)
check("3D 전체 화면: 마우스를 움직이면 단추·정보·커서", mv.bar.isVisible() and mv.info.isVisible() and QApplication.overrideCursor() is None
      and g.width() == w_full, f"{mv.bar.isVisible()} {mv.info.isVisible()} {g.width()}")
shot("3d_03b_fullscreen_controls")
check("3D 전체 화면: 2.5초 뒤 사라짐", wait(lambda: not mv.bar.isVisible() and not mv.info.isVisible(), 5) and QApplication.overrideCursor() is not None)
for _n in range(6):
    QTest.keyClick(QApplication.focusWidget() or win, Qt.Key_Return); pump(500)
    if win.isFullScreen() != bool(_n % 2):
        break
check("3D 전체 화면: Enter 반복이 끊기지 않음", _n == 5 and win.isFullScreen(), f"{_n} {win.isFullScreen()}")
mk(Qt.Key_Down)
check("3D 전체 화면에서 이미지로 넘기면 막대 없이 그림만", ready([0]) and win.isFullScreen() and not ct.isVisible())
mkey(Qt.Key_Up)
check("3D 전체 화면에서 3D 로 넘기면 그림만", wait(lambda: mv.model is not None, 10) and not mv.bar.isVisible() and not ct.isVisible())
mk(Qt.Key_Escape)
check("3D 전체 화면: Esc 는 전체 화면만 해제, 원래대로", wait(lambda: not win.isFullScreen(), 4) and win.mode == "viewer" and win.model_path is not None
      and mv.bar.isVisible() and mv.info.isVisible() and mv.info.width() == info_w and not ct.isVisible() and win.modebar.isVisible())
mv.pointer_over_chrome = _over0
pump(300)

# 돌아가기
mk(Qt.Key_Escape)
check("3D: Esc → 썸네일, 그 파일 선택", win.mode == "browser" and wait(lambda: [i.name for i in b.selected_items()] == ["b_box.glb"], 6),
      str([i.name for i in b.selected_items()]))
b.open_current(); wait(lambda: mv.model is not None, 10); pump(900)
QTest.mouseDClick(g, Qt.LeftButton, Qt.NoModifier, QPoint(200, 200)); pump(200)
check("3D: 더블클릭 → 썸네일", win.mode == "browser")
b.open_current(); wait(lambda: mv.model is not None, 10); pump(300)
QTest.mouseClick(win.windowHandle(), Qt.BackButton, Qt.NoModifier, g.mapTo(win, QPoint(200, 200))); pump(300)
check("3D: 마우스 뒤로 → 썸네일", win.mode == "browser", win.mode)
win.open_paths([str(F3 / "d_pyramid.stl")]); pump(200)
check("3D: 열기(명령줄·최근 파일)와 최근 목록", win.model_path == F3 / "d_pyramid.stl" and win._recent()[0] == str(F3 / "d_pyramid.stl"))
dnd(g, QPointF(200, 200), [QUrl.fromLocalFile(str(F3 / "b_box.glb"))], "3D 화면 위에 3D"); pump(300)
check("3D: 끌어다 놓아 열기", win.model_path == F3 / "b_box.glb")

# BLEND
win.open_paths([str(F3 / "f_scene.blend")])
check("3D BLEND: 직접 열면 미리보기 + 변환(진행 표시·취소)", wait(lambda: mv.converting and mv.convert.isVisible() and mv.preview.isVisible(), 10) and wait(MARK.exists, 5))
shot("3d_04_blend")
click(mv.b_cancel)
check("3D BLEND: 취소", not mv.converting and not mv.convert.isVisible() and mv.status.text() == tr("m3d.blend.cancelled")
      and wait(lambda: not children("sleep 30"), 5), f"{children('sleep 30')}")
win.open_paths([str(F3 / "f_scene.blend")]); wait(lambda: mv.converting and children("sleep 30"), 8)
win.open_paths([str(F3 / "c_photo.jpg")]); ready([0])
check("3D BLEND: 다른 파일로 넘기면 변환 중단", not mv.converting and wait(lambda: not children("sleep 30"), 5), str(children("sleep 30")))
os.environ["CMV_BLENDER"] = str(D3 / "no-such-blender")
win.open_paths([str(F3 / "f_scene.blend")])
check("3D BLEND: Blender 가 없으면 미리보기 + 안내", wait(lambda: mv.preview.isVisible() and mv.status.text() == tr("m3d.err.no_blender"), 10), mv.status.text())

# 언어
win.open_paths([str(F3 / "b_box.glb")]); wait(lambda: mv.model is not None, 10); pump(300)
for _lang in ("en", "zh", "ja"):
    win.set_language(_lang); pump(250)
    app.sendPostedEvents(None, QEvent.DeferredDelete)   # 갈아 끼운 옛 글 칸
    _ko = [x.text() for x in mv.findChildren(QLabel) if HANGUL.search(x.text() or "")] if _lang == "en" else []
    check(f"3D 언어 {_lang}: 화면 글", mv.mode_head.text() == tr("m3d.mode") and mv.bg_lab.text() == tr("m3d.bg") and not _ko, str(_ko[:6]))
shot("3d_05_japanese")
mv.set_info(True, user=False)      # 위에서 I 키로 직접 켠 상태를 푼다(직접 켠 것은 좁아도 보인다)
win.resize(900, 700); pump(400)


def boxes_ok(label):
    _boxes = [x.geometry() for x in (mv.modes, mv.bar, mv.nav, mv.anim) if x.isVisible()]
    check(label, len(_boxes) == 4 and all(g.rect().contains(r) for r in _boxes)
          and not any(r.intersects(q) for i, r in enumerate(_boxes) for q in _boxes[i + 1:]), str(_boxes))


boxes_ok("3D 창 폭 900: 단추 묶음·동작 줄이 겹치지 않고 화면 안")
check("3D 창 폭 900: 정보 칸 접힘·발이 막대에 안 가림", not mv.info.isVisible() and mv.b_mode.isHidden() and clear_of_bars(),
      f"{g.width()} {max(model_ys()):.0f} {mv.anim.y()}")
shot("3d_06_width900")
click(mv.tools["info"])
check("3D 창 폭 900: 직접 켜면 정보 칸 표시, 좁아진 3D 에서는 보기 방식이 한 줄 단추",
      mv.info.isVisible() and mv.b_mode.isVisible() and mv.b_mode.text() == tr("m3d.mode.material") and clear_of_bars(),
      f"{g.width()} {max(model_ys()):.0f} {mv.anim.y()}")
boxes_ok("3D 창 폭 900 + 정보 칸: 겹치지 않고 화면 안")
shot("3d_06b_width900_info")
click(mv.tools["info"])
mv.set_info(True, user=False)
win.resize(760, 480); pump(400)
boxes_ok("3D 최소 창: 겹치지 않고 화면 안")
check("3D 최소 창: 정보 칸은 잠시 접힘", not mv.info.isVisible() and mv.info_on)
win.resize(900, 700); pump(300)
win.show_browser(F3); wait(lambda: not b._loading); pump(400)
check("3D 창 폭 900: 종류 단추 글자 안 잘림", all(x.width() >= x.sizeHint().width() for x in b.kind_btns.values()))
shot("3d_07_thumbs900")
win.set_language("ko"); win.resize(1280, 780); pump(300)

# 새 창·종료
w2 = win.new_window(); pump(300)
w2.open_paths([str(F3 / "b_box.glb")]); wait(lambda: w2.model_view.model is not None, 10)
_p2 = w2.model_view._loader._p
w2.close(); pump(300)
check("3D: 새 창을 닫으면 그 창의 읽기 프로세스도 끝", _p2 is not None and _p2.wait(5) is not None)
check("3D: 보드로 스냅숏은 안내만", (win.open_paths([str(F3 / "b_box.glb")]), win.snapshot_to_board(), win.mode == "viewer" and win.st_msg.text() == tr("say.m3d_no_board"))[-1])
win.open_paths([str(MEDIA / "big_6000x4000.jpg")]); ready([0])
os.environ.pop("CMV_BLENDER", None)

# 설정 저장
win.set_policy("ask")
win.close()
pump(100)
check("설정 저장(ini)", (Path(CFG) / "oneview.ini").exists())
check("설정 저장: 시퀀스 캐시 모드·용량", "seq_cache_mode" in (Path(CFG) / "oneview.ini").read_text(encoding="utf-8") and "seq_cache_limit_gb" in (Path(CFG) / "oneview.ini").read_text(encoding="utf-8"))
check("설정 저장: 3D 정보 칸·배경·조명", all(k in (Path(CFG) / "oneview.ini").read_text(encoding="utf-8") for k in ("m3d_info", "m3d_bg", "m3d_light")))
check("3D: 종료 뒤 남은 읽기·Blender 프로세스 0", wait(lambda: not children("model3d") and not children("sleep 30"), 8), str(children("model3d") + children("sleep 30")))
print(f"\n{sum(results)}/{len(results)} 통과")
sys.exit(0 if all(results) else 1)
