"""와이프 분할선을 끌 때 겹쳐 그리는 표시(overlay: 라벨·테두리)가 캔버스와 같은 순간에 새 위치로 다시 그려지는가.
메인 창의 주기 갱신(tick)을 쓰지 않는 하네스라서, 다시 그려지는 것은 캔버스 신호로만 가능하다. GL 은 쓰지 않는다."""
import os
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("CMV_TEST_HIDE", "1")
import pytest
from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QApplication

from oneview.canvas import Canvas, _Slot
from oneview.ui.overlay import SlotOverlay


class _RecOverlay(SlotOverlay):
    """그릴 때마다 그 순간의 분할선 위치와 그리기 시간을 남긴다"""

    def __init__(self, canvas):
        super().__init__(canvas, None)
        self.paints = []   # (분할선 위치, 그리기에 걸린 초)

    def paintEvent(self, e):
        t0 = time.perf_counter()
        super().paintEvent(e)
        self.paints.append((self.canvas.wipe_pos, time.perf_counter() - t0))


@pytest.fixture
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def rig(app, monkeypatch):
    c = Canvas()
    c.resize(400, 300)
    for i in range(2):
        s = _Slot(None)
        s.w, s.h, s.ow, s.oh = 800, 600, 800, 600
        c._slots[i] = s
    monkeypatch.setattr(Canvas, "pixel_at", lambda self, p: None)
    monkeypatch.setattr(Canvas, "_start_window_move", lambda self: None)
    c.set_layout("wipe")
    ov = _RecOverlay(c)
    ov.setGeometry(0, 0, 400, 300)
    ov.show()
    _pump(app, 0.1)
    return c, ov


def _pump(app, secs):
    end = time.monotonic() + secs
    while time.monotonic() < end:
        app.processEvents()
        time.sleep(0.005)


def _ev(c, kind, x, y, btn=Qt.LeftButton, btns=Qt.LeftButton):
    p = QPointF(x, y)
    return QMouseEvent(kind, p, c.mapToGlobal(p), btn, btns, Qt.NoModifier)


@pytest.mark.parametrize("vertical", [True, False])
def test_drag_repaints_overlay_at_new_position(app, rig, vertical):
    c, ov = rig
    c.set_wipe(0.5, vertical)
    _pump(app, 0.05)
    n0 = len(ov.paints)
    cx, cy = (200, 150)
    c.mousePressEvent(_ev(c, QEvent.MouseButtonPress, cx, cy))
    assert c._drag == ("wipe",)
    target = (300, 150) if vertical else (200, 210)   # 끌기: 가로면 0.75, 세로면 0.7
    c.mouseMoveEvent(_ev(c, QEvent.MouseMove, *target, Qt.NoButton))
    _pump(app, 0.05)
    want = 0.75 if vertical else 0.7
    assert c.wipe_pos == pytest.approx(want, abs=0.01)
    assert len(ov.paints) > n0, "분할선을 옮겼는데 겹쳐 그리는 표시가 다시 그려지지 않았다"
    assert ov.paints[-1][0] == pytest.approx(want, abs=0.01), "마지막으로 그린 표시가 옛 위치다"


@pytest.mark.parametrize("vertical", [True, False])
def test_same_value_does_not_repaint(app, rig, vertical):
    c, ov = rig
    c.set_wipe(0.5, vertical)
    _pump(app, 0.05)
    n0 = len(ov.paints)
    c.set_wipe(0.5, vertical)
    c.set_wipe(None, None)
    _pump(app, 0.05)
    assert len(ov.paints) == n0


def test_drag_paint_cost_is_reported(app, rig, capsys):
    """끌기 중 한 번 그리는 시간(참고용 출력). 옛 코드는 그리지 않아 0건."""
    c, ov = rig
    c.mousePressEvent(_ev(c, QEvent.MouseButtonPress, 200, 150))
    for x in range(200, 301, 10):
        c.mouseMoveEvent(_ev(c, QEvent.MouseMove, x, 150, Qt.NoButton))
        _pump(app, 0.01)
    costs = [d for _, d in ov.paints]
    print(f"\nPAINT n={len(costs)} avg_ms={1000 * sum(costs) / max(1, len(costs)):.2f}")
