"""조작 막대: 재생 단추가 막대 한가운데에 있고, 좁아져도 단추가 겹치거나 잘리지 않는다."""
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QObject, Signal  # noqa: E402
from PySide6.QtWidgets import QApplication, QWidget  # noqa: E402

from oneview.ui.controls import ControlBar  # noqa: E402


class _Sync(QObject):
    changed = Signal()
    duration, fps = 0.0, 24.0

    def toggle(self):
        pass


class _Canvas(QWidget):
    channel, exposure, gamma = "rgb", 0.0, 1.0

    def set_channel(self, _k):
        pass

    set_exposure = set_gamma = set_channel

    def reset_color(self):
        pass


@pytest.fixture
def bar():
    app = QApplication.instance() or QApplication([])
    canvas = _Canvas()
    b = ControlBar(_Sync(), canvas)
    b.setMinimumSize(1, 60)      # 창이 아니라 창 안의 막대처럼: 레이아웃 최소 폭이 시험 폭을 붙잡지 않게
    b.show()
    yield app, b
    b.close()


def _boxes(b):
    ws = [b.b_panel, b.b_browser, b.b_mute, b.vol, b.b_cc, b.b_cc_menu, b.spin_fps, b.b_cache, b.combo_speed, b.b_first, b.b_back,
          b.b_play, b.b_fwd, b.b_last, b.b_loop, b.b_capture, b.b_copy, *b.layout_btns.values(), b.b_swap, b.b_link, b.b_color, b.b_compact, b.b_full]
    return [w.geometry() for w in ws if w.isVisible()]


@pytest.mark.parametrize("cache", [False, True])
def test_play_centered(bar, cache):
    app, b = bar
    b.set_seq_mode(cache)
    for w in (1100, 1500, 2400):
        b.resize(w, b.sizeHint().height())
        app.processEvents()
        assert abs(b.b_play.geometry().center().x() - w / 2) <= 2, (w, b.b_play.geometry())


@pytest.mark.parametrize("cache", [False, True])
def test_narrow_no_overlap(bar, cache):
    app, b = bar
    b.set_seq_mode(cache)
    app.processEvents()
    for w in (320, 400, 500, 640, 760, 900, 1000, 1200):
        for compact in (False, True):
            b.set_compact(compact)
            b.resize(w, b.sizeHint().height())
            app.processEvents()
            g = _boxes(b)
            assert all(p.right() < q.left() for p, q in zip(g, g[1:])), (w, compact, g)
            assert g[0].left() >= 0 and g[-1].right() < b.width(), (w, compact, g)
            assert abs(b.b_play.geometry().center().x() - w / 2) <= 2, (w, compact, b.b_play.geometry())
            assert b.height() == 60 and b.b_mute.isVisible() and b.b_compact.isVisible() and b.b_full.isVisible()


def test_hide_order(bar):
    app, b = bar
    b.resize(2000, 60)
    app.processEvents()
    assert all(w.isVisible() for w in (b.spin_fps, b.vol, b.b_color, b.layout_btns["overlay"]))
    seen = []
    watch = {"fps": b.spin_fps, "vol": b.vol, "overlay": b.layout_btns["overlay"], "color": b.b_color}
    for w in range(1200, 300, -10):
        b.resize(w, 60)
        app.processEvents()
        seen += [k for k, x in watch.items() if not x.isVisible() and k not in seen]
    assert seen.index("fps") < seen.index("vol") and seen.index("overlay") < seen.index("color"), seen


def test_fullscreen_hides_panes_button_and_keeps_play_centered(bar):
    app, b = bar
    for w in (640, 900, 1500, 2400):
        for on in (True, False):
            b.set_fullscreen(on)
            b.resize(w, b.sizeHint().height())
            app.processEvents()
            assert b.b_panel.isVisible() != on, (w, on)
            assert abs(b.b_play.geometry().center().x() - w / 2) <= 2, (w, on, b.b_play.geometry())
