"""썸네일은 자기 파일의 화면이어야 한다: 이전 파일 이벤트 무시, 필터·정렬·탭·「시퀀스」 모드 뒤의 경로→썸네일 대응."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("CMV_TEST_HIDE", "1")
import threading
import time
from types import SimpleNamespace

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication

from oneview.ui import browser as B
from oneview.ui import thumbs


def _wait(app, cond, t=10.0):
    end = time.time() + t
    while time.time() < end:
        app.processEvents()
        if cond():
            return True
        time.sleep(0.005)
    return False


class _FakeMpv:
    """갈아 끼울 때의 실제 순서를 흉내: 이전 파일 end-file(이때 path 는 벌써 새 파일) → 조금 뒤 새 파일 start-file·restart"""

    def __init__(self):
        self.cb, self.playlist, self.path, self.frame, self.n = {}, [], None, None, 0

    def event_callback(self, name):
        return lambda fn: self.cb.__setitem__(name, fn)

    def loadfile(self, path, start="0"):
        prev, self.n = self.n, self.n + 1
        self.path, self.playlist = path, [{"id": self.n}]

        def run():
            if prev:
                self.cb["end-file"](SimpleNamespace(data=SimpleNamespace(playlist_entry_id=prev)))
            time.sleep(0.05)
            self.cb["start-file"](SimpleNamespace(data=SimpleNamespace(playlist_entry_id=self.n)))
            self.frame = path
            self.cb["playback-restart"](None)

        threading.Thread(target=run, daemon=True).start()


def test_loader_waits_for_the_new_file_not_the_previous_end_event():
    m = _FakeMpv()
    loader = thumbs._Loader(m)
    for name in ("b.mp4", "still.exr", "a.mp4"):
        assert loader.load(name, "0")
        assert m.frame == name


def test_thumbnail_follows_its_file_after_filter_sort_tab_and_mode(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setenv("ONEVIEW_THUMB_DIR", str(tmp_path / "cache"))
    root = tmp_path / "media"
    (root / "sub").mkdir(parents=True)

    def save(name, color):
        img = QImage(64, 48, QImage.Format_RGB32)
        img.fill(QColor(color))
        assert img.save(str(root / name))

    colors = {"a.png": "#ff0000", "m.png": "#00ff00", "z.png": "#0000ff", "shot_0001.png": "#ffff00", "shot_0002.png": "#00ffff", "shot_0003.png": "#ff00ff"}
    for n, c in colors.items():
        save(n, c)
    b = B.Browser()
    b.resize(1000, 600)
    b.show()

    def check():
        assert _wait(app, lambda: not b._loading and not b._rt.isActive())
        files = [i for i in b.model.items if i.kind != "folder"]
        assert files
        b._want_visible()
        assert _wait(app, lambda: all(b.mgr.pixmap(i.req.key) for i in files))
        for i in files:
            assert i.req.key[0] == str(i.path)
            got = b.mgr.pixmap(i.req.key).toImage().pixelColor(5, 5)
            want = QColor(colors[i.path.name])
            assert sum(abs(x - y) for x, y in zip(got.getRgb()[:3], want.getRgb()[:3])) < 40, i.name

    try:
        b.navigate(root)
        check()
        b.set_sort("name", True)
        check()
        b.search.setText("z")
        check()
        b.search.setText("")
        b.set_seq_only(True)
        check()
        b.new_tab(root / "sub")
        b.prev_tab()
        check()
        b.set_seq_only(False)
        check()
    finally:
        b.shutdown()
