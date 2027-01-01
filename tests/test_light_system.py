"""시스템이 밝은 화면 모드여도 목록·표 바탕은 어둡다(글자가 밝아서 바탕이 하얘지면 안 보인다)."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("CMV_TEST_HIDE", "1")

from PySide6.QtCore import Qt
from PySide6.QtGui import QPalette
from PySide6.QtWidgets import QApplication

from oneview.ui import macfs
from oneview.ui.batchrename import RenameDialog
from oneview.ui.main_window import MainWindow


def _corner(view):
    vp = view.viewport()
    img = vp.grab().toImage()
    return img.pixelColor(img.width() // 2, img.height() - 3)


def test_lists_stay_dark_on_a_light_system(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    for k in ("ONEVIEW_SETTINGS_DIR", "ONEVIEW_THUMB_DIR", "ONEVIEW_CACHE_DIR"):
        monkeypatch.setenv(k, str(tmp_path / k))
    monkeypatch.setattr(macfs, "window_level", lambda w: None)
    monkeypatch.setattr(macfs, "set_window_level", lambda w, lv: True)
    before = app.palette()
    light = QPalette(before)
    for role in (QPalette.Base, QPalette.AlternateBase, QPalette.Window):
        light.setColor(role, Qt.white)
    app.setPalette(light)
    w = MainWindow()
    try:
        w.resize(1200, 700)
        w.show()
        w.show_viewer()
        w.set_panel(True)
        app.processEvents()
        f = tmp_path / "a.png"
        f.write_bytes(b"x")
        dlg = RenameDialog(w, [f], "")
        dlg.show()
        app.processEvents()
        for view in (w.panel.br.view, w.browser.view, dlg.table):
            assert _corner(view).lightness() < 60, (view.objectName(), type(view).__name__, _corner(view).name())
        dlg.close()
    finally:
        w.close()
        app.setPalette(before)
        app.processEvents()
