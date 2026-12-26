"""사이드바 맨 아래 배너: 왼쪽 클릭만 홈페이지를 연다, 메인 창에 하나, 언어 전환"""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("CMV_TEST_HIDE", "1")
import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from oneview.ui import i18n, promo
from oneview.ui.main_window import MainWindow


@pytest.fixture
def opened(monkeypatch):
    """브라우저를 실제로 열지 않고 열려던 주소만 모은다"""
    urls: list[str] = []
    monkeypatch.setattr(promo.QDesktopServices, "openUrl", lambda u: urls.append(u.toString()) or True)
    return urls


@pytest.fixture
def win(tmp_path, monkeypatch, opened):
    QApplication.instance() or QApplication([])
    monkeypatch.setenv("ONEVIEW_SETTINGS_DIR", str(tmp_path / "cfg"))
    monkeypatch.setenv("ONEVIEW_THUMB_DIR", str(tmp_path / "thumbs"))
    w = MainWindow()
    yield w
    w.close()
    i18n.set_language("ko")


def test_only_left_release_inside_opens(win, opened):
    b = win.browser.sidebar.promo
    b.resize(200, b.height())
    inside, outside = QPoint(100, 30), QPoint(100, -20)
    QTest.mouseClick(b, Qt.RightButton, pos=inside)
    QTest.mouseClick(b, Qt.MiddleButton, pos=inside)
    QTest.mousePress(b, Qt.LeftButton, pos=inside)
    QTest.mouseRelease(b, Qt.LeftButton, pos=outside)      # 밖에서 떼기
    QTest.mouseRelease(b, Qt.LeftButton, pos=inside)       # 밖에서 눌러 끌고 와 떼기(누름을 받지 않음)
    assert opened == []
    QTest.mouseClick(b, Qt.LeftButton, pos=inside)
    assert opened == ["https://cookieplay.app/"]
    assert b.focusPolicy() == Qt.NoFocus and b.cursor().shape() == Qt.PointingHandCursor


def test_one_banner_in_main_window_only(win):
    assert win.findChildren(promo.Promo) == [win.browser.sidebar.promo]
    assert win.browser.sidebar.isAncestorOf(win.browser.sidebar.promo)
    win.set_sidebar(False)
    assert not win.browser.sidebar.promo.isVisibleTo(win)
    win.set_sidebar(True)
    assert win.browser.sidebar.promo.isVisibleTo(win)


def test_language_switch_changes_text(win):
    b = win.browser.sidebar.promo
    seen = set()
    for lang in ("ko", "en", "ja", "zh"):
        win.set_language(lang)
        assert b.text() == b.accessibleName() == i18n.tr("promo.text")
        assert "cookieplay.app" in b.toolTip()
        seen.add(b.text())
    assert len(seen) == 4
