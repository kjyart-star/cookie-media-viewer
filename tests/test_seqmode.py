"""「시퀀스」 모드 표시 필터·전환 줄 선택 표시·Finder 즐겨찾기 파서."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("CMV_TEST_HIDE", "1")
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QApplication

from oneview.ui import browser as B
from oneview.ui import places
from oneview.ui.main_window import MainWindow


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
    (tmp_path / "sub").mkdir()
    for n in ("shot_0001.png", "shot_0002.png", "shot_0003.png", "one.png", "a.mp4"):
        (tmp_path / n).write_bytes(b"x")
    b = B.Browser()
    b.resize(1000, 600)

    def settle():
        assert _wait(app, lambda: not b._loading and not b._rt.isActive())

    b.navigate(tmp_path)
    settle()
    yield b, settle, tmp_path
    b.shutdown()


def _kinds(b):
    return sorted(i.kind for i in b.model.items)


def test_seq_only_shows_folders_and_sequences_then_restores(env):
    b, settle, _ = env
    before = [i.name for i in b.model.items]
    b.set_seq_only(True)
    settle()
    assert _kinds(b) == ["folder", "seq"]
    assert b.empty.isHidden() and b.chk_seq.isHidden()
    b.set_seq_only(False)
    settle()
    assert [i.name for i in b.model.items] == before


def test_seq_only_does_not_touch_folder_prefs(env):
    b, settle, root = env
    assert "seq" not in _kinds(b) and not b.chk_seq.isChecked()     # 「뷰어」 화면 기본은 낱장
    b.set_seq_group(True)
    settle()
    assert "seq" in _kinds(b) and b.chk_seq.isChecked()
    b.set_seq_group(False)
    settle()
    assert "seq" not in _kinds(b)
    b.set_seq_only(True)
    settle()
    assert _kinds(b) == ["folder", "seq"]       # 묶지 않는 폴더여도 이 모드에서는 묶는다
    assert b.prefs.group(root) is False and b.prefs.expand(root) == frozenset()
    b.set_seq_only(False)
    settle()
    assert "seq" not in _kinds(b) and b.prefs.group(root) is False


def test_seq_only_name_filter_tabs_and_empty_message(env):
    b, settle, root = env
    b.set_search = b.search.setText
    b.search.setText("shot")
    b.set_seq_only(True)
    settle()
    assert _kinds(b) == ["seq"] and b.search.text() == "shot"
    b.new_tab(root / "sub")
    settle()
    assert not b.model.items and not b.empty.isHidden() and b.empty.text() == B.tr("br.empty_seq")
    b.prev_tab()
    settle()
    assert _kinds(b) == ["folder", "seq"]


def test_open_and_step_follow_the_screen(tmp_path, monkeypatch):
    """파일 열기·넘기기: 「뷰어」는 낱장, 「시퀀스」 화면·묶기를 켠 폴더는 시퀀스. 열어 둔 시퀀스는 낱장 화면에서도 넘길 수 있다."""
    app = QApplication.instance() or QApplication([])
    monkeypatch.setenv("ONEVIEW_SETTINGS_DIR", str(tmp_path / "cfg"))
    d = tmp_path / "m"
    d.mkdir()
    for n in ("shot_0001.png", "shot_0002.png", "shot_0003.png", "take_01.png", "take_02.png", "take_03.png", "z.mp4"):
        (d / n).write_bytes(b"x")
    w = MainWindow()
    try:
        e = w._resolve_file(d / "shot_0002.png")
        assert e.seq is None and e.path.name == "shot_0002.png"
        es, i = w._neighbors(e.path)
        assert len(es) == 7 and es[i].path == e.path and all(x.seq is None for x in es)

        w.set_seq_mode(True)
        s = w._resolve_file(d / "shot_0002.png")
        assert s.kind == "seq" and s.start == 1
        es, i = w._neighbors(s.seq)
        assert [x.kind for x in es] == ["seq", "seq"] and i == 0

        w.set_seq_mode(False)                    # 「시퀀스」에서 연 것을 「뷰어」로 돌아와 넘긴다
        es, i = w._neighbors(s.seq)
        assert i == 0 and es[0].kind == "seq"
        assert [x.path.name for x in es[1:]] == ["take_01.png", "take_02.png", "take_03.png", "z.mp4"]

        w.show_browser(d, s.seq)                 # 낱장 목록으로 돌아가면 첫 장이 선택된다
        assert _wait(app, lambda: [x.name for x in w.browser.selected_items()] == ["shot_0001.png"])

        w.prefs.set_group(d, True)
        assert w._resolve_file(d / "shot_0002.png").kind == "seq"
        es, i = w._neighbors(s.seq)
        assert [x.kind for x in es] == ["seq", "seq", "video"]
    finally:
        w.close()
        app.processEvents()


@pytest.mark.parametrize("mode,seq,want", [("browser", False, "viewer"), ("viewer", False, "viewer"), ("board", False, "board"),
                                           ("browser", True, "seq"), ("viewer", True, "seq"), ("board", True, "board")])
def test_modebar_selection(mode, seq, want):
    assert MainWindow._modebar_active(SimpleNamespace(mode=mode, seq_mode=seq)) == want


@pytest.mark.skipif(sys.platform != "darwin", reason="Finder 즐겨찾기는 맥 전용")
def test_parse_finder_favorites(tmp_path):
    work, mine = tmp_path / "작업 폴더", tmp_path / "mine"
    for d in (work, mine, tmp_path / "q.cannedSearch", tmp_path / "App.app"):
        d.mkdir()
    (tmp_path / "f.txt").write_bytes(b"x")
    raw = [("", "nwnode://domain-AirDrop"), ("최근", (tmp_path / "q.cannedSearch").as_uri()), ("앱", (tmp_path / "App.app").as_uri()),
           ("파일", (tmp_path / "f.txt").as_uri()), ("없음", (tmp_path / "nope").as_uri()), ("", work.as_uri() + "/"),
           ("중복", work.as_uri()), ("내 것", mine.as_uri()), ("", "")]
    assert places.parse_finder_favorites(raw, skip=[str(mine)]) == [("작업 폴더", Path(work))]


def test_finder_favorites_read_failure_is_silent(monkeypatch):
    def boom():
        raise OSError("no api")

    monkeypatch.setattr(places, "_read_finder_raw", boom)
    monkeypatch.setattr(places, "_finder", [])
    places._load_finder()
    assert places._finder == []
