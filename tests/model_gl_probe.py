"""test_model_gl.py 가 따로 띄우는 점검: 실제 OpenGL 로 그려 픽셀을 본다(숨김 창). 결과를 JSON 한 줄로 찍는다.
다른 시험은 GL 없는 오프스크린 플랫폼에서 돌아 같은 프로세스에서는 할 수 없다."""
import json
import os
import sys
import threading
import time
from pathlib import Path

os.environ["CMV_TEST_HIDE"] = "1"
os.environ.pop("QT_QPA_PLATFORM", None)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
import numpy as np  # noqa: E402
from PySide6.QtCore import QEventLoop, QPointF, QTimer  # noqa: E402
from PySide6.QtGui import QImage  # noqa: E402

from oneview.__main__ import make_app  # noqa: E402

app = make_app(["probe"])
from oneview.canvas import Canvas  # noqa: E402
from oneview.model3d import textures  # noqa: E402
from oneview.model3d.offscreen import Offscreen  # noqa: E402
from oneview.model3d.scene import Builder  # noqa: E402
from oneview.ui.model_view import ModelView  # noqa: E402


def pixels(img: QImage) -> np.ndarray:
    q = img.convertToFormat(QImage.Format_RGBX8888)
    return np.frombuffer(q.constBits(), np.uint8).reshape(q.height(), q.width(), 4)[:, :, :3].astype(int)


def quad(blob: bytes | None = None):
    """앞(+Z)을 보는 2x2 판. 텍스처는 위 두 칸이 빨강·초록, 아래 두 칸이 파랑·흰색"""
    b = Builder("GLB", "m")
    tex = {"base": b.tex_ref(b.image("t", blob=blob, embedded=True), 0, None, (1, 1), True)} if blob else None
    m = b.material("", (1, 1, 1, 1), 0.0, 1.0, unlit=True, two_sided=False, tex=tex)
    b.add(np.float32([[-1, -1, 0], [1, -1, 0], [1, 1, 0], [-1, 1, 0]]), np.uint32([0, 1, 2, 0, 2, 3]), uv0=np.float32([[0, 1], [1, 1], [1, 0], [0, 0]]), mat=m)
    return b.finish()


def to_png(a) -> bytes:
    import io

    from PIL import Image
    f = io.BytesIO()
    Image.fromarray(np.uint8(a)).save(f, "PNG")
    return f.getvalue()


def png4(k: int = 1, j: int = 1) -> bytes:
    """네 칸(빨강·초록 / 파랑·흰색). 칸 하나가 k x j 픽셀"""
    return to_png(np.repeat(np.repeat([[(255, 0, 0), (0, 255, 0)], [(0, 0, 255), (255, 255, 255)]], j, 0), k, 1))


def spin(ms):
    lo = QEventLoop()
    QTimer.singleShot(ms, lo.quit)
    lo.exec()


out: dict = {}
osr = Offscreen()
if not osr.begin():
    print(json.dumps({"gl": False}))
    raise SystemExit(0)
out["gl"] = True
s = 200
a = pixels(osr.render(quad(png4()), s, 64, "front"))
at = lambda x, y: a[int(y * s), int(x * s)].tolist()                     # noqa: E731
out["corners"] = [at(0.3, 0.3), at(0.7, 0.3), at(0.3, 0.7), at(0.7, 0.7)]
# 여러 조각으로 나눠 올린 2의 거듭제곱이 아닌 텍스처, 그리고 멀리서 볼 때 쓰는 축소판(1픽셀 바둑판은 고른 회색이 돼야 한다)
whole, textures.STRIP = textures.STRIP, 4000
a = pixels(osr.render(quad(png4(150, 101)), s, 4096, "front"))
out["corners_strips"] = [at(0.3, 0.3), at(0.7, 0.3), at(0.3, 0.7), at(0.7, 0.7)]
textures.STRIP = whole
y, x = np.mgrid[0:1024, 0:1024]
b = pixels(osr.render(quad(to_png(np.repeat(((x + y) % 2 * 255)[:, :, None], 3, 2))), s, 4096, "front"))[60:140, 60:140]
out["far_checker"] = [int(b.min()), int(b.max())]
a = pixels(osr.render(quad(png4()), s, 64, "front"))
out["back_culled"] = bool(np.abs(pixels(osr.render(quad(png4()), s, 64, "back")) - a[1, 1]).max() < 3)     # 한쪽 면 재질은 뒤에서 안 보인다
osr.end()

# 다른 스레드에서 그리기(썸네일)
got = []
o2 = Offscreen()
th = threading.Thread(target=lambda: (got.append(pixels(o2.render(quad(png4()), 64, 64, "front"))[19, 19].tolist()), o2.end()))
th.start()
th.join(30)
out["thread"] = got

# 같은 창에 영상 캔버스(QOpenGLWidget)와 함께
from PySide6.QtWidgets import QSplitter  # noqa: E402

win = QSplitter()
c, v = Canvas(), ModelView()
win.addWidget(c)
win.addWidget(v)
win.resize(1500, 600)
win.setSizes([400, 1100])
win.show()
spin(200)
v.path = Path(__file__)
v._show(quad(png4()))
v.set_immersive(True)          # 얹은 것 없이: 물체가 화면 가운데에 놓인다
v.set_view("front")
spin(500)
out["canvas_ready"] = c._ready
g = v.gl
img = pixels(v.grab_image())
h, w = img.shape[:2]
out["size_ok"] = [w, h] == [round(g.width() * g.devicePixelRatioF()), round(g.height() * g.devicePixelRatioF())]
g.set_grid(False)
spin(50)
p = g.pick(QPointF(g.width() / 2, g.height() / 2))
out["pick_center"] = np.round(p, 3).tolist()
u = 2 * g.cam.dist * np.tan(g.cam.fov / 2) / g.height()
out["pick_side"] = np.round(g.pick(QPointF(g.width() / 2 + 0.5 / u, g.height() / 2 - 0.25 / u)), 2).tolist()
out["pick_empty"] = g.pick(QPointF(3, 3)) is None
modes = {}
for m in ("material", "clay", "wire"):
    v.set_mode(m)
    modes[m] = pixels(v.grab_image())[h // 2 - h // 8, w // 2 - w // 40].tolist()
out["modes"] = modes
v.set_mode("material")
bgs = {}
for b in ("dark", "mid", "light"):
    v.set_background(b)
    bgs[b] = pixels(v.grab_image())[5, w // 2].tolist()
out["bgs"] = bgs

# 가만히 있으면 그리지 않는다 / 자동 회전은 그린다
spin(200)
n = g.frames
spin(700)
out["idle_frames"] = g.frames - n
v.set_spin(True)
n, t = g.frames, time.perf_counter()
spin(500)
out["spin_frames"] = g.frames - n
v.set_spin(False)
v.close_model()
spin(50)
out["cleared"] = not g._r.vbo and not g._r.tex
v.shutdown()
print(json.dumps(out))
