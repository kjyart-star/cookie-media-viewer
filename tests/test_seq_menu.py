"""우클릭 메뉴의 시퀀스 항목은 상관있는 것을 골랐을 때만 나온다(격자·왼쪽 파일 목록 같은 규칙)."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("CMV_TEST_HIDE", "1")
import time

import pytest
from PySide6.QtCore import QItemSelectionModel as SM
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication, QMenu

from oneview.ui import browser as B, macfs
from oneview.ui.i18n import tr
from oneview.ui.main_window import MainWindow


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
    class Menu(QMenu):
        def exec(self, *_a):         # 띄우지 않고 _menu_obj 의 항목만 본다
            return None

    monkeypatch.setattr(B, "QMenu", Menu)
    media = tmp_path / "media"
    (media / "folder").mkdir(parents=True)
    img = QImage(32, 18, QImage.Format_RGB32)
    img.fill(QColor("#ff0000"))
    for n in ("shot.0001.png", "shot.0002.png", "shot.0003.png", "photo.png", "pair1.png", "pair2.png"):
        assert img.save(str(media / n))
    for n in ("clip0001.mp4", "clip0002.mp4", "clip0003.mp4", "a.wav", "m.stl"):
        (media / n).write_bytes(b"x")
    w = MainWindow()
    w.resize(1200, 700)
    w.show()
    w.show_browser(media)
    w.set_panel(True)
    yield w, media
    w.close()
    QApplication.processEvents()


def _menu(br, *names):
    have = [i.name for i in br.model.items]
    sm = br.view.selectionModel()
    sm.clearSelection()
    for name in names:
        ix = br.model.index(have.index(name))
        sm.select(ix, SM.Select)
        sm.setCurrentIndex(ix, SM.NoUpdate)
    br._menu(br.view.visualRect(br.model.index(have.index(names[0]))).center())
    return [a.text() for a in br._menu_obj.actions()]


SEQ_KEYS = ("br.menu.seq_on", "br.menu.seq_off", "br.menu.seqf_on", "br.menu.seqf_off")


def _seq_items(texts):
    return [k for k in SEQ_KEYS if tr(k) in texts]


@pytest.mark.parametrize("which", ["grid", "panel"])
def test_sequence_items_only_where_they_apply(env, which):
    w, media = env
    br = w.browser if which == "grid" else w.panel.br
    assert _wait(lambda: br.folder == media and not br._loading and len(br.model.items) >= 12)
    for name in ("clip0001.mp4", "a.wav", "m.stl", "photo.png", "pair1.png"):
        got = _menu(br, name)
        assert _seq_items(got) == [] and tr("menu.open_single") not in got, name
    assert _seq_items(_menu(br, "shot.0002.png")) == ["br.menu.seqf_on"]
    assert _seq_items(_menu(br, "folder")) == ["br.menu.seq_on"]
    assert _seq_items(_menu(br, "folder", "shot.0001.png")) == ["br.menu.seq_on"]     # 섞어 고르면 폴더에
    assert _seq_items(_menu(br, "clip0001.mp4", "shot.0001.png")) == ["br.menu.seqf_on"]
    assert _seq_items(_menu(br, "clip0001.mp4", "photo.png")) == []

    br.set_seq_group(True)
    assert _wait(lambda: not br._loading and any(i.kind == "seq" for i in br.model.items))
    seq = next(i.name for i in br.model.items if i.kind == "seq")
    got = _menu(br, seq)
    assert _seq_items(got) == ["br.menu.seqf_off"] and tr("menu.open_single") in got
    got = _menu(br, seq, "photo.png")
    assert _seq_items(got) == ["br.menu.seqf_off"] and tr("menu.open_single") not in got
    assert _seq_items(_menu(br, "clip0001.mp4")) == []
