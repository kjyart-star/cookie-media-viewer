"""창 폭을 끌어 바꾸는 동안 아래 조작 막대: 다음 이벤트를 기다리지 않고 바로, 폭만으로 정해진 모습이어야 한다
(늦게 자리 잡으면 윈도우에서 끄는 동안 단추가 어긋나 깜박인다 — scripts/winresizecheck.py)."""
import os
import shutil
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("CMV_TEST_HIDE", "1")
os.environ.setdefault("ONEVIEW_NOAUDIO", "1")
import pytest
from fontvariants import VARIANTS, font
from PySide6.QtCore import QPoint
from PySide6.QtWidgets import QApplication, QWidget

from oneview.ui.browser import Browser
from oneview.ui.main_window import MainWindow

# 710~835: 시퀀스 재생 화면에서 단추가 숨고 나타나는 폭(윈도우 점검의 770±64 를 덮는다)
STEPS = (1, 2, 3, 5, 8, 7, 4, 6)


def _widths():
    out, w, i = [], 700, 0
    while w < 1000:
        out.append(w)
        w += STEPS[i % len(STEPS)]
        i += 1
    return out + out[::-1]


def _open(app, width):
    w = MainWindow()
    w.resize(width, 600)
    w.show()
    for t in w.findChildren(type(w.sync._timer)):
        t.stop()                       # 주기 갱신이 상태를 바꾸지 않게
    w.controls.set_mode(still=False, has_seq=True)     # 시퀀스 재생 화면(캐시 단추·fps 칸까지)
    w.controls.set_seq_mode(True)
    w.controls.show()
    app.processEvents()
    return w


def _look(bar):
    """보이는 단추·칸의 자리"""
    return {i: (type(x).__name__, x.geometry().getRect()) for i, x in enumerate(bar.findChildren(QWidget))
            if x.parentWidget() is bar and x.isVisibleTo(bar)}


@pytest.fixture
def app(tmp_path, monkeypatch):
    for k in ("SETTINGS", "THUMB", "CACHE"):
        monkeypatch.setenv(f"ONEVIEW_{k}_DIR", str(tmp_path / k))
    return QApplication.instance() or QApplication([])


@pytest.mark.parametrize("variant", ["default", "fusion-14pt", "windows-wide14"])
def test_control_bar_depends_on_width_only_and_at_once(app, variant):
    with font(app, variant):
        _control_bar(app)


def _control_bar(app):
    w = _open(app, 700)
    ref, late, differ = {}, [], []
    for width in _widths():
        w.resize(width, 600)
        now = _look(w.controls)        # 화면에 처음 그려질 때의 모습
        app.processEvents()
        after = _look(w.controls)
        if width not in ref:
            fresh = _open(app, width)
            ref[width] = _look(fresh.controls)
            fresh.close()
        if now != after:
            late.append(width)
        if after != ref[width]:
            differ.append(width)
    w.close()
    assert len({len(v) for v in ref.values()}) > 1, "이 폭 범위에서 숨는 단추가 있어야 시험이 뜻이 있다"
    assert not late and not differ, (late[:10], differ[:10])


def _deep(box):
    """보이는 자손 모두의 box 안 자리"""
    out = []
    for x in box.findChildren(QWidget):
        if x.isVisibleTo(box) and x.width() > 0:
            p = x.mapTo(box, QPoint(0, 0))
            out.append((type(x).__name__, x.objectName(), p.x(), p.y(), x.width(), x.height()))
    return sorted(out)


@pytest.mark.parametrize("variant", VARIANTS)
def test_thumb_toolbar_depends_on_width_only_and_at_once(app, tmp_path, monkeypatch, variant):
    # 상태줄의 여유 공간 글은 여는 때마다 달라져 창의 최소 폭(1px)을 바꾼다: 도구 줄과 무관한 그 값은 고정
    monkeypatch.setattr(shutil, "disk_usage", lambda _p: shutil._ntuple_diskusage(10**12, 5 * 10**11, 5 * 10**11))
    with font(app, variant):
        _thumb_toolbar(app, tmp_path)


def _thumb_toolbar(app, tmp_path):
    (tmp_path / "a.png").write_bytes(b"x")

    def open_(width):
        b = Browser(external_sidebar=True)     # 사이드바 없이: 도구 줄 폭 = 창 폭
        b.resize(width, 600)
        b.show()
        b.navigate(tmp_path)
        end = time.time() + 5
        while time.time() < end and (b._loading or b._rt.isActive()):
            app.processEvents()
        end = time.time() + 0.15     # 상태줄 글까지 자리 잡을 시간(덜 잡히면 창 최소 폭이 아직 작다)
        while time.time() < end:
            app.processEvents()
            time.sleep(0.005)
        return b

    b = open_(1400)
    ref, late, differ = {}, [], []
    widths = list(range(320, 1400, 29))
    for width in widths[::-1] + widths:
        b.resize(width, 600)
        now = _deep(b.topw), b.topw.height()
        app.processEvents()
        after = _deep(b.topw), b.topw.height()
        if width not in ref:
            fresh = open_(width)
            ref[width] = _deep(fresh.topw), fresh.topw.height()
            fresh.close()
        if now != after:
            late.append(width)
        if after != ref[width]:
            differ.append(width)
    b.close()
    assert not late and not differ, (late[:10], differ[:10])
