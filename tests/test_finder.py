"""파인더식 기능: 목록/아이콘 전환(선택 유지)·열 머리 정렬 동기·탭·경로 입력·숨김 파일·표기 함수."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("CMV_TEST_HIDE", "1")
import time
from pathlib import Path

import pytest
from PySide6.QtCore import QItemSelectionModel, Qt
from PySide6.QtGui import QFontMetrics
from PySide6.QtWidgets import QApplication

from oneview.ui import browser as B


def _wait(app, cond, t=5.0):
    end = time.time() + t
    while time.time() < end:
        app.processEvents()
        if cond():
            return True
        time.sleep(0.005)
    return False


@pytest.fixture
def env(tmp_path):
    app = QApplication.instance() or QApplication([])
    root = tmp_path / "한글 폴더 시험"
    (root / "sub dir").mkdir(parents=True)
    (root / ".숨김폴더").mkdir()
    for n in ("a.mp4", "b.png", "c.jpg", "d.mov"):
        (root / n).write_bytes(b"x" * 10)
    (root / "sub dir" / "inner.png").write_bytes(b"y")
    b = B.Browser()
    b.resize(1000, 600)
    b.show()

    def go(folder, **kw):
        b.navigate(folder, **kw)
        assert _wait(app, lambda: not b._loading)
    yield app, b, root, go
    b.shutdown()
    b.close()


def names(b):
    return [i.name for i in b.model.items]


def test_view_switch_keeps_selection(env):
    app, b, root, go = env
    go(root)
    b.set_view_kind("table")
    app.processEvents()
    assert b.delegate.mode == "table" and not b.hdr_wrap.isHidden()
    ix = [b.model.index(n) for n in (1, 3)]
    for i in ix:
        b.view.selectionModel().select(i, QItemSelectionModel.Select)
    before = [i.path for i in b.selected_items()]
    assert len(before) == 2
    b.set_view_kind("grid")
    app.processEvents()
    assert b.delegate.mode == "grid" and b.hdr_wrap.isHidden()
    assert [i.path for i in b.selected_items()] == before
    b.set_view_kind("table")
    assert [i.path for i in b.selected_items()] == before


def test_header_sort_sync(env):
    app, b, root, go = env
    go(root)
    b.set_view_kind("table")
    b.header.sectionClicked.emit(1)
    assert (b.sort_key, b.sort_desc) == ("mtime", False) and b.combo_sort.currentData() == "mtime"
    b.header.sectionClicked.emit(1)
    assert b.sort_desc and "↓" in b.hdr_model.headerData(1, Qt.Horizontal)
    b.header.sectionClicked.emit(3)
    assert (b.sort_key, b.sort_desc) == ("size", False)
    b.set_sort("kind", True)    # 콤보·단추 쪽에서 바꿔도 열 머리가 따라간다
    assert "↓" in b.hdr_model.headerData(2, Qt.Horizontal) and "↓" not in b.hdr_model.headerData(3, Qt.Horizontal)
    b.set_sort("name", False)
    assert names(b)[0] == "sub dir"        # 폴더가 항상 앞


def test_tabs(env):
    app, b, root, go = env
    go(root)
    b.select_source(root / "b.png")
    assert [i.name for i in b.selected_items()] == ["b.png"]
    b.new_tab()
    assert len(b.tabs) == 2 and b.tab_i == 1 and b.folder == root and b.tabbar.count() == 2
    assert b.tabbar.tabText(1) == root.name
    go(root / "sub dir")
    assert b.tabs[1].back == [root]
    b.prev_tab()
    assert b.tab_i == 0 and b.folder == root and b._back == []
    assert _wait(app, lambda: [i.name for i in b.selected_items()] == ["b.png"] and not b._loading)   # 탭 0 의 선택이 유지
    b.next_tab()
    assert b.folder == root / "sub dir" and b._back == [root] and b.tabbar.tabText(1) == "sub dir"
    b.go_back()
    assert _wait(app, lambda: b.folder == root and not b._loading)
    assert b.close_tab() and len(b.tabs) == 1 and b.tabbar.count() == 1 and b.folder == root
    assert b.close_tab() is False


def test_tab_folder_gone(env):
    app, b, root, go = env
    go(root / "sub dir")
    b.new_tab()
    go(root)
    (root / "sub dir" / "inner.png").unlink()
    (root / "sub dir").rmdir()
    b.prev_tab()
    assert _wait(app, lambda: b.folder == root and not b._loading)


def test_go_path(env, monkeypatch):
    app, b, root, go = env
    go(root)
    assert b.go_path(f'  "{root / "sub dir"}"  ') and b.folder == root / "sub dir"
    assert _wait(app, lambda: not b._loading)
    monkeypatch.setenv("HOME", str(root))
    monkeypatch.setenv("USERPROFILE", str(root))   # 윈도우의 ~ 는 USERPROFILE
    assert b.go_path("~") and b.folder == root
    here = b.folder
    msgs = []
    b.notice.connect(msgs.append)
    assert b.go_path(str(root / "없는 경로")) is False
    assert b.folder == here and b.path_edit.property("bad") is True and msgs
    assert b.go_path("~/a.mp4") and b.folder == root       # 파일이면 그 폴더에서 고른다
    assert _wait(app, lambda: not b._loading and [i.name for i in b.selected_items()] == ["a.mp4"])
    assert b.path_edit.text() == str(root)


def test_hidden_toggle(env):
    app, b, root, go = env
    go(root)
    assert ".숨김폴더" not in names(b)
    b.set_show_hidden(True)
    assert _wait(app, lambda: not b._loading and ".숨김폴더" in names(b))
    assert b.b_hidden.isChecked()
    b.set_show_hidden(False)
    assert _wait(app, lambda: not b._loading and ".숨김폴더" not in names(b))


def test_status_text_and_free(env):
    app, b, root, go = env
    go(root)
    assert _wait(app, lambda: b._free >= 0)
    assert b.lbl_count.text().startswith(B.tr("br.items", n=len(b.model.items))) and "·" in b.lbl_count.text()
    assert b.search.parent() is b.statusw


def test_pure_helpers():
    assert B.fmt_free(27_190_000_000) == "27.19 GB"
    fm = QFontMetrics(QApplication.instance().font()) if QApplication.instance() else None
    if fm is None:
        QApplication([])
        fm = QFontMetrics(QApplication.instance().font())
    long = "아주아주아주긴파일이름_" * 6 + ".mp4"
    out = B.elide_name(fm, long, 120)
    assert out.endswith(".mp4") and "…" in out and fm.horizontalAdvance(out) <= 120
    assert B.elide_name(fm, "a.mp4", 400) == "a.mp4"
