"""윈도우 전체 화면 나가기 점검(실제 창·실제 플랫폼 플러그인, CI 러너에서): 보통/최대화 × 나가는 길마다
들어가기 전 모습으로 돌아오는가, 중간에 작은 창이 보이지 않는가, 최대화를 풀면 원래 크기·자리인가.
하나라도 다르면 1 로 끝난다.

    uv run python scripts/winfscheck.py
"""
import ctypes
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

if sys.platform != "win32" or not os.environ.get("GITHUB_ACTIONS"):
    sys.exit("윈도우 CI 러너에서만 돌린다(화면에 창을 띄운다)")

sys.stdout.reconfigure(encoding="utf-8")
tmp = Path(tempfile.mkdtemp(prefix="winfs-"))
os.environ.update(CMV_TEST_HIDE="0", ONEVIEW_NOAUDIO="1",
                  **{f"ONEVIEW_{k}_DIR": str(tmp / k) for k in ("SETTINGS", "THUMB", "CACHE")})
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
os.environ.update(MESA_GL_VERSION_OVERRIDE="4.1", MESA_GLSL_VERSION_OVERRIDE="410")
import PySide6  # noqa: E402

shutil.copy(Path(PySide6.__file__).parent / "opengl32sw.dll", tmp / "opengl32.dll")     # GPU 없는 러너: llvmpipe
ctypes.WinDLL(str(tmp / "opengl32.dll"))

from PySide6.QtCore import QEvent, QObject, Qt  # noqa: E402
from PySide6.QtGui import QColor, QImage  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402

from oneview.__main__ import make_app  # noqa: E402

app = make_app(sys.argv[:1])
from oneview.ui import windows  # noqa: E402
from oneview.ui.main_window import MainWindow  # noqa: E402

image = QImage(640, 360, QImage.Format_RGB32)
image.fill(QColor("#335577"))
image.save(str(tmp / "a.png"))
failed = []


def pump(sec=0.6):
    end = time.time() + sec
    while time.time() < end:
        app.processEvents()
        time.sleep(0.005)


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + ("" if ok else f"  {detail}"), flush=True)
    if not ok:
        failed.append(name)


class Sizes(QObject):
    """창이 거쳐 간 크기"""

    def __init__(self, w):
        super().__init__(w)
        self.seen = []
        w.installEventFilter(self)

    def eventFilter(self, o, e):
        if e.type() == QEvent.Resize:
            self.seen.append((e.size().width(), e.size().height()))
        return False


def make():
    w = MainWindow()
    w.show()
    w.setGeometry(120, 90, 900, 600)
    w.open_paths([tmp / "a.png"])
    pump(1.2)
    w.activateWindow()
    w.canvas.setFocus()
    return w


def key(w, k):
    QTest.keyClick(w.canvas if w.mode == "viewer" else w, k)


def leave_double(w):
    w._opened_at = 0.0
    w._canvas_double()


EXITS = {
    "enter": (lambda w: key(w, Qt.Key_Return), lambda w: key(w, Qt.Key_Return)),
    "f11": (lambda w: key(w, Qt.Key_F11), lambda w: key(w, Qt.Key_F11)),
    "esc": (lambda w: key(w, Qt.Key_Return), lambda w: key(w, Qt.Key_Escape)),
    "button": (lambda w: w.controls.b_full.click(), lambda w: w.controls.b_full.click()),
    "double_click": (lambda w: key(w, Qt.Key_Return), leave_double),
    "back": (lambda w: key(w, Qt.Key_Return), lambda w: w.nav(True)),
    "system_end": (lambda w: key(w, Qt.Key_Return), lambda w: w.setWindowState(w.windowState() & ~Qt.WindowFullScreen)),
    "system_start": (lambda w: w.setWindowState(w.windowState() | Qt.WindowFullScreen), lambda w: key(w, Qt.Key_Return)),
}

for maxed in (False, True):
    for name, (enter, leave) in EXITS.items():
        label = f"{'최대화' if maxed else '보통'} / {name}"
        w = make()
        normal = w.geometry().getRect()
        if maxed:
            w.showMaximized()
            pump()
        before = w.geometry().getRect()
        enter(w)
        pump(1.0)
        if not w.isFullScreen():
            check(label, False, "전체 화면에 들어가지 못했다")
            w.close()
            continue
        sizes = Sizes(w)
        leave(w)
        pump(1.0)
        now = w.geometry().getRect()
        small = [s for s in sizes.seen if s[0] < before[2] - 20 or s[1] < before[3] - 60]
        check(label, not w.isFullScreen() and w.isMaximized() == maxed and now == before and not small,
              f"full={w.isFullScreen()} max={w.isMaximized()} {before} -> {now} 거친 작은 크기={small}")
        if maxed:
            w.showNormal()
            pump()
            check(label + " → 최대화 풀기", w.geometry().getRect() == normal, f"{normal} -> {w.geometry().getRect()}")
        w.close()
        pump(0.3)

for maxed in (False, True):
    label = "최대화" if maxed else "보통"
    # 전체 화면 중 새 창 → 원래 창은 그대로, 새 창은 보통 창 크기
    w = make()
    normal = w.geometry().getRect()
    if maxed:
        w.showMaximized()
        pump()
    before = w.geometry().getRect()
    key(w, Qt.Key_Return)
    pump(1.0)
    n = windows.open_new(w)
    pump(1.0)
    check(f"{label} / 전체 화면 중 새 창의 크기", (n.width(), n.height()) == normal[2:] and not n.isMaximized(),
          f"{normal} -> {n.geometry().getRect()} max={n.isMaximized()}")
    n.close()
    pump(0.3)
    w.activateWindow()
    w.toggle_fullscreen()
    pump(1.0)
    check(f"{label} / 새 창을 닫고 나가기", w.isMaximized() == maxed and w.geometry().getRect() == before,
          f"max={w.isMaximized()} {before} -> {w.geometry().getRect()}")
    w.close()
    pump(0.3)

    # 전체 화면 중 종료 → 다시 켜기
    w = make()
    if maxed:
        w.showMaximized()
        pump()
    before = w.geometry().getRect()
    key(w, Qt.Key_Return)
    pump(1.0)
    w.close()
    pump(0.5)
    w = MainWindow()
    w.show()
    pump(1.0)
    check(f"{label} / 전체 화면에서 종료 후 재시작",
          not w.isFullScreen() and w.isMaximized() == maxed and (w.width(), w.height()) == before[2:],
          f"full={w.isFullScreen()} max={w.isMaximized()} {before} -> {w.geometry().getRect()}")
    w.close()
    pump(0.3)

    # 간략히 보기에서 전체 화면을 오간 뒤 간략히 보기 끝내기
    w = make()
    if maxed:
        w.showMaximized()
        pump()
    before = w.geometry().getRect()
    w.compact.enter()
    pump(1.0)
    small = w.geometry().getRect()
    key(w, Qt.Key_Return)
    pump(1.0)
    key(w, Qt.Key_Return)
    pump(1.0)
    check(f"{label} / 간략히 보기 ↔ 전체 화면", w.compact.on and not w.isMaximized() and w.geometry().getRect() == small,
          f"compact={w.compact.on} {small} -> {w.geometry().getRect()}")
    w.compact.leave()
    pump(1.0)
    check(f"{label} / 간략히 보기 끝내기", w.isMaximized() == maxed and w.geometry().getRect() == before,
          f"max={w.isMaximized()} {before} -> {w.geometry().getRect()}")
    w.close()
    pump(0.3)

print(f"실패 {len(failed)}: {failed}", flush=True)
os._exit(1 if failed else 0)
