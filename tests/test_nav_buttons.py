"""마우스 뒤로·앞으로(옆 버튼·쓸기 동작), 선택 모드의 더블클릭.
offscreen 에는 GL 이 없어 캔버스에 아무것도 안 올라간다: 올라간 파일·칸·비교 복귀는 scripts/uicheck.py 에서 본다."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("CMV_TEST_HIDE", "1")
import time

import pytest
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QColor, QImage, QNativeGestureEvent, QPointingDevice
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog

from oneview.ui import macfs
from oneview.ui.main_window import MainWindow

NAMES = ("a.png", "g.png", "m.png", "t.png")


def _wait(cond, t=10.0):
    end = time.time() + t
    while time.time() < end:
        QApplication.processEvents()
        if cond():
            return True
        time.sleep(0.005)
    return False


def _pump(ms=30):
    end = time.time() + ms / 1000
    while time.time() < end:
        QApplication.processEvents()
        time.sleep(0.005)


@pytest.fixture
def env(tmp_path, monkeypatch):
    QApplication.instance() or QApplication([])
    monkeypatch.setenv("ONEVIEW_SETTINGS_DIR", str(tmp_path / "cfg"))
    monkeypatch.setenv("ONEVIEW_THUMB_DIR", str(tmp_path / "thumbs"))
    monkeypatch.setattr(macfs, "window_level", lambda w: None)          # offscreen 창에는 NSView 가 없다(전체 화면에서 죽는다)
    monkeypatch.setattr(macfs, "set_window_level", lambda w, lv: True)
    root = tmp_path / "media"
    (root / "sub").mkdir(parents=True)
    for d, names in ((root, NAMES), (root / "sub", ("s.png",))):
        for n in names:
            img = QImage(64, 48, QImage.Format_RGB32)
            img.fill(QColor("#ff0000"))
            assert img.save(str(d / n))
    w = MainWindow()
    w.resize(1100, 700)
    w.show()
    _go(w, root)
    yield w, root
    w.close()


def _loaded(w, folder):
    b = w.browser
    return _wait(lambda: b.folder == folder and not b._loading and len(b.model.items) == (1 if folder.name == "sub" else 5))


def _go(w, folder):
    w.show_browser(folder)
    assert _loaded(w, folder)
    _pump()


def _press(w, button=Qt.BackButton, pos=QPoint(5, 5)):
    QTest.mouseClick(w.windowHandle(), button, Qt.NoModifier, pos)
    _pump()


def _back(w):
    _press(w, Qt.BackButton)


def _fwd(w):
    _press(w, Qt.ForwardButton)


def _pos(w, name):
    """썸네일 칸 가운데(뷰포트 좌표). 체크 동그라미가 아닌 곳"""
    b = w.browser
    ix = b.model.index([i.name for i in b.model.items].index(name))
    b.view.scrollTo(ix)
    return b.view.visualRect(ix).center() + QPoint(10, 10)


def _click(w, name):
    QTest.mouseClick(w.browser.view.viewport(), Qt.LeftButton, Qt.NoModifier, _pos(w, name))
    _pump()


def _open(w, name):
    _click(w, name)
    QTest.mouseDClick(w.browser.view.viewport(), Qt.LeftButton, Qt.NoModifier, _pos(w, name))
    _pump()
    assert w.mode == "viewer"


def _sel(w):
    return [i.name for i in w.browser.selected_items()]


def test_folder_back_forward_and_two_quick_presses(env):
    w, root = env
    sub = root / "sub"
    w.browser.navigate(sub)
    assert _loaded(w, sub)
    _back(w)
    assert _loaded(w, root)
    _fwd(w)
    assert _loaded(w, sub)
    deeper = root.parent
    w.browser.navigate(deeper)          # 기록: root → sub → 상위
    assert _wait(lambda: w.browser.folder == deeper and not w.browser._loading)
    for _ in range(2):                  # 쉬지 않고 두 번(Qt 는 둘째를 더블클릭 이벤트로도 보낸다)
        QTest.mouseClick(w.windowHandle(), Qt.BackButton, Qt.NoModifier, QPoint(5, 5))
    assert _loaded(w, root)


def test_viewer_back_then_forward(env):
    w, _ = env
    _open(w, "m.png")
    _back(w)
    assert w.mode == "browser"
    _fwd(w)
    assert w.mode == "viewer"
    _fwd(w)                             # 뷰어에서 앞으로는 아무 일도 없다
    assert w.mode == "viewer"


def test_board_back_to_browser_and_forward(env):
    w, _ = env
    w.show_board()
    _back(w)
    assert w.mode == "browser"
    _fwd(w)
    assert w.mode == "board"


def test_fullscreen_back_only_leaves_fullscreen(env):
    w, _ = env
    _open(w, "a.png")
    w.toggle_fullscreen()
    assert _wait(lambda: w.isFullScreen(), 3)
    _fwd(w)
    assert w.isFullScreen() and w.mode == "viewer"
    _back(w)
    assert _wait(lambda: not w.isFullScreen(), 3) and w.mode == "viewer"
    _back(w)
    assert w.mode == "browser"


def test_press_over_thumbnail_keeps_selection(env):
    w, _ = env
    _click(w, "a.png")
    vp = w.browser.view.viewport()
    at = vp.mapTo(w, _pos(w, "t.png"))
    assert w.childAt(at) is vp              # 정말 다른 썸네일 위에서 누른다
    for button in (Qt.BackButton, Qt.ForwardButton):
        _press(w, button, at)
    assert _sel(w) == ["a.png"] and w.mode == "browser"


def test_ignored_while_modal_dialog(env):
    w, _ = env
    _open(w, "a.png")
    d = QDialog(w)
    d.setModal(True)
    d.show()
    assert _wait(lambda: QApplication.activeModalWidget() is d, 3)
    w.nav(True)
    _back(w)
    assert w.mode == "viewer"
    d.close()
    _pump()
    _back(w)
    assert w.mode == "browser"


def _swipe(w, angle):
    p = QPointF(5, 5)
    ev = QNativeGestureEvent(Qt.SwipeNativeGesture, QPointingDevice.primaryPointingDevice(), 3, p, p,
                             QPointF(w.mapToGlobal(p.toPoint())), angle, QPointF(), 0)
    QApplication.sendEvent(w.windowHandle(), ev)


def test_swipe_back_and_forward(env):
    w, _ = env
    _open(w, "a.png")
    _swipe(w, 180.0)
    assert w.mode == "browser"
    _pump(80)
    _swipe(w, 0.0)
    assert w.mode == "viewer"


def test_duplicate_swipe_within_50ms_counts_once(env, monkeypatch):
    w, _ = env
    calls = []
    monkeypatch.setattr(w, "nav", calls.append)
    _swipe(w, 180.0)
    _swipe(w, 180.0)
    assert calls == [True]
    time.sleep(0.08)
    _swipe(w, 180.0)
    assert calls == [True, True]


def test_duplicate_swipe_counts_once_even_when_nav_is_slow(env, monkeypatch):
    w, _ = env
    calls = []
    monkeypatch.setattr(w, "nav", lambda back: (calls.append(back), time.sleep(0.08)))
    _swipe(w, 180.0)
    _swipe(w, 180.0)                    # 첫 처리 동안 밀려 있던 끝 신호
    assert calls == [True]


def test_forward_after_changing_folder_does_not_reopen_viewer(env):
    w, root = env
    _open(w, "m.png")
    _back(w)
    w.browser.navigate(root / "sub")
    assert _loaded(w, root / "sub")
    w.browser.navigate(root)
    assert _loaded(w, root)
    _fwd(w)
    assert w.mode == "browser"


def test_double_click_opens_in_select_mode_but_circle_toggles(env):
    w, _ = env
    b = w.browser
    QTest.mouseClick(b.view.viewport(), Qt.LeftButton, Qt.ControlModifier, _pos(w, "a.png"))
    _pump()
    assert b.view.select_mode
    ix = b.model.index([i.name for i in b.model.items].index("t.png"))
    circle = b.delegate.check_rect(b.view.visualRect(ix)).center()
    QTest.mouseDClick(b.view.viewport(), Qt.LeftButton, Qt.NoModifier, circle)
    _pump()
    assert w.mode == "browser" and "t.png" in _sel(w)
    QTest.mouseDClick(b.view.viewport(), Qt.LeftButton, Qt.NoModifier, _pos(w, "m.png"))
    _pump()
    assert w.mode == "viewer"
