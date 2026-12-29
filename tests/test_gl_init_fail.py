"""GL 4.1 이 안 되는 컴퓨터(구형 드라이버·원격 데스크톱·GPU 없는 CI)에서도 새 창이 죽지 않는다.

initializeGL 밖으로 예외가 나가면 PySide 6.12 가 같은 클래스 paintGL 의 참조 수를 깨뜨린다. 죽을 수 있어 별도 프로세스에서 돌린다."""
import os
import subprocess
import sys
from pathlib import Path

SRC = Path(__file__).resolve().parent.parent / "src"
CHILD = """
import faulthandler, sys, time
faulthandler.enable()
faulthandler.dump_traceback_later(30, exit=True)
from oneview.__main__ import make_app
app = make_app()
from oneview.canvas import Canvas
from oneview.ui.main_window import MainWindow

tried = []
def fail(self, *a):
    tried.append(1)
    raise RuntimeError("forced")
Canvas._link = fail
before = sys.getrefcount(Canvas.__dict__["paintGL"])
win = MainWindow()
win.show()
end = time.time() + 0.5
while time.time() < end:
    app.processEvents()
    time.sleep(0.01)
win.canvas.grabFramebuffer()
assert tried, "initializeGL 이 불리지 않음"
after = sys.getrefcount(Canvas.__dict__["paintGL"])
assert after == before, f"paintGL 참조 수 {before} -> {after}"
win.new_window()
print("END", flush=True)
"""


def test_new_window_after_gl_init_failure(tmp_path):
    env = dict(os.environ, CMV_TEST_HIDE="1", ONEVIEW_NOAUDIO="1", PYTHONPATH=str(SRC),
               ONEVIEW_SETTINGS_DIR=str(tmp_path / "cfg"), ONEVIEW_THUMB_DIR=str(tmp_path / "thumbs"),
               ONEVIEW_CACHE_DIR=str(tmp_path / "cache"))
    env.pop("QT_QPA_PLATFORM", None)
    r = subprocess.run([sys.executable, "-c", CHILD], env=env, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=60)
    assert r.returncode == 0 and "END" in r.stdout, f"{r.returncode}\n{r.stderr[-3000:]}"
