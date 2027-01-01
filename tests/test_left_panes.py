"""왼쪽 창 모두 접기/펴기: 조작 막대의 b_panel(왼쪽 클릭 = 모두, 오른쪽 클릭 = 하나씩)과 켜짐 표시."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("CMV_TEST_HIDE", "1")
import time

import pytest
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QColor, QContextMenuEvent, QImage, QKeySequence, QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from oneview.ui import actions as AC, i18n, macfs
from oneview.ui.actions import KM
from oneview.ui.main_window import MainWindow


def _pump(ms=40):
    end = time.time() + ms / 1000
    while time.time() < end:
        QApplication.processEvents()
        time.sleep(0.005)


@pytest.fixture
def env(tmp_path, monkeypatch):
    QApplication.instance() or QApplication([])
    for k in ("ONEVIEW_SETTINGS_DIR", "ONEVIEW_THUMB_DIR", "ONEVIEW_CACHE_DIR"):
        monkeypatch.setenv(k, str(tmp_path / k))
    monkeypatch.setattr(macfs, "window_level", lambda w: None)          # offscreen 창에는 NSView 가 없다
    monkeypatch.setattr(macfs, "set_window_level", lambda w, lv: True)
    media = tmp_path / "media"
    media.mkdir()
    img = QImage(64, 48, QImage.Format_RGB32)
    img.fill(QColor("#ff0000"))
    assert img.save(str(media / "a.png"))
    wins = []

    def make(width=1200):
        w = MainWindow()
        wins.append(w)
        w.resize(width, 700)
        w.show()
        _pump()
        return w

    w = make()
    w.set_sidebar(True)
    w.set_panel(True)
    _pump()
    yield w, media, make
    for x in wins:
        x.close()
    QApplication.processEvents()


def _click(w):
    b = w.controls.b_panel
    assert b.isVisible()
    QTest.mouseClick(b, Qt.LeftButton)
    _pump()


def _toggle(w):
    """조작 막대가 없는 화면: 메뉴·단축키가 부르는 동작"""
    AC.BY_ID["left_panes_toggle"].cb(w)
    _pump()


def _lit(w):
    return w.controls.b_panel.isChecked()


def _shown(w):
    return (not w.browser.sidebar.isHidden(), not w.panel.isHidden())


def _widths(w):
    return w.splitter.sizes()[:2]


def test_click_hides_both_and_restores_widths(env):
    w, _, _ = env
    w._panel_w, w.browser.sidebar_w = 260, 200
    w._layout_split()
    _pump()
    before = _widths(w)
    assert before == [200, 260] and _lit(w)
    _click(w)
    assert _shown(w) == (False, False) and not _lit(w) and w.stack.width() == w.splitter.width()
    assert not w.act_panel.isChecked() and not w.act_sidebar.isChecked()
    _click(w)
    assert _shown(w) == (True, True) and _widths(w) == before and _lit(w)


@pytest.mark.parametrize("only", ["sidebar", "panel"])
def test_expand_shows_both_even_if_one_was_visible(env, only):
    w, media, _ = env
    w.open_paths([media / "a.png"])
    w.set_sidebar(only == "sidebar")
    w.set_panel(only == "panel")
    assert _lit(w)
    _click(w)
    assert _shown(w) == (False, False) and not _lit(w)
    _click(w)
    assert _shown(w) == (True, True) and _lit(w) and min(_widths(w)) >= 160
    end = time.time() + 10
    while time.time() < end and "a.png" not in [i.name for i in w.panel.br.model.items]:
        _pump()
    assert "a.png" in [i.name for i in w.panel.br.model.items]      # 목록이 비어 있지 않다


def test_expand_after_sidebar_was_opened_alone(env):
    """둘 다 접고 폴더만 따로 편 뒤 다시 접었다 펴도 파일 목록이 나온다"""
    w, _, _ = env
    _click(w)
    AC.BY_ID["sidebar_toggle"].cb(w)
    _pump()
    assert _shown(w) == (True, False)
    _click(w)
    _click(w)
    assert _shown(w) == (True, True) and _lit(w)


def test_both_closed_one_by_one_then_expand(env):
    w, _, _ = env
    w.set_sidebar(False)
    assert _lit(w)
    w.set_panel(False)
    _pump()
    assert not _lit(w)
    _click(w)
    assert _shown(w) == (True, True) and _lit(w)


def test_thumbnail_screen_and_mode_changes(env):
    w, media, _ = env
    w.show_browser(media)
    _pump()
    assert not w.controls.isVisible() and _lit(w)
    _toggle(w)
    assert w.browser.sidebar.isHidden() and not _lit(w)
    for go in (w.show_viewer, lambda: w.set_seq_mode(True), lambda: w.show_browser(media), w.show_viewer):
        go()
        _pump()
        assert _shown(w) == (False, False) and not _lit(w)
    w.show_board()
    _pump()
    _toggle(w)      # 보드에서는 아무 일도 하지 않는다
    assert not w.sidebar_want and not w.panel_want and not _lit(w)
    w.show_browser(media)
    _toggle(w)
    assert _shown(w) == (True, True) and _lit(w)
    w.show_viewer()
    _pump()
    assert _shown(w) == (True, True) and _lit(w)


def _thumb_click(w):
    b = w.browser.b_sidebar
    assert w.mode == "browser" and b.isVisible()
    QTest.mouseClick(b, Qt.LeftButton)
    _pump()


def _names(w):
    return [i.name for i in w.panel.br.model.items]


def _wait(cond, sec=10):
    end = time.time() + sec
    while time.time() < end and not cond():
        _pump()
    return cond()


def _folders(media):
    """media/a.png, media/sub/b.png"""
    sub = media / "sub"
    sub.mkdir()
    assert QImage(str(media / "a.png")).save(str(sub / "b.png"))
    return sub


def test_thumbnail_button_toggles_both(env):
    w, media, _ = env
    w.show_browser(media)
    _pump()
    b = w.browser.b_sidebar
    assert _shown(w) == (True, True) and b.isChecked()
    before = _widths(w)
    for want in (False, True, False, True):
        _thumb_click(w)
        assert _shown(w) == (want, want) and b.isChecked() == want == _lit(w)
    assert _widths(w) == before
    assert _wait(lambda: "a.png" in _names(w))
    assert w.browser.view.hasFocus() or not w.panel.br.view.hasFocus()


def test_collapse_in_viewer_expand_in_thumbnails_then_open(env):
    w, media, _ = env
    w.open_paths([media / "a.png"])
    _click(w)
    w.show_browser(media)
    _pump()
    assert _shown(w) == (False, False) and not w.browser.b_sidebar.isChecked()
    _thumb_click(w)
    assert _shown(w) == (True, True)
    w.open_paths([media / "a.png"])
    _pump()
    assert _shown(w) == (True, True) and _wait(lambda: "a.png" in _names(w))


def test_sidebar_alone_off_keeps_panel(env):
    w, media, _ = env
    w.show_browser(media)
    AC.BY_ID["sidebar_toggle"].cb(w)
    _pump()
    assert _shown(w) == (False, True) and w.browser.b_sidebar.isChecked()
    w.show_viewer()
    _pump()
    assert _shown(w) == (False, True) and _lit(w)


def test_thumbnail_button_menu_and_tooltip(env):
    w, media, _ = env
    w.show_browser(media)
    _pump()
    b = w.browser.b_sidebar
    assert b.toolTip() == w.controls.b_panel.toolTip()
    m = _right_click(w, b)
    assert m.isVisible() and m.actions() == [w.qact["sidebar_toggle"], w.qact["panel_toggle"]]
    assert m.y() >= b.mapToGlobal(QPoint(0, b.height())).y() - 1
    w.qact["panel_toggle"].trigger()
    m.close()
    _pump()
    assert _shown(w) == (True, False) and b.isChecked()


def test_panel_follows_thumbnails(env):
    w, media, _ = env
    sub = _folders(media)
    w.show_browser(media)
    assert _wait(lambda: "a.png" in _names(w))
    w.browser.navigate(sub)
    assert w.panel.folder == media      # 격자를 다 읽기 전에는 목록이 함께 읽지 않는다(격자가 늦어지지 않게)
    assert _wait(lambda: _names(w) == ["b.png"])
    assert QImage(str(media / "a.png")).save(str(sub / "c.png"))
    w.browser.reload()                  # 새로 고침하면 목록도 다시 읽는다
    assert _wait(lambda: _names(w) == ["b.png", "c.png"])
    (sub / "c.png").unlink()
    w.browser.reload()
    assert _wait(lambda: _names(w) == ["b.png"])
    w.browser.go_back()
    assert _wait(lambda: "a.png" in _names(w))
    w.browser.new_tab(sub)
    assert _wait(lambda: _names(w) == ["b.png"])
    w.browser.prev_tab()
    assert _wait(lambda: "a.png" in _names(w))
    w.browser.set_sort("name", True)
    assert (w.panel.br.sort_key, w.panel.br.sort_desc) == ("name", True)
    w.browser.search.setText("sub")
    assert w.panel.br.query == "sub"
    w.browser.search.setText("")
    assert w.panel.br.query == ""


def test_thumbnails_follow_panel(env):
    w, media, _ = env
    sub = _folders(media)
    w.show_browser(media)
    assert _wait(lambda: "sub" in _names(w))
    seen = []
    w.browser.folderChanged.connect(seen.append)
    w.panel.br.navigate(sub)
    _pump(200)
    assert w.browser.folder == sub == w.panel.folder and w.mode == "browser" and seen == [sub]
    assert w.browser.view.hasFocus() or not w.panel.br.view.hasFocus()
    w.panel.br.go_back()
    _pump(200)
    assert w.browser.folder == media == w.panel.folder and seen == [sub, media]


def test_panel_file_click_opens_viewer(env, monkeypatch):
    w, media, _ = env
    opened = []      # offscreen 에는 GL 이 없어 칸에 파일이 안 올라간다: 열라고 넘긴 항목을 본다
    monkeypatch.setattr(w, "_load_entries", lambda es, _slot: opened.extend(e.path for e in es))
    w.show_browser(media)
    assert _wait(lambda: "a.png" in _names(w))
    v = w.panel.br.view
    QTest.mouseClick(v.viewport(), Qt.LeftButton, Qt.NoModifier,
                     v.visualRect(w.panel.br.model.index(_names(w).index("a.png"))).center())
    assert w.mode == "viewer" and opened == [media / "a.png"] and _shown(w) == (True, True)


def test_hidden_panel_is_not_read(env):
    w, media, _ = env
    sub = _folders(media)
    w.set_panel(False)
    w.show_browser(media)
    w.browser.navigate(sub)
    _pump(200)
    assert w.panel.folder is None
    w.set_panel(True)
    assert _wait(lambda: _names(w) == ["b.png"])


def test_restart_into_thumbnails(env):
    w, media, make = env
    w.show_browser(media)
    _thumb_click(w)
    _thumb_click(w)
    w.close()
    n = make()
    n.show_browser(media)
    _pump()
    assert _shown(n) == (True, True) and n.browser.b_sidebar.isChecked() and _wait(lambda: "a.png" in _names(n))


def test_thumbnail_minimum_window(env):
    w, media, _ = env
    w.show_browser(media)
    w.resize(w.minimumWidth(), w.minimumHeight())
    _pump(200)
    assert _shown(w) == (True, True) and w.stack.width() >= 300, (w.width(), w.splitter.sizes())


def test_fullscreen_from_thumbnails(env):
    w, media, _ = env
    w.show_browser(media)
    w.toggle_fullscreen()
    _pump()
    assert _shown(w) == (False, False)
    w.toggle_fullscreen()
    _pump()
    assert _shown(w) == (True, True)
    w.show_board()
    assert w.panel.isHidden()
    w.show_browser(media)
    assert _shown(w) == (True, True)


def test_model_screen_keeps_state(env):
    w, _, _ = env
    _click(w)
    w.model_path = w.cfg.fileName()      # 3D 화면 판정만 흉내
    w._layout_split()
    assert w._in_3d() and not _lit(w) and _shown(w) == (False, False)
    w.model_path = None


def test_fullscreen_does_nothing(env):
    w, _, _ = env
    for collapsed in (False, True):
        if collapsed:
            _click(w)
        w.toggle_fullscreen()
        _pump()
        assert w.isFullScreen()
        _toggle(w)
        assert _lit(w) == (not collapsed) and w.sidebar_want == w.panel_want == (not collapsed)
        w.toggle_fullscreen()
        _pump()
        assert _shown(w) == (not collapsed, not collapsed) and _lit(w) == (not collapsed)


@pytest.mark.parametrize("collapsed", [True, False])
def test_restart(env, collapsed):
    w, _, make = env
    w._panel_w, w.browser.sidebar_w = 270, 210
    w._layout_split()
    _pump()
    before = _widths(w)
    if collapsed:
        _click(w)
    w.close()
    n = make()
    n.show_viewer()
    _pump()
    assert _shown(n) == (not collapsed, not collapsed) and _lit(n) == (not collapsed)
    if collapsed:
        _click(n)
    assert _shown(n) == (True, True) and _widths(n) == before and _lit(n)


def test_mixed_with_single_toggles(env):
    w, _, _ = env
    _click(w)
    AC.BY_ID["panel_toggle"].cb(w)
    _pump()
    assert _shown(w) == (False, True) and _lit(w)
    _click(w)
    assert _shown(w) == (False, False) and not _lit(w)
    _click(w)
    assert _shown(w) == (True, True) and _lit(w)
    _click(w)
    AC.BY_ID["sidebar_toggle"].cb(w)
    _pump()
    assert _shown(w) == (True, False) and _lit(w)


@pytest.mark.parametrize("aid", ["sidebar_toggle", "panel_toggle", "left_panes_toggle"])
def test_shortcuts_keep_button_in_step(env, aid):
    w, _, _ = env
    if aid != "left_panes_toggle":      # 다른 창을 꺼 두면 이 창 하나로 켜짐 표시가 정해진다
        AC.BY_ID["panel_toggle" if aid == "sidebar_toggle" else "sidebar_toggle"].cb(w)
    assert KM.keys(aid)
    for key in KM.keys(aid):
        k = QKeySequence(key)[0]
        for want in (False, True):
            QTest.keyClick(w, k.key(), k.keyboardModifiers())
            _pump()
            assert _lit(w) == want == any(_shown(w)), (key, want)


def _drag(w, dx):
    """화면 바로 왼쪽 경계 막대를 끈다"""
    bar = w.splitter.handle(2)
    g = bar.mapToGlobal(bar.rect().center())

    def send(kind, at, button, buttons):
        QApplication.sendEvent(bar, QMouseEvent(kind, QPointF(bar.mapFromGlobal(at)), QPointF(at), button, buttons,
                                                Qt.NoModifier))

    send(QEvent.MouseButtonPress, g, Qt.LeftButton, Qt.LeftButton)
    for step in (1, 2, 3):
        send(QEvent.MouseMove, g + QPoint(dx * step // 3, 0), Qt.NoButton, Qt.LeftButton)
        _pump(10)
    send(QEvent.MouseButtonRelease, g + QPoint(dx, 0), Qt.LeftButton, Qt.NoButton)
    _pump()


@pytest.mark.parametrize("panel", [True, False])
def test_dragging_the_bar_resizes(env, panel):
    w, _, _ = env
    w.set_panel(panel)
    _pump()
    i = 1 if panel else 0
    before = _widths(w)[i]
    _drag(w, 60)
    assert _widths(w)[i] == before + 60 and _lit(w)
    assert (w._panel_w if panel else w.browser.sidebar_w) == before + 60


def test_dragging_sidebar_shut_turns_button_off(env):
    w, _, _ = env
    w.set_panel(False)
    _pump()
    _drag(w, -600)
    assert w.browser.sidebar.isHidden() and not w.sidebar_want and not _lit(w)


def test_minimum_window(env):
    w, _, _ = env
    w.resize(w.minimumWidth(), w.minimumHeight())
    _pump()
    before, b = _widths(w), w.controls.b_panel
    assert b.isVisible() and w.controls.rect().contains(b.geometry())
    _click(w)
    assert _shown(w) == (False, False) and b.isVisible()
    _click(w)
    assert _widths(w) == before


def _right_click(w, b=None):
    b = b or w.controls.b_panel
    at = b.rect().center()
    QApplication.sendEvent(b, QContextMenuEvent(QContextMenuEvent.Mouse, at, b.mapToGlobal(at)))
    _pump()
    return w._left_popup


@pytest.mark.parametrize("aid", ["sidebar_toggle", "panel_toggle"])
def test_right_click_menu_toggles_one(env, aid):
    w, _, _ = env
    sidebar = aid == "sidebar_toggle"
    for want in (False, True):
        m = _right_click(w)
        assert m.isVisible() and m.actions() == [w.qact["sidebar_toggle"], w.qact["panel_toggle"]]
        assert [a.isChecked() for a in m.actions()] == list(_shown(w))
        w.qact[aid].trigger()
        m.close()
        _pump()
        assert _shown(w) == ((want, True) if sidebar else (True, want)) and _lit(w)


def test_right_click_menu_can_turn_button_off(env):
    w, _, _ = env
    for aid in ("sidebar_toggle", "panel_toggle"):
        m = _right_click(w)
        w.qact[aid].trigger()
        m.close()
        _pump()
    assert _shown(w) == (False, False) and not _lit(w)


@pytest.mark.parametrize("lang", ["ko", "en", "ja", "zh"])
def test_tooltip(env, lang):
    w, _, _ = env
    try:
        i18n.set_language(lang)
        w.controls.retranslate()
        tip = w.controls.b_panel.toolTip()
        assert AC.BY_ID["left_panes_toggle"].name in tip and i18n.tr("ctl.panes.menu") in tip
        assert KM.keys("left_panes_toggle") == ["Ctrl+\\"] and KM.first_key("left_panes_toggle") in tip
    finally:
        i18n.set_language("ko")


def test_fullscreen_bar_has_no_panes_button(env):
    w, _, _ = env
    b = w.controls.b_panel
    for _ in range(2):
        w.toggle_fullscreen()
        _pump()
        w._fs_show_controls()
        _pump()
        ct = w.controls
        assert ct.isVisible() and not b.isVisible()
        assert abs(ct.b_play.geometry().center().x() - ct.width() / 2) <= 2
        w.toggle_fullscreen()
        _pump()
        assert b.isVisible() and _lit(w)


def _open_3d(w, media):
    p = media / "t.stl"
    p.write_text("solid t\nfacet normal 0 0 1\nouter loop\nvertex 0 0 0\nvertex 1 0 0\nvertex 0 1 0\nendloop\nendfacet\nendsolid t\n")
    w._show_model(p)
    _pump(200)
    assert w._in_3d() and not w.controls.isVisible()
    return w.model_view.tools["left"]


def test_3d_button_collapses_and_restores(env):
    w, media, _ = env
    b = _open_3d(w, media)
    assert b.isVisible() and b.isChecked() and b.x() == min(t.x() for t in w.model_view.tools.values())
    assert b.toolTip() == w.controls.b_panel.toolTip()
    for want in (False, True):
        QTest.mouseClick(b, Qt.LeftButton)
        _pump()
        assert _shown(w) == (want, want) and b.isChecked() == want == _lit(w)
    w.set_sidebar(False)
    w.set_panel(False)      # 다른 길로 접어도 표시가 따라온다
    _pump()
    assert not b.isChecked()


def test_3d_button_right_click_menu(env):
    w, media, _ = env
    b = _open_3d(w, media)
    for aid in ("sidebar_toggle", "panel_toggle"):
        m = _right_click(w, b)
        assert m.isVisible() and m.actions() == [w.qact["sidebar_toggle"], w.qact["panel_toggle"]]
        w.qact[aid].trigger()
        m.close()
        _pump()
    assert _shown(w) == (False, False) and not b.isChecked()


def test_3d_bar_fits_minimum_window(env):
    w, media, _ = env
    _open_3d(w, media)
    w.resize(w.minimumWidth(), w.minimumHeight())
    _pump(200)
    v = w.model_view
    assert all(t.isVisible() and v.bar.rect().contains(t.geometry()) for t in v.tools.values())
    assert v.bar.x() >= 0 and v.bar.geometry().right() < v.gl.width(), (v.bar.geometry(), v.gl.width())


def test_3d_fullscreen_hides_button(env):
    w, media, _ = env
    b = _open_3d(w, media)
    w.toggle_fullscreen()
    _pump()
    w._fs_show_controls()
    _pump()
    assert w.model_view.bar.isVisible() and not b.isVisible()
    w.toggle_fullscreen()
    _pump()
    assert b.isVisible() and b.isChecked()
