"""정렬 칸: 항목 이름(이름·날짜·용량·종류), 고를 때의 처음 방향, 펼침 표시, 좁은 폭에서 글자 안 잘림, 뷰어 넘기기 순서."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("CMV_TEST_HIDE", "1")
import time

import pytest
from PySide6.QtWidgets import QApplication

from oneview.ui import browser as B
from oneview.ui.combo import ARROW_W, Combo
from oneview.ui import theme
from oneview.ui.i18n import set_language, tr


def _wait(app, cond, t=5.0):
    end = time.time() + t
    while time.time() < end:
        app.processEvents()
        if cond():
            return True
        time.sleep(0.005)
    return False


@pytest.fixture
def folder(tmp_path):
    # 이름·날짜·용량·종류의 순서가 서로 다르게 나오도록 만든다
    (tmp_path / "sub").mkdir()
    for name, size, mtime in (("b.png", 3, 1000), ("a.mp4", 10, 3000), ("c.jpg", 1, 2000)):
        p = tmp_path / name
        p.write_bytes(b"x" * size)
        os.utime(p, (mtime, mtime))
    return tmp_path


def _open(app, folder, compact=False):
    b = B.Browser(compact=compact)
    b.resize(180 if compact else 1000, 600)
    b.show()
    b.navigate(folder)
    assert _wait(app, lambda: not b._loading and not b._rt.isActive())
    return b


def _names(b):
    return [e.path.name for e in b.entries_in_order()]


@pytest.fixture
def app():
    a = QApplication.instance() or QApplication([])
    a.setStyleSheet(theme.QSS)   # 앱과 같은 바탕·테두리로 그려야 화살표 밝기를 재는 뜻이 있다
    return a


@pytest.mark.parametrize("key, desc, expected", [
    ("name", False, ["a.mp4", "b.png", "c.jpg"]),
    ("name", True, ["c.jpg", "b.png", "a.mp4"]),
    ("mtime", True, ["a.mp4", "c.jpg", "b.png"]),    # 날짜: 최신(큰 값)부터
    ("mtime", False, ["b.png", "c.jpg", "a.mp4"]),
    ("size", True, ["a.mp4", "b.png", "c.jpg"]),     # 용량: 큰 것부터
    ("size", False, ["c.jpg", "b.png", "a.mp4"]),
    ("kind", False, ["a.mp4", "c.jpg", "b.png"]),    # 종류: 영상 → 이미지(확장자 순)
    ("kind", True, ["b.png", "c.jpg", "a.mp4"]),
])
def test_sort_order(app, folder, key, desc, expected):
    b = _open(app, folder)
    b.set_sort(key, desc)
    assert _names(b) == expected


def test_pick_uses_first_direction(app, folder):
    b = _open(app, folder)
    for key in B.SORTS:
        idx = B.SORTS.index(key)
        b.set_sort("name" if key != "name" else "size", False)   # 다른 항목에서 출발
        b.combo_sort.setCurrentIndex(idx)
        b.combo_sort.activated.emit(idx)
        assert b.sort_key == key
        assert b.sort_desc is B.SORT_DESC_FIRST[key]
    assert B.SORT_DESC_FIRST == {"name": False, "mtime": True, "size": True, "kind": False}


def test_pick_same_key_keeps_direction(app, folder):
    b = _open(app, folder)
    b.set_sort("name", True)
    idx = B.SORTS.index("name")
    b.combo_sort.setCurrentIndex(idx)
    b.combo_sort.activated.emit(idx)
    assert b.sort_desc is True


def test_item_labels(app, folder):
    set_language("ko")
    b = _open(app, folder)
    assert [b.combo_sort.itemText(i) for i in range(b.combo_sort.count())] == ["이름", "날짜", "용량", "종류"]
    # 목록 보기 열 머리글은 그대로(수정한 날짜·크기)
    assert tr("br.sort.mtime") == "수정한 날짜"
    set_language("en")
    assert [tr(f"br.pick.{k}") for k in B.SORTS] == ["Name", "Date", "Size", "Kind"]
    set_language("ko")


@pytest.mark.parametrize("compact", [False, True])
def test_sort_combo_text_fits(app, folder, compact):
    """좁은 패널(180px)에서도 가장 긴 항목이 잘리지 않고, 펼침 표시가 글자와 겹치지 않는다"""
    b = _open(app, folder, compact=compact)
    c = b.combo_sort
    fm = c.fontMetrics()
    longest = max(fm.horizontalAdvance(c.itemText(i)) for i in range(c.count()))
    assert c.width() >= longest + 2 + 12 + ARROW_W, (c.width(), longest)
    assert b.lbl_sort.geometry().right() < c.geometry().left() or b.lbl_sort.parent() is not c
    assert c.geometry().right() <= b.width()


def _arrow_ink(combo):
    img = combo.grab().toImage()
    w, h = img.width(), img.height()
    ink = 0
    for x in range(w - 16, w - 2):
        for y in range(h // 2 - 3, h // 2 + 4):
            ink = max(ink, img.pixelColor(x, y).lightness())
    return ink


def test_arrow_drawn_and_dims_when_disabled(app, folder):
    b = _open(app, folder)
    c = b.combo_sort
    c.setEnabled(True)
    on = _arrow_ink(c)
    c.setEnabled(False)
    off = _arrow_ink(c)
    c.setEnabled(True)
    assert on > 120           # 펼침 표시가 보인다
    assert off < on - 40      # 꺼진 칸은 흐리게


def test_viewer_order_follows_panel_sort(app, folder):
    """뷰어의 이전/다음은 패널(뷰어 왼쪽 목록)에 보이는 순서를 따른다"""
    b = _open(app, folder, compact=True)
    b.set_sort("mtime", True)
    assert [e.path.name for e in b.entries_in_order()] == ["a.mp4", "c.jpg", "b.png"]
