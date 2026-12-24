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
