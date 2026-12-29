"""임시 진단: 앱 코드 없이 QOpenGLWidget 창 두 개. 인자: core41|default, pump|nopump, show|hidden"""
import faulthandler, sys, time
faulthandler.enable(all_threads=True)
from PySide6.QtCore import Qt
from PySide6.QtGui import QSurfaceFormat
from PySide6.QtOpenGLWidgets import QOpenGLWidget
from PySide6.QtWidgets import QApplication, QMainWindow
fmt_kind, pump, vis = sys.argv[1:4]
if fmt_kind == "core41":
    f = QSurfaceFormat(); f.setVersion(4, 1); f.setProfile(QSurfaceFormat.CoreProfile); QSurfaceFormat.setDefaultFormat(f)
app = QApplication([])
keep = []
for i in range(2):
    print("@make%d" % i, flush=True)
    w = QMainWindow()
    g = QOpenGLWidget()
    w.setCentralWidget(g)
    if vis == "hidden":
        w.setAttribute(Qt.WA_DontShowOnScreen, True)
    w.show(); keep.append(w)
    end = time.time() + (1.5 if pump == "pump" else 0)
    while time.time() < end:
        app.processEvents(); time.sleep(0.01)
    c = g.context()
    if c is not None:
        print("GL", c.format().majorVersion(), c.format().minorVersion(), "valid", g.isValid(), flush=True)
    else:
        print("GL context none", flush=True)
print("@END", flush=True)
