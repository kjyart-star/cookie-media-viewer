"""삭제는 그 자리에서(스크롤 유지), 휴지통 되돌리기, 밖에서 생긴 변화의 자동 반영.
실제 휴지통은 쓰지 않는다: fileops.trash 를 임시 폴더로 옮기는 가짜로 바꾼다."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("CMV_TEST_HIDE", "1")
import shutil
import time

import pytest
from PySide6.QtCore import QItemSelectionModel as SM
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication

from oneview.ui import browser as B, fileops, macfs
from oneview.ui.main_window import MainWindow

COUNT = 240


def _wait(cond, sec=10.0):
    end = time.time() + sec
    while time.time() < end:
        QApplication.processEvents()
        if cond():
            return True
        time.sleep(0.005)
    return False


def _spin(sec):
    _wait(lambda: False, sec)


@pytest.fixture
def env(tmp_path, monkeypatch):
    QApplication.instance() or QApplication([])
    for k in ("ONEVIEW_SETTINGS_DIR", "ONEVIEW_THUMB_DIR", "ONEVIEW_CACHE_DIR"):
        monkeypatch.setenv(k, str(tmp_path / k))
    monkeypatch.setattr(macfs, "window_level", lambda w: None)
    monkeypatch.setattr(macfs, "set_window_level", lambda w, lv: True)
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    fail = set()

    def trash(p):
        if p.name in fail:
            return False
        to = bin_ / f"{len(os.listdir(bin_))}-{p.name}"
        os.rename(p, to)
        return str(to)

    warned = []
    monkeypatch.setattr(fileops, "trash", trash)
    monkeypatch.setattr(fileops, "confirm", lambda *_a: True)
    monkeypatch.setattr(fileops, "warn", lambda _p, text: warned.append(text))
    monkeypatch.setattr(fileops, "CAN_RESTORE", True, raising=False)
    media = tmp_path / "media"
    media.mkdir()
    img = QImage(32, 18, QImage.Format_RGB32)
    img.fill(QColor("#ff0000"))
    assert img.save(str(tmp_path / "one.png"))
    for n in range(COUNT):
        shutil.copyfile(tmp_path / "one.png", media / f"f{n:03d}.png")
    w = MainWindow()
    w.resize(1200, 700)
    w.show()
    w.show_browser(media)
    assert _wait(lambda: not w.browser._loading and len(w.browser.model.items) == COUNT)
    said = []
    w.browser.notice.connect(said.append)

    class E:
        pass

    e = E()
    e.w, e.b, e.media, e.bin, e.fail, e.said, e.warned, e.img = w, w.browser, media, bin_, fail, said, warned, tmp_path / "one.png"
    yield e
    w.close()
    QApplication.processEvents()


def _names(br):
    return [i.name for i in br.model.items]


def _select(br, *names):
    sm = br.view.selectionModel()
    sm.clearSelection()
    for name in names:
        ix = br.model.index(_names(br).index(name))
        sm.select(ix, SM.Select)
        sm.setCurrentIndex(ix, SM.NoUpdate)


def _scroll_mid(br):
    """가운데까지 스크롤하고 (스크롤 값, 화면에 보이는 첫 항목 이름 + 몇 칸 뒤)"""
    bar = br.view.verticalScrollBar()
    assert _wait(lambda: bar.maximum() > 0)
    bar.setValue(bar.maximum() // 2)
    QApplication.processEvents()
    assert bar.value() > 0
    a, _b, cols = br.visible_range()
    return bar.value(), _names(br)[a + cols]


def _panel(e):
    e.w.set_panel(True)
    p = e.w.panel.br
    assert _wait(lambda: p.folder == e.media and not p._loading and len(p.model.items) >= COUNT - 5)
    return p


def _selected(br):
    return [i.name for i in br.selected_items()]


def _never_empty(br):
    seen = []
    br.model.modelReset.connect(lambda: seen.append(len(br.model.items)))
    return seen


@pytest.mark.parametrize("where", ["grid", "table", "panel"])
def test_delete_keeps_scroll_and_selects_next(env, where):
    e = env
    br = e.b
    if where == "table":
        br.set_view_kind("table")
        QApplication.processEvents()
    if where == "panel":
        br = _panel(e)
    y, name = _scroll_mid(br)
    names = _names(br)
    at = names.index(name)
    _select(br, name)
    br.view.verticalScrollBar().setValue(y)
    resets = _never_empty(br)
    for k in range(1, 4):                      # 연달아
        assert br.trash_selected()
        assert br.view.verticalScrollBar().value() == y
        assert _selected(br) == [names[at + k]]
        assert br.current_item().name == names[at + k]
    _spin(1.0)                                 # 뒤에서 맞춘 뒤에도 그대로
    assert br.view.verticalScrollBar().value() == y
    assert _names(br) == names[:at] + names[at + 3:]
    assert all(n > 0 for n in resets)
    assert e.w.mode == "browser"               # 열지 않는다


def test_delete_at_end_clamps_and_selects_previous(env):
    br = env.b
    bar = br.view.verticalScrollBar()
    assert _wait(lambda: bar.maximum() > 0)
    cols = br.visible_range()[2]
    tail = _names(br)[-(cols + 1):]
    _select(br, *tail)
    bar.setValue(bar.maximum())
    old = bar.value()
    assert br.trash_selected()
    QApplication.processEvents()
    assert bar.value() == min(old, bar.maximum()) == bar.maximum()
    assert _selected(br) == [_names(br)[-1]]


def test_two_tabs_and_panel_keep_their_scroll(env):
    e = env
    b = e.b
    p = _panel(e)
    py, pname = _scroll_mid(p)
    b.new_tab()
    assert _wait(lambda: len(b.tabs) == 2 and not b._loading)
    y2, _ = _scroll_mid(b)
    b.prev_tab()
    assert _wait(lambda: not b._loading)
    y1, name = _scroll_mid(b)
    y1 = y1 // 2
    b.view.verticalScrollBar().setValue(y1)
    name = _names(b)[b.visible_range()[0] + b.visible_range()[2]]
    _select(b, name)
    b.view.verticalScrollBar().setValue(y1)
    p.view.verticalScrollBar().setValue(py)
    assert b.trash_selected()
    _spin(0.6)
    assert b.view.verticalScrollBar().value() == y1
    assert p.view.verticalScrollBar().value() == py and name not in _names(p)
    assert all(name not in [i.name for i in t.items] for t in b.tabs if t.items is not None)
    b.next_tab()
    assert _wait(lambda: not b._loading and name not in _names(b))
    _spin(0.2)
    assert b.view.verticalScrollBar().value() == y2


def test_sequence_folder_and_partial_failure(env):
    e = env
    b = e.b
    (e.media / "sub").mkdir()
    for n in range(1, 6):
        shutil.copyfile(e.img, e.media / f"shot.{n:04d}.png")
    b.set_seq_group(True)
    # f000.. 도 한 시퀀스가 된다
    assert _wait(lambda: not b._loading and any(i.name.startswith("shot") for i in b.model.items) and "sub" in _names(b))
    shot = next(n for n in _names(b) if n.startswith("shot"))
    _select(b, "sub", shot)
    e.fail.add("shot.0003.png")
    assert b.trash_selected()
    assert "sub" not in _names(b)
    assert _wait(lambda: sorted(p.name for p in e.media.glob("shot*")) == ["shot.0003.png"] and "shot.0003.png" in _names(b))
    assert any("shot.0003.png" in s for s in e.said)
    e.fail.clear()


def test_undo_restores_selects_and_shows(env):
    e = env
    b = e.b
    y, name = _scroll_mid(b)
    _select(b, name)
    b.view.verticalScrollBar().setValue(y)
    assert b.trash_selected()
    assert not (e.media / name).exists()
    resets = _never_empty(b)
    e.w.undo_file_move()
    assert _wait(lambda: name in _names(b) and e.w.mover.job is None and _selected(b) == [name])
    assert (e.media / name).exists()
    assert b.view.verticalScrollBar().value() == y          # 이미 보이는 자리: 움직이지 않는다
    assert all(n > 0 for n in resets)

    _select(b, name)
    assert b.trash_selected()                               # 멀리 가서 되돌리면 보이게 스크롤
    b.view.verticalScrollBar().setValue(0)
    e.w.undo_file_move()
    assert _wait(lambda: _selected(b) == [name])
    r = b.view.visualRect(b.view.currentIndex())
    assert b.view.viewport().rect().intersects(r)


def test_undo_never_overwrites(env):
    e = env
    b = e.b
    _select(b, "f010.png")
    assert b.trash_selected()
    (e.media / "f010.png").write_bytes(b"new")
    e.w.undo_file_move()
    assert _wait(lambda: e.w.mover.job is None and e.warned)
    assert (e.media / "f010.png").read_bytes() == b"new"
    assert len(os.listdir(e.bin)) == 1


def test_undo_unavailable_does_not_undo_older_move(env, monkeypatch):
    e = env
    b = e.b
    dest = e.media / "dest"
    dest.mkdir()
    assert e.w.mover.start([[e.media / "f000.png"]], dest)
    assert _wait(lambda: e.w.mover.job is None)
    assert _wait(lambda: not b._loading and "f001.png" in _names(b))
    monkeypatch.setattr(fileops, "CAN_RESTORE", False)
    _select(b, "f001.png")
    assert b.trash_selected()
    e.w.undo_file_move()
    assert (dest / "f000.png").exists() and not (e.media / "f001.png").exists()
    e.w.undo_file_move()                                    # 그다음은 그 전의 옮기기
    assert _wait(lambda: e.w.mover.job is None and (e.media / "f000.png").exists())


def test_outside_changes_show_up_without_moving(env):
    e = env
    b = e.b
    p = _panel(e)
    y, name = _scroll_mid(b)
    _select(b, name)
    b.view.verticalScrollBar().setValue(y)
    resets = _never_empty(b)
    shutil.copyfile(e.img, e.media / "z_new.png")
    gone = _names(b)[-1]
    (e.media / gone).unlink()
    assert _wait(lambda: "z_new.png" in _names(b) and gone not in _names(b), 8)
    assert b.view.verticalScrollBar().value() == y and _selected(b) == [name]
    assert _wait(lambda: "z_new.png" in _names(p) and gone not in _names(p), 8)
    assert all(n > 0 for n in resets)


def test_no_change_no_redraw(env):
    b = env.b
    resets = _never_empty(b)
    b.on_activated()
    assert _wait(lambda: b._fresh is not None)
    assert _wait(lambda: b._fresh is None)
    assert resets == []


def test_watch_only_the_visible_folder(env, monkeypatch):
    e = env
    seen = []
    real = B._dir_stamp
    monkeypatch.setattr(B, "_dir_stamp", lambda f: seen.append(f) or real(f))
    assert _wait(lambda: e.media in seen, 3)
    other = e.media / "other"
    other.mkdir()
    e.b.navigate(other)
    assert _wait(lambda: not e.b._loading)
    _spin(0.2)
    seen.clear()
    _spin(1.3)
    assert seen and set(seen) == {other}      # 떠난 폴더도, 안 보이는 패널도 보지 않는다


def test_deferred_while_dialog_or_drag(env):
    b = env.b
    b._set_dragging(True)
    shutil.copyfile(env.img, env.media / "z_drag.png")
    _spin(1.5)
    assert "z_drag.png" not in _names(b)
    b._set_dragging(False)
    assert _wait(lambda: "z_drag.png" in _names(b))


def test_sidebar_folder_trash_can_be_undone(env):
    e = env
    b = e.b
    (e.media / "sub").mkdir()
    assert _wait(lambda: "sub" in _names(b))
    b.sidebar.trash_folder(e.media / "sub")
    assert "sub" not in _names(b) and not (e.media / "sub").exists()
    e.w.undo_file_move()
    assert _wait(lambda: e.w.mover.job is None and _selected(b) == ["sub"])
    assert (e.media / "sub").is_dir()
