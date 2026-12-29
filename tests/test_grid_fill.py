"""썸네일 격자의 오른쪽이 비지 않는다: 첫 줄의 실제 칸 수 = 계산한 칸 수, 남는 폭 < 한 칸.
세로 스크롤바가 자리를 차지하는 스타일(Fusion, 윈도우처럼)에서 잰다."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("CMV_TEST_HIDE", "1")
import time

import pytest
from PySide6.QtWidgets import QApplication

from oneview.ui import browser as B


@pytest.fixture
def grid(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setenv("ONEVIEW_SETTINGS_DIR", str(tmp_path / "cfg"))
    monkeypatch.setenv("ONEVIEW_THUMB_DIR", str(tmp_path / "thumbs"))
    was_style, was_sheet = app.style().name(), app.styleSheet()
    app.setStyleSheet("")
    app.setStyle("Fusion")
    root = tmp_path / "media"
    root.mkdir()
    for i in range(60):
        (root / f"f{i:02d}x.png").write_bytes(b"x")
    b = B.Browser()
    b.resize(700, 600)
    b.show()
    b.navigate(root)
    end = time.time() + 10
    while time.time() < end and (b._loading or len(b.model.items) != 60):
        app.processEvents()
        time.sleep(0.005)
    assert len(b.model.items) == 60
    yield b
    b.shutdown()
    b.close()
    app.setStyle(was_style)
    app.setStyleSheet(was_sheet)


def test_first_row_fills_the_width(grid):
    b = grid
    view, wrong, scrolled = b.view, [], set()
    for size in (B.THUMB_MIN, 120, B.THUMB_DEFAULT, 220, B.THUMB_MAX):
        b.set_thumb_size(size)
        for width, height in ((w, h) for h in (600, 2400) for w in range(700, 1601, 7)):   # 2400: 스크롤바 없이 다 들어가는 높이
            b.resize(width, height)
            QApplication.processEvents()
            view.doItemsLayout()          # Adjust 의 지연 배치(100ms)를 기다리지 않는다
            QApplication.processEvents()
            rects = [view.visualRect(b.model.index(i)) for i in range(60)]
            cellw = b.delegate.cell().width()
            first = sum(r.y() == rects[0].y() for r in rects)
            blank = view.viewport().width() - first * cellw
            cols = b.visible_range()[2]
            scrolled.add(view.verticalScrollBar().isVisible())
            if first != cols or not 0 <= blank < cellw:
                wrong.append((size, width, first, cols, blank, cellw))
    assert view.verticalScrollBar().sizeHint().width() > 8 and scrolled == {True, False}   # 자리를 차지하는 스크롤바, 있을 때와 없을 때
    assert not wrong, f"{len(wrong)}건 (크기, 창 폭, 첫 줄, 계산, 빈 폭, 칸 폭): {wrong[:8]}"
