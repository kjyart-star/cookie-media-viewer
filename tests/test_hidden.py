"""「숨김 보기」: 판정·격자·사이드바·뷰어 목록·이전/다음·패널 단추·설정 저장."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("CMV_TEST_HIDE", "1")
os.environ.setdefault("ONEVIEW_NOAUDIO", "1")
import stat
import sys
import time
from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from oneview import hidden, renaming
from oneview.ui import browser as B
from oneview.ui import sidebar as SB
from oneview.ui.entries import list_entries
from oneview.ui.settings import make_settings

MAC = sys.platform == "darwin"
WIN = sys.platform.startswith("win")


def _wait(cond, t=10.0):
    end = time.time() + t
    while time.time() < end:
        QApplication.processEvents()
        if cond():
            return True
        time.sleep(0.005)
    return False


def _hide(path):
    if MAC:
        os.chflags(path, os.stat(path).st_flags | stat.UF_HIDDEN)
    elif WIN:
        import ctypes
        ctypes.windll.kernel32.SetFileAttributesW(str(path), 2)


def _make(root):
    """보통 것 / 점 이름 / (맥·윈도우) 숨김 표시 / AppleDouble. 숨김 항목 이름 집합을 돌려준다."""
    for d in ("plain", ".dotdir"):
        (root / d).mkdir(parents=True)
    for f in ("a.png", "c.png", ".dot.png", "._a.png", ".dotdir/in.png"):
        (root / f).write_bytes(b"x")
    dirs, files = {".dotdir"}, {".dot.png"}
    if MAC or WIN:
        (root / "flagdir").mkdir()
        (root / "flagdir" / "in.png").write_bytes(b"x")
        (root / "b.png").write_bytes(b"x")
        _hide(root / "flagdir")
        _hide(root / "b.png")
        dirs.add("flagdir")
        files.add("b.png")
    return dirs, files


@pytest.fixture
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def env(app, tmp_path, monkeypatch):
    for k in ("SETTINGS", "THUMB", "CACHE"):
        monkeypatch.setenv(f"ONEVIEW_{k}_DIR", str(tmp_path / k.lower()))
    root = tmp_path / "media"
    root.mkdir()
    dirs, files = _make(root)
    return root, dirs, files


def _browser(root, **kw):
    b = B.Browser(**kw)
    b.resize(1000, 600)
    b.navigate(root)
    _settle(b)
    return b


def _settle(b):
    assert _wait(lambda: not b._loading and not b._rt.isActive())


def _names(b):
    return {i.name for i in b.model.items}


NORMAL = {"plain", "a.png", "c.png"}


def test_rules():
    st = lambda **k: SimpleNamespace(**k)
    assert hidden.is_hidden(".x") and not hidden.is_hidden("x", st())
    assert hidden.is_hidden("x", st(st_flags=0x8000)) and hidden.is_hidden("x", st(st_file_attributes=2))
    assert hidden.is_junk("._x.jpg") and hidden.is_junk("$RECYCLE.BIN", st(st_file_attributes=6))
    assert not hidden.is_junk("x", st(st_file_attributes=4))        # 시스템만이면 보통 것


@pytest.mark.parametrize("compact", [False, True])
def test_browser_toggle(env, compact):
    root, dirs, files = env
    b = _browser(root, compact=compact)
    assert _names(b) == NORMAL
    b.select_source(root / "c.png")
    b.search.setText("")
    b.b_hidden.click()
    _settle(b)
    assert b.show_hidden and _names(b) == NORMAL | dirs | files and "._a.png" not in _names(b)
    assert {i.name for i in b.model.items if i.hidden} == dirs | files
    assert [i.path for i in b.selected_items()] == [root / "c.png"]      # 선택 유지
    assert tr_on() in b.b_hidden.toolTip()
    b.b_hidden.click()
    _settle(b)
    assert _names(b) == NORMAL and [i.path for i in b.selected_items()] == [root / "c.png"]
    b.shutdown()


def tr_on():
    from oneview.ui.i18n import tr
    return tr("br.hidden.on")


def test_search_kept_and_kind_filter_and_sequence(env):
    root, _, _ = env
    for n in (1, 2, 3):
        (root / f".s_{n:04d}.png").write_bytes(b"x")
    (root / ".v.mp4").write_bytes(b"x")
    b = _browser(root)
    b.set_seq_group(True)
    _settle(b)
    b.search.setText("v")
    b.set_show_hidden(True)
    _settle(b)
    assert b.search.text() == "v" and _names(b) == {".v.mp4"}
    b.search.setText("")
    seq = [i for i in b.model.items if i.kind == "seq"]
    assert len(seq) == 1 and seq[0].hidden and seq[0].seq.count == 3
    b.set_kind_filter("video")
    assert ".v.mp4" in _names(b) and ".dot.png" not in _names(b)
    b.shutdown()


def test_inside_hidden_folder(env):
    root, dirs, _ = env
    for d in dirs:
        b = _browser(root / d)
        assert _names(b) == {"in.png"} and not b.model.items[0].hidden
        b.shutdown()


def test_list_entries(env):
    root, _, files = env
    names = lambda **k: [e.path.name for e in list_entries(root, **k)]
    assert names() == ["a.png", "c.png"]
    assert set(names(hidden=True)) == {"a.png", "c.png"} | files
    for f in files:                                   # 지금 보는 숨김 파일은 남는다
        assert set(names(keep=[f])) == {"a.png", "c.png", f}
    assert [e.path.name for e in list_entries(root / ".dotdir")] == ["in.png"]


def test_batch_rename_targets_skip_hidden(env):
    root, _, files = env
    assert renaming.is_target(root / "a.png")
    assert not any(renaming.is_target(root / f) for f in files)


def test_setting_saved(env):
    root, dirs, _ = env
    cfg = make_settings()
    a = B.Browser()
    a.load(cfg)
    assert not a.show_hidden and not a.b_hidden.isChecked()
    a.set_show_hidden(True)
    a.save(cfg)
    a.shutdown()
    for compact in (False, True):
        b = B.Browser(compact=compact)
        b.load(make_settings())
        assert b.show_hidden and b.b_hidden.isChecked()
        b.navigate(root)
        _settle(b)
        assert dirs <= _names(b)
        b.shutdown()


def test_panel_head_fits_narrow(env):
    b = _browser(env[0], compact=True)
    b.show()
    for w, wrapped in ((300, False), (230, False), (160, True), (230, False)):
        b.resize(w, 500)
        QApplication.processEvents()
        assert b.width() == w
        assert (b.head_row1b.indexOf(b.head_views) >= 0) == wrapped
        btns = [b.b_back, b.b_fwd, b.b_up, b.b_fav, b.b_hidden, *b.vm_btns.values()]
        rects = [x.rect().translated(x.mapTo(b, x.rect().topLeft())) for x in btns]
        assert all(r.right() < w for r in rects)
        assert not any(p.intersects(q) for i, p in enumerate(rects) for q in rects[i + 1:])
        assert b.b_hidden.x() < b.vm_btns["list"].x()      # 목록 보기 단추 왼쪽
    b.shutdown()


def test_sidebar(env):
    root, dirs, _ = env
    sb = SB.Sidebar()
    top = sb._mk("fav", "media", root, "folder", True, "fav", True)
    sb.heads["fav"].appendRow(top)
    sb.tree.expand(sb.heads["fav"].index())
    sb.tree.expand(top.index())

    def subs():
        return {top.child(r).text() for r in range(top.rowCount())}

    def done():
        return top.data(SB.R_STATE) == SB.ST_DONE and not sb._jobs

    assert _wait(done) and subs() == {"plain"}
    plain = top.child(0)
    sb.tree.expand(plain.index())
    sb.tree.setCurrentIndex(plain.index())
    sb._current = root / "plain"
    sb.set_show_hidden(True)
    assert _wait(done) and subs() == {"plain"} | dirs
    assert sb.tree.isExpanded(top.index()) and sb.tree.isExpanded(plain.index())
    assert sb.tree.currentIndex().data(SB.R_PATH) == str(root / "plain")
    for r in range(top.rowCount()):
        assert bool(top.child(r).data(SB.R_HIDDEN)) == (top.child(r).text() in dirs)
    sb.set_show_hidden(False)
    assert _wait(done) and subs() == {"plain"}
    assert sb.tree.isExpanded(top.index()) and sb.tree.currentIndex().data(SB.R_PATH) == str(root / "plain")


def test_window_neighbors_and_shared_state(env):
    from PySide6.QtTest import QTest

    from oneview.ui import actions as AC
    from oneview.ui.main_window import MainWindow

    root, _, files = env
    w, w2 = MainWindow(), MainWindow()
    try:
        names = lambda src: [e.path.name for e in w._neighbors(src)[0]]
        assert names(root / "a.png") == ["a.png", "c.png"]
        for f in files:                                  # 숨김 파일을 보는 중: 자기는 남고 이전/다음이 된다
            es, i = w._neighbors(root / f)
            assert es[i].path.name == f and {e.path.name for e in es} == {"a.png", "c.png", f}
        w.panel.br.b_hidden.click()
        for x in (w, w2):
            assert x.browser.show_hidden and x.panel.br.show_hidden and x.browser.sidebar.show_hidden
            assert x.browser.b_hidden.isChecked() and x.panel.br.b_hidden.isChecked()
        assert set(names(root / "a.png")) == {"a.png", "c.png"} | files
        # 단축키: 뷰어에서 파일 패널에 초점이 있어도
        w.set_panel(True)
        w.show()
        w.show_viewer()
        w.panel.set_folder(root)
        w.panel.br.view.setFocus()
        seq = AC.KM.first_key("browser_hidden")
        assert seq
        key, mods = (Qt.Key_Period, Qt.ControlModifier | Qt.ShiftModifier) if "." in seq or ">" in seq \
            else (Qt.Key_H, Qt.ControlModifier)
        QTest.keyClick(w.panel.br.view, key, mods)
        assert not w.browser.show_hidden and not w2.panel.br.show_hidden
    finally:
        w.close()
        w2.close()


@pytest.mark.parametrize("on", [False, True])
def test_board_add_folder_follows_toggle(env, app, on):
    """보드에 폴더를 올릴 때 「숨김 보기」 설정을 따른다(켜면 숨김 파일도, 끄면 뺀다)."""
    from oneview.media import disp
    from oneview.ui.board import Board
    root, _, files = env
    cfg = make_settings()
    cfg.setValue("br_hidden", on)
    bd = Board(cfg=cfg)
    got = {i.name for i in bd.add_paths([root])}
    want = {"a.png", "c.png"} | (files if on else set())
    assert got == {disp(n) for n in want}
