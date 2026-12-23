"""맞춤 상태에서 화면을 끌면 창 이동 요청, 확대 상태는 그림 이동(pan), 짧은 클릭·전체화면은 이동 없음"""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import pytest
from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QApplication

from oneview.canvas import Canvas, _Slot


@pytest.fixture
def cv(monkeypatch):
    QApplication.instance() or QApplication([])
    c = Canvas()
    c.resize(400, 300)
    s = _Slot(None)
    s.w, s.h, s.ow, s.oh = 800, 600, 800, 600
    c._slots[0] = s
    c.moves = 0
    c.dbl = 0
    c.doubleClicked.connect(lambda: setattr(c, "dbl", c.dbl + 1))
    monkeypatch.setattr(Canvas, "pixel_at", lambda self, p: None)  # GL 없는 환경
    monkeypatch.setattr(Canvas, "_start_window_move", lambda self: setattr(self, "moves", self.moves + 1))
    return c


def _ev(c, kind, x, y, btn=Qt.LeftButton, btns=Qt.LeftButton):
    p = QPointF(x, y)
    return QMouseEvent(kind, p, c.mapToGlobal(p), btn, btns, Qt.NoModifier)


def _press(c, x=100, y=100):
    c.mousePressEvent(_ev(c, QEvent.MouseButtonPress, x, y))


def _move(c, x, y):
    c.mouseMoveEvent(_ev(c, QEvent.MouseMove, x, y, Qt.NoButton))


def test_fit_drag_moves_window(cv):
    _press(cv)
    _move(cv, 102, 100)
    assert cv.moves == 0                       # 문턱 아래
    _move(cv, 160, 130)
    assert cv.moves == 1 and cv._drag is None
    _move(cv, 200, 160)
    assert cv.moves == 1                       # 한 번만


def test_short_click_keeps_old_behavior(cv):
    _press(cv)
    _move(cv, 101, 101)
    cv.mouseReleaseEvent(_ev(cv, QEvent.MouseButtonRelease, 101, 101, Qt.LeftButton, Qt.NoButton))
    cv.mouseDoubleClickEvent(_ev(cv, QEvent.MouseButtonDblClick, 101, 101))
    assert cv.moves == 0 and cv.dbl == 1


def test_zoomed_drag_pans(cv):
    cv.zoom_by(2.0)
    v0 = cv._views[0]
    cx0 = v0.cx
    _press(cv)
    _move(cv, 140, 100)
    assert cv.moves == 0 and cv._drag and cv._drag[0] == "pan"
    assert cv._views[0].cx != cx0


def test_fullscreen_no_move(cv):
    cv.setWindowState(Qt.WindowFullScreen)
    _press(cv)
    _move(cv, 200, 200)
    assert cv.moves == 0
