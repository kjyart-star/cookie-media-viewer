"""끌기 그림(작게, 커서 오른쪽 아래)과 휴지통 삭제 키. 실제 휴지통·클립보드는 쓰지 않는다(fileops.confirm·trash 를 가짜로)."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("CMV_TEST_HIDE", "1")
import time

import pytest
from PySide6.QtCore import QItemSelectionModel, QPoint, Qt
from PySide6.QtGui import QColor, QImage, QKeySequence, QPixmap
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from oneview.ui import actions as AC, browser as B, fileops, macfs, places
from oneview.ui.actions import KM
from oneview.ui.main_window import MainWindow
from oneview.ui.sidebar import R_PATH


def _wait(cond, sec=10.0):
    end = time.time() + sec
    while time.time() < end:
        QApplication.processEvents()
        if cond():
            return True
        time.sleep(0.005)
    return False


@pytest.fixture
def env(tmp_path, monkeypatch):
    QApplication.instance() or QApplication([])
    for k in ("ONEVIEW_SETTINGS_DIR", "ONEVIEW_THUMB_DIR", "ONEVIEW_CACHE_DIR"):
        monkeypatch.setenv(k, str(tmp_path / k))
    monkeypatch.setattr(macfs, "window_level", lambda w: None)
    monkeypatch.setattr(macfs, "set_window_level", lambda w, lv: True)
    calls = {"asked": [], "trashed": [], "answer": True, "ok": True}
    monkeypatch.setattr(fileops, "confirm", lambda _p, _t, text, _ok: calls["asked"].append(text) or calls["answer"])
    monkeypatch.setattr(fileops, "trash", lambda p: calls["trashed"].append(p.name) or calls["ok"])
    media = tmp_path / "media"
    (media / "folder").mkdir(parents=True)
    img = QImage(640, 360, QImage.Format_RGB32)
    img.fill(QColor("#ff0000"))
    for n in ("a.png", "b.png"):
        assert img.save(str(media / n))
    (media / "t.stl").write_text("solid t\nfacet normal 0 0 1\nouter loop\nvertex 0 0 0\nvertex 1 0 0\nvertex 0 1 0\n"
                                 "endloop\nendfacet\nendsolid t\n")
    w = MainWindow()
    w.resize(1200, 700)
    w.show()
    yield w, media, calls
    w.close()
    QApplication.processEvents()


def _select(br, *names):
    assert _wait(lambda: {i.name for i in br.model.items} >= set(names)), [i.name for i in br.model.items]
    sm = br.view.selectionModel()
    sm.clearSelection()
    for name in names:
        ix = br.model.index([i.name for i in br.model.items].index(name))
        sm.select(ix, QItemSelectionModel.Select)
        sm.setCurrentIndex(ix, QItemSelectionModel.NoUpdate)


def _viewer(w, media):
    w.show_browser(media)
    w.show_viewer()
    w.set_panel(True)
    w.panel.set_folder(media)
    assert _wait(lambda: w.panel.ready)


def _press_trash(w, widget=None):
    k = QKeySequence(KM.keys("browser_trash")[0])[0]
    QTest.keyClick(widget or w, k.key(), k.keyboardModifiers())
    QApplication.processEvents()


class _Mgr:
    def __init__(self, pm):
        self.pm = pm

    def pixmap(self, _key):
        return self.pm


@pytest.mark.parametrize("dpr", [1.0, 2.0])
@pytest.mark.parametrize("w_h", [(512, 384), (200, 800), None])
def test_drag_pixmap_is_small(env, dpr, w_h):
    _w, media, _c = env
    item = B.Item("image", media / "a.png", "a.png")
    thumb = QPixmap(*w_h) if w_h else None
    if thumb:
        thumb.fill(QColor("#00ff00"))
    for count in (1, 3):
        pm = B.drag_pixmap(item, count, _Mgr(thumb), dpr)
        assert pm.devicePixelRatio() == dpr
        assert abs(max(pm.width(), pm.height()) / dpr - 72) <= 1, (pm.size(), dpr)
    one, many = (B.drag_pixmap(item, n, _Mgr(thumb), dpr).toImage() for n in (1, 3))
    assert one != many      # 개수 배지


@pytest.mark.parametrize("panel", [False, True])
def test_start_drag_keeps_data_and_moves_picture_off_the_cursor(env, monkeypatch, panel):
    w, media, _c = env
    got = {}

    class Drag:
        def __init__(self, source):
            got["source"] = source

        def setMimeData(self, md):
            got["mime"] = md

        def setPixmap(self, pm):
            got["pm"] = pm

        def setHotSpot(self, at):
            got["hot"] = at

        def exec(self, actions, default):
            got["exec"] = (actions, default, list(states))
            return Qt.CopyAction

    monkeypatch.setattr(B, "QDrag", Drag)
    if panel:
        _viewer(w, media)
        br = w.panel.br
    else:
        w.show_browser(media)
        br = w.browser
        br.delegate.thumb = 400      # 썸네일을 크게 해도 끄는 그림은 같다
    states = []
    br.view.dragState.connect(states.append)
    _select(br, "a.png", "b.png")
    br.view.startDrag(br.model.supportedDragActions())
    want = br.model.mimeData(br.view.selectedIndexes())
    assert got["source"] is br.view
    assert set(got["mime"].formats()) == set(want.formats())
    assert all(got["mime"].data(f) == want.data(f) for f in want.formats())
    assert max(got["pm"].width(), got["pm"].height()) / got["pm"].devicePixelRatio() <= 73
    assert got["hot"].x() < 0 and got["hot"].y() < 0      # 그림은 커서 오른쪽 아래
    actions, default, during = got["exec"]
    assert actions == br.model.supportedDragActions() and default == Qt.CopyAction
    assert during == [True] and states == [True, False]


def test_trash_key_has_no_other_use_in_the_viewer():
    for os_name in ("win", "mac"):
        keys = set(AC.table_keys(os_name, "browser_trash"))
        users = [a.id for a in AC.BY_ID.values() if a.ctx not in (AC.BOARD, AC.BROWSER)
                 and keys & set(AC.table_keys(os_name, a.id))]
        assert keys and not users, (os_name, users)


def test_key_on_thumbnails(env):
    w, media, c = env
    w.show_browser(media)
    _select(w.browser, "a.png")
    _press_trash(w, w.browser.view)
    assert c["trashed"] == ["a.png"]


@pytest.mark.parametrize("case", ["folder", "protected", "parent"])
def test_key_on_sidebar_folder_takes_the_folder_not_the_grid(env, monkeypatch, case):
    w, media, c = env
    places.add_favorite(w.cfg, media)       # 임시 폴더는 숨김 폴더 아래라 트리에 안 나올 수 있다: 즐겨찾기 줄로 세운다
    w.show_browser(media)
    _select(w.browser, "a.png")
    side = w.browser.sidebar

    def current():
        it = side._item(side.tree.currentIndex())
        return it and it.data(R_PATH)

    assert _wait(lambda: current() == str(media)), current()
    monkeypatch.setattr(side.tree, "hasFocus", lambda: True)
    if case == "protected":
        monkeypatch.setattr(side, "is_protected", lambda _p: True)
    elif case == "parent":      # 보고 있는 것은 트리에 없는 하위 폴더, 강조는 윗 폴더
        side._current = media / ".hidden"
    _press_trash(w, side.tree)
    assert c["trashed"] == (["media"] if case == "folder" else [])
    assert len(c["asked"]) == (1 if case == "folder" else 0)


def test_viewer_tab_is_marked_from_the_start(env):
    w, _media, _c = env
    assert w.mode == "viewer" and w.mode_btns["viewer"].isChecked()


def test_key_in_viewer_trashes_list_selection(env):
    w, media, c = env
    _viewer(w, media)
    _select(w.panel.br, "b.png")
    _press_trash(w)
    assert c["trashed"] == ["b.png"] and "b.png" in c["asked"][0]


def test_key_in_viewer_cancel(env):
    w, media, c = env
    _viewer(w, media)
    _select(w.panel.br, "b.png")
    c["answer"] = False
    _press_trash(w)
    assert len(c["asked"]) == 1 and not c["trashed"]


@pytest.mark.parametrize("why", ["hidden", "empty"])
def test_key_in_viewer_without_target_only_says(env, why):
    w, media, c = env
    _viewer(w, media)
    _select(w.panel.br, "b.png")
    if why == "hidden":
        w.set_panel(False)
    else:
        w.panel.br.view.selectionModel().clearSelection()
    _press_trash(w)
    assert not c["asked"] and not c["trashed"] and w.st_msg.text()


def test_key_does_nothing_on_board_and_fullscreen(env):
    w, media, c = env
    _viewer(w, media)
    _select(w.panel.br, "b.png")
    w.toggle_fullscreen()
    assert _wait(w.isFullScreen)
    _press_trash(w)
    w.toggle_fullscreen()
    assert _wait(lambda: not w.isFullScreen())
    w.show_board()
    _press_trash(w)
    assert not c["asked"] and not c["trashed"]


def test_key_on_3d_screen_closes_the_open_file(env):
    w, media, c = env
    _viewer(w, media)
    w._show_model(media / "t.stl")
    _select(w.panel.br, "t.stl")
    _press_trash(w)
    assert c["trashed"] == ["t.stl"] and w.model_path is None


def test_release_under_folder(env):
    w, media, _c = env
    _viewer(w, media)
    w._show_model(media / "t.stl")
    assert not w.release_under([media / "folder"]) and w.model_path is not None
    assert w.release_under([media]) and w.model_path is None


def test_failure_says_why(env):
    w, media, c = env
    c["ok"] = False
    w.show_browser(media)
    said = []
    w.browser.notice.connect(said.append)
    _select(w.browser, "a.png")
    assert not w.browser.trash_selected()
    assert said and "a.png" in said[-1] and fileops.tr("fo.trash.why.busy") in said[-1]
