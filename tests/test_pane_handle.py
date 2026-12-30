"""왼쪽 창 모두 접기/펴기(ui/panehandle.py). offscreen 에는 GL 이 없어 그림 위 겹침 모양은 캡처로 본다."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("CMV_TEST_HIDE", "1")
import time

import pytest
from PySide6.QtCore import QEvent, QObject, QPoint, QPointF, Qt
from PySide6.QtGui import QColor, QImage, QMouseEvent, QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from oneview.ui import actions as AC, macfs
from oneview.ui.actions import KM
from oneview.ui.main_window import MainWindow


def _pump(ms=40):
    end = time.time() + ms / 1000
    while time.time() < end:
        QApplication.processEvents()
        time.sleep(0.005)


@pytest.fixture
def env(tmp_path, monkeypatch):
    QApplication.instance() or QApplication([])
    for k in ("ONEVIEW_SETTINGS_DIR", "ONEVIEW_THUMB_DIR", "ONEVIEW_CACHE_DIR"):
        monkeypatch.setenv(k, str(tmp_path / k))
    monkeypatch.setattr(macfs, "window_level", lambda w: None)          # offscreen 창에는 NSView 가 없다
    monkeypatch.setattr(macfs, "set_window_level", lambda w, lv: True)
    media = tmp_path / "media"
    media.mkdir()
    img = QImage(64, 48, QImage.Format_RGB32)
    img.fill(QColor("#ff0000"))
    assert img.save(str(media / "a.png"))
    wins = []

    def make(width=1200):
        w = MainWindow()
        wins.append(w)
        w.resize(width, 700)
        w.show()
        _pump()
        return w

    w = make()
    w.set_sidebar(True)
    w.set_panel(True)
    _pump()
    yield w, media, make
    for x in wins:
        x.close()
    QApplication.processEvents()


def _click(w):
    QTest.mouseClick(w.pane_handle, Qt.LeftButton, pos=w.pane_handle.tab_rect().center().toPoint())
    _pump()


def _shown(w):
    return (not w.browser.sidebar.isHidden(), not w.panel.isHidden())


def _widths(w):
    return w.splitter.sizes()[:2]


def test_click_hides_both_and_restores_widths(env):
    w, _, _ = env
    w._panel_w, w.browser.sidebar_w = 260, 200
    w._layout_split()
    _pump()
    before, h = _widths(w), w.pane_handle
    stack_w = w.stack.width()
    assert before == [200, 260] and h.isVisible() and not h.collapsed()
    assert abs(h.x() - (w.splitter.x() + w.splitter.handle(2).x() - 1)) <= 1
    assert abs(h.geometry().center().y() - w.splitter.geometry().center().y()) <= 1
    _click(w)
    assert _shown(w) == (False, False) and h.collapsed() and h.isVisible() and h.x() == w.splitter.x()
    assert w.stack.width() == w.splitter.width() > stack_w       # 손잡이는 그림 폭을 먹지 않는다
    assert not w.act_panel.isChecked() and not w.act_sidebar.isChecked()
    _click(w)
    assert _shown(w) == (True, True) and _widths(w) == before and not h.collapsed()


@pytest.mark.parametrize("only", ["sidebar", "panel"])
def test_only_one_was_visible(env, only):
    w, _, _ = env
    w.set_sidebar(only == "sidebar")
    w.set_panel(only == "panel")
    want = _shown(w)
    _click(w)
    assert _shown(w) == (False, False)
    _click(w)
    assert _shown(w) == want


def test_no_memory_shows_both(env):
    w, _, _ = env
    w.set_sidebar(False)
    w.set_panel(False)
    _pump()
    assert w.pane_handle.collapsed()
    _click(w)
    assert _shown(w) == (True, True)


def test_thumbnail_screen_and_mode_changes(env):
    w, media, _ = env
    w.show_browser(media)
    _pump()
    h = w.pane_handle
    assert h.isVisible() and not h.collapsed()
    _click(w)
    assert w.browser.sidebar.isHidden() and h.collapsed() and h.x() == w.splitter.x()
    for go in (w.show_viewer, lambda: w.set_seq_mode(True), lambda: w.show_browser(media), w.show_viewer):
        go()
        _pump()
        assert _shown(w) == (False, False) and h.isVisible() and h.collapsed()
    w.show_board()
    _pump()
    assert not h.isVisible()
    AC.BY_ID["left_panes_toggle"].cb(w)      # 보드에서는 아무 일도 하지 않는다
    assert not w.sidebar_want and not w.panel_want
    w.show_browser(media)
    _click(w)
    assert not w.browser.sidebar.isHidden() and w.panel.isHidden()
    w.show_viewer()
    _pump()
    assert _shown(w) == (True, True)


def test_thumbnail_expand_when_only_panel_was_on(env):
    w, media, _ = env
    w.set_sidebar(False)
    _click(w)                      # 뷰어: 파일 목록만 있던 것을 접음
    w.show_browser(media)
    _pump()
    _click(w)
    assert not w.browser.sidebar.isHidden() and not w.pane_handle.collapsed()


def test_model_screen_keeps_state(env):
    w, _, _ = env
    _click(w)
    w.model_path = w.cfg.fileName()      # 3D 화면 판정만 흉내
    w._layout_split()
    assert w._in_3d() and w.pane_handle.collapsed() and _shown(w) == (False, False)
    w.model_path = None


def test_fullscreen_hides_handle(env):
    w, _, _ = env
    h = w.pane_handle
    for collapsed in (False, True):
        if collapsed:
            _click(w)
        w.toggle_fullscreen()
        _pump()
        assert w.isFullScreen() and not h.isVisible()
        AC.BY_ID["left_panes_toggle"].cb(w)
        assert not h.isVisible() and h.collapsed() == collapsed
        w.toggle_fullscreen()
        _pump()
        assert h.isVisible() and _shown(w) == (not collapsed, not collapsed)


@pytest.mark.parametrize("collapsed", [True, False])
def test_restart(env, collapsed):
    w, _, make = env
    w._panel_w, w.browser.sidebar_w = 270, 210
    w._layout_split()
    _pump()
    before = _widths(w)
    if collapsed:
        _click(w)
    w.close()
    n = make()
    assert _shown(n) == (not collapsed, not collapsed) and n.pane_handle.collapsed() == collapsed
    if collapsed:
        _click(n)
    assert _shown(n) == (True, True) and _widths(n) == before


def test_mixed_with_single_toggles(env):
    w, _, _ = env
    h = w.pane_handle
    _click(w)
    AC.BY_ID["panel_toggle"].cb(w)
    _pump()
    assert _shown(w) == (False, True) and not h.collapsed() and h.x() > w.splitter.x()
    _click(w)
    assert _shown(w) == (False, False)
    _click(w)
    assert _shown(w) == (False, True)
    _click(w)
    AC.BY_ID["sidebar_toggle"].cb(w)
    _pump()
    assert _shown(w) == (True, False) and not h.collapsed()


def _mouse(h, kind, g, button, buttons):
    QApplication.sendEvent(h, QMouseEvent(kind, QPointF(h.mapFromGlobal(g)), QPointF(g), button, buttons, Qt.NoModifier))


@pytest.mark.parametrize("panel", [True, False])
def test_dragging_the_handle_resizes(env, panel):
    w, _, _ = env
    w.set_panel(panel)
    _pump()
    h = w.pane_handle
    i = 1 if panel else 0
    before = _widths(w)[i]
    g = h.mapToGlobal(h.tab_rect().center().toPoint())
    _mouse(h, QEvent.MouseButtonPress, g, Qt.LeftButton, Qt.LeftButton)
    for dx in (20, 40, 60):
        _mouse(h, QEvent.MouseMove, g + QPoint(dx, 0), Qt.NoButton, Qt.LeftButton)
        _pump(10)
    _mouse(h, QEvent.MouseButtonRelease, g + QPoint(60, 0), Qt.LeftButton, Qt.NoButton)
    _pump()
    assert _widths(w)[i] == before + 60 and not h.collapsed()
    assert abs(h.x() - (w.splitter.x() + w.splitter.handle(2).x() - 1)) <= 1
    assert (w._panel_w if panel else w.browser.sidebar_w) == before + 60


def test_minimum_window(env):
    w, _, _ = env
    w.resize(w.minimumWidth(), w.minimumHeight())
    _pump()
    before, h = _widths(w), w.pane_handle
    assert h.isVisible() and w.rect().contains(h.geometry())
    _click(w)
    assert _shown(w) == (False, False) and w.rect().contains(h.geometry())
    _click(w)
    assert _widths(w) == before


def test_wheel_goes_to_widget_below_and_tooltip_key(env):
    w, media, _ = env
    _click(w)
    w.show_browser(media)
    _pump()
    h, seen = w.pane_handle, []

    class Spy(QObject):
        def eventFilter(self, obj, ev):
            if ev.type() == QEvent.Wheel:
                seen.append(obj)
            return False

    spy = Spy()
    QApplication.instance().installEventFilter(spy)
    c = h.rect().center()
    QApplication.sendEvent(h, QWheelEvent(QPointF(c), QPointF(h.mapToGlobal(c)), QPoint(), QPoint(0, 120), Qt.NoButton,
                                          Qt.NoModifier, Qt.NoScrollPhase, False))
    QApplication.instance().removeEventFilter(spy)
    assert any(o is not h and w.stack.isAncestorOf(o) for o in seen), seen
    assert KM.keys("left_panes_toggle") == ["Ctrl+\\"] and h.cursor().shape() == Qt.PointingHandCursor
    assert KM.first_key("left_panes_toggle") in AC.tip("left_panes_toggle")
    QTest.keyClick(w, Qt.Key_Backslash, Qt.ControlModifier)
    _pump()
    assert not w.browser.sidebar.isHidden()
