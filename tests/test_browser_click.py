"""탐색 화면: 한 번 클릭 = 선택만, 더블클릭·Enter = 열기. 뷰어 왼쪽 패널(compact)은 한 번 클릭 = 열기."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("CMV_TEST_HIDE", "1")
import time

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from oneview.ui import browser as B


def _wait(app, cond, t=10.0):
    end = time.time() + t
    while time.time() < end:
        app.processEvents()
        if cond():
            return True
        time.sleep(0.005)
    return False


@pytest.fixture
def make(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setenv("ONEVIEW_THUMB_DIR", str(tmp_path / "cache"))
    root = tmp_path / "media"
    root.mkdir()
    for n in ("a.png", "m.png"):
        img = QImage(64, 48, QImage.Format_RGB32)
        img.fill(QColor("#ff0000"))
        assert img.save(str(root / n))
    made = []

    def _make(**kw):
        b = B.Browser(**kw)
        made.append(b)
        b.resize(900, 600)
        b.show()
        opened = []
        b.openRequested.connect(opened.append)
        b.navigate(root)
        assert _wait(app, lambda: not b._loading and len(b.model.items) == 2)
        app.processEvents()
        center = b.view.visualRect(b.model.index(0)).center()
        return b, opened, center

    yield _make
    for b in made:
        b.shutdown()


@pytest.mark.parametrize("kind", ["grid", "table"])
def test_single_click_selects_double_click_and_enter_open(make, kind):
    b, opened, center = make()
    b.set_view_kind(kind, save=False)
    QApplication.processEvents()
    center = b.view.visualRect(b.model.index(0)).center()
    vp = b.view.viewport()
    QTest.mouseClick(vp, Qt.LeftButton, Qt.NoModifier, center)
    assert not opened and [i.name for i in b.selected_items()] == ["a.png"] and not b.view.select_mode
    QTest.keyClick(b.view, Qt.Key_Down if kind == "table" else Qt.Key_Right)
    assert not opened and b.current_item().name == "m.png"
    QTest.mouseDClick(vp, Qt.LeftButton, Qt.NoModifier, center)
    assert [e.path.name for e in opened] == ["a.png"]
    QTest.keyClick(b.view, Qt.Key_Return)
    assert len(opened) == 2


def test_compact_panel_opens_on_single_click(make):
    b, opened, center = make(compact=True)
    QTest.mouseClick(b.view.viewport(), Qt.LeftButton, Qt.NoModifier, center)
    assert [e.path.name for e in opened] == ["a.png"]
