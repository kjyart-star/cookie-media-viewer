"""왼쪽 창 접기 단추의 화면 캡처(눈으로 확인용, CI). 사용: python scripts/leftshots.py <저장 폴더>"""
import os
import sys
import tempfile
import time
from pathlib import Path

out = Path(sys.argv[1]).resolve()
out.mkdir(parents=True, exist_ok=True)
tmp = Path(tempfile.mkdtemp())
for k in ("ONEVIEW_SETTINGS_DIR", "ONEVIEW_THUMB_DIR", "ONEVIEW_CACHE_DIR"):
    os.environ[k] = str(tmp / k)
os.environ["CMV_TEST_HIDE"] = "1"
os.environ["ONEVIEW_NOAUDIO"] = "1"
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from PySide6.QtCore import QPoint  # noqa: E402
from PySide6.QtGui import QColor, QContextMenuEvent, QImage, QPainter  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from oneview.__main__ import make_app  # noqa: E402
from oneview.ui.main_window import MainWindow  # noqa: E402


def pump(sec=0.5):
    end = time.time() + sec
    while time.time() < end:
        app.processEvents()
        time.sleep(0.005)


def shot(name, widget):
    ok = widget.grab().save(str(out / f"{name}.png"))
    print(name, "저장" if ok else "실패", flush=True)


def menu_shot(name, button):
    """창 그림 위에 오른쪽 클릭 메뉴를 뜨는 자리대로 얹는다"""
    at = button.rect().center()
    QApplication.sendEvent(button, QContextMenuEvent(QContextMenuEvent.Mouse, at, button.mapToGlobal(at)))
    pump()
    m = w._left_popup
    pm = w.grab()
    p = QPainter(pm)
    p.drawPixmap(w.mapFromGlobal(m.mapToGlobal(QPoint(0, 0))), m.grab())
    p.end()
    print(name, "저장" if pm.save(str(out / f"{name}.png")) else "실패", flush=True)
    m.close()
    pump(0.2)


app = make_app()
image = QImage(640, 360, QImage.Format_RGB32)
image.fill(QColor("#335577"))
image.save(str(tmp / "a.png"))
(tmp / "t.stl").write_text("solid t\nfacet normal 0 0 1\nouter loop\nvertex 0 0 0\nvertex 1 0 0\nvertex 0 1 0\nendloop\nendfacet\nendsolid t\n")

w = MainWindow()
w.resize(1200, 700)
w.show()
w.open_paths([tmp / "a.png"])
w.set_sidebar(True)
w.set_panel(True)
pump(1.5)
shot("1_viewer_open", w)
shot("1_viewer_open_bar", w.controls)
w.toggle_left_panes()
pump()
shot("2_viewer_collapsed", w)
shot("2_viewer_collapsed_bar", w.controls)
w.toggle_left_panes()
pump()
menu_shot("3_viewer_menu", w.controls.b_panel)

w._show_model(tmp / "t.stl")
pump(4)
shot("4_3d_open", w)
shot("4_3d_bar", w.model_view.bar)
menu_shot("5_3d_menu", w.model_view.tools["left"])
w.toggle_left_panes()
pump()
shot("6_3d_collapsed", w)
w.resize(w.minimumWidth(), w.minimumHeight())
w.toggle_left_panes()
pump(1)
shot("7_3d_minimum", w)
sys.stdout.flush()
os._exit(0)      # 3D 읽기 프로세스·mpv 종료를 기다리지 않는다
