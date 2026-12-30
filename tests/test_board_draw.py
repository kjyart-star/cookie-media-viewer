"""보드 드로잉(ui/board_draw.py): 실제 마우스·펜 이벤트, 붙은 획의 따라가기(픽셀), 저장·불러오기, 되돌리기 단추."""
import json
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("CMV_TEST_HIDE", "1")
import time
from pathlib import Path

import pytest
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QColor, QImage, QInputDevice, QMouseEvent, QPointingDevice, QTabletEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from oneview.ui import board as BD
from oneview.ui import board_draw as BDraw
from oneview.ui import i18n, windows
from oneview.ui.main_window import MainWindow

BASE = "#406080"


def _wait(cond, t=10.0):
    end = time.time() + t
    while time.time() < end:
        QApplication.processEvents()
        if cond():
            return True
        time.sleep(0.005)
    return False


@pytest.fixture
def env(tmp_path, monkeypatch, capfd):
    QApplication.instance() or QApplication([])
    for k in ("ONEVIEW_SETTINGS_DIR", "ONEVIEW_THUMB_DIR", "ONEVIEW_CACHE_DIR"):
        monkeypatch.setenv(k, str(tmp_path / k))
        (tmp_path / k).mkdir()
    img = QImage(400, 300, QImage.Format_RGB32)
    img.fill(QColor(BASE))
    png = tmp_path / "a.png"
    img.save(str(png), "PNG")
    w = MainWindow()
    w.set_language("ko")
    w.resize(1100, 750)
    w.show()
    w.show_board()
    yield w, png, tmp_path
    for x in windows.all_windows():
        for b in x.boards.boards():
            b.ask_save = lambda: "discard"
    windows.close_all()
    for x in windows.all_windows():
        x.close()
    i18n.set_language("ko")
    QApplication.processEvents()
    err = capfd.readouterr().err
    assert "Traceback" not in err, err


def _item(w, png, at=(0, 0)):
    """400×300 그림 하나를 배율 1 로 가운데에"""
    b = w.board
    n = len(b.items())
    b.add_paths([png], QPointF(*at))
    assert _wait(lambda: len(b.items()) == n + 1 and not b.pending_batches() and not b.loading())
    it = b.items()[-1]
    it.sc = 1.0
    it.setPos(*at)
    it.update()
    b.view.resetTransform()
    b.view.centerOn(0, 0)
    b.clear_selection()
    return it


def _vp(b, x, y) -> QPoint:
    return b.view.mapFromScene(QPointF(x, y))


def _mouse(b, kind, p: QPoint, button=Qt.LeftButton, mods=Qt.NoModifier):
    buttons = Qt.NoButton if kind == QEvent.MouseButtonRelease else button
    btn = Qt.NoButton if kind == QEvent.MouseMove else button
    vp = b.view.viewport()
    QApplication.sendEvent(vp, QMouseEvent(kind, QPointF(p), QPointF(vp.mapToGlobal(p)), btn, buttons, mods))


def _drag(b, *pts, mods=Qt.NoModifier, button=Qt.LeftButton, steps=8):
    """장면 좌표의 꺾은선을 마우스로 끈다"""
    qs = [_vp(b, *p) for p in pts]
    _mouse(b, QEvent.MouseButtonPress, qs[0], button, mods)
    for a, c in zip(qs, qs[1:]):
        for i in range(1, steps + 1):
            _mouse(b, QEvent.MouseMove, a + (c - a) * i / steps, button, mods)
    _mouse(b, QEvent.MouseButtonRelease, qs[-1], button, mods)


def _px(b, x, y) -> QColor:
    """장면 점이 화면에 보이는 색"""
    QApplication.processEvents()
    img = b.view.viewport().grab().toImage()
    p = _vp(b, x, y)
    r = img.devicePixelRatio()
    return img.pixelColor(int(p.x() * r), int(p.y() * r))


def _near(c: QColor, hexv: str, tol=40) -> bool:
    d = QColor(hexv)
    return abs(c.red() - d.red()) <= tol and abs(c.green() - d.green()) <= tol and abs(c.blue() - d.blue()) <= tol


RED = BDraw.COLORS[0][1]


def _draw_on(b, tool="marker", color=0, width=1):
    b.set_tool(tool)
    b.set_color(color)
    b.set_width(width)
    assert b.drawing and b.drawbar.isVisible()


def test_draw_undo_redo_and_dirty(env):
    w, png, tmp = env
    b = w.board
    assert not b.drawing and not b.drawbar.isVisible() and not b.b_undo.isEnabled() and not b.b_redo.isEnabled()
    QTest.keyClick(b.view, Qt.Key_D)
    assert b.drawing and b.b_draw.isChecked() and w.qact["board_draw"].isChecked()
    _draw_on(b)
    assert not b.dirty
    _drag(b, (-100, 0), (100, 0))
    assert len(b.ink.strokes) == 1 and b.undo.count() == 1 and b.dirty and b.title().endswith("*")
    assert _near(_px(b, 0, 0), RED)
    assert b.b_undo.isEnabled() and not b.b_redo.isEnabled() and "그리기" in b.b_undo.toolTip() and "Z" in b.b_undo.toolTip()
    b.b_undo.click()
    assert not b.ink.strokes and not b.dirty and not _near(_px(b, 0, 0), RED) and b.b_redo.isEnabled()
    b.b_redo.click()
    assert len(b.ink.strokes) == 1 and _near(_px(b, 0, 0), RED)
    QTest.keyClick(b.view, Qt.Key_Z, Qt.ControlModifier)
    assert not b.ink.strokes
    # 점 하나
    p = _vp(b, 30, 30)
    _mouse(b, QEvent.MouseButtonPress, p)
    _mouse(b, QEvent.MouseButtonRelease, p)
    assert len(b.ink.strokes) == 1 and _near(_px(b, 30, 30), RED)


def test_history_buttons_without_draw_and_per_tab(env):
    w, png, tmp = env
    b = w.board
    _item(w, png)
    assert not b.drawing and b.b_undo.isVisible() and b.b_undo.isEnabled()
    b.b_undo.click()
    assert not b.items() and not b.b_undo.isEnabled() and b.b_redo.isEnabled()
    b.b_redo.click()
    assert len(b.items()) == 1
    b2 = w.boards.new_tab()
    assert not b2.b_undo.isEnabled() and not b2.b_redo.isEnabled() and not b2.drawing
    _draw_on(b2)
    _drag(b2, (-50, 0), (50, 0))
    assert b2.b_undo.isEnabled() and len(b2.ink.strokes) == 1 and not b.ink.strokes and b.undo.index() == 1
    assert "그리기" in b2.b_undo.toolTip()
    w.set_language("en")                          # 쌓아 둔 동작 이름도 지금 언어로
    assert "Draw" in b2.b_undo.toolTip() and "그리기" not in b2.b_undo.toolTip()
    w.set_language("ko")
    w.boards.select(0)
    assert w.board is b and b.b_undo.isEnabled() and not b.drawbar.isVisible()
    b.set_tool("pen")
    assert b.drawbar.tools["pen"].isChecked()
    w.boards.select(1)
    assert b2.drawbar.tools["pen"].isChecked(), "도구 선택은 탭이 함께 쓴다"


def test_shift_line_eraser_clear(env):
    w, png, tmp = env
    b = w.board
    _draw_on(b)
    _drag(b, (-200, -100), (-100, -20), (0, -100), mods=Qt.ShiftModifier)
    assert len(b.ink.strokes[0].pts) == 2
    assert _near(_px(b, -100, -100), RED) and not _near(_px(b, -100, -20), RED)
    for y in (0, 60, 120):
        _drag(b, (-100, y), (100, y))
    n = b.undo.count()
    b.set_tool("eraser")
    _drag(b, (0, -30), (0, 90), steps=2)        # 빠른 끌기도 사이의 획을 놓치지 않는다
    assert len(b.ink.strokes) == 2 and b.undo.count() == n + 1
    b.step_undo()
    assert len(b.ink.strokes) == 4 and [s.pts[0][1] for s in b.ink.strokes] == [-100, 0, 60, 120]
    b.step_redo()
    assert len(b.ink.strokes) == 2
    _drag(b, (300, 300), (310, 300))             # 아무것도 안 닿으면 단계가 안 생긴다
    assert b.undo.count() == n + 1
    b.drawbar.b_clear.click()
    assert not b.has_ink() and b.undo.count() == n + 2 and not b.drawbar.b_clear.isEnabled()
    b.step_undo()
    assert len(b.ink.strokes) == 2


def test_draw_mode_blocks_select_and_esc_restores(env):
    w, png, tmp = env
    b = w.board
    it = _item(w, png)
    it.setSelected(True)
    before = it.snap()
    _draw_on(b)
    _drag(b, (-50, 0), (50, 40))
    assert it.snap() == before and b.selected() == [it] and len(it.strokes) == 1 and not b.ink.strokes
    # 가운데 버튼 이동·휠 확대는 그대로
    c0, z0 = b.view.center_scene(), b.view.zoom
    _drag(b, (100, 100), (40, 60), button=Qt.MiddleButton)
    assert (b.view.center_scene() - c0).manhattanLength() > 20 and len(it.strokes) == 1
    b.view.set_zoom(z0 * 2)
    assert b.view.zoom == pytest.approx(z0 * 2)
    b.view.set_zoom(z0)
    b.view.centerOn(0, 0)
    QTest.keyPress(b.view, Qt.Key_Space)
    _drag(b, (100, 100), (60, 60))
    QTest.keyRelease(b.view, Qt.Key_Space)
    assert len(it.strokes) == 1
    b.view.centerOn(0, 0)
    QTest.keyClick(b.view, Qt.Key_Escape)
    assert not b.drawing and b.selected() == [it] and not b.drawbar.isVisible()
    _drag(b, (0, -80), (90, -80))                # 끄면 예전처럼 항목이 움직인다
    assert it.pos().x() == pytest.approx(90, abs=2) and len(it.strokes) == 1
    QTest.keyClick(b.view, Qt.Key_Escape)
    assert not b.selected()


def test_tool_keys_and_memory(env):
    w, png, tmp = env
    b = w.board
    assert BDraw.PREFS == {"tool": "pen", "color": 0, "width": 1}
    for key, tool in ((Qt.Key_M, "marker"), (Qt.Key_L, "hl"), (Qt.Key_X, "eraser"), (Qt.Key_N, "pen")):
        QTest.keyClick(b.view, key)
        assert BDraw.PREFS["tool"] == tool and b.drawing and b.drawbar.tools[tool].isChecked()
    QTest.keyClick(b.view, Qt.Key_BracketRight)
    QTest.keyClick(b.view, Qt.Key_BracketRight)
    assert BDraw.PREFS["width"] == 2
    QTest.keyClick(b.view, Qt.Key_BracketLeft)
    assert BDraw.PREFS["width"] == 1
    b.drawbar.colors[4].click()
    b.drawbar.tools["hl"].click()
    BDraw.PREFS.update(tool="pen", color=0, width=1)
    BDraw.load_prefs(w.cfg)
    assert BDraw.PREFS == {"tool": "hl", "color": 4, "width": 1}


def test_strokes_follow_item(env):
    w, png, tmp = env
    b = w.board
    it = _item(w, png)
    _draw_on(b)
    _drag(b, (50, -60), (150, -60))             # 그림 안의 오른쪽 위
    _drag(b, (150, 100), (280, 100))            # 그림 밖으로 나가는 획
    assert len(it.strokes) == 2 and _near(_px(b, 100, -60), RED) and _near(_px(b, 270, 100), RED), "밖으로 나간 부분도 보인다"
    assert b.view.itemAt(_vp(b, 270, 100)) is None, "밖으로 나간 획은 클릭 대상이 아니다"
    b.set_draw(False)
    it.setSelected(True)

    def red_at(x, y):
        b.clear_selection()
        ok = _near(_px(b, x, y), RED)
        it.setSelected(True)
        return ok
    b.set_pos_size(it, QPointF(-100, 50))
    assert red_at(0, -10) and not red_at(100, -60)
    b.set_pos_size(it, sc=0.5)
    assert red_at(-50, 20)
    b.set_pos_size(it, QPointF(0, 0), sc=1.0)
    b.rotate_by(90)
    assert red_at(60, 100) and not red_at(100, -60)
    b.step_undo()
    b.flip(True)
    assert red_at(-100, -60) and not red_at(100, -60)
    b.flip(True)
    b.flip(False)
    assert red_at(100, 60)
    b.flip(False)
    b.duplicate()
    dup = b.selected()[0]
    assert dup is not it and len(dup.strokes) == 2
    b.clear_selection()
    assert _near(_px(b, 128, -32), RED)          # 28 px 비껴 놓인 복제본의 획
    b.step_undo()
    it.setSelected(True)
    other = _item(w, png, (600, 0))
    b.arrange_grid()
    b.view.resetTransform()
    b.view.centerOn(it.pos())
    c = it.mapToScene(QPointF(100, -60))
    assert _near(_px(b, c.x(), c.y()), RED), "정렬 뒤에도 그림을 따라간다"
    b.clear_selection()
    other.setSelected(True)
    it.setSelected(False)
    b.to_front()
    it.setSelected(True)
    other.setSelected(False)
    b.delete_selected()
    assert not b.has_ink() and not _near(_px(b, c.x(), c.y()), RED)
    b.step_undo()
    assert len(it.strokes) == 2 and _near(_px(b, c.x(), c.y()), RED)


def test_popup_shows_item_strokes(env):
    w, png, tmp = env
    b = w.board
    it = _item(w, png)
    _draw_on(b)
    _drag(b, (-100, 0), (100, 0))
    b.set_draw(False)
    b.open_popup(it)
    QApplication.processEvents()
    pop = b.popup
    img = pop.grab().toImage()
    r = pop.image_rect()
    k = img.devicePixelRatio()
    c = r.center()
    assert _near(img.pixelColor(int(c.x() * k), int(c.y() * k)), RED)
    assert _near(img.pixelColor(int(c.x() * k), int((r.top() + 20) * k)), BASE)
    b.close_popup()


def test_highlighter_does_not_darken_itself(env):
    w, png, tmp = env
    b = w.board
    _item(w, png)
    _draw_on(b, "hl", color=2)
    _drag(b, (-100, 0), (100, 0), (-100, 2))     # 같은 자리를 두 번 지나는 한 획
    once = _px(b, -150 + 100, 1)
    _drag(b, (-100, 60), (100, 60))
    single = _px(b, -50, 60)
    assert abs(once.red() - single.red()) <= 6 and abs(once.blue() - single.blue()) <= 6
    assert not _near(single, BASE, 20) and not _near(single, BDraw.COLORS[2][1], 20), "아래 그림이 비친다"


def test_width_is_screen_width_then_scales(env):
    w, png, tmp = env
    b = w.board
    _draw_on(b)
    b.view.set_zoom(2.0)
    _drag(b, (-50, 0), (50, 0))
    assert b.ink.strokes[0].w == pytest.approx(BDraw.WIDTHS["marker"][1] / 2)


def test_save_load_old_and_broken(env):
    w, png, tmp = env
    b = w.board
    it = _item(w, png)
    _draw_on(b)
    _drag(b, (-50, 0), (50, 40))                 # 그림에
    _drag(b, (-300, -250), (-200, -250), (-150, -200))      # 빈 곳에
    f = tmp / "x.cmvboard"
    assert b.save_to(f) and not b.dirty
    d = json.loads(f.read_text(encoding="utf-8"))
    assert len(d["ink"]) == 1 and len(d["items"][0]["strokes"]) == 1
    want = (it.strokes[0].pts, b.ink.strokes[0].pts)
    b2 = w.boards.new_tab()
    assert b2.load_from(f) and not b2.dirty
    assert (b2.items()[0].strokes[0].pts, b2.ink.strokes[0].pts) == want
    assert b2.items()[0].strokes[0].color == RED
    # 옛 파일(획 없음)
    old = {k: v for k, v in d.items() if k != "ink"}
    old["items"] = [{k: v for k, v in r.items() if k != "strokes"} for r in d["items"]]
    (tmp / "old.cmvboard").write_text(json.dumps(old), encoding="utf-8")
    assert b2.load_from(tmp / "old.cmvboard") and len(b2.items()) == 1 and not b2.has_ink()
    # 깨진 획은 그 획만 건너뛴다
    good = d["ink"][0]
    bad = [None, 5, "x", {}, {**good, "pts": []}, {**good, "pts": [[1]]}, {**good, "pts": [["a", 2]]},
           {**good, "w": -1}, {**good, "w": "nan"}, {**good, "color": "nope"}, {**good, "tool": "laser"},
           {**good, "pts": [[1, 2], [1, 2, 3]]}, {**good, "pts": [[1e400, 0]]}]
    d["ink"] = bad + [good]
    d["items"][0]["strokes"] = "broken"
    (tmp / "bad.cmvboard").write_text(json.dumps(d), encoding="utf-8")
    assert b2.load_from(tmp / "bad.cmvboard") and len(b2.ink.strokes) == 1 and len(b2.items()) == 1
    assert b2.new_board() and not b2.has_ink() and not b2.b_undo.isEnabled()
    _draw_on(b2)
    _drag(b2, (0, 0), (40, 0))
    assert len(b2.ink.strokes) == 1


def test_many_strokes_cache_stays_correct(env):
    """획이 많으면 그림판 캐시를 쓴다: 이동·확대·그리는 중·지우기·뒤집기 뒤에도 화면이 맞아야 한다"""
    w, png, tmp = env
    b = w.board
    it = _item(w, png)

    def many(owner, y0):
        owner.strokes = [BDraw.Stroke("pen", RED, 4.0, [(-100 + i % 7, y0), (100, y0)]) for i in range(BDraw.CACHE_MIN + 5)]
        owner.ink_changed()
    many(b.ink, -200)
    many(it, 0)
    k = it.dims()[1] / BDraw.UNIT                  # 그림 좌표로 다시
    it.strokes = [BDraw.Stroke("pen", RED, 4.0 / k, [(-100 / k, 50 / k), (-20 / k, 50 / k)]) for _ in it.strokes]
    it.ink_changed()
    assert _near(_px(b, 0, -200), RED) and _near(_px(b, -60, 50), RED)
    assert b.ink.cache.img is not None and it.ink_cache.img is not None
    b.view.centerOn(40, 20)                        # 이동
    assert _near(_px(b, 0, -200), RED) and _near(_px(b, -60, 50), RED)
    b.view.set_zoom(1.3)                           # 확대 직후(늘려 붙임)와 멈춘 뒤(다시 그림)
    assert _near(_px(b, 50, -200), RED)
    assert _wait(lambda: False, 0.3) is False
    assert _near(_px(b, 50, -200), RED) and _near(_px(b, -60, 50), RED) and not _near(_px(b, 60, 50), RED)
    it.setSelected(True)
    b.flip(True)
    b.clear_selection()
    assert _near(_px(b, 60, 50), RED) and not _near(_px(b, -60, 50), RED)
    b.view.resetTransform()
    b.view.centerOn(0, 0)
    _draw_on(b, "marker", color=4)
    p, q = _vp(b, -100, -150), _vp(b, 100, -150)
    _mouse(b, QEvent.MouseButtonPress, p)
    _mouse(b, QEvent.MouseMove, q)
    assert _near(_px(b, 0, -150), BDraw.COLORS[4][1]) and _near(_px(b, 0, -200), RED), "긋는 중"
    _mouse(b, QEvent.MouseButtonRelease, q)
    assert _near(_px(b, 0, -150), BDraw.COLORS[4][1])
    b.step_undo()
    assert not _near(_px(b, 0, -150), BDraw.COLORS[4][1]) and _near(_px(b, 0, -200), RED)
    b.clear_ink()
    assert not _near(_px(b, 0, -200), RED) and not _near(_px(b, 60, 50), RED)


def test_tablet_pressure(env):
    w, png, tmp = env
    b = w.board
    _draw_on(b)
    dev = QPointingDevice("t-pen", 7, QInputDevice.DeviceType.Stylus, QPointingDevice.PointerType.Pen,
                          QInputDevice.Capability.Position | QInputDevice.Capability.Pressure, 1, 1)
    vp = b.view.viewport()

    def send(kind, x, pr):
        p = QPointF(_vp(b, x, 0))
        g = QPointF(vp.mapToGlobal(p.toPoint()))
        e = QTabletEvent(kind, dev, p, g, pr, 0, 0, 0, 0, 0, Qt.NoModifier,
                         Qt.LeftButton, Qt.NoButton if kind == QEvent.TabletRelease else Qt.LeftButton)
        QApplication.sendEvent(vp, e)
        return e.isAccepted()
    assert send(QEvent.TabletPress, -200, 0.05)
    for i in range(1, 41):
        send(QEvent.TabletMove, -200 + i * 10, 0.05 + 0.9 * i / 40)
    send(QEvent.TabletRelease, 200, 0.0)
    s = b.ink.strokes[0]
    assert len(b.ink.strokes) == 1 and s.pressured and s.pts[0][2] < 0.1 < 0.8 < s.pts[-1][2]
    QApplication.processEvents()
    img = vp.grab().toImage()

    def thick(x):
        p, r = _vp(b, x, 0), img.devicePixelRatio()
        return sum(_near(img.pixelColor(int(p.x() * r), int(y * r)), RED) for y in range(p.y() - 30, p.y() + 30))
    assert thick(150) > thick(-150) * 2
