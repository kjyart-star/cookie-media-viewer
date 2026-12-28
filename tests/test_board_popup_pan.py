"""보드 크게 보기: 왼쪽·가운데 버튼 끌기로 이동, 끌기 뒤에는 닫히지 않음, 누른 채 휠이 돌아도 튀지 않음"""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("CMV_TEST_HIDE", "1")
import pytest
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QColor, QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from oneview.ui.main_window import MainWindow


@pytest.fixture
def pop(tmp_path, monkeypatch):
    QApplication.instance() or QApplication([])
    monkeypatch.setenv("ONEVIEW_SETTINGS_DIR", str(tmp_path / "cfg"))
    monkeypatch.setenv("ONEVIEW_THUMB_DIR", str(tmp_path / "thumbs"))
    w = MainWindow()
    w.resize(1000, 700)
    w.show()
    w.show_board()
    img = QImage(320, 180, QImage.Format_RGB32)
    img.fill(QColor("#336699"))
    w.board.add_image(img, "a")
    w.board.open_popup(w.board.items()[0])
    QApplication.processEvents()
    yield w.board.popup
    w.board.ask_save = lambda: "discard"
    w.close()


@pytest.mark.parametrize("button", [Qt.LeftButton, Qt.MiddleButton])
def test_drag_moves_image(pop, button):
    a, z = QPoint(400, 300), pop.zrel
    QTest.mousePress(pop, button, pos=a)
    QTest.mouseMove(pop, a + QPoint(30, 10))
    QTest.mouseMove(pop, a + QPoint(80, 45))
    QTest.mouseRelease(pop, button, pos=a + QPoint(80, 45))
    assert pop.pan == QPointF(80, 45) and pop.zrel == z
    assert pop.board.popup is pop       # 끌기 뒤에는 닫히지 않는다


def test_middle_click_outside_does_not_close(pop):
    QTest.mouseClick(pop, Qt.MiddleButton, pos=QPoint(3, 3))
    assert pop.board.popup is pop and pop.pan == QPointF(0, 0)
    QTest.mouseClick(pop, Qt.LeftButton, pos=QPoint(3, 3))
    assert pop.board.popup is None


def test_zoom_while_dragging_does_not_jump(pop):
    a = QPoint(400, 300)
    QTest.mousePress(pop, Qt.MiddleButton, pos=a)
    QTest.mouseMove(pop, a + QPoint(40, 0))
    pop.set_zrel(pop.zrel * 1.5, QPointF(a + QPoint(40, 0)))
    before = QPointF(pop.pan)
    QTest.mouseMove(pop, a + QPoint(41, 0))
    assert pop.pan - before == QPointF(1, 0)
    QTest.mouseRelease(pop, Qt.MiddleButton, pos=a + QPoint(41, 0))
