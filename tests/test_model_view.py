"""3D 보기 화면: 단추별 조작, 자동 회전과 타이머, 시점·동작 고르기, 정보·알림 글. GL 없이(오프스크린) 돈다."""
import math
import os
import re
import string
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("CMV_TEST_HIDE", "1")
import numpy as np
import pytest
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QMouseEvent, QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from oneview.model3d import blend
from oneview.model3d.scene import Builder, Model
from oneview.ui import i18n, model_view
from oneview.ui.model_view import SPIN, VIEWS, ModelView, info_rows


class FakeLoader:
    def __init__(self, on_message):
        self.send, self.n, self.asked = on_message, 0, []

    def request(self, path):
        self.n += 1
        self.asked.append(path)
        return self.n

    def warm(self):
        pass

    cancel = close = warm


def box(**meta) -> Model:
    b = Builder("GLB", "m")
    b.add(np.float32([[0, 0, 0], [2, 0, 0], [0, 1, 0], [0, 0, 1]]), np.uint32([0, 1, 2, 0, 1, 3]))
    m = b.finish()
    m.meta |= meta
    return m


@pytest.fixture
def view(monkeypatch, tmp_path):
    QApplication.instance() or QApplication([])
    monkeypatch.setattr(model_view, "Loader", FakeLoader)
    monkeypatch.setenv("ONEVIEW_CACHE_DIR", str(tmp_path / "cache"))
    i18n.set_language("ko")
    v = ModelView()
    v.resize(1000, 700)
    v.show()
    QApplication.processEvents()
    (tmp_path / "모델 (1).glb").write_bytes(b"x" * 2048)
    v.open(tmp_path / "모델 (1).glb")
    give(v, box())
    yield v
    v.shutdown()
    v.close()


def give(v, m: Model, anims=None):
    v._on_message(v._id, "model", m.meta, m.arr)
    if anims:
        v._on_message(v._id, "anim", {"anims": [{"name": n, "duration": d, "frames": 2} for n, d in anims]}, {})


def drag(g, button, path, mod=Qt.NoModifier):
    """누르고 path 를 따라 끈다(놓지는 않는다)"""
    a = QPoint(300, 300)
    QTest.mousePress(g, button, mod, a)
    for x, y in path:
        p = QPointF(a) + QPointF(x, y)
        QApplication.sendEvent(g, QMouseEvent(QEvent.MouseMove, p, g.mapToGlobal(p), Qt.NoButton, button, mod))
    return a + QPoint(*path[-1])


def settle(v, sec=0.5):
    """부드러운 이동이 끝날 때까지"""
    end = time.time() + sec + 2
    while v.gl._ease is not None and time.time() < end:
        QTest.qWait(10)
    assert v.gl._ease is None


def cam(v):
    return v.gl.cam.yaw, v.gl.cam.pitch, v.gl.cam.dist, tuple(v.gl.cam.pivot)


# ---------------- 단추별 조작 ----------------
def test_left_drag_rotates(view):
    y, p, d, c = cam(view)
    end = drag(view.gl, Qt.LeftButton, [(10, 0), (50, 20)])
    QTest.mouseRelease(view.gl, Qt.LeftButton, pos=end)
    y2, p2, d2, c2 = cam(view)
    assert y2 != y and p2 > p and d2 == d and c2 == c            # 중심·거리는 그대로
    assert view.view_box.currentIndex() == -1 and view.view_box.placeholderText() == "자유 시점"


@pytest.mark.parametrize("button, mod", [(Qt.LeftButton, Qt.ShiftModifier), (Qt.RightButton, Qt.NoModifier), (Qt.MiddleButton, Qt.NoModifier)])
def test_pan_drags(view, button, mod):
    """오른쪽·가운데·⇧왼쪽 끌기 = 이동: 잡은 점이 커서를 따라온다"""
    menus = []
    view.gl.menuRequested.connect(menus.append)
    y, p, d, _c = cam(view)
    g = view.gl
    grabbed = g.cam.plane_point(300, 300, g.width(), g.height())
    end = drag(g, button, [(5, 0), (40, 25)], mod)
    assert np.allclose(g.cam.plane_point(340, 325, g.width(), g.height()), grabbed)
    QTest.mouseRelease(g, button, mod, end)
    assert cam(view)[:3] == (y, p, d) and menus == [] and g._ease is None      # 끌었으면 메뉴도 중심 맞추기도 없다


def test_right_click_opens_menu_without_moving(view, monkeypatch):
    shown = []
    monkeypatch.setattr(ModelView, "_popup_menu", lambda self, pos: shown.append(pos))
    view.gl.menuRequested.disconnect()
    view.gl.menuRequested.connect(view._popup_menu)
    before = cam(view)
    end = drag(view.gl, Qt.RightButton, [(2, 1)])                 # 4픽셀 안쪽의 떨림은 클릭
    QTest.mouseRelease(view.gl, Qt.RightButton, pos=end)
    assert len(shown) == 1 and cam(view) == before


def test_middle_click_centers_on_the_point(view, monkeypatch):
    """누른 표면이 화면 가운데이자 회전 중심이 된다(부드럽게)"""
    hit = np.array([0.5, 0.25, 0.1])
    asked = []
    monkeypatch.setattr(view.gl, "pick", lambda pos: asked.append(pos) or hit)
    y, p, d, c = cam(view)
    end = drag(view.gl, Qt.MiddleButton, [(1, 2)])
    QTest.mouseRelease(view.gl, Qt.MiddleButton, pos=end)
    assert asked == [QPointF(300, 300)] and view.gl._ease is not None and cam(view)[3] == c      # 바로 튀지 않는다
    settle(view)
    assert np.allclose(view.gl.cam.pivot, hit) and np.allclose(cam(view)[:3], (y, p, d))


def test_middle_click_on_empty_space(view):
    """빈 곳(표면 없음)을 눌러도 그 자리가 가운데로"""
    g = view.gl
    want = g.cam.plane_point(300, 300, g.width(), g.height())
    QTest.mouseClick(g, Qt.MiddleButton, pos=QPoint(300, 300))
    settle(view)
    assert np.allclose(g.cam.pivot, want)


def test_wheel_zooms_at_cursor(view):
    g = view.gl
    pos = QPointF(600, 150)
    p, d = g.cam.plane_point(600, 150, g.width(), g.height()), g.cam.dist
    QApplication.sendEvent(g, QWheelEvent(pos, g.mapToGlobal(pos), QPoint(), QPoint(0, 120), Qt.NoButton, Qt.NoModifier, Qt.NoScrollPhase, False))
    assert g.cam.dist < d and np.allclose(g.cam.plane_point(600, 150, g.width(), g.height()), p)


def test_double_click_does_nothing_special(view):
    before = cam(view)
    QTest.mouseDClick(view.gl, Qt.LeftButton, pos=QPoint(300, 300))
    QTest.mouseRelease(view.gl, Qt.LeftButton, pos=QPoint(300, 300))
    assert cam(view) == before and view.gl._drag is None


def test_second_button_during_drag_is_ignored(view):
    g = view.gl
    drag(g, Qt.LeftButton, [(20, 0)])
    QTest.mousePress(g, Qt.RightButton, pos=QPoint(320, 300))
    QTest.mouseRelease(g, Qt.RightButton, pos=QPoint(320, 300))
    assert g._drag[0] == "rotate"
    QTest.mouseRelease(g, Qt.LeftButton, pos=QPoint(320, 300))
    assert g._drag is None


# ---------------- 가려지지 않는 자리에 맞추기 ----------------
def on_screen(g, p):
    q = g.cam.proj(g.width() / g.height()) @ g.cam.view() @ np.array([*p, 1])
    return (q[0] / q[3] + 1) / 2 * g.width(), (1 - q[1] / q[3]) / 2 * g.height()


def inside_free(v):
    """물체 상자의 모든 꼭짓점이 위 목록과 아래 막대 사이에 있다"""
    g = v.gl
    top, bottom = g.insets
    lo, hi = g.cam.lo, g.cam.hi
    ys = [on_screen(g, (x, y, z))[1] for x in (lo[0], hi[0]) for y in (lo[1], hi[1]) for z in (lo[2], hi[2])]
    return top > 0 and bottom > 0 and top <= min(ys) and max(ys) <= g.height() - bottom


def test_fits_between_the_overlays(view):
    view.open(view.path)
    give(view, box(), [("a", 1.0)])
    assert inside_free(view) and view.gl.insets[1] >= view.gl.height() - view.anim.y()
    view.resize(500, 400)
    QApplication.processEvents()
    assert inside_free(view)                     # 손대지 않았으면 칸이 바뀔 때 다시 맞춘다
    view.gl.zoom_by(3)
    d = view.gl.cam.dist
    view.resize(900, 700)
    QApplication.processEvents()
    assert view.gl.cam.dist == d                 # 사용자가 확대한 뒤에는 그대로
    view.gl.home()
    settle(view)
    assert inside_free(view)


def test_narrow_folds_info_and_shading_list(view):
    assert view.info.isVisible() and view.b_mode.isHidden() and not view.mode_btns["clay"].isHidden()
    view.resize(700, 600)
    QApplication.processEvents()
    assert view.info.isHidden() and view.info_on and not view.tools["info"].isChecked()
    view.tools["info"].click()                   # 직접 켜면 좁아도 보인다
    assert view.info.isVisible() and view.tools["info"].isChecked()
    QApplication.processEvents()
    assert view.gl.width() < 560 and not view.b_mode.isHidden() and view.mode_btns["clay"].isHidden()
    view.mode_acts["clay"].trigger()
    assert view.gl.mode == "clay" and view.b_mode.text() == "클레이" and view.mode_btns["clay"].isChecked()


# ---------------- 자동 회전과 타이머 ----------------
def test_idle_view_has_no_timer(view):
    assert not view.gl._timer.isActive()


def test_auto_rotate_pause_resume_stop(view):
    g, b = view.gl, view.tools["spin"]
    assert not g._timer.isActive()
    QTest.mouseClick(b, Qt.LeftButton)
    assert g.spin and g._timer.isActive()
    y = g.cam.yaw
    QTest.qWait(120)
    assert g.cam.yaw != y and g.cam.pitch == pytest.approx(math.radians(12))          # 세로축으로만
    end = drag(g, Qt.LeftButton, [(30, 0)])                       # 잡으면 멈추고
    assert not g._timer.isActive()
    y = g.cam.yaw
    QTest.qWait(60)
    assert g.cam.yaw == y
    QTest.mouseRelease(g, Qt.LeftButton, pos=end)                 # 놓으면 이어진다
    assert g._timer.isActive()
    QTest.mouseClick(b, Qt.LeftButton)
    assert not g.spin and not g._timer.isActive()


def test_auto_rotate_speed():
    assert SPIN * 12 == pytest.approx(2 * math.pi)                # 12초에 한 바퀴


def test_timer_stops_when_hidden_or_minimized(view, monkeypatch):
    g = view.gl
    view.set_spin(True)
    assert g._timer.isActive()
    view.hide()
    assert not g._timer.isActive()
    view.show()
    QApplication.processEvents()
    assert g._timer.isActive() and g.spin
    monkeypatch.setattr(type(view), "isMinimized", lambda self: True)
    QApplication.sendEvent(view, QEvent(QEvent.WindowStateChange))
    QTest.qWait(20)
    assert not g._timer.isActive()
    monkeypatch.undo()
    QApplication.sendEvent(view, QEvent(QEvent.WindowStateChange))
    QTest.qWait(20)
    assert g._timer.isActive()


def test_hidden_view_jumps_instead_of_easing(view):
    view.hide()
    view.set_view("top")
    assert view.gl._ease is None and view.gl.cam.preset() == "top"


# ---------------- 시점 ----------------
def test_view_list_and_axis_widget(view):
    assert [view.view_box.itemText(i) for i in range(8)] == ["기본", "등각", "앞", "뒤", "왼쪽", "오른쪽", "위", "아래"]
    assert view.gl.cam.preset() == "home" and view.view_box.currentText() == "기본"
    view.view_box.activated.emit(VIEWS.index("top"))
    settle(view)
    assert view.view_box.currentText() == "위" and view.gl.cam.preset() == "top"
    ends = {n: p for _z, n, p, _c, _l in view.gizmo.ends()}
    view.set_view("iso")
    settle(view)
    ends = {n: p for _z, n, p, _c, _l in view.gizmo.ends()}
    QTest.mouseClick(view.gizmo, Qt.LeftButton, pos=ends["right"].toPoint())      # X 를 누르면 오른쪽에서
    settle(view)
    assert view.gl.cam.preset() == "right" and view.view_box.currentText() == "오른쪽"


def test_home_and_fit(view):
    g = view.gl
    start = cam(view)
    g.cam.rotate(80, 10)
    g.cam.pan(200, 50, g.height())
    g.zoom_by(3)
    yaw = g.cam.yaw
    QTest.mouseClick(view.tools["fit"], Qt.LeftButton)            # 맞추기: 보는 방향은 두고 전체가 들어오게
    settle(view)
    dist, pivot = g.framed(g.cam)
    assert g.cam.yaw == pytest.approx(yaw) and np.allclose(g.cam.pivot, pivot) and g.cam.dist == pytest.approx(dist)
    QTest.mouseClick(view.tools["home"], Qt.LeftButton)
    settle(view)
    y, *rest = cam(view)
    assert math.cos(y - start[0]) == pytest.approx(1)             # 한 바퀴 차이는 같은 방향
    assert np.allclose(np.hstack(rest), np.hstack(start[1:]))


def test_new_file_resets_view_but_keeps_choices(view):
    view.set_mode("wire")
    view.set_spin(True)
    view.set_background("light")
    view.gl.zoom_by(4)
    view.open(view.path)
    give(view, box())
    assert view.gl.cam.preset() == "home" and (view.gl.mode, view.gl.spin, view.gl.bg) == ("wire", True, "light")


def test_light_background_grid(view):
    view.light.setValue(150)
    view.bg_btns["light"].click()
    view.tools["grid"].click()
    assert (view.gl.light, view.gl.bg, view.gl.grid) == (1.5, "light", False)


def test_menu_has_everything(view):
    extra = []
    view.menu_extra = lambda m: extra.append(m)
    m = view.build_menu()
    text = [a.text() for a in m.actions() if not a.isSeparator()]
    assert text == ["화면에 맞추기", "처음 시점으로", "보기 방식", "시점", "배경", "바닥 격자", "자동 회전"] and extra == [m]
    subs = {a.text(): [b.text() for b in a.menu().actions()] for a in m.actions() if a.menu()}
    assert subs["보기 방식"] == ["재질", "클레이", "와이어프레임"] and len(subs["시점"]) == 8 and subs["시점"][0] == "기본"
    next(b for a in m.actions() if a.text() == "보기 방식" for b in a.menu().actions() if b.text() == "클레이").trigger()
    assert view.gl.mode == "clay" and view.mode_btns["clay"].isChecked()


# ---------------- 동작 ----------------
def test_clip_list_starts_with_idle(view):
    names = [("Walking_A", 1.0), ("Idle_B", 2.0), ("Death_A", 0.5)]
    view.open(view.path)
    give(view, box(), names)
    assert [view.clip_box.itemText(i) for i in range(3)] == [n for n, _d in names]       # 파일에 적힌 이름 그대로
    assert view.clip_box.currentText() == "Idle_B" and view.gl.playing and view.gl._timer.isActive() and view.anim.isVisible()
    view.clip_box.setCurrentIndex(2)
    view.clip_box.activated.emit(2)
    assert view.gl.clip == 2 and view.gl.duration == 0.5
    view.b_play.click()
    assert not view.gl.playing and not view.gl._timer.isActive()


def test_first_clip_when_no_idle_and_no_name(view):
    view.open(view.path)
    give(view, box(), [("", 1.0), ("Run", 1.0)])
    assert view.clip_box.currentText() == "동작 1"


def test_loop_off_stops_at_the_end_and_play_restarts(view):
    view.open(view.path)
    give(view, box(), [("a", 0.12)])
    assert view.gl.loop
    QTest.qWait(300)
    assert view.gl.playing                                        # 기본은 반복
    view.b_loop.click()
    QTest.qWait(300)
    assert not view.gl.playing and view.gl.time == pytest.approx(0.12) and not view.gl._timer.isActive()
    view.b_play.click()
    assert view.gl.playing and view.gl.time < 0.12


def test_no_clip_bar_without_animation(view):
    assert not view.anim.isVisible()


# ---------------- 글 ----------------
def test_info_rows(view):
    m = box(anims=[{"name": "a", "duration": 1.0, "frames": 2}, {"name": "b", "duration": 2.5, "frames": 2}])
    rows = dict(info_rows(view.path, m))
    assert dict(rows["일반"]) == {"파일 이름": "모델 (1).glb", "형식": "GLB", "크기": "2.0 KB", "파일 단위": "m", "객체": "0"}
    assert dict(rows["형상"]) == {"삼각형": "2", "점": "4", "가로 (X)": "2 m", "세로 (Z)": "1 m", "높이 (Y)": "1 m"}
    assert dict(rows["재질"]) == {"재질 수": "0", "포함된 텍스처": "0"}      # 우리가 채운 기본 재질은 세지 않는다
    assert dict(rows["애니메이션"]) == {"동작 수": "2", "길이": "1.0–2.5초"}


def test_says_why_it_is_gray(view):
    view.open(view.path)
    give(view, box(notes=[["no_mtl", 0]]))
    assert view.note.isVisible() and "MTL" in view.note.text()
    view.open(view.path)
    assert not view.note.isVisible()


def test_unreadable_texture_is_reported_once(view):
    view._on_texture(view._gen, 0, None)
    view._on_texture(view._gen, 1, None)
    assert view.model.meta["notes"] == [["tex_format", 0]] and view.note.isVisible()


def test_error_and_late_results(view):
    codes = []
    view.failed.connect(codes.append)
    view.open(view.path)
    old = view._id
    view.open(view.path)
    view._on_message(old, "error", {"code": "bad", "detail": ""}, {})      # 앞 파일의 늦은 결과는 버린다
    view._on_message(old, "model", box().meta, box().arr)
    assert codes == [] and view.model is None
    view._on_message(view._id, "error", {"code": "crash", "detail": ""}, {})
    assert codes == ["crash"] and view.status.isVisible() and view.status.text() == i18n.STR["m3d.err.crash"][0]


def test_blend_without_blender_shows_preview(view, monkeypatch):
    monkeypatch.setattr(blend, "find_blender", lambda: None)
    img = np.zeros((4, 4, 4), np.uint8)
    view.open(view.path)
    m = box(preview_only=True, app="Blender 5.0", format="BLEND")
    view._on_message(view._id, "model", m.meta, {"preview": img})
    assert view.preview.isVisible() and "Blender" in view.status.text()
    assert dict(dict(info_rows(view.path, view.model))["일반"])["만든 프로그램"] == "Blender 5.0"


def test_blend_conversion_result_replaces_preview(view, monkeypatch):
    import threading
    go = threading.Event()
    monkeypatch.setattr(blend, "find_blender", lambda: ("x", (5, 0)))
    monkeypatch.setattr(blend, "convert", lambda src, dst, started: (go.wait(5), box(app=None))[1])
    monkeypatch.setattr(Path, "touch", lambda self, *a, **k: None)
    view.open(view.path)
    m = box(preview_only=True, app="Blender 5.0", format="BLEND")
    view._on_message(view._id, "model", m.meta, {})
    assert view.status.isVisible() and "Blender" in view.status.text()
    go.set()
    end = time.time() + 5
    while view._proc is not None and time.time() < end:
        QTest.qWait(10)
    assert not view.model.meta.get("preview_only") and not view.status.isVisible() and view.model.meta["app"] == "Blender 5.0"


def test_blend_uncached_result_is_shown_without_leaving_a_file(view, monkeypatch):
    dsts = []
    monkeypatch.setattr(blend, "find_blender", lambda: ("x", (5, 0)))
    monkeypatch.setattr(blend, "convert", lambda src, dst, started: (dst.parent.mkdir(parents=True, exist_ok=True), dsts.append(dst), box(no_cache=True))[2])
    view.open(view.path)
    m = box(preview_only=True, app="Blender 5.0", format="BLEND")
    view._on_message(view._id, "model", m.meta, {})
    end = time.time() + 5
    while view._proc is not None and time.time() < end:
        QTest.qWait(10)
    assert not view.model.meta.get("preview_only") and not view.status.isVisible()
    assert dsts and not dsts[0].exists()                 # 빈 캐시 파일이 생기면 다음에 열 때 실패한다


def test_blend_elapsed_seconds_timeout_reason_and_log(view, monkeypatch):
    import threading
    go, logged = threading.Event(), []

    def convert(src, dst, started):
        go.wait(8)
        raise model_view.ModelError("blender_timeout", "code 1 start 0.4 stuck 179.6")
    monkeypatch.setattr(model_view, "log", logged.append)
    monkeypatch.setattr(blend, "find_blender", lambda: ("x", (5, 0)))
    monkeypatch.setattr(blend, "convert", convert)
    view._busy.setInterval(20)
    view.open(view.path)
    m = box(preview_only=True, app="Blender 5.0", format="BLEND")
    view._on_message(view._id, "model", m.meta, {})
    assert view.status.text().endswith(" 0초")
    view._since -= 75
    QTest.qWait(60)
    assert view.status.text() == i18n.STR["m3d.blend.busy"][0].format(n=75)
    go.set()
    end = time.time() + 5
    while view._proc is not None and time.time() < end:
        QTest.qWait(10)
    QTest.qWait(60)                                      # 끝난 뒤에는 초가 다시 덮어쓰지 않는다
    assert view.status.text() == i18n.STR["m3d.err.blender_timeout"][0] and not view._busy.isActive() and not view.convert.isVisible()
    assert logged == ["blend blender_timeout: code 1 start 0.4 stuck 179.6"]


def test_language_switch(view):
    i18n.set_language("en")
    try:
        view.retranslate()
        assert view.view_box.itemText(0) == "Default" and view.hint.text().startswith("Drag")
        assert dict(info_rows(view.path, view.model))["General"][0][0] == "File name"
    finally:
        i18n.set_language("ko")


def test_text_table_is_complete():
    """표의 자리표시자가 두 언어에서 같고, 코드가 쓰는 글·오류·알림이 모두 표에 있다"""
    def fields(s):
        return {f for _, f, _, _ in string.Formatter().parse(s) if f is not None}
    assert [k for k, (ko, en) in i18n.STR.items() if k.startswith("m3d.") and fields(ko) != fields(en)] == []
    root = Path(model_view.__file__).resolve().parents[1]
    src = "".join(p.read_text(encoding="utf-8") for p in [Path(model_view.__file__), *(root / "model3d").glob("*.py")])
    used = set(re.findall(r'tr\("(m3d\.[\w.]+)"', src)) | {f"m3d.err.{c}" for c in re.findall(r'ModelError\("(\w+)"', src)}
    used |= {f"m3d.note.{c}" for c in re.findall(r'\.note\("(\w+)"', src)} | {f"m3d.err.{c}" for c in re.findall(r'"code": "(\w+)"', src)}
    assert sorted(k for k in used if k not in i18n.STR) == []


@pytest.mark.parametrize("width", [900, 320, 290])
def test_bottom_buttons_are_not_cut_when_narrow(view, width):
    view.resize(width, 600)
    QApplication.processEvents()
    assert all(b.isVisible() and view.bar.rect().contains(b.geometry()) for b in view.tools.values())
    assert view.bar.x() >= 0 and view.bar.geometry().right() < view.gl.width()
