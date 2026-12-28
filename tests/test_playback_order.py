"""이어 재생 순서: 영상·시퀀스끼리(소리는 소리끼리), 이미지 건너뜀, 끝 처리, 썸네일의 정렬·검색·거르기, 자기 하나뿐, 깨진 파일"""
import os
import time
from pathlib import Path
from types import SimpleNamespace as NS

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("CMV_TEST_HIDE", "1")
import pytest
from PySide6.QtWidgets import QApplication

from oneview.ui.controls import LOOP_ALL, LOOP_NONE, LOOP_ONE, LOOP_ORDER, LOOP_PINGPONG
from oneview.ui.entries import Entry, next_playable
from oneview.ui.main_window import MainWindow

KINDS = ["video", "image", "audio", "seq", "image", "video", "audio"]


def _entries(kinds):
    return [Entry(Path(f"/m/{i}_{k}"), k) for i, k in enumerate(kinds)]


def test_videos_and_sequences_skip_images_and_audio():
    es = _entries(KINDS)
    assert next_playable(es, 0, False) == 3
    assert next_playable(es, 3, False) == 5
    assert next_playable(es, 5, False) is None          # 순서대로: 끝에서 멈춤
    assert next_playable(es, 5, True) == 0              # 계속 반복: 처음으로


def test_audio_follows_audio():
    es = _entries(KINDS)
    assert next_playable(es, 2, False) == 6
    assert next_playable(es, 6, False) is None
    assert next_playable(es, 6, True) == 2


def test_only_one_of_its_kind():
    es = _entries(["image", "video", "image", "audio"])
    assert next_playable(es, 1, False) is None
    assert next_playable(es, 1, True) == 1              # 그 파일을 다시


def test_broken_files_are_skipped_and_all_broken_ends():
    es = _entries(["video", "video", "video"])
    assert next_playable(es, 0, False, {es[1].path}) == 2
    assert next_playable(es, 0, True, {e.path for e in es}) is None


class FakeWin:
    """_on_ended 만 시험: 목록을 열면 그 항목이 지금 파일이 된다"""
    _on_ended = MainWindow._on_ended

    def __init__(self, es, i, mode, broken=()):
        self.es, self.broken, self.loaded, self.played = es, set(broken), [], 0
        self._auto_src, self._auto_bad = None, set()
        self.p = NS(source=es[i].source, failed=i in self.broken)
        self.controls = NS(loop_mode=mode)
        self.canvas = NS(active_slot=0, player=lambda _s: self.p)
        self.sync = NS(play=self._play)

    def _play(self):
        self.played += 1

    def _neighbors(self, src):
        return self.es, next(k for k, e in enumerate(self.es) if e.matches(src))

    def _load_entries(self, entries, _slot):
        i = self.es.index(entries[0])
        self.loaded.append(i)
        self.p = NS(source=entries[0].source, failed=i in self.broken)


@pytest.mark.parametrize("mode", [LOOP_NONE, LOOP_ONE, LOOP_PINGPONG])
def test_other_modes_do_not_advance(mode):
    w = FakeWin(_entries(["video", "video"]), 0, mode)
    w._on_ended()
    assert w.loaded == [] and w.played == 0


def test_order_advances_then_stops():
    w = FakeWin(_entries(["video", "image", "video"]), 0, LOOP_ORDER)
    w._on_ended()
    w._on_ended()
    assert w.loaded == [2] and w.played == 1


def test_repeat_single_video_replays_without_reopening():
    w = FakeWin(_entries(["image", "video"]), 1, LOOP_ALL)
    w._on_ended()
    assert w.loaded == [] and w.played == 1


def test_chain_skips_broken_file():
    w = FakeWin(_entries(["video", "video", "video"]), 0, LOOP_ORDER, broken={1})
    w._on_ended()
    w._on_ended()                       # 깨진 1 번이 알려 온 끝
    assert w.loaded == [1, 2] and not w.p.failed


def test_all_next_files_broken_does_not_loop_forever():
    w = FakeWin(_entries(["video", "video", "video"]), 0, LOOP_ALL, broken={0, 1, 2})
    w._auto_src = w.p.source
    for _ in range(20):
        w._on_ended()
    assert len(w.loaded) == 2


def test_broken_file_opened_by_user_stays():
    w = FakeWin(_entries(["video", "video"]), 0, LOOP_ALL, broken={0})
    w._on_ended()
    assert w.loaded == []


def test_thumbnail_sort_search_and_kind_filter(tmp_path, monkeypatch):
    """실제 패널 목록: 썸네일 화면의 정렬·이름 검색·종류 거르기 순서를 따른다"""
    app = QApplication.instance() or QApplication([])
    monkeypatch.setenv("ONEVIEW_SETTINGS_DIR", str(tmp_path / "cfg"))
    monkeypatch.setenv("ONEVIEW_THUMB_DIR", str(tmp_path / "thumbs"))
    d = tmp_path / "media"
    d.mkdir()
    for n in ("a_cut.mp4", "b.png", "c_other.mp4", "d_cut.mp4", "e.mp3"):
        (d / n).write_bytes(b"x")

    def wait(cond):
        end = time.time() + 10
        while time.time() < end and not cond():
            app.processEvents()
            time.sleep(0.005)
        return cond()

    w = MainWindow()
    try:
        b = w.browser
        b.show_folder(d)
        assert wait(lambda: len(b.entries_in_order()) == 5)

        def following(name, wrap=False):
            w._panel_follow_browser()
            assert wait(lambda: w.panel.ready and w.panel.folder == d and w.panel.entries)
            es, i = w._neighbors(d / name)
            j = next_playable(es, i, wrap)
            return None if j is None else es[j].path.name

        assert following("a_cut.mp4") == "c_other.mp4"
        b.set_sort("name", True)
        assert following("d_cut.mp4") == "c_other.mp4"
        b.set_sort("name", False)
        b.search.setText("cut")
        assert following("a_cut.mp4") == "d_cut.mp4"
        b.search.setText("")
        b.set_kind_filter("video")
        assert following("d_cut.mp4", wrap=True) == "a_cut.mp4"
    finally:
        w.close()
        w.deleteLater()
