"""test_close_during_scan.py 가 별도 프로세스로 돌린다: 작업 스레드가 읽는 중에 창을 닫고 앱을 끝낸다.

사용: close_scan_probe.py <sidebar|browser|texture|thumbs|board> <임시 폴더> <stuck|release>
stuck = 읽기가 끝내 돌아오지 않는다(응답 없는 네트워크 폴더), release = 창이 없어진 뒤에 돌아온다.
sidebar·browser·texture 는 두 번째 창을 닫고, thumbs·board(모든 창이 함께 씀)는 마지막 창을 닫는다."""
import faulthandler
import os
import sys
import threading
import time
from pathlib import Path

faulthandler.enable(all_threads=True)
faulthandler.dump_traceback_later(20, exit=True)     # 멈추면 어디서 멈췄는지 남기고 죽는다
case, tmp, mode = sys.argv[1], Path(sys.argv[2]), sys.argv[3]

from PySide6.QtCore import QCoreApplication, QEvent  # noqa: E402
from PySide6.QtGui import QImage  # noqa: E402

from oneview.__main__ import make_app  # noqa: E402

app = make_app()
from oneview.model3d import textures  # noqa: E402
from oneview.ui import board, thumbs  # noqa: E402
from oneview.ui.main_window import MainWindow  # noqa: E402
from oneview.ui.model_view import ModelView, _TexJob  # noqa: E402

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


def mark(x):
    print("@" + x, flush=True)


win = MainWindow()
mark("WIN")
win.show()
# 앱처럼 첫 창의 이벤트를 먼저 처리한다(「새 창」은 app.exec() 안에서만 눌린다). 이게 없으면 GPU 없는 윈도우 CI 에서
# 두 번째 창의 QOpenGLWidget 생성자가 접근 위반(0xC0000005)으로 죽는다. 시간을 재우는 것으로는 안 되고 processEvents 여야 한다.
pump(0.3)
mark("SHOWN")
shared = case in ("thumbs", "board")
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
    textures.decode = stick
    w.model_view = mv = ModelView(w)
    mv._pool.start(_TexJob(mv._tex.emit, mv._gen, 0, {}, {}, 64))
elif case == "thumbs":
    thumbs.ThumbManager._do_image = stick
    img = QImage(8, 8, QImage.Format_RGB32)
    img.fill(0)
    img.save(str(plain / "x.png"))
    w.browser.reload()
else:
    board.BoardLoader.decode = stick
    board.loader().request(board.Src("k", plain / "x.png", "image"), 256)

mark("STARTED")
pump(5, entered.is_set)
assert entered.is_set(), "읽기가 시작되지 않음"
mark("CLOSE")
w.close()
QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
mark("DELETED")
pump(0.3)
if mode == "release":
    release.set()
    pump(0.5)
if not shared:
    win.close()
pump(0.2)
print("END", flush=True)
sys.exit(0)
