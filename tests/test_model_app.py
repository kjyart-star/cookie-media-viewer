"""3D 를 본 앱에 이은 부분: 종류·거르기·비교 제외·뷰어 전환·키. GL 없이(오프스크린) 돈다(읽기 프로세스는 실제로 띄운다)."""
import os
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("CMV_TEST_HIDE", "1")
os.environ.setdefault("ONEVIEW_NOAUDIO", "1")
import pytest
from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

from oneview.media import classify
from oneview.model3d import MODEL_EXT
from oneview.ui import actions as AC
from oneview.ui import browser as B

STL = "solid t\nfacet normal 0 0 1\nouter loop\nvertex 0 0 0\nvertex 1 0 0\nvertex 0 1 0\nendloop\nendfacet\nendsolid t\n"


def wait(cond, t=15.0):
    end = time.time() + t
    while time.time() < end:
        QApplication.processEvents()
        if cond():
            return True
        time.sleep(0.005)
    return False


@pytest.fixture
def folder(tmp_path, monkeypatch):
    QApplication.instance() or QApplication([])
    for k in ("SETTINGS", "THUMB", "CACHE"):
        monkeypatch.setenv(f"ONEVIEW_{k}_DIR", str(tmp_path / k.lower()))
    d = tmp_path / "f"
    d.mkdir()
    img = QImage(32, 32, QImage.Format_RGB32)
    img.fill(Qt.red)
    img.save(str(d / "a.png"))
    (d / "b.stl").write_text(STL)
    img.save(str(d / "c.png"))
    return d


@pytest.fixture
def win(folder):
    from oneview.ui.main_window import MainWindow

    w = MainWindow()
    w.show()
    yield w
    w.close()


def test_thumbnail_object_fills_85_percent(tmp_path):
    from oneview.ui import thumbs

    img = QImage(512, 512, QImage.Format_RGBA8888_Premultiplied)
    img.fill(Qt.transparent)
    for x in range(100, 140):
        for y in range(50, 250):
            img.setPixelColor(x, y, Qt.red)
    out = thumbs._framed(img)
    rows = [y for y in range(out.height()) if out.pixelColor(out.width() // 2, y).alpha() > 128]
    assert (out.width(), out.height()) == (thumbs.SIZE, thumbs.SIZE) and len(rows) / thumbs.SIZE == pytest.approx(0.85, abs=0.02)
    assert rows[0] == pytest.approx(thumbs.SIZE - 1 - rows[-1], abs=2) and out.pixelColor(2, 2).alpha() == 0
    f = tmp_path / "x.glb"
    f.write_bytes(b"x")
    assert thumbs._paths(thumbs.req_for(f, "model"))[0] != thumbs._paths(thumbs.req_for(f, "image"))[0]      # 3D 만의 캐시 버전


def test_every_model_extension_is_the_model_kind():
    assert {classify(f"x.{e.upper()}") for e in MODEL_EXT} == {"model"}


def test_filter_and_compare_leave_3d_out(folder):
    b = B.Browser()
    notes, sent = [], []
    b.notice.connect(notes.append)
    b.compareRequested.connect(sent.append)
    b.boardRequested.connect(sent.append)
    b.navigate(folder)
    assert wait(lambda: not b._loading and len(b.model.items) == 3)
    b.select_all()
    assert b.b_compare.isEnabled()
    b.send_compare()
    b.send_board()
    assert [[e.kind for e in es] for es in sent] == [["image", "image"]] * 2 and len(notes) == 2
    b.set_kind_filter("model")
    assert [i.name for i in b.model.items] == ["b.stl"]
    b.select_all()
    assert not b.b_compare.isEnabled() and not b.b_board.isEnabled()
    b.shutdown()


def test_open_leave_and_go_back_to_thumbnails(win, folder):
    """영상·이미지 캔버스는 GL 이 있어야 해서 넘기기의 반대 방향은 scripts/uicheck.py 「3D」 구간에서 본다"""
    assert win.model_view is None        # 3D 화면은 처음 필요할 때 만든다
    win.open_paths([str(folder / "b.stl")])
    v = win.model_view
    assert win.mode == "viewer" and win.model_path == folder / "b.stl" and win.stack.currentWidget() is v
    assert "b.stl" in win.windowTitle() and win.controls.isHidden()
    assert wait(lambda: v.model is not None) and v.model.meta["tris"] == 1
    win.step_entry(1)
    assert win.model_path is None and win.stack.currentWidget() is win.canvas and not win.controls.isHidden() and v.path is None
    win.open_paths([str(folder / "b.stl")])
    win.show_browser()
    assert win.browser.folder == folder
    assert wait(lambda: not win.browser._loading and [i.name for i in win.browser.selected_items()] == ["b.stl"])


def test_3d_keys(win, folder):
    win.open_paths([str(folder / "b.stl")])
    assert win._in_3d() and wait(lambda: win.model_view.model is not None)
    g = win.model_view.gl

    def key(k):
        from PySide6.QtGui import QKeyEvent

        QApplication.sendEvent(g, QKeyEvent(QEvent.KeyPress, k, Qt.NoModifier))

    d = g.cam.dist
    key(Qt.Key_Equal)
    assert g.cam.dist < d
    key(Qt.Key_Minus)
    assert g.cam.dist == pytest.approx(d)
    for k, state in ((Qt.Key_S, lambda: g.spin), (Qt.Key_E, lambda: not g.grid), (Qt.Key_I, lambda: not win.model_view.info_on),
                     (Qt.Key_W, lambda: g.mode == "clay")):
        key(k)
        assert state(), k
    key(Qt.Key_Down)
    assert win.model_path is None


def test_3d_keys_do_not_clash():
    for os_name in ("win", "mac"):
        for preset in AC.PRESETS:
            used = {}
            for a in AC.BY_ID.values():
                for k in AC.table_keys(os_name, a.id, preset):
                    used.setdefault(k, []).append(a)
            for k, acts in used.items():
                if any(a.ctx == AC.MODEL for a in acts):
                    assert len(acts) == 1, (os_name, preset, k, [a.id for a in acts])


def test_broken_file_and_shutdown_leaves_no_process(win, folder):
    (folder / "bad.glb").write_bytes(b"glTF" + b"\0" * 20)
    codes = []
    win.open_paths([str(folder / "b.stl")])
    win.model_view.failed.connect(codes.append)
    win.open_paths([str(folder / "bad.glb")])
    assert wait(lambda: bool(codes)) and win.model_view.status.text()
    p = win.model_view._loader._p
    win.close()
    assert p is None or p.wait(5) is not None
    assert win.model_view._loader._p is None
