"""임시 진단(diag/close-crash 전용): 두 번째 창 닫기 충돌이 어느 단계에서 나는지 표식을 남긴다.

사용: diag_probe.py <noread|bare|sidebar|browser|texture|thumbs> <임시 폴더> <stuck|release>
noread = 두 번째 창을 열고 닫기만 한다. bare = 첫 창만 열고 닫고 끝낸다."""
import atexit
import faulthandler
import os
import sys
import threading
import time
from pathlib import Path

faulthandler.enable(all_threads=True)
faulthandler.dump_traceback_later(float(os.environ.get("DIAG_LIMIT", "20")), exit=True)


def mark(s):
    print("@" + s, flush=True)


atexit.register(mark, "ATEXIT")
case, tmp, mode = sys.argv[1], Path(sys.argv[2]), sys.argv[3]

from PySide6.QtCore import QCoreApplication, QEvent  # noqa: E402
from PySide6.QtGui import QImage  # noqa: E402

from oneview.__main__ import make_app  # noqa: E402

app = make_app()
from oneview.ui import thumbs  # noqa: E402
from oneview.ui.main_window import MainWindow  # noqa: E402

slow, plain = tmp / "slow", tmp / "plain"
(slow / "child").mkdir(parents=True)
plain.mkdir()
entered, release = threading.Event(), threading.Event()


def stick(*_a):
    entered.set()
    release.wait()
    return None, None


def pump(sec, until=lambda: False):
    end = time.time() + sec
    while time.time() < end and not until():
        app.processEvents()
        time.sleep(0.01)


import importlib

for m in filter(None, os.environ.get("DIAG_IMPORT", "").split(",")):
    importlib.import_module(m)
def dump(tag):
    if not os.environ.get("DIAG_DUMP"):
        return
    from oneview.canvas import Canvas

    for cls in Canvas.__mro__:
        d = cls.__dict__
        print(f"DICT {tag} {cls.__name__} id={id(d):x}", flush=True)
        for k in list(d):
            print(f"KEY {tag} {cls.__name__}.{k}", flush=True)
            v = d[k]
            print(f"VAL {id(v):016x} {type(v).__name__} rc={sys.getrefcount(v)}", flush=True)
            if type(v).__name__ == "Signal":
                print(f"DICT {tag} {cls.__name__}.{k} {id(v):016x} rc={sys.getrefcount(v)}", flush=True)


dump("before")
win = MainWindow()
dump("after1")
win.show()
if os.environ.get("DIAG_PUMP"):
    pump(float(os.environ["DIAG_PUMP"]))
if os.environ.get("DIAG_SLEEP"):
    time.sleep(float(os.environ["DIAG_SLEEP"]))
for m in filter(None, os.environ.get("DIAG_IMPORT_LATE", "").split(",")):
    importlib.import_module(m)
if os.environ.get("DIAG_MV"):     # 3D 파일을 한 번 연 것과 같은 상태
    win._ensure_model_view()
    pump(0.5)
dump("before2")
if case == "exec":          # 실제 앱 순서: app.exec() 안에서 가장 이른 타이머로 「새 창」
    from PySide6.QtCore import QTimer

    def go():
        mark("WIN")
        w2 = win.new_window()
        mark("SECOND")
        QTimer.singleShot(300, lambda: (w2.close(), mark("CLOSED"), QTimer.singleShot(300, app.quit)))

    QTimer.singleShot(int(os.environ.get("DIAG_DELAY", "0")), go)
    app.exec()
    mark("END")
    sys.exit(0)
if case == "cycle":         # 켠 뒤 새 창 열고 닫기를 되풀이
    from oneview.ui import places

    for i in range(15):
        places.recheck()
        w2 = win.new_window()
        mark(f"OPEN{i}")
        pump(0.2)
        w2.close()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        pump(0.1)
        mark(f"CLOSED{i}")
    mark("END")
    sys.exit(0)
c = win.canvas.context()
print("GL", None if c is None else (c.format().majorVersion(), c.format().minorVersion()), "ready", win.canvas._ready, flush=True)
mark("WIN")
shared = case in ("thumbs", "bare")
w = win if shared else win.new_window()
mark("SECOND")
w.show_browser(plain)
pump(5, lambda: not w.browser._loading)
mark("LOADED")

if case in ("sidebar", "browser"):
    real = os.scandir

    def scandir(p="."):
        if str(p) == str(slow) and Path(sys._getframe(1).f_code.co_filename).stem == case:
            stick()
        return real(p)

    os.scandir = scandir
    if case == "sidebar":
        sb = w.browser.sidebar
        it = sb._mk("sub", "slow", str(slow), "folder", True, "fav", True)
        sb.heads["fav"].appendRow(it)
        sb._load(it)
    else:
        w.browser.navigate(slow)
elif case == "texture":
    from oneview.model3d import textures
    from oneview.ui.model_view import ModelView, _TexJob

    textures.decode = stick
    w.model_view = mv = ModelView(w)
    mark("MODELVIEW")
    mv._pool.start(_TexJob(mv._tex.emit, mv._gen, 0, {}, {}, 64))
elif case == "thumbs":
    thumbs.ThumbManager._do_image = stick
    img = QImage(8, 8, QImage.Format_RGB32)
    img.fill(0)
    img.save(str(plain / "x.png"))
    w.browser.reload()

if case not in ("noread", "bare"):
    pump(5, entered.is_set)
    assert entered.is_set(), "읽기가 시작되지 않음"
mark("CLOSE")
w.close()
mark("CLOSED")
QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
mark("DELETED")
pump(0.3)
mark("PUMPED")
if mode == "release":
    release.set()
    pump(0.5)
    mark("RELEASED")
if not shared:
    win.close()
    mark("WINCLOSED")
pump(0.2)
mark("END")
sys.exit(0)
