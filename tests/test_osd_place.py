"""화면 표시(OSD)는 화면 아래 가운데(재생 단추 바로 위). 채널 보기 안내·전체 화면 조작 막대 위, 작은 창에서도 안에.
음량·음소거·탐색은 오른쪽 위에 작게, 재생/정지는 화면 한가운데."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("CMV_TEST_HIDE", "1")
import pytest
from PySide6.QtCore import QPoint, QRectF
from PySide6.QtGui import QImage, QRegion
from PySide6.QtWidgets import QApplication, QWidget

from oneview.ui import i18n
from oneview.ui.main_window import MainWindow


@pytest.fixture
def win(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setenv("ONEVIEW_SETTINGS_DIR", str(tmp_path / "cfg"))
    monkeypatch.setenv("ONEVIEW_THUMB_DIR", str(tmp_path / "thumbs"))
    w = MainWindow()
    w.resize(1280, 780)
    w.show()
    w.show_viewer()
    app.processEvents()
    yield app, w
    w.close()


def _pixels(ov):
    img = QImage(ov.size(), QImage.Format_ARGB32_Premultiplied)
    img.fill(0)
    ov.render(img, QPoint(), QRegion(), QWidget.RenderFlag.DrawChildren)
    return img


def _drawn(app, ov, *osd):
    """OSD 가 있을 때와 없을 때의 그림 차이 = OSD 가 칠해진 사각형"""
    ov.hide_osd()
    a = _pixels(ov)
    ov.show_osd(*(osd or ("speed", "2x")))
    b = _pixels(ov)
    app.processEvents()
    ys = [y for y in range(a.height()) if a.constScanLine(y).tobytes() != b.constScanLine(y).tobytes()]
    assert ys, "OSD 가 안 그려짐"
    xs = [x for x in range(a.width()) if any(a.pixel(x, y) != b.pixel(x, y) for y in ys[::4])]
    return QRectF(xs[0], ys[0], xs[-1] - xs[0] + 1, ys[-1] - ys[0] + 1)


def _draw(app, w, *osd):
    w.overlay.setGeometry(w.canvas.rect())
    return _drawn(app, w.overlay, *osd)


def test_bottom_center_above_play_button(win):
    app, w = win
    ov = w.overlay
    for osd in (("speed", "2x"), ("loop_one", "반복"), ("camera", "저장", None, "a_long_file_name_0001.png")):
        r = _draw(app, w, *osd)
        assert ov.height() - 20 <= r.bottom() <= ov.height() - 4, (osd, r, ov.height())
        play = w.controls.b_play
        px = ov.mapFromGlobal(play.mapToGlobal(play.rect().center())).x()
        assert abs(r.center().x() - px) <= 2, (r, px)


def test_above_channel_notice(win):
    app, w = win
    w.canvas.set_channel("r")
    r = _draw(app, w)
    assert r.bottom() <= w.overlay._channel_top() - 4, r
    assert r.bottom() > w.overlay.height() - 80


def test_above_floating_controls_in_fullscreen(win):
    app, w = win
    w._fs_on = True                          # 창 상태는 건드리지 않고 막대만 띄운다
    try:
        w._root.removeWidget(w.controls)
        w.controls.hide()
        app.processEvents()
        low = _draw(app, w)
        assert low.bottom() >= w.overlay.height() - 20
        w._fs_show_controls()
        app.processEvents()
        r = _draw(app, w)
        top = w.overlay.mapFromGlobal(w.controls.mapToGlobal(w.controls.rect().topLeft())).y()
        assert top < w.overlay.height() and r.bottom() <= top - 4, (r, top, w.overlay.height())
    finally:
        w._fs_on = False


def test_stays_inside_a_tiny_view(win):
    app, w = win
    w.overlay.resize(230, 120)
    r = _drawn(app, w.overlay)
    assert r.bottom() >= 120 - 20, r
    assert r.left() >= 0 and r.right() <= 230 and r.top() >= 0 and r.bottom() <= 120, r


def test_above_subtitles(win, monkeypatch):
    app, w = win
    d, h = w.canvas.devicePixelRatioF(), w.canvas.height()

    class _P:
        sub_shown = True
        sub_lift = 0.0

        def tracks(self, _kind):
            return []
    monkeypatch.setattr(w.canvas, "source_rects", lambda: {0: (0, 0, w.canvas.width() * d, h * d)})
    monkeypatch.setattr(w.canvas, "player", lambda i: _P())
    w.overlay.setGeometry(w.canvas.rect())
    top, end = w.overlay._subtitle_zones()[0]
    assert end == h and top < h - 40
    assert w.overlay._osd_place(300, 60).bottom() <= top - 4
    _P.sub_shown = False
    assert w.overlay._osd_place(300, 60).bottom() >= h - 20


@pytest.mark.parametrize("kind", ["play", "pause"])
def test_play_pause_at_the_center(win, kind):
    app, w = win
    ov = w.overlay
    for size in (None, (230, 120)):
        if size:
            ov.resize(*size)
        else:
            ov.setGeometry(w.canvas.rect())
        r = _drawn(app, ov, kind, "")
        assert abs(r.center().x() - ov.width() / 2) <= 2 and abs(r.center().y() - ov.height() / 2) <= 2, (r, ov.size())
    ov.setGeometry(w.canvas.rect())
    ov.right_inset = 300                     # 「자막 설정」 패널이 열려 있으면 남은 화면의 가운데
    assert abs(_drawn(app, ov, kind, "").center().x() - (ov.width() - 300) / 2) <= 2
    ov.right_inset = 0


SEEK = (("seek_f", "+5초", 0.3, "00:00:05 / 00:01:00"), ("seek_b", "-5초", 0.0, "00:00:00 / 00:00:06"))


@pytest.mark.parametrize("osd", SEEK)
def test_seek_is_small_at_top_right(win, osd):
    app, w = win
    ov = w.overlay
    r = _draw(app, w, *osd)
    assert abs(r.right() - (ov.width() - 12)) <= 2 and abs(r.top() - 12) <= 2, (r, ov.width())
    assert 57 <= r.height() <= 61, r
    vol = _draw(app, w, "volume", "55%", 0.55)
    assert abs(r.width() - vol.width()) <= 12, (r, vol)      # 글자 오른쪽이 넓게 비지 않는다
    ov.resize(230, 120)
    r = _drawn(app, ov, *osd)
    assert r.left() >= 0 and r.right() <= 230 and r.top() >= 0 and r.bottom() <= 120, r


VOLUME = (("volume", "55%", 0.55), ("mute", "음소거", 0.0))


@pytest.mark.parametrize("osd", VOLUME)
def test_volume_is_small_at_top_right(win, osd):
    app, w = win
    ov = w.overlay
    r = _draw(app, w, *osd)
    assert abs(r.right() - (ov.width() - 12)) <= 2 and abs(r.top() - 12) <= 2, (r, ov.width())
    assert 46 <= r.height() <= 50 and r == r.intersected(QRectF(ov.rect())), r
    assert _draw(app, w, "speed", "2x").height() >= 58      # 다른 표시의 크기는 그대로


@pytest.mark.parametrize("lang", ["ko", "en", "ja", "zh"])
def test_volume_fits_a_tiny_view(win, lang):
    app, w = win
    i18n.set_language(lang)
    try:
        w.overlay.resize(230, 120)
        r = _drawn(app, w.overlay, "mute", i18n.tr("osd.muted"), 0.0)
        assert r.left() >= 0 and r.right() <= 230 and r.top() >= 0 and r.bottom() <= 120, r
    finally:
        i18n.set_language("ko")


def test_volume_goes_below_a_label_at_top_right(win):
    app, w = win
    w.overlay.setGeometry(w.canvas.rect())
    label = QRectF(w.overlay.width() - 200, 8, 192, 20)
    w.overlay._new = [(None, label)]
    r = w.overlay._osd_corner(240, 48)
    assert r.top() >= label.bottom() + 4 and abs(r.right() - (w.overlay.width() - 12)) <= 1, r
    w.overlay._new = [(0, QRectF(8, 8, 100, 20))]
    assert w.overlay._osd_corner(240, 48).top() == 12
