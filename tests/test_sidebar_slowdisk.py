"""느리거나 응답 없는 드라이브: 폴더 이동이 GUI 스레드를 막지 않고, 결과는 나중에 사이드바에 반영된다."""
import os
import threading
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("CMV_TEST_HIDE", "1")
import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from oneview.ui import places
from oneview.ui.browser import Browser
from oneview.ui.settings import make_settings

DELAY = 0.2


def _wait(cond, t=10.0):
    end = time.time() + t
    while time.time() < end:
        QApplication.processEvents()
        if cond():
            return True
        time.sleep(0.005)
    return False


@pytest.fixture
def env(tmp_path, monkeypatch):
    QApplication.instance() or QApplication([])
    monkeypatch.setenv("ONEVIEW_SETTINGS_DIR", str(tmp_path / "cfg"))
    monkeypatch.setenv("ONEVIEW_THUMB_DIR", str(tmp_path / "thumbs"))
    slow = tmp_path / "slow"
    drives = [slow / "drive1", slow / "drive2"]
    for d in (*drives, slow / "fav" / "child", tmp_path / "a", tmp_path / "b"):
        d.mkdir(parents=True)
    state = {"roots": [str(d) for d in drives], "main": 0, "info": [], "stuck": {}, "release": threading.Event()}
    real_is_dir = Path.is_dir

    def is_dir(self, *a, **k):
        s = str(self)
        if s.startswith(str(slow)):
            if threading.current_thread() is threading.main_thread():
                state["main"] += 1
            if s in state["stuck"]:
                state["stuck"][s] += 1
                state["release"].wait(30)
            else:
                time.sleep(DELAY)
        return real_is_dir(self, *a, **k)

    def info(root):
        state["info"].append(root)
        return Path(root).name, "smbfs"

    monkeypatch.setattr(Path, "is_dir", is_dir)
    monkeypatch.setattr(places, "_roots", lambda: list(state["roots"]), raising=False)
    monkeypatch.setattr(places, "_volume_info", info, raising=False)
    monkeypatch.setattr(places, "_extras", lambda: [], raising=False)
    for name in ("_cache", "_fresh"):
        getattr(places, name, set()).clear()
    cfg = make_settings()
    cfg.setValue(places.FAV_KEY, [str(slow / "fav"), str(slow / "gone")])
    made = []

    def make():
        b = Browser()
        made.append(b)
        b.load(cfg)
        b.resize(900, 600)
        b.show()
        return b

    yield make, state, slow, tmp_path
    state["release"].set()
    for b in made:
        b.shutdown()
        b.close()


def _names(sb, sec):
    h = sb.heads[sec]
    return [h.child(r).text() for r in range(h.rowCount())]


def _item(sb, path):
    return sb.find_item(path, sec="fav")


def _greyed(sb, path):
    it = _item(sb, path)
    return it is not None and not (it.flags() & Qt.ItemIsEnabled)


def test_real_volume_query():
    """OS 에 직접 묻는 부분(윈도우 GetVolumeInformationW·맥 statfs)이 시작 디스크를 읽는다."""
    root = os.environ.get("SystemDrive", "C:") + "/" if os.name == "nt" else "/"
    assert root in places._roots()
    name, fs = places._volume_info(root)
    assert name and fs


def test_navigation_does_not_block_and_results_arrive_later(env):
    make, state, slow, tmp = env
    b = make()
    sb = b.sidebar
    b.navigate(tmp / "a")
    assert _wait(lambda: _greyed(sb, slow / "gone"))
    _wait(lambda: False, 3 * DELAY)
    asked, worst = len(state["info"]), 0.0
    state["main"] = 0
    for d in ("b", "a", "b"):
        t = time.perf_counter()
        b.navigate(tmp / d)
        QApplication.processEvents()
        worst = max(worst, time.perf_counter() - t)
        _wait(lambda: False, 0.1)
    assert state["main"] == 0                      # GUI 스레드에서는 느린 드라이브를 한 번도 확인하지 않는다
    assert worst < DELAY, worst
    assert len(state["info"]) == asked             # 폴더 이동만으로는 드라이브를 다시 조회하지 않는다
    assert _names(sb, "loc") == ["drive1", "drive2"]

    state["roots"].pop()                           # 드라이브를 뺐다
    places.recheck()
    assert _wait(lambda: _names(sb, "loc") == ["drive1"])


def test_update_keeps_selection_and_expansion(env):
    make, state, slow, tmp = env
    b = make()
    sb = b.sidebar
    child = slow / "fav" / "child"
    b.navigate(child)
    assert _wait(lambda: sb.selected_paths() == [str(child)] and len(_names(sb, "loc")) == 2)
    state["roots"].append(str(slow / "drive3"))
    (slow / "drive3").mkdir()
    (slow / "gone").mkdir()
    places.recheck()
    assert _wait(lambda: len(_names(sb, "loc")) == 3 and not _greyed(sb, slow / "gone"))
    assert sb.tree.isExpanded(_item(sb, slow / "fav").index())
    assert sb.selected_paths() == [str(child)]


def test_stuck_drive_does_not_hold_back_others_or_pile_up(env):
    make, state, slow, tmp = env
    stuck = str(slow / "drive1")
    state["stuck"][stuck] = 0
    b = make()
    sb = b.sidebar
    assert _wait(lambda: _names(sb, "loc") == ["drive2"] and _greyed(sb, slow / "gone"))
    for _ in range(5):
        places.recheck()
        _wait(lambda: False, 0.05)
    assert state["stuck"][stuck] == 1              # 멈춘 확인 위에 새 확인을 쌓지 않는다
    assert all(t.daemon for t in threading.enumerate() if t.name == "oneview-places")   # 종료를 막지 않는다
    state["release"].set()
    assert _wait(lambda: _names(sb, "loc") == ["drive1", "drive2"])
