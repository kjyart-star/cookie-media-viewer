"""맥(cocoa) 전용: 썸네일 도구 줄과 뷰어 패널 단추가 자기 부모 밖으로 1px 도 나가지 않는다(언어 4개 · 목록/아이콘 보기 · 여러 창 폭).
실행: QT_QPA_PLATFORM=cocoa uv run pytest tests/test_toolbar_bounds.py   (offscreen 에서는 건너뜀: 맥 글꼴·여백으로 재는 시험이라)"""
import os
import sys
import time

import pytest

pytestmark = pytest.mark.skipif(
    sys.platform != "darwin" or os.environ.get("QT_QPA_PLATFORM", "cocoa") == "offscreen",
    reason="맥 cocoa 에서만 재는 시험",
)

os.environ.setdefault("CMV_TEST_HIDE", "1")
os.environ.setdefault("ONEVIEW_NOAUDIO", "1")

from PySide6.QtCore import QPoint, QRect  # noqa: E402
from PySide6.QtWidgets import QApplication, QWidget  # noqa: E402

from oneview.ui import browser as B  # noqa: E402
from oneview.ui import theme  # noqa: E402
from oneview.ui.i18n import set_language  # noqa: E402

LANGS = ("ko", "en", "ja", "zh")
THUMB_WIDTHS = (400, 480, 600, 760, 1000, 1300, 2000)   # 좁은 두 줄(400~600, 묶기·파일명 표시가 밀려나는 구간), 두 줄, 한 줄(2000~)
PANEL_WIDTHS = (180, 320)


def _wait(app, cond, t=15.0):
    end = time.time() + t
    while time.time() < end and not cond():
        app.processEvents()
        time.sleep(0.01)
    end = time.time() + 0.2
    while time.time() < end:
        app.processEvents()
        time.sleep(0.01)


def _outside(box: QWidget):
    """box 안의 보이는 자손 중 box 바깥으로 나간 것(이름, 나간 px)"""
    out = []
    br = box.rect()
    for w in box.findChildren(QWidget):
        if not w.isVisibleTo(box) or w.width() <= 0 or w.height() <= 0:
            continue
        r = QRect(w.mapTo(box, QPoint(0, 0)), w.size())
        over = max(-r.top(), r.bottom() - br.bottom(), -r.left(), r.right() - br.right())
        # 바로 위 부모(묶음)가 눌려 작아져도 그 밖은 잘려 보인다
        g, pr = w.geometry(), w.parentWidget().rect()
        over = max(over, -g.top(), g.bottom() - pr.bottom())
        if over > 0:
            out.append((w.objectName() or type(w).__name__, over))
    return out


@pytest.fixture
def media(tmp_path):
    for n in ("a.png", "b.mp4", "c.wav"):
        (tmp_path / n).write_bytes(b"x")
    return tmp_path


@pytest.fixture
def app():
    a = QApplication.instance() or QApplication([])
    a.setStyleSheet(theme.QSS)
    yield a
    set_language("ko")


@pytest.mark.parametrize("lang", LANGS)
@pytest.mark.parametrize("mode", ["list", "grid"])
def test_thumb_toolbar_inside_parent(app, media, lang, mode):
    set_language(lang)
    bad = {}
    for w in THUMB_WIDTHS:
        b = B.Browser()
        b.resize(w, 600)
        b.show()
        b.navigate(media)
        _wait(app, lambda: not b._loading and not b._rt.isActive())
        (b.b_vlist if mode == "list" else b.b_vgrid).click()
        _wait(app, lambda: False, t=0.3)
        found = _outside(b.topw)
        if found:
            bad[w] = found
        b.close()
    assert not bad


@pytest.mark.parametrize("lang", LANGS)
def test_viewer_panel_inside_parent(app, media, lang):
    set_language(lang)
    bad = {}
    for w in PANEL_WIDTHS:
        b = B.Browser(compact=True)
        b.resize(w, 520)
        b.show()
        b.navigate(media)
        _wait(app, lambda: not b._loading and not b._rt.isActive())
        found = _outside(b)
        if found:
            bad[w] = found
        b.close()
    assert not bad
