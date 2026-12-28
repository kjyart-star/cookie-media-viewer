"""3D 보기 실측: 형식별 열림/실패, 첫 화면까지 시간, 텍스처까지 시간, 회전 프레임 시간. 창은 띄우지 않는다(숨김 모드).
사용: uv run python scripts/model3dcheck.py <파일·폴더·목록.txt ...> [--limit N] [--size 1280x800] [--no-blender]
파일 이름은 찍지 않는다(형식·크기·오류 종류만)."""
import os
import statistics
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
from oneview import testmode  # noqa: E402

testmode.force_hide()
for k in ("ONEVIEW_SETTINGS_DIR", "ONEVIEW_THUMB_DIR", "ONEVIEW_CACHE_DIR"):
    os.environ.setdefault(k, tempfile.mkdtemp(prefix="cmv-m3d-"))

from PySide6.QtCore import QEventLoop, QTimer  # noqa: E402

from oneview.__main__ import make_app  # noqa: E402

app = make_app(["model3dcheck"])
from oneview.model3d import MODEL_EXT  # noqa: E402
from oneview.model3d.renderer import GL  # noqa: E402
from oneview.ui.model_view import ModelCanvas, ModelView  # noqa: E402


def collect(args) -> list[Path]:
    out = []
    for a in args:
        p = Path(a)
        if p.is_dir():
            out += sorted(f for f in p.rglob("*") if f.is_file())
        elif p.suffix == ".txt":
            out += [Path(x) for x in p.read_text(encoding="utf-8").splitlines() if x]
        else:
            out.append(p)
    seen, uniq = set(), []
    for f in out:
        try:
            k = (f.name, f.stat().st_size)
        except OSError:
            continue
        if f.suffix.lower().lstrip(".") in MODEL_EXT and k not in seen:
            seen.add(k)
            uniq.append(f)
    return uniq


class Probe(ModelView):
    """첫 화면 = 형태가 들어간 첫 paintGL 이 GPU 에서 끝난 때"""

    def __init__(self):
        super().__init__()
        self.first = self.err = None
        self.failed.connect(lambda c: setattr(self, "err", c))
        paint = ModelCanvas.paintGL

        def timed(gl):
            paint(gl)
            if gl.model is not None and self.first is None:
                GL.glFinish()
                self.first = time.perf_counter()

        type(self.gl).paintGL = timed


def spin(ms: int):
    lo = QEventLoop()
    QTimer.singleShot(ms, lo.quit)
    lo.exec()


def one(v: Probe, f: Path, timeout: float) -> dict:
    v.first = v.err = None
    t = time.perf_counter()
    v.open(f)
    while v.first is None and v.err is None and time.perf_counter() - t < timeout:
        spin(1)
    if v.first is None:
        return {"err": v.err or "timeout"}
    r = {"first": v.first - t}
    while (v._pool.activeThreadCount() or v.gl._texq) and time.perf_counter() - t < timeout:
        spin(2)
    r["tex"] = time.perf_counter() - t
    while v._loader._busy and time.perf_counter() - t < timeout:      # 동작까지 다 온 뒤에 세고, 회전을 잰다
        spin(2)
    spin(30)
    v.gl.set_playing(False)
    g, n = v.gl, 20
    g.makeCurrent()
    GL.glFinish()
    t = time.perf_counter()
    for _ in range(n):
        g.cam.rotate(18, 0)
        g.paintGL()
        GL.glFinish()
    r["frame"] = (time.perf_counter() - t) / n
    g.doneCurrent()
    m = v.model.meta
    return r | {"tris": m["tris"], "notes": [c for c, _n in m["notes"]], "anims": len(m["anims"])}


def main() -> int:
    argv = sys.argv[1:]
    opt = {}
    for k in ("--limit", "--size"):
        if k in argv:
            i = argv.index(k)
            opt[k] = argv[i + 1]
            del argv[i:i + 2]
    files = collect([a for a in argv if not a.startswith("--")])
    w, h = (int(x) for x in opt.get("--size", "1280x800").split("x"))
    v = Probe()
    v.resize(w, h)
    v.show()
    v.warm()
    spin(600)
    by: dict[str, list[tuple[Path, dict]]] = {}
    for f in files:
        ext = f.suffix.lower().lstrip(".")
        if ext == "blend" and "--no-blender" in argv or len(by.get(ext, [])) >= int(opt.get("--limit", 10 ** 9)):
            continue
        by.setdefault(ext, []).append((f, one(v, f, 180 if ext == "blend" else 60)))
    print(f"화면 {v.gl.width()}x{v.gl.height()} (화면 픽셀 배율 {v.gl.devicePixelRatioF():g})")
    print("형식    열림/전체  첫 화면 중앙/최대(ms)  텍스처까지 중앙/최대(ms)  회전 1프레임 중앙/최대(ms)  가장 큰 파일  삼각형 최대")
    for ext, rs in sorted(by.items()):
        ok = [r for _f, r in rs if "err" not in r]
        size = max(f.stat().st_size for f, _r in rs) / 1e6
        if ok:
            c = [[1000 * r[k] for r in ok] for k in ("first", "tex", "frame")]
            nums = "  ".join(f"{statistics.median(x):9.1f} / {max(x):8.1f}" for x in c)
            print(f"{ext:6s} {len(ok):4d}/{len(rs):<4d}  {nums}   {size:7.1f}MB  {max(r['tris'] for r in ok):>10,}")
        else:
            print(f"{ext:6s} {len(ok):4d}/{len(rs):<4d}")
        why = [r["err"] for _f, r in rs if "err" in r]
        notes = [n for r in ok for n in r["notes"]]
        if why:
            print("        실패:", {k: why.count(k) for k in sorted(set(why))}, "크기", [f.stat().st_size for f, r in rs if "err" in r][:12])
        if notes or any(r["anims"] for r in ok):
            print("        알림:", {k: notes.count(k) for k in sorted(set(notes))}, f"동작 있는 파일 {sum(bool(r['anims']) for r in ok)}")
    v.shutdown()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
