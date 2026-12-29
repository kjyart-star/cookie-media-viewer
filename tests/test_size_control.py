"""썸네일 크기 조절은 아이콘 보기에서만 보인다(목록 보기에서는 어떤 경우에도 숨김)."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("CMV_TEST_HIDE", "1")
import time

import pytest
from PySide6.QtCore import QSettings, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from oneview.ui import browser as B
from oneview.ui.i18n import language, set_language


@pytest.fixture
def env(tmp_path):
    app = QApplication.instance() or QApplication([])
    was = language()
    set_language("ko")          # 앞 시험이 남긴 언어에 따라 글자 폭이 달라지지 않게
    (tmp_path / "sub").mkdir()
    (tmp_path / "one.png").write_bytes(b"x")
    b = B.Browser()

    def settle():
        end = time.time() + 5
        while time.time() < end and (b._loading or b._rt.isActive()):
            app.processEvents()
            time.sleep(0.005)
        app.processEvents()

    b.resize(1400, 600)
    b.show()
    b.navigate(tmp_path)
    settle()
    yield b, settle, tmp_path
    b.shutdown()
    b.close()
    set_language(was)


def _shown(b):
    return [not w.isHidden() for w in (b.slider, b.lbl_size)]


def _pos(b):
    """종류 단추 셋의 (x, y): 브라우저 좌표"""
    QApplication.processEvents()
    return [(p.x(), p.y()) for p in (btn.mapTo(b, btn.rect().topLeft()) for btn in b.kind_btns.values())]


def _resize(b, settle, root):
    b.resize(1100, 600)


def _language(b, settle, root):
    was = language()
    try:
        set_language("en")
        b.retranslate()
    finally:
        set_language(was)
        b.retranslate()


def _seq_mode(b, settle, root):
    b.set_seq_only(True)
    settle()
    b.set_seq_only(False)


def _tabs(b, settle, root):
    b.new_tab(root / "sub")
    settle()
    b.prev_tab()


@pytest.mark.parametrize("act", [_resize, _language, _seq_mode, _tabs])
def test_hidden_in_table_shown_in_grid(env, act):
    b, settle, root = env
    b.set_view_kind("table")
    assert _shown(b) == [False, False]
    act(b, settle, root)
    settle()
    assert _shown(b) == [False, False]
    b.set_view_kind("grid")
    assert _shown(b) == [True, True], (f"창 {b.width()} 위 줄 {b.topw.width()} 묶음 {b.barw.sizeHint().width()} 언어 {language()} "
                                       f"글꼴 {b.font().toString()} 폭(가나다) {b.fontMetrics().horizontalAdvance('가나다')} "
                                       f"dpi {b.logicalDpiX()}")


def test_table_view_restored_at_start(env, tmp_path):
    cfg = QSettings(str(tmp_path / "s.ini"), QSettings.IniFormat)
    cfg.setValue("br_view", "table")
    b = B.Browser()
    try:
        b.load(cfg)
        b.resize(1400, 600)
        b.show()
        QApplication.processEvents()
        assert b.view_kind == "table" and _shown(b) == [False, False]
    finally:
        b.shutdown()
        b.close()


@pytest.mark.parametrize("width", [800, 1000, 1280, 1600])
@pytest.mark.parametrize("lang", ["ko", "en"])
def test_kind_buttons_stay_put_between_views(env, width, lang):
    b, settle, _ = env
    was = language()
    try:
        set_language(lang)
        b.retranslate()
        b.resize(width, 600)
        settle()
        grid = _pos(b)
        assert all(btn.isVisible() and btn.width() >= btn.sizeHint().width() for btn in b.kind_btns.values())   # 눌려서 잘리지 않음
        b.set_view_kind("table")
        assert _pos(b) == grid and all(btn.isVisible() for btn in b.kind_btns.values())
        b.set_view_kind("grid")
        assert _pos(b) == grid
    finally:
        set_language(was)
        b.retranslate()


def test_click_in_table_view_filters_and_survives_view_switch(env):
    b, settle, root = env
    for n in ("a.mp4", "s.wav"):
        (root / n).write_bytes(b"x")
    b.reload()
    settle()
    b.set_view_kind("table")

    def rows():
        return sorted(i.name for i in b.model.items)

    for kind, want in (("image", ["one.png", "sub"]), ("video", ["a.mp4", "sub"])):
        QTest.mouseClick(b.kind_btns[kind], Qt.LeftButton)
        assert rows() == want
        for view in ("grid", "table"):
            b.set_view_kind(view)
            assert rows() == want and b.kind_btns[kind].isChecked()
