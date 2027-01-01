"""왼쪽 창 접기 단추의 화면 캡처(눈으로 확인용, CI). 사용: python scripts/leftshots.py <저장 폴더>"""
import ctypes
import os
import shutil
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
os.environ.update(MESA_GL_VERSION_OVERRIDE="4.1", MESA_GLSL_VERSION_OVERRIDE="410")
if sys.platform == "win32":      # GPU 없는 러너: llvmpipe 를 먼저 올려 그림이 보이게
    import PySide6
    shutil.copy(Path(PySide6.__file__).parent / "opengl32sw.dll", tmp / "opengl32.dll")
    ctypes.WinDLL(str(tmp / "opengl32.dll"))

from PySide6.QtCore import QPoint  # noqa: E402
from PySide6.QtGui import QColor, QContextMenuEvent, QImage, QPainter  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from oneview.__main__ import make_app  # noqa: E402
from oneview.ui.browser import DRAG_GAP, drag_pixmap  # noqa: E402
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
# ---- 음량 표시(오른쪽 위): 보통 창과 비교 4칸 ----
w.resize(1200, 700)
w.set_sidebar(True)
files = []
for i, color in enumerate(("#335577", "#557733", "#775533", "#553377")):
    img = QImage(640, 360, QImage.Format_RGB32)
    img.fill(QColor(color))
    files.append(tmp / f"q{i}.png")
    img.save(str(files[-1]))
for name, paths, layout in (("8_osd_single", files[:1], "single"), ("9_osd_quad", files, "quad")):
    w.show_viewer()
    w.canvas.set_layout(layout)
    w.open_paths(paths, 0)
    pump(2)
    w.overlay.show_osd("volume", "55%", 0.55, level=0.55, ms=60000)
    pump(0.5)
    shot(name, w)
    w.overlay.hide_osd()

# ---- 끌기 그림: 썸네일을 크게 하고 폴더 칸 위에 얹은 모습 ----
d = tmp / "drag"
(d / "folder").mkdir(parents=True)
for f in files:
    shutil.copy(f, d / f.name)
w.show_browser(d)
w.browser.delegate.thumb = 320
w.browser.view.doItemsLayout()
pump(3)
br = w.browser
names = [i.name for i in br.model.items]
for name, count in (("10_drag_one", 1), ("11_drag_three", 3)):
    item = br.model.items[names.index("q0.png")]
    picture = drag_pixmap(item, count, br.delegate.mgr, w.devicePixelRatioF())
    cell = br.view.visualRect(br.model.index(names.index("folder")))
    cursor = br.view.viewport().mapTo(w, cell.center())
    pm = w.grab()
    p = QPainter(pm)
    p.drawPixmap(cursor + QPoint(DRAG_GAP, DRAG_GAP), picture)
    p.setPen(QColor("white"))
    p.setBrush(QColor("black"))
    p.drawPolygon([cursor, cursor + QPoint(0, 16), cursor + QPoint(4, 12), cursor + QPoint(11, 11)])      # 커서
    p.end()
    print(name, "저장" if pm.save(str(out / f"{name}.png")) else "실패", flush=True)
sys.stdout.flush()
os._exit(0)      # 3D 읽기 프로세스·mpv 종료를 기다리지 않는다
