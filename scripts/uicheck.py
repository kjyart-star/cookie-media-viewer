"""UI 점검: 실제 창을 띄워 QTest 로 단축키·버튼을 누르고 상태 변화를 확인하며, 화면 상태별 window.grab() PNG 를 저장한다.
사용: uv run python scripts/uicheck.py <테스트 미디어 폴더> [출력 폴더]"""
import os
import sys
import tempfile
import time
from pathlib import Path

os.environ.setdefault("ONEVIEW_NOAUDIO", "1")
CFG = tempfile.mkdtemp(prefix="oneview-cfg-")
os.environ["ONEVIEW_SETTINGS_DIR"] = CFG
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
from PySide6.QtCore import QMimeData, QPointF, QUrl, Qt  # noqa: E402
from PySide6.QtGui import QDragEnterEvent, QDragMoveEvent, QDropEvent  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402

from oneview.__main__ import make_app  # noqa: E402

MEDIA = Path(sys.argv[1])
OUT = Path(sys.argv[2]) if len(sys.argv) > 2 else Path("uicheck_out")
OUT.mkdir(parents=True, exist_ok=True)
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
click(ct.b_loop)
check("반복 모드 한 개", ct.loop_mode == 1 and sync.loop)
click(ct.b_loop); click(ct.b_loop)
check("반복 모드 순환", ct.loop_mode == 0 and not sync.loop)
key(Qt.Key_M)
check("M 음소거", sync.muted)
key(Qt.Key_M)
# 타임코드/프레임 전환
t0 = ct.lbl_cur.text()
QTest.mouseClick(ct.lbl_cur, Qt.LeftButton)
pump(150)
check("타임코드↔프레임 전환", ct.frame_mode and ct.lbl_cur.text() != t0, f"{t0}->{ct.lbl_cur.text()}")
QTest.mouseClick(ct.lbl_cur, Qt.LeftButton)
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
key(Qt.Key_2)
check("2 → 100%", wait(lambda: abs(cv.zoom_percent - 100) < 1, 2), f"{cv.zoom_percent:.1f} {cv.layout} {cv.active_slot}")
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

# 파일 목록
win.open_paths([str(MEDIA / "seq")])
pump(300)
labels = [win.panel.list.item(i).text() for i in range(win.panel.list.count())]
check("목록에 시퀀스 한 줄", any("[" in t and "-" in t for t in labels), str(labels))
win.panel.set_folder(MEDIA)
idx = next(i for i, e in enumerate(win.panel.entries) if e.path.name == "b_640x480.mp4")
cv.set_active_slot(0)
it = win.panel.list.item(idx)
win.panel.list.itemDoubleClicked.emit(it)
check("목록 더블클릭 열기", wait(lambda: cv.player(0) and cv.player(0).title == "b_640x480.mp4"))
key(Qt.Key_PageDown)
check("PageDown 다음 파일", wait(lambda: cv.player(0) and cv.player(0).title != "b_640x480.mp4"), cv.player(0).title)
key(Qt.Key_PageUp)
check("PageUp 이전 파일", wait(lambda: cv.player(0) and cv.player(0).title == "b_640x480.mp4"))
shot("07_panel")
win.set_panel(False); pump(150)
check("목록 접기", not win.panel.isVisible())
win.set_panel(True)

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
win.open_paths([str(MEDIA / "seq" / "seq_0005.png")], 0)
check("낱장 열기 → 시퀀스(시작 프레임 5)", ready([0]) and wait(lambda: sync.frame == 4), str(sync.frame))
win.set_policy("never")
win.open_paths([str(MEDIA / "seq" / "seq_0005.png")], 0)
check("정책 안 함 → 낱장", wait(lambda: not isinstance(cv.player(0).source, Sequence)))
win.set_policy("always")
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
check("  → 목록 3개·첫 항목만 열림", len(win.panel.entries) == 3 and win.panel.folder == DND, f"{len(win.panel.entries)}")
for i in range(1, 4):
    win.clear_slot(i)
dnd(win.panel.list.viewport(), QPointF(30, 30), [U(str(DND / "日本語 テスト.png"))], "파일 목록 패널 위 파일")
check("  → 선택 슬롯에 로드", wait(lambda: cv.player(cv.active_slot) and cv.player(cv.active_slot).title == "日本語 テスト.png"))
dnd(win.panel.list.viewport(), QPointF(30, 30), [U(str(DND))], "파일 목록 패널 위 폴더")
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
key(Qt.Key_Down); key(Qt.Key_Down)
check("팟플레이어 영상: ↓ 음량 내림", sync.volume == v0 - 10, str(sync.volume))
key(Qt.Key_Up)
check("팟플레이어 영상: ↑ 음량 올림", sync.volume == v0 - 5, str(sync.volume))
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
check("프리셋 전환", KM.preset == "frame" and "Left" in win.qact["step_back"].text(), win.qact["step_back"].text())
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
key(Qt.Key_Down)
check("프레임 검토: ↓ 다음 파일", wait(lambda: cv.player(0).title == "b_640x480.mp4"), cv.player(0).title)
key(Qt.Key_Up)
check("프레임 검토: ↑ 이전 파일", wait(lambda: cv.player(0).title == "a_1280x720.mp4"), cv.player(0).title)
check("메뉴에 현재 프리셋 키 표시", "Up" in win.qact["file_prev"].text() or "↑" in win.qact["file_prev"].text(), win.qact["file_prev"].text())
KM.set_preset("potplayer")
check("프리셋 복귀 시 메뉴 키 갱신", "PageUp" in win.qact["file_prev"].text() and "Up" not in win.qact["file_prev"].text().replace("PageUp", ""))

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

# 설정 저장
win.set_policy("ask")
win.close()
pump(100)
check("설정 저장(ini)", (Path(CFG) / "oneview.ini").exists())
print(f"\n{sum(results)}/{len(results)} 통과")
sys.exit(0 if all(results) else 1)
