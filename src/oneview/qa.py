"""화면 점검(QA) 공용 모듈 — 개발 환경의 scripts/selfcheck.py·pathcheck.py 와 설치본의 `--qa` 가 같은 코드를 쓴다.

- QA.core(구역들): 실제 창을 띄워 레이아웃 캡처·동기 탐색·시퀀스·확대·색·큰 이미지·종횡비를 확인한다(옛 selfcheck 본문).
- path_checks(): 한글·일본어·공백·괄호·NFD 경로를 창·GL 없이 mpv 로 연다(옛 pathcheck 본문).
- QA.browser/board/korean_open/language/shortcut/prefs: 설치본 검수용 추가 확인.
- run_installed(): `쿠키미디어 뷰어 --qa <미디어 폴더> <출력 폴더>`. PNG 와 result.json 을 쓰고 종료 코드로 알린다.
GL 이 안 되는 환경(GPU 없는 CI 러너)에서는 GL 이 필요한 항목을 「건너뜀」으로 기록하고 나머지만 필수로 본다.
"""
from __future__ import annotations

import json
import os
import platform
import shutil
import subprocess  # noqa: F401  (core 구역에서 ffmpeg 호출)
import sys
import tempfile
import time
import traceback
import unicodedata
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from . import __version__, app_version
from .media import detect_sequence

CORE_ALL = ("layouts", "sync", "seq", "zoom", "color", "stills", "quad", "mixed", "aspect", "8k", "huge", "engine")
CORE_INSTALLED = ("layouts", "sync", "seq", "aspect", "8k")
# 설정 유지 시험용: 바꿔 둘 단축키(동작 id, 키)
PREF_KEY = ("layout_stack", "Ctrl+Alt+7")


# ---------------------------------------------------------------- 시험 미디어
def frame_image(w: int, h: int, n: int, label: str, hue: int) -> Image.Image:
    """가로 그라데이션 + 세로 줄무늬(좌우·뒤집힘 판별용), 왼쪽 위 모서리 표식, 프레임 번호"""
    x = (np.arange(w, dtype=np.int64) * 255 // w + hue) % 256
    y = np.arange(h, dtype=np.int64) * 255 // h
    arr = np.empty((h, w, 3), np.uint8)
    arr[..., 0] = x[None, :]
    arr[..., 1] = y[:, None]
    arr[..., 2] = (n * 8 + hue) % 256
    img = Image.fromarray(arr, "RGB")
    d = ImageDraw.Draw(img)
    d.rectangle([0, 0, w // 8, h // 8], fill=(255, 255, 255))
    d.text((w // 2, h // 2), f"{n:04d}", fill=(255, 255, 0), font=ImageFont.load_default(size=max(24, h // 3)), anchor="mm")
    d.text((w // 2, h // 8), label, fill=(0, 0, 0), font=ImageFont.load_default(size=max(14, h // 12)), anchor="mm")
    d.rectangle([w // 2 - 2, h - h // 4, w // 2 + 2, h], fill=(255, 0, 0))
    return img


def make_minimal_media(root: Path) -> Path:
    """ffmpeg 없이 Pillow 만으로 최소 시험 세트를 만든다: seq/(30장 320x240), a_seq/·b_seq/(72장 영상 대용), big_6000x4000.jpg"""
    root.mkdir(parents=True, exist_ok=True)
    for sub, (w, h), count, label, hue, stem in (("seq", (320, 240), 30, "SEQ", 40, "seq"),
                                                   ("a_seq", (1280, 720), 72, "A", 0, "a"),
                                                   ("b_seq", (640, 480), 72, "B", 90, "b")):
        d = root / sub
        d.mkdir(exist_ok=True)
        for i in range(1, count + 1):
            frame_image(w, h, i if sub == "seq" else i - 1, label, hue).save(d / f"{stem}_{i:04d}.png", compress_level=1)
    if not (root / "big_6000x4000.jpg").exists():
        frame_image(6000, 4000, 1, "BIG", 200).save(root / "big_6000x4000.jpg", quality=90)
    return root


def make_models(root: Path) -> tuple[Path, Path]:
    """시험용 3D: 움직이는 주황 정육면체 GLB 와 삼각뿔 STL 을 코드로 만든다."""
    import struct

    root.mkdir(parents=True, exist_ok=True)
    pos = np.array([[x, y, z] for x in (-1, 1) for y in (-1, 1) for z in (-1, 1)], np.float32)
    idx = np.array([0, 1, 3, 0, 3, 2, 4, 6, 7, 4, 7, 5, 0, 4, 5, 0, 5, 1, 2, 3, 7, 2, 7, 6, 0, 2, 6, 0, 6, 4, 1, 5, 7, 1, 7, 3], np.uint16)
    times = np.array([0.0, 1.0, 2.0], np.float32)
    turns = np.array([[0, 0, 0, 1], [0, 1, 0, 0], [0, 0, 0, -1]], np.float32)     # 세로축 한 바퀴
    blob, views = b"", []
    for a in (pos, idx, times, turns):
        views.append({"buffer": 0, "byteOffset": len(blob), "byteLength": a.nbytes})
        blob += a.tobytes() + b"\0" * (-a.nbytes % 4)
    gltf = {
        "asset": {"version": "2.0"}, "scene": 0, "scenes": [{"nodes": [0]}], "nodes": [{"mesh": 0, "name": "box"}],
        "meshes": [{"primitives": [{"attributes": {"POSITION": 0}, "indices": 1, "material": 0}]}],
        "materials": [{"pbrMetallicRoughness": {"baseColorFactor": [0.9, 0.45, 0.1, 1], "metallicFactor": 0.0}}],
        "animations": [{"name": "idle", "samplers": [{"input": 2, "output": 3}],
                        "channels": [{"sampler": 0, "target": {"node": 0, "path": "rotation"}}]}],
        "accessors": [{"bufferView": 0, "componentType": 5126, "count": 8, "type": "VEC3", "min": [-1, -1, -1], "max": [1, 1, 1]},
                      {"bufferView": 1, "componentType": 5123, "count": len(idx), "type": "SCALAR"},
                      {"bufferView": 2, "componentType": 5126, "count": 3, "type": "SCALAR", "min": [0], "max": [2]},
                      {"bufferView": 3, "componentType": 5126, "count": 3, "type": "VEC4"}],
        "bufferViews": views, "buffers": [{"byteLength": len(blob)}]}
    js = json.dumps(gltf).encode()
    js += b" " * (-len(js) % 4)
    glb = root / "box.glb"
    glb.write_bytes(struct.pack("<III", 0x46546C67, 2, 28 + len(js) + len(blob)) + struct.pack("<II", len(js), 0x4E4F534A) + js
                    + struct.pack("<II", len(blob), 0x004E4942) + blob)
    pts = ((0, 0, 0), (1, 0, 0), (0, 1, 0), (0, 0, 1))
    stl = root / "pyramid.stl"
    stl.write_text("solid p\n" + "".join(
        "facet normal 0 0 0\nouter loop\n" + "".join(f"vertex {pts[i][0]} {pts[i][1]} {pts[i][2]}\n" for i in f) + "endloop\nendfacet\n"
        for f in ((0, 2, 1), (0, 1, 3), (0, 3, 2), (1, 2, 3))) + "endsolid p\n", encoding="ascii")
    return glb, stl


# ---------------------------------------------------------------- 한글 경로 (창·GL 없음)
def path_checks(log=print) -> list[tuple[str, bool, str]]:
    """한글·일본어·공백·괄호 경로·NFD 자모 분리 이름·한글 시퀀스를 mpv(vo=null)로 연다. [(이름, 통과, 상세)]"""
    from .player import Player

    os.environ.setdefault("ONEVIEW_NOAUDIO", "1")
    root = Path(tempfile.mkdtemp(prefix="cmv-path-"))
    d = root / "한글 폴더" / "테스트 (1)"
    d.mkdir(parents=True)
    Image.new("RGB", (320, 180), (200, 40, 40)).save(d / "결전 컷 (1).png")
    Image.new("RGB", (640, 360), (40, 200, 40)).save(d / "日本語 テスト.jpg")
    Image.new("RGB", (100, 50), (40, 40, 200)).save(d / unicodedata.normalize("NFD", "자모분리.png"))
    for i in range(1, 6):
        Image.new("RGB", (200, 100), (i * 40, 20, 20)).save(d / f"결전_{i:04d}.png")
    results: list[tuple[str, bool, str]] = []

    def wait(cond, t=10.0):
        end = time.time() + t
        while time.time() < end:
            if cond():
                return True
            time.sleep(0.02)
        return False

    def one(name, src, size, frames=None):
        p = Player(headless=True)
        try:
            p.load(src, 24.0)
            ok = wait(lambda: p.size == size)
            if ok and frames:
                ok = wait(lambda: p.frame_count == frames)
            detail = f"size={p.size} frames={p.frame_count}"
        finally:
            p.free()        # m.terminate() 만 부르면 속성을 읽던 스레드가 끝난 mpv 를 건드려 죽는다
        results.append((name, ok, detail))
        log(("PASS" if ok else "FAIL"), name, detail)

    try:
        one("한글·공백·괄호 PNG", d / "결전 컷 (1).png", (320, 180))
        one("일본어 JPG", d / "日本語 テスト.jpg", (640, 360))
        one("자모 분리(NFD) 이름 PNG", d / unicodedata.normalize("NFD", "자모분리.png"), (100, 50))
        seq = detect_sequence(d / "결전_0003.png")
        ok = seq is not None and seq.count == 5
        results.append(("한글 시퀀스 인식", ok, str(seq and seq.count)))
        log("PASS" if ok else "FAIL", "한글 시퀀스 인식", seq and seq.count)
        if seq:
            one("한글 시퀀스(mf 목록 UTF-8)", seq, (200, 100), 5)
    finally:
        shutil.rmtree(root, ignore_errors=True)
    return results


# ---------------------------------------------------------------- 점검기
class QA:
    def __init__(self, app, win, media: Path, out: Path, log=print):
        self.app, self.win, self.out, self.log = app, win, Path(out), log
        self.out.mkdir(parents=True, exist_ok=True)
        self.cv, self.sync = win.canvas, win.sync
        self.media = Path(media) if media else None
        self.results: list[dict] = []
        self.media_mode = "files"
        self.VA = self.VB = self.SEQ0 = None
        self.gl_ok = True
        self._in_gl = False       # core() 안의 점검은 모두 GL 렌더링이 필요하다

    # ---- 기록 ----
    def check(self, name, ok, detail="", gl=False):
        """gl=True 인 항목은 GL 이 안 될 때 건너뛴다(호출하는 쪽이 이미 건너뛰므로 여기서는 표시만)."""
        self.results.append({"name": name, "ok": bool(ok), "detail": str(detail), "skipped": False, "gl": gl or self._in_gl})
        self.log(("PASS" if ok else "FAIL"), name, detail)

    def skip(self, name, why):
        self.results.append({"name": name, "ok": True, "detail": why, "skipped": True, "gl": True})
        self.log("SKIP", name, why)

    def trash_check(self):
        """설치본에서 휴지통이 되는가(CI 에서만, 임시 파일). 옮긴 것을 확인하고 되살린다."""
        from PySide6.QtCore import QFile

        p = Path(tempfile.mkdtemp(prefix="cmv-qa-trash-")) / "휴지통 시험.txt"
        p.write_text("x")
        f = QFile(str(p))
        moved = f.moveToTrash()
        there = Path(f.fileName())
        ok = moved and not p.exists() and there.exists()
        if ok:
            os.replace(there, p)
        self.check("휴지통으로 옮기고 되살림", ok and p.exists(), f"{moved} {f.errorString()}")

    # ---- 도구 ----
    def pump(self, ms):
        end = time.time() + ms / 1000
        while time.time() < end:
            self.app.processEvents()
            time.sleep(0.005)

    def wait(self, cond, timeout=10.0):
        end = time.time() + timeout
        while time.time() < end:
            self.app.processEvents()
            if cond():
                return True
            time.sleep(0.01)
        return False

    def grab(self, name):
        from PySide6.QtGui import QImage

        img = self.cv.grabFramebuffer().convertToFormat(QImage.Format_RGBA8888)
        img.save(str(self.out / f"{name}.png"))
        w, h = img.width(), img.height()
        a = np.frombuffer(img.constBits(), np.uint8).reshape(h, img.bytesPerLine())[:, : w * 4].reshape(h, w, 4)
        return a[..., :3].astype(np.float32)

    def shot(self, name):
        """창 전체 캡처(캔버스 말고 메뉴·패널·브라우저·보드까지)"""
        self.pump(300)
        self.win.grab().save(str(self.out / f"{name}.png"))

    @staticmethod
    def nonblack(arr, region=None):
        if region:
            y0, y1, x0, x1 = region
            arr = arr[int(y0 * arr.shape[0]): int(y1 * arr.shape[0]), int(x0 * arr.shape[1]): int(x1 * arr.shape[1])]
        return float(arr.std()), float(arr.mean())

    def ready(self, slots):
        cv = self.cv
        return self.wait(lambda: all(cv.player(i) and cv.player(i).size != (0, 0) and cv._slots[i].w for i in slots), 10)

    def frame_diff_zero(self, slots, target, timeout=6.0):
        cv = self.cv
        self.wait(lambda: all(cv.player(i).frame == target for i in slots), timeout)
        return [cv.player(i).frame for i in slots]

    def detect_gl(self) -> bool:
        cv = self.cv
        self.pump(600)
        self.gl_ok = bool(getattr(cv, "_ready", False))
        return self.gl_ok

    def gl_info(self) -> dict:
        cv = self.cv
        info = {"available": self.gl_ok}
        if not self.gl_ok:
            return info
        try:
            from OpenGL import GL

            cv.makeCurrent()
            dec = lambda v: v.decode() if isinstance(v, bytes) else str(v)  # noqa: E731
            info.update(vendor=dec(GL.glGetString(GL.GL_VENDOR)), renderer=dec(GL.glGetString(GL.GL_RENDERER)),
                        version=dec(GL.glGetString(GL.GL_VERSION)), max_texture=cv.gl_limit)
            cv.doneCurrent()
        except Exception as ex:  # noqa: BLE001
            info["error"] = str(ex)
        return info

    # ---- 시험 미디어 고르기 ----
    def prepare_media(self):
        """미디어 폴더에 a_1280x720.mp4·b_640x480.mp4·seq/·big_6000x4000.jpg 가 다 있으면 그대로 쓰고,
        아니면 Pillow 로 최소 세트(영상 대신 72장 시퀀스)를 out/_media 에 만든다."""
        m = self.media
        full = m is not None and all((m / n).exists() for n in ("a_1280x720.mp4", "b_640x480.mp4", "seq", "big_6000x4000.jpg"))
        if full:
            self.VA, self.VB = m / "a_1280x720.mp4", m / "b_640x480.mp4"
            self.MEDIA = m
            self.media_mode = "files"
        else:
            self.MEDIA = make_minimal_media(self.out / "_media")
            self.VA = detect_sequence(self.MEDIA / "a_seq" / "a_0001.png")
            self.VB = detect_sequence(self.MEDIA / "b_seq" / "b_0001.png")
            self.media_mode = "generated-sequences"
        self.SEQ0 = self.MEDIA / "seq" / "seq_0001.png"
        self.log("미디어:", self.media_mode, self.MEDIA)

    # ---- 본문(옛 selfcheck) ----
    def core(self, S):
        self._in_gl = True
        try:
            self._core(S)
        finally:
            self._in_gl = False

    def _core(self, S):
        check, pump, wait, grab, nonblack = self.check, self.pump, self.wait, self.grab, self.nonblack
        ready, frame_diff_zero = self.ready, self.frame_diff_zero
        cv, sync, OUT, MEDIA = self.cv, self.sync, self.out, self.MEDIA
        VA, VB, SEQ0 = self.VA, self.VB, self.SEQ0
        from PySide6.QtCore import QPointF

        rng = np.random.default_rng(7)

        def big_png(name, w_, h_):
            path = OUT / name
            gx = np.linspace(0, 255, w_, dtype=np.uint8)[None, :].repeat(h_, 0)
            gy = np.linspace(0, 255, h_, dtype=np.uint8)[:, None].repeat(w_, 1)
            noise = rng.integers(0, 256, (h_, w_), dtype=np.uint8)
            arr = np.stack([gx, gy, noise], -1)
            Image.fromarray(arr).save(path)
            return path, arr

        if "layouts" in S:
            # ---------- 1. 영상 2개 불러오기 + 레이아웃별 캡처 ----------
            cv.load(0, VA)
            cv.load(1, VB)
            check("영상 2개 불러오기", ready([0, 1]), f"sizes={[cv.player(i).size for i in (0, 1)]}")
            pump(500)
            cv.set_layout("side")
            pump(300)
            img = grab("layout_side")
            sl, sr = nonblack(img, (0, 1, 0, 0.48)), nonblack(img, (0, 1, 0.52, 1))
            check("좌우: 왼쪽 반 렌더", sl[0] > 20, f"std={sl[0]:.1f}")
            check("좌우: 오른쪽 반 렌더", sr[0] > 20, f"std={sr[0]:.1f}")
            for lay in ("stack", "wipe", "diff", "overlay", "single"):
                cv.set_layout(lay)
                pump(300)
                img = grab(f"layout_{lay}")
                s = nonblack(img)
                check(f"{lay} 레이아웃 비검정", s[0] > 5 or lay == "diff", f"std={s[0]:.1f} mean={s[1]:.1f}")
            cv.set_layout("stack")
            pump(300)
            img = grab("layout_stack")
            check("상하: 위 반", nonblack(img, (0, 0.48, 0, 1))[0] > 20)
            check("상하: 아래 반", nonblack(img, (0.52, 1, 0, 1))[0] > 20)

            # 와이프 분할선 이동
            cv.set_layout("wipe")
            cv.set_wipe(0.3, True)
            pump(300)
            grab("layout_wipe_30")
            # 차이: 같은 영상끼리는 검정, 다른 영상이면 밝음
            cv.load(1, VA)
            ready([1])
            pump(600)
            cv.set_layout("diff")
            cv.set_diff_gain(1.0)
            pump(300)
            same = grab("diff_same")
            check("차이(동일 영상) 거의 검정", same.mean() < 14, f"mean={same.mean():.2f}")
            cv.load(1, VB)
            ready([1])
            pump(600)
            diff = grab("diff_different")
            check("차이(다른 영상) 밝음", diff.mean() > same.mean() + 5, f"mean={diff.mean():.2f}")


        if "sync" in S:
            # ---------- 2. 영상 2개 동기 탐색 ----------
            cv.set_layout("side")
            sync.pause()
            ok_all = True
            for target in (30, 10, 55, 0, 71):
                sync.seek_frame(target)
                fs = frame_diff_zero([0, 1], target)
                ok_all &= (fs[0] - fs[1] == 0)
                check(f"동기 탐색 프레임 {target}", fs[0] == fs[1] == target, f"슬롯 프레임={fs}")
            sync.seek_frame(20)
            frame_diff_zero([0, 1], 20)
            for _ in range(5):
                sync.step(1)
            fs = frame_diff_zero([0, 1], 25)
            check("프레임 스텝 +5 후 일치", fs[0] == fs[1] == 25, f"{fs}")
            sync.step(-1)
            fs = frame_diff_zero([0, 1], 24)
            check("프레임 스텝 -1 후 일치", fs[0] == fs[1] == 24, f"{fs}")
            pump(300)
            grab("sync_frame24_side")
            # 오프셋 +3
            sync.set_offset(1, 3)
            fs = frame_diff_zero([0], 24)
            pump(800)
            f0, f1 = cv.player(0).frame, cv.player(1).frame
            check("슬롯 오프셋 +3", f1 - f0 == 3, f"{f0},{f1}")
            sync.set_offset(1, 0)
            pump(500)


        if "seq" in S:
            # ---------- 3. 시퀀스 ----------
            seq = detect_sequence(SEQ0)
            check("시퀀스 30프레임 인식", seq is not None and seq.length == 30, f"length={seq and seq.length}")
            cv.load(0, seq, 24.0)
            ready([0])
            pump(500)
            p0 = cv.player(0)
            check("시퀀스 mpv 프레임 수", wait(lambda: p0.frame_count == 30), f"frame_count={p0.frame_count} duration={p0.duration:.3f}")
            cv.set_layout("single")
            sync.pause()
            sync.seek_frame(12)
            frame_diff_zero([0], 12)
            check("시퀀스 프레임 탐색", p0.frame == 12, f"frame={p0.frame}")
            pump(300)
            img = grab("seq_frame12")
            check("시퀀스 비검정", nonblack(img)[0] > 20)
            # 픽셀 값 비교(원본 PNG 와)
            ref = np.asarray(Image.open(MEDIA / "seq" / "seq_0013.png").convert("RGB"))


            def pixel_check(label, pos, expect_xy=None):
                info = cv.pixel_at(pos)
                if not info:
                    check(label, False, "pixel_at None")
                    return
                x, y = info["x"], info["y"]
                got = np.array(info["rgba"][:3]) * 255
                exp = ref[y, x].astype(float)
                err = float(np.abs(got - exp).max())
                check(label, err <= 8, f"({x},{y}) got={got.round()} exp={exp} err={err:.1f}")


            cv.fit()
            pump(200)
            dpr = cv.devicePixelRatio()
            for fx, fy in ((0.5, 0.5), (0.3, 0.4), (0.7, 0.6)):
                pixel_check(f"픽셀 값(맞춤 {fx},{fy})", QPointF(cv.width() * fx, cv.height() * fy))

        if "zoom" in S:
            # ---------- 4. 400% 확대 ----------
            cv.set_zoom_percent(400)
            pump(300)
            check("확대 400%", abs(cv.zoom_percent - 400) < 1, f"{cv.zoom_percent:.1f}%")
            grab("zoom_400_center")
            cv.zoom_by(1.0)
            # 커서 기준 확대: 왼쪽 위 쪽 점 아래 픽셀이 확대 전후 같아야 함
            cv.fit()
            pump(200)
            anchor = QPointF(cv.width() * 0.4, cv.height() * 0.45)
            before = cv.pixel_at(anchor)
            cv.zoom_by(3.0, anchor)
            pump(200)
            after = cv.pixel_at(anchor)
            check("커서 기준 확대(고정점 유지)", abs(before["x"] - after["x"]) <= 3 and abs(before["y"] - after["y"]) <= 3,
                  f"{before['x']},{before['y']} -> {after['x']},{after['y']}")
            cv.zoom_by(1.3, anchor)
            pump(200)
            check("확대 시 최근접 필터", cv._slots[0].filter_nearest is True or cv.zoom_percent < 400, f"{cv.zoom_percent:.0f}%")
            cv.fit()
            cv.set_zoom_percent(1600)
            pan_before = cv.pixel_at(QPointF(cv.width() / 2, cv.height() / 2))
            cv.pan_by(-40, -30, QPointF(cv.width() / 2, cv.height() / 2))
            pan_after = cv.pixel_at(QPointF(cv.width() / 2, cv.height() / 2))
            check("이동(드래그)", pan_before and pan_after and (pan_before["x"], pan_before["y"]) != (pan_after["x"], pan_after["y"]),
                  f"{pan_before['x'],pan_before['y']} -> {pan_after['x'],pan_after['y']}")
            pump(300)
            grab("zoom_400_panned")
            pixel_check("픽셀 값(400%·이동)", QPointF(cv.width() / 2, cv.height() / 2))
            cv.set_zoom_percent(6400)
            check("최대 확대 6400%", abs(cv.zoom_percent - 6400) < 1, f"{cv.zoom_percent:.0f}%")
            cv.set_zoom_percent(100)
            check("100%", abs(cv.zoom_percent - 100) < 0.5, f"{cv.zoom_percent:.1f}%")
            pump(200)
            grab("zoom_100")


        if "color" in S:
            # ---------- 5. 회전·뒤집기·채널·노출 ----------
            cv.fit()
            cv.rotate(1)
            pump(300)
            img = grab("rot90")
            pixel_check("픽셀 값(회전 90)", QPointF(cv.width() * 0.5, cv.height() * 0.4))
            cv.flip_horizontal()
            pump(300)
            grab("rot90_flipH")
            pixel_check("픽셀 값(회전 90+좌우 뒤집기)", QPointF(cv.width() * 0.45, cv.height() * 0.55))
            cv.set_rotation(0)
            cv.flip_horizontal()
            cv.flip_vertical()
            pump(300)
            grab("flipV")
            pixel_check("픽셀 값(상하 뒤집기)", QPointF(cv.width() * 0.5, cv.height() * 0.35))
            cv.flip_vertical()
            cv.set_channel("r")
            pump(300)
            r_img = grab("channel_R")
            check("채널 R: G=B", np.allclose(r_img[..., 0], r_img[..., 1], atol=1) and np.allclose(r_img[..., 1], r_img[..., 2], atol=1))
            cv.reset_color()
            cv.set_exposure(1.5)
            pump(300)
            ex = grab("exposure_1_5")
            cv.reset_color()
            pump(300)
            base = grab("color_reset")
            check("노출 +1.5 밝아짐", ex.mean() > base.mean() + 5, f"{base.mean():.1f} -> {ex.mean():.1f}")


        if "stills" in S:
            # ---------- 6. 큰 JPG, EXR ----------
            cv.load(0, MEDIA / "big_6000x4000.jpg")
            ok = wait(lambda: cv.source_size(0) == (6000, 4000), 15)
            pump(800)
            cv.fit()
            pump(300)
            img = grab("big_jpg")
            check("큰 JPG 6000x4000", ok and nonblack(img)[0] > 20, f"size={cv.source_size(0)}")
            cv.load(0, MEDIA / "still.exr")
            ok = wait(lambda: cv.source_size(0) == (400, 300), 15)
            pump(800)
            cv.fit()
            img = grab("exr")
            check("EXR 1장", ok and nonblack(img)[0] > 20, f"size={cv.source_size(0)}")


        if "quad" in S:
            # ---------- 7. 4슬롯 동시 재생 ----------
            srcs = [VA, VB, VA, VB]
            for i, s in enumerate(srcs):
                cv.load(i, s)
            ready([0, 1, 2, 3])
            cv.set_layout("quad")
            sync.set_speed(1.0)
            sync.seek_frame(0)
            frame_diff_zero([0, 1, 2, 3], 0)
            pump(500)
            grab("quad_paused")
            n0 = cv.frames_painted
            t0 = [cv.player(i).time_pos for i in range(4)]
            sync.play()
            pump(1200)
            img = grab("quad_playing")
            sync.pause()
            pump(300)
            t1 = [cv.player(i).time_pos for i in range(4)]
            adv = [b - a for a, b in zip(t0, t1)]
            check("4슬롯 동시 재생(모두 진행)", all(a > 0.8 for a in adv), f"진행(초)={[round(a, 2) for a in adv]}")
            check("4슬롯 화면 갱신", cv.frames_painted - n0 > 20, f"paint={cv.frames_painted - n0}회/1.5초")
            check("4분면 모두 비검정", all(nonblack(img, r)[0] > 15 for r in
                                   ((0, .48, 0, .48), (0, .48, .52, 1), (.52, 1, 0, .48), (.52, 1, .52, 1))))
            # 재생 중 드리프트 후 맞춰 정지하면 프레임 번호 같아야 함
            sync.seek_frame(40)
            fs = frame_diff_zero([0, 1, 2, 3], 40)
            check("4슬롯 탐색 후 프레임 일치", len(set(fs)) == 1 and fs[0] == 40, f"{fs}")
            sync.play()
            pump(1000)
            fa = [cv.player(i).frame for i in range(4)]
            spread = max(fa) - min(fa)
            check("4슬롯 재생 중 프레임 편차 ≤3", spread <= 3, f"프레임={fa}")
            sync.pause()


        if "mixed" in S:
            # ---------- 8. 시퀀스 + 영상 혼합 비교 ----------
            cv.load(0, seq, 24.0)
            cv.load(1, VA)
            cv.set_layout("side")
            ready([0, 1])
            pump(600)
            grab("mixed_seq_video")


        if "aspect" in S:
            # ---------- 9. 종횡비 회귀: 해상도·종횡비가 크게 다른 두 장(2688x1520 JPG, 3840x329 PNG) ----------
            AR_A, AR_B = OUT / "ar_a_2688x1520.jpg", OUT / "ar_b_3840x329.png"
            for (w_, h_), path in (((2688, 1520), AR_A), ((3840, 329), AR_B)):
                gx = np.linspace(0, 255, w_, dtype=np.uint8)[None, :].repeat(h_, 0)
                gy = np.linspace(0, 255, h_, dtype=np.uint8)[:, None].repeat(w_, 1)
                Image.fromarray(np.stack([gx, gy, np.full((h_, w_), 90, np.uint8)], -1)).save(path)
            cv.load(0, AR_A)
            cv.load(1, AR_B)
            cv.clear(2)
            cv.clear(3)
            wait(lambda: cv.source_size(0) == (2688, 1520) and cv.source_size(1) == (3840, 329), 10)
            pump(800)
            RATIO = {0: 2688 / 1520, 1: 3840 / 329}
            cv.set_rotation(0)
            cv.fit()


            def bbox_ratio(img, region):
                """BG(26/255)가 아닌 픽셀의 bbox 가로/세로. region=(x0,y0,x1,y1) 장치 픽셀"""
                x0, y0, x1, y1 = (int(v) for v in region)
                m = (np.abs(img[y0:y1, x0:x1] - BG255).max(axis=2) > 8)
                ys, xs = np.where(m)
                if len(xs) == 0:
                    return None
                return (xs.max() - xs.min() + 1) / (ys.max() - ys.min() + 1)


            BG255 = 0.10 * 255
            def ar_ok(label, got, slot):
                ok = got is not None and abs(got / RATIO[slot] - 1) <= 0.02
                check(f"종횡비 {label}", ok, f"그려진 비={got and round(got, 3)} 원본={RATIO[slot]:.3f}")


            def geometry_ok(label):
                rects = cv.source_rects()
                ok = set(rects) >= {0, 1} and all(abs(r[2] / r[3] / RATIO[i] - 1) <= 0.02 for i, r in rects.items())
                check(f"종횡비(기하) {label}", ok, f"{ {i: round(r[2] / r[3], 3) for i, r in rects.items()} }")


            for lay in ("side", "stack", "quad"):
                cv.set_layout(lay)
                pump(300)
                img = grab(f"ar_{lay}")
                for slot, (_a, _b, rect) in zip((0, 1), [c for c in cv._cells() if c[0] in (0, 1)]):
                    ar_ok(f"{lay} 슬롯{slot}", bbox_ratio(img, (rect[0], rect[1], rect[0] + rect[2], rect[1] + rect[3])), slot)
                geometry_ok(lay)
            H_, W_ = img.shape[:2]
            full = (0, 0, W_, H_)
            cv.set_layout("wipe")
            for pos, slot in ((1.0, 0), (0.0, 1)):
                cv.set_wipe(pos, True)
                pump(300)
                img = grab(f"ar_wipe_{slot}")
                ar_ok(f"wipe 슬롯{slot}", bbox_ratio(img, (4, 0, W_ - 4, H_)), slot)
            geometry_ok("wipe")
            cv.set_layout("overlay")
            for slot in (0, 1):
                cv.set_active_slot(slot)
                pump(300)
                img = grab(f"ar_overlay_{slot}")
                ar_ok(f"overlay 슬롯{slot}", bbox_ratio(img, full), slot)
            cv.set_active_slot(0)
            cv.set_layout("diff")
            pump(300)
            img = grab("ar_diff")
            ar_ok("diff 큰 쪽(한쪽만 있는 영역은 어둡게 표시)", bbox_ratio(img, full), 0)
            geometry_ok("diff")
            # 확대·이동은 화면 기준으로 동기: 같은 배율로 확대되고 가운데가 같은 점에 놓인다
            for lay in ("wipe", "diff", "overlay"):
                cv.set_layout(lay)
                cv.fit()
                cv.zoom_by(3.0, QPointF(cv.width() * 0.6, cv.height() * 0.5))
                pump(200)
                r = cv.source_rects()
                cell = cv._cells()[0][2]
                z = [r[i][2] / (cv._fit(cv._slots[i], cell) * cv._osize(cv._slots[i])[0]) for i in r]
                cx = [r[i][0] + r[i][2] / 2 for i in r]
                same = cv._views[0] == cv._views[1]  # 겹치기는 한 번에 한 소스만 보이므로 뷰 동일성으로 확인
                check(f"확대 동기 {lay}", same and max(cx) - min(cx) < 1e-3 and all(abs(v - 3.0) < 1e-6 for v in z),
                      f"배율={z} 중심x={cx}")
                if lay != "overlay":
                    geometry_ok(f"{lay} 확대 후")
            cv.fit()
            cv.set_active_slot(1)
            cv.set_layout("side")
            cv.actual_size()
            check("100%는 선택 슬롯 기준", abs(cv.zoom_percent - 100) < 0.5 and abs(cv.source_rects()[1][2] / 3840 - 1.0) < 0.01,
                  f"{cv.zoom_percent:.1f}%")
            cv.set_active_slot(0)
            cv.fit()


        if "8k" in S:
            cv.set_layout("single")
            cv.clear(1)
            P8, A8 = big_png("big_8k.png", 7680, 4320)
            cv.load(0, P8)
            ok = wait(lambda: cv.source_size(0) == (7680, 4320), 30)
            pump(1200)
            wait(lambda: nonblack(grab("big_8k_probe"))[0] > 20, 40)      # 8K PNG 디코딩이 느린 컴퓨터에서도 첫 화면을 기다린다
            cv.fit()
            pump(500)
            img = grab("big_8k_fit")
            w_, h_ = cv.display_size(0)
            check("8K 이미지 열림·비검정", ok and nonblack(img)[0] > 20, f"source={cv.source_size(0)}")
            check("8K 맞춤 보기: FBO 축소(메모리 절약)", cv.is_reduced(0) and w_ * h_ < 7680 * 4320 / 3 and abs(w_ / h_ - 7680 / 4320) < 0.01,
                  f"display={(w_, h_)}")
            check("GL 한계 읽음", cv.gl_limit >= 4096, f"limit={cv.gl_limit}")
            cv.actual_size()
            wait(lambda: cv.display_size(0) == cv.source_size(0) or cv.is_limited(0), 40)
            pump(800)
            check("8K 100%: 원본 해상도로 올림", cv.display_size(0) == cv.source_size(0) or cv.is_limited(0), f"display={cv.display_size(0)}")
            bad = 0
            cw, ch = cv.width(), cv.height()
            for fx, fy in ((0.5, 0.5), (0.3, 0.4), (0.7, 0.6), (0.45, 0.55)):
                pos = QPointF(cw * fx, ch * fy)
                r = cv.pixel_at(pos)
                if not r:
                    bad += 1
                    continue
                exp = A8[r["y"], r["x"]].astype(float)
                got = np.array(r["rgba"][:3]) * 255
                if np.abs(exp - got).max() > 2.5:
                    bad += 1
            check("8K 100% 픽셀 값 = 원본 픽셀", bad == 0, f"불일치 {bad}/4")
            cv.set_zoom_percent(400)
            wait(lambda: cv.display_size(0) == cv.source_size(0), 40)
            pump(800)
            bad = 0
            for fx, fy in ((0.5, 0.5), (0.4, 0.45), (0.6, 0.55)):
                r = cv.pixel_at(QPointF(cw * fx, ch * fy))
                if not r:
                    bad += 1
                    continue
                exp = A8[r["y"], r["x"]].astype(float)
                got = np.array(r["rgba"][:3]) * 255
                if np.abs(exp - got).max() > 2.5:
                    bad += 1
            check("8K 400% 픽셀 값 = 원본 픽셀", bad == 0 and cv.display_size(0) == cv.source_size(0), f"불일치 {bad}/3")
            cv.fit()
            pump(300)


        if "huge" in S:
            P16, _ = big_png("big_16k.png", 15360, 8640)
            cv.load(0, P16)
            ok = wait(lambda: cv.source_size(0) == (15360, 8640), 60)
            pump(1500)
            cv.fit()
            pump(500)
            img = grab("big_16k_fit")
            check("16K 이미지 열림·비검정", ok and nonblack(img)[0] > 20, f"source={cv.source_size(0)} display={cv.display_size(0)}")
            cv.actual_size()
            pump(1500)
            dw, dh = cv.display_size(0)
            img = grab("big_16k_100")
            check("16K 100%: GL 한계 안으로 줄여 렌더(종횡비 유지·검은 화면 아님)",
                  max(dw, dh) <= cv.gl_limit and abs(dw / dh - 15360 / 8640) < 0.01 and nonblack(img)[0] > 20,
                  f"display={(dw, dh)} limit={cv.gl_limit} limited={cv.is_limited(0)}")
            cv.fit()

            PP, _ = big_png("pano_30000x2000.png", 30000, 2000)
            cv.load(0, PP)
            ok = wait(lambda: cv.source_size(0) == (30000, 2000) and max(cv.player(0).size) <= cv.gl_limit, 60)
            pump(2500)
            cv.fit()
            pump(500)
            img = grab("pano")
            dw, dh = cv.display_size(0)
            check("파노라마 30000x2000 열림·한계 안", ok and max(dw, dh) <= cv.gl_limit and nonblack(img)[0] > 20, f"display={(dw, dh)}")

            V4K = OUT / "v4k.mp4"
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=size=3840x2160:rate=24:duration=3",
                            "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(V4K)], check=True)
            cv.load(0, V4K)
            ok = wait(lambda: cv.source_size(0) == (3840, 2160), 20)
            pump(600)
            sync.pause()
            sync.seek_time(1.0)
            pump(600)
            f1 = cv.player(0).frame
            sync.step(1)
            pump(300)
            f2 = cv.player(0).frame
            sync.play()
            pump(1000)
            t_play = sync.time
            sync.pause()
            check("4K 영상: 열기·탐색·프레임 이동·재생", ok and f1 == 24 and f2 == 25 and t_play > 1.5, f"frames={f1},{f2} t={t_play:.2f} hwdec={cv.player(0).m.hwdec_current}")
            img = grab("v4k")
            check("4K 영상 비검정", nonblack(img)[0] > 20)

        if "engine" in S:
            # ---------- 화면비 강제·자르기·칸 맞바꾸기·재생 묶기(엔진) ----------
            cv.clear(0)
            cv.load(0, VA); cv.load(1, VB)
            ready([0, 1]); cv.set_layout("single"); cv.set_active_slot(0); cv.set_rotation(0); cv.fit(); sync.pause(); pump(500)
            W_, H_ = cv.width() * cv.devicePixelRatio(), cv.height() * cv.devicePixelRatio()


            def drawn_ratio():
                img = grab("aspect_probe")
                return bbox_ratio(img, (0, 0, img.shape[1], img.shape[0]))


            r0 = drawn_ratio()
            check("화면비/자르기 기준: 원본 16:9", r0 is not None and abs(r0 - 16 / 9) < 0.03, f"{r0}")
            cv.set_aspect("4:3"); pump(400)
            r1 = drawn_ratio()
            check("화면비 강제 4:3: 실제 그려진 비율", r1 is not None and abs(r1 - 4 / 3) < 0.03, f"{r1}")
            cv.set_aspect("9:16"); pump(400)
            r2 = drawn_ratio()
            check("화면비 강제 9:16", r2 is not None and abs(r2 - 9 / 16) < 0.03, f"{r2}")
            cv.set_aspect("source")
            cv.set_crop("1:1"); pump(400)
            r3 = drawn_ratio()
            check("자르기 1:1: 가운데만 정사각형으로", r3 is not None and abs(r3 - 1.0) < 0.03, f"{r3}")
            a = grab("crop_sq")
            mid = a[a.shape[0] // 2, a.shape[1] // 2]
            cv.set_crop("none"); pump(400)
            b0 = grab("crop_none")
            check("자르기 중앙 픽셀 = 자르지 않은 화면의 중앙 픽셀(가운데를 자름)", np.abs(mid - b0[b0.shape[0] // 2, b0.shape[1] // 2]).max() < 12, f"{mid} {b0[b0.shape[0] // 2, b0.shape[1] // 2]}")
            cv.set_crop("2.35:1"); pump(400)
            r4 = drawn_ratio()
            check("자르기 2.35:1", r4 is not None and abs(r4 - 2.35) < 0.06, f"{r4}")
            cv.set_crop("none")
            px = cv.pixel_at(QPointF(cv.width() / 2, cv.height() / 2))
            cv.set_crop("1:1"); pump(300)
            px2 = cv.pixel_at(QPointF(cv.width() / 2, cv.height() / 2))
            check("자르기 중에도 중앙 픽셀 좌표가 같음", px and px2 and abs(px["x"] - px2["x"]) <= 2 and abs(px["y"] - px2["y"]) <= 2, f"{px and (px['x'], px['y'])} {px2 and (px2['x'], px2['y'])}")
            cv.set_crop("none")
            # 슬롯별 독립(선택 슬롯 기준)
            cv.set_layout("side"); cv.set_active_slot(1); cv.fit(); cv.set_aspect("1:1"); pump(300)
            rr = cv.source_rects()
            check("화면비는 선택 슬롯에만", abs(rr[1][2] / rr[1][3] - 1.0) < 0.02 and abs(rr[0][2] / rr[0][3] - 16 / 9) < 0.02, f"{ {i: round(r[2] / r[3], 3) for i, r in rr.items()} }")
            cv.set_aspect("source")
            # 칸 맞바꾸기: Player 가 그대로(mpv 재로드 없음)
            sync.pause(); sync.seek_frame(15); pump(500)
            p0, p1 = cv.player(0), cv.player(1)
            f0, f1_ = p0.frame, p1.frame
            n_painted = cv.frames_painted
            cv.swap_slots(0, 1); pump(400)
            check("칸 맞바꾸기: Player 객체 교환·재로드 없음·위치 유지", cv.player(0) is p1 and cv.player(1) is p0 and p0.frame == f0 and p1.frame == f1_ and p0.source == VA and p1.source == VB)
            img = grab("swapped")
            l_, r_ = nonblack(img, (0, 1, 0, 0.48)), nonblack(img, (0, 1, 0.52, 1))
            check("칸 맞바꾸기 후 양쪽 렌더", l_[0] > 15 and r_[0] > 15, f"{l_[0]:.1f} {r_[0]:.1f}")
            cv.swap_slots(0, 1)
            # 재생 묶기
            sync.set_offset(1, 0)
            sync.set_linked(False); cv.set_active_slot(0); pump(200)
            t1_before = cv.player(1).time_pos
            sync.seek_time(1.5); pump(600)
            check("묶기 끔: 선택 슬롯만 탐색", abs(cv.player(0).time_pos - 1.5) < 0.1 and abs(cv.player(1).time_pos - t1_before) < 0.1, f"{cv.player(0).time_pos} {cv.player(1).time_pos}")
            cv.set_active_slot(1); pump(100)
            sync.seek_time(0.5); pump(600)
            check("묶기 끔: 다른 슬롯 선택 후 그 슬롯만", abs(cv.player(1).time_pos - 0.5) < 0.1 and abs(cv.player(0).time_pos - 1.5) < 0.1)
            sync.set_linked(True); pump(200)
            want = round((cv.player(1).time_pos - (cv.player(0).time_pos - sync.offsets[0] / cv.player(0).fps)) * cv.player(1).fps)
            check("다시 묶기: 위치 차이가 슬롯 오프셋으로", sync.offsets[1] == want and sync.offsets[1] != 0, f"{sync.offsets}")
            sync.seek_time(1.0); pump(600)
            check("다시 묶은 뒤 차이를 유지하며 함께 이동", abs((cv.player(1).time_pos - cv.player(0).time_pos) - sync.offsets[1] / cv.player(1).fps) < 0.1,
                  f"{cv.player(0).time_pos} {cv.player(1).time_pos}")
            sync.set_offset(1, 0)
            cv.set_layout("single"); cv.set_active_slot(0)
            cv.clear(1)


    # ---- 설치본 검수 추가 확인 ----
    def _work_dir(self) -> Path:
        root = self.out / "_work"
        shutil.rmtree(root, ignore_errors=True)
        root.mkdir(parents=True)
        return root

    def make_browser_folder(self) -> tuple[Path, int]:
        """한글·NFD·일본어 이름의 이미지, 한글 시퀀스, 하위 폴더(NFD 포함), (영상 파일이 있으면) 영상 2개. (폴더, 기대 항목 수)"""
        br = self._work_dir() / "브라우저 시험"
        br.mkdir()
        frame_image(320, 180, 1, "KO", 10).save(br / "결전 컷 (1).png")
        frame_image(360, 640, 2, "NFD", 80).save(br / unicodedata.normalize("NFD", "세로 사진.png"))
        frame_image(400, 300, 3, "JP", 150).save(br / "日本語 テスト.jpg")
        for i in range(1, 6):
            frame_image(200, 100, i, "SEQ", 220).save(br / f"결전_{i:04d}.png")
        (br / "하위 폴더").mkdir()
        (br / unicodedata.normalize("NFD", "한글 폴더")).mkdir()
        n = 2 + 3 + 1
        if self.media_mode == "files":
            for f in (self.VA, self.VB):
                shutil.copy(f, br / f.name)
            n += 2
        return br, n

    def korean_open(self, br: Path):
        """한글 경로 파일을 실제 창에서 연다(인자로 연 것과 같은 open_paths 경로)."""
        win, cv = self.win, self.cv
        win.set_policy("never")
        win.show_viewer()
        for i in range(4):          # 앞 구역이 남긴 칸을 비워 두어야 열린 파일이 0번 칸에 들어간다
            win.clear_slot(i)
        cv.set_layout("single")
        cv.set_active_slot(0)
        self.pump(300)
        for name, size in (("결전 컷 (1).png", (320, 180)), ("日本語 テスト.jpg", (400, 300)),
                           (unicodedata.normalize("NFD", "세로 사진.png"), (360, 640))):
            win.open_paths([str(br / name)])
            ok = self.wait(lambda: cv.source_size(0) == size, 15)
            self.pump(300)
            self.check(f"한글 경로 열기: {unicodedata.normalize('NFC', name)}", ok, f"size={cv.source_size(0)}", gl=True)
        img = self.grab("korean_open")
        self.check("한글 경로 열기: 화면이 검지 않음", self.nonblack(img)[0] > 15, f"std={self.nonblack(img)[0]:.1f}", gl=True)
        self.check("창 제목에 파일 이름·프로그램 이름", "쿠키미디어 뷰어" in win.windowTitle() and "세로 사진" in win.windowTitle(), win.windowTitle(), gl=True)
        win.clear_slot(0)

    def browser(self, br: Path, expected: int):
        from .ui import thumbs  # noqa: F401
        from PySide6.QtGui import QImage

        win = self.win
        win.set_language("ko")
        win.show_browser(br)
        b = win.browser
        items = lambda: [i for i in b.model.items if i.kind not in ("folder", "audio")]  # noqa: E731
        self.wait(lambda: win.mode == "browser" and not b._loading and bool(b.model.items), 30)
        self.check("썸네일 브라우저: 뷰어 기본은 낱장", not any(i.kind == "seq" for i in b.model.items) and not b.chk_seq.isChecked())
        b.set_seq_group(True)
        ok = self.wait(lambda: win.mode == "browser" and not b._loading and len(b.model.items) == expected, 30)
        self.check("썸네일 브라우저: 폴더 항목 수", ok and len(b.model.items) == expected, f"{len(b.model.items)} / 기대 {expected}")
        self.check("썸네일 브라우저: 한글(NFD) 폴더 이름이 NFC 로 표시", any(i.name == "한글 폴더" for i in b.model.items))
        seq_it = next((i for i in b.model.items if i.kind == "seq"), None)
        self.check("썸네일 브라우저: 한글 시퀀스가 한 묶음", seq_it is not None and seq_it.seq.count == 5, f"{seq_it and seq_it.name}")
        done = self.wait(lambda: not b._loading and bool(items()) and all(
            i.req.key in b.mgr.mem or i.req.key in b.mgr._failed for i in items()), 90)
        failed = [i.name for i in items() if i.req.key in b.mgr._failed]
        self.check("썸네일 브라우저: 썸네일 전부 생성(실패 0)", done and not failed, f"stats={b.mgr.stats} failed={failed}")

        def pm_std(pm):
            im = pm.toImage().convertToFormat(QImage.Format_RGB32)
            a = np.frombuffer(im.constBits(), dtype=np.uint8).reshape(im.height(), im.bytesPerLine())[:, : im.width() * 4]
            return float(a.std())

        stds = {i.name: pm_std(b.mgr.mem[i.req.key]) for i in items() if i.req.key in b.mgr.mem}
        self.check("썸네일 브라우저: 썸네일이 빈 그림이 아님(픽셀 분산)", len(stds) == len(items()) and all(v > 3 for v in stds.values()),
                   str({k: round(v, 1) for k, v in stds.items()}))
        win.resize(1280, 780)
        self.shot("browser_ko")

    def media_folder(self):
        """주어진 미디어 폴더 자체(읽기만)를 썸네일로 펼치고, 첫 영상·이미지 하나를 뷰어에서 연다"""
        from .media import classify
        from .ui.entries import list_entries

        win, cv, m = self.win, self.cv, self.media
        ents = [e for e in list_entries(m) if e.kind in ("video", "image", "seq")]
        win.show_browser(m)
        b = win.browser
        items = lambda: [i for i in b.model.items if i.kind not in ("folder", "audio")]  # noqa: E731
        self.wait(lambda: win.mode == "browser" and not b._loading, 60)
        done = self.wait(lambda: bool(items()) and all(i.req.key in b.mgr.mem or i.req.key in b.mgr._failed for i in items()), 180)
        failed = [i.name for i in items() if i.req.key in b.mgr._failed]
        self.check("미디어 폴더 썸네일: 항목이 보임·생성 완료", done and len(items()) >= len(ents) > 0, f"{len(items())}개 (미디어 {len(ents)}) stats={b.mgr.stats}")
        self.check("미디어 폴더 썸네일: 못 만든 항목", True, f"{len(failed)}개 {failed[:5]}")
        self.shot("browser_media_folder")
        if self.gl_ok and ents:
            win.set_policy("never")
            win.open_paths([str(ents[0].path)])
            ok = self.wait(lambda: cv.source_size(0) != (0, 0), 30)
            self.pump(800)
            std = self.nonblack(self.grab("media_folder_open"))[0]
            self.check(f"미디어 폴더 첫 파일 열기: {ents[0].label}", ok and std > 3, f"size={cv.source_size(0)} std={std:.1f}", gl=True)
            win.clear_slot(0)

    def models(self):
        """3D 열기·회전·닫기. 읽기는 별도 프로세스라 GL 이 없어도 「읽었는가」는 확인한다(묶인 앱에서 그 프로세스가 도는지)."""
        win = self.win
        glb, stl = make_models(self.out / "_work" / "3d")
        win.open_paths([str(glb)])
        v = win.model_view
        ok = v is not None and self.wait(lambda: v.model is not None, 60)
        self.check("3D: 별도 읽기 프로세스가 GLB 를 읽음", ok, v.status.text() if v is not None else "")
        if ok:
            if self.gl_ok:
                self.wait(lambda: bool(v.model.meta["anims"]), 20)
                v.gl.set_playing(False)
                self.pump(400)
                a = v.grab_image()
                v.gl.cam.rotate(120, 40)
                v.gl.update()
                self.pump(200)
                b = v.grab_image()
                self.check("3D: GLB 가 그려지고 돌리면 화면이 바뀜", not a.isNull() and a != b, f"{a.width()}x{a.height()}", gl=True)
                self.shot("model_glb")
            win.open_paths([str(stl)])
            self.check("3D: STL 열기", self.wait(lambda: v.model is not None and v.model.meta["format"] == "STL", 60), v.status.text())
        win.back_to_browser()
        self.check("3D: 닫고 썸네일로", self.wait(lambda: win.mode == "browser", 5))
        win.stop_and_clear()      # 뒤의 점검은 영상·이미지 뷰어를 전제로 한다

    def board(self, br: Path):
        from .ui.entries import list_entries

        win = self.win
        bd = win.board
        ents = list_entries(br)
        win.send_to_board(ents)
        ok = self.wait(lambda: bd.loading() == 0 and not bd.pending_batches() and bd.loader.pending() == 0, 60)
        self.check("보드: 브라우저 항목을 올림", ok and len(bd.items()) == len(ents), f"{len(bd.items())} / {len(ents)}")
        self.shot("board_ko")
        f = self.out / "_work" / "보드 시험.cmvboard"
        saved = bd.save_to(f)
        data = json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}
        self.check("보드: .cmvboard 저장(한글 경로)", saved is not False and data.get("format") == "cmvboard" and len(data.get("items", [])) == len(ents),
                   f"items={len(data.get('items', []))}")
        bd.new_board()
        loaded = bd.load_from(f)
        self.wait(lambda: bd.loading() == 0 and not bd.pending_batches() and bd.loader.pending() == 0, 60)
        self.check("보드: 저장한 파일을 다시 열기", loaded and len(bd.items()) == len(ents), f"{len(bd.items())}")
        win.show_viewer()

    def language(self):
        from .ui.i18n import tr

        win = self.win
        win.set_language("en")
        self.pump(300)
        menus = [a.text() for a in win.menuBar().actions()]
        self.check("언어 전환(English): 창 제목·메뉴", "Cookie Media Viewer" in win.windowTitle() and any("Help" in m for m in menus),
                   f"{win.windowTitle()!r} {menus}")
        self.check("언어 전환(English): 정보 문구", "Cookie Media Viewer" in tr("about.text", ver=app_version()))
        self.shot("language_en")
        win.set_language("ko")
        self.pump(300)
        menus = [a.text() for a in win.menuBar().actions()]
        self.check("언어 전환(한국어): 창 제목·메뉴", "쿠키미디어 뷰어" in win.windowTitle() and any("도움말" in m for m in menus),
                   f"{win.windowTitle()!r} {menus}")

    def press(self, widget, key, mods):
        """QtTest 는 묶음에서 빠져 있으므로 키 이벤트를 직접 보낸다"""
        from PySide6.QtCore import QEvent
        from PySide6.QtGui import QKeyEvent

        text = chr(key) if 32 <= key < 127 else ""
        for t in (QEvent.KeyPress, QEvent.KeyRelease):
            self.app.sendEvent(widget, QKeyEvent(t, key, mods, text))

    def shortcut(self):
        from PySide6.QtCore import Qt
        from PySide6.QtGui import QKeySequence

        from .ui.actions import KEY_OS, KM, pretty

        aid, key = PREF_KEY
        win, cv = self.win, self.cv
        win.show_viewer()
        cv.set_layout("single")
        KM.set_keys(aid, [key])
        self.press(cv, Qt.Key_7, Qt.ControlModifier | Qt.AltModifier)
        self.pump(200)
        self.check("단축키 바꾸기: 새 키가 동작을 실행", cv.layout == "stack", f"layout={cv.layout}")
        KM.reset(aid)
        cv.set_layout("single")
        self.press(cv, Qt.Key_7, Qt.ControlModifier | Qt.AltModifier)
        self.pump(200)
        self.check("단축키 되돌리기: 새 키는 더 이상 동작 안 함", cv.layout == "single", f"layout={cv.layout}")
        # 기본 키는 OS 별 표(keytables)가 정한다(윈도우 Alt+7, 맥 Alt+3 — 맥의 Alt+7 은 겹치기). 현재 표에서 읽어 그 키를 누른다
        dk = KM.keys(aid)
        if dk:
            kc = QKeySequence(dk[0], QKeySequence.PortableText)[0]
            self.press(cv, kc.key().value, kc.keyboardModifiers())
            self.pump(200)
            self.check(f"기본 단축키({pretty(dk[0])})가 상하 비교", cv.layout == "stack", f"layout={cv.layout} key={dk[0]} os={KEY_OS}")
        else:
            self.check("기본 단축키: 상하 비교에 키가 있음", False, f"os={KEY_OS}")
        cv.set_layout("single")

    def prefs_check(self):
        """덮어 설치 뒤 시험: 앞서 바꿔 둔 단축키·언어가 새 앱에 그대로 읽혔는가(시작 직후 상태)"""
        from .ui import i18n
        from .ui.actions import KM, canon

        aid, key = PREF_KEY
        self.check("설정 유지: 언어(English)가 그대로", i18n.setting() == "en", f"setting={i18n.setting()}")
        self.check("설정 유지: 바꿔 둔 단축키가 그대로", KM.keys(aid) == [canon(key)], f"{aid}={KM.keys(aid)}")
        KM.reset_all()
        self.win.set_language("ko")

    def prefs_set(self):
        """덮어 설치 시험을 위해 단축키 1개·언어를 바꿔 둔 채로 남긴다"""
        from .ui.actions import KM, canon

        aid, key = PREF_KEY
        KM.set_keys(aid, [key])
        self.win.set_language("en")
        KM.save(self.win.cfg)
        self.win.cfg.sync()
        self.check("설정 남기기: 단축키 1개·언어(English) 저장", KM.keys(aid) == [canon(key)] and str(self.win.cfg.value("lang")) == "en")

    # ---- 정보 ----
    def environment(self) -> dict:
        from PySide6 import __version__ as pyside
        from PySide6.QtCore import qVersion

        env = {"app": "쿠키미디어 뷰어", "version": app_version(), "package_version": __version__, "platform": platform.platform(),
               "machine": platform.machine(), "python": sys.version.split()[0], "pyside6": pyside, "qt": qVersion(),
               "frozen": bool(getattr(sys, "frozen", False)), "executable": sys.executable}
        try:
            from .player import Player

            p = Player(headless=True)
            env["libmpv"] = str(p.m.mpv_version)
            env["ffmpeg"] = str(p.m.ffmpeg_version)
            p.free()
        except Exception as ex:  # noqa: BLE001
            env["libmpv"] = f"오류: {ex}"
        return env


# ---------------------------------------------------------------- 실행기
def run_full(app, media: Path, out: Path) -> int:
    """scripts/selfcheck.py: 모든 구역"""
    from . import testmode
    testmode.force_hide()  # 점검은 화면에 창을 띄우지 않는다(사용자가 screen/0 을 명시했을 때만 예외)
    testmode.install(app)
    from .ui.main_window import MainWindow

    win = MainWindow()
    win.resize(1200, 760)
    win.show()
    win.raise_()
    qa = QA(app, win, media, out)
    qa.pump(600)
    qa.prepare_media()
    qa.core(CORE_ALL)
    qa.cv.clear(0)
    win.close()
    qa.pump(200)
    return summary(qa.results)


def summary(results) -> int:
    fails = [r for r in results if not r["ok"]]
    skipped = [r for r in results if r["skipped"]]
    print(f"\n합계 {len(results)}건 중 통과 {len(results) - len(fails) - len(skipped)}, 실패 {len(fails)}, 건너뜀 {len(skipped)}")
    for r in fails:
        print("  FAIL:", r["name"], r["detail"])
    return 1 if fails else 0


def run_installed(app, args: list[str]) -> int:
    """`--qa <미디어 폴더> <출력 폴더>`: 묶인 앱 안에서 도는 검수. 사용자 설정·캐시는 건드리지 않는다(환경변수로 따로 줄 때만 예외)."""
    from . import testmode
    testmode.force_hide()
    testmode.install(app)
    media = Path(args[0]) if args and args[0] not in ("", "-") else None
    out = Path(args[1]) if len(args) > 1 else Path.cwd() / "qa_out"
    out.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    os.environ.setdefault("ONEVIEW_NOAUDIO", "1")
    if not os.environ.get("ONEVIEW_SETTINGS_DIR"):
        os.environ["ONEVIEW_SETTINGS_DIR"] = tempfile.mkdtemp(prefix="cmv-qa-cfg-")
    if not os.environ.get("ONEVIEW_THUMB_DIR"):
        os.environ["ONEVIEW_THUMB_DIR"] = tempfile.mkdtemp(prefix="cmv-qa-thumbs-")
    if not os.environ.get("ONEVIEW_CACHE_DIR"):
        os.environ["ONEVIEW_CACHE_DIR"] = tempfile.mkdtemp(prefix="cmv-qa-seqcache-")   # 시퀀스 프레임 캐시도 사용자 캐시 폴더 밖
    log_f = open(out / "qa.log", "w", encoding="utf-8", buffering=1)

    def log(*a):
        line = " ".join(str(x) for x in a)
        log_f.write(line + "\n")
        try:
            print(line, flush=True)
        except Exception:  # noqa: BLE001  (콘솔 없는 윈도우 앱)
            pass

    qa = None
    crash = None
    env = {}
    gl = {}
    hwdec = None
    try:
        from .ui.main_window import MainWindow

        win = MainWindow()
        win.resize(1200, 760)
        win.show()
        win.raise_()
        qa = QA(app, win, media, out, log=log)
        env = qa.environment()
        prefs_mode = os.environ.get("CMV_QA_PREFS", "")
        if prefs_mode == "check":
            qa.prefs_check()
        win.set_language("ko")
        qa.detect_gl()
        gl = qa.gl_info()
        log("GL:", gl)
        qa.prepare_media()
        if qa.gl_ok:
            qa.cv.load(0, qa.VA)
            qa.ready([0])
            try:
                hwdec = str(qa.cv.player(0).m.hwdec_current)
            except Exception:  # noqa: BLE001
                hwdec = None
            qa.cv.clear(0)
            qa.core(CORE_INSTALLED)
        else:
            for name in CORE_INSTALLED:
                qa.skip(f"화면 점검({name})", "GL 컨텍스트가 없어 건너뜀")
        for r in path_checks(log):
            qa.results.append({"name": "한글 경로(mpv 헤드리스): " + r[0], "ok": r[1], "detail": r[2], "skipped": False, "gl": False})
        br, expected = qa.make_browser_folder()
        if qa.gl_ok:
            qa.korean_open(br)
        else:
            qa.skip("한글 경로 열기(창)", "GL 컨텍스트가 없어 건너뜀")
        qa.browser(br, expected)
        if qa.media is not None and qa.media.is_dir():
            qa.media_folder()
        qa.models()
        qa.board(br)
        qa.language()
        qa.shortcut()
        if os.environ.get("CMV_QA_TRASH") and sys.platform == "win32":
            qa.trash_check()
        if prefs_mode == "set":
            qa.prefs_set()
        win.close()
        qa.pump(200)
    except Exception:  # noqa: BLE001
        crash = traceback.format_exc()
        log("예외:\n" + crash)
    results = qa.results if qa else []
    if crash:
        results.append({"name": "점검 중 예외 없음", "ok": False, "detail": crash.splitlines()[-1], "skipped": False, "gl": False})
    fails = [r for r in results if not r["ok"]]
    skipped = [r for r in results if r["skipped"]]
    data = {**env, "hwdec": hwdec, "gl": gl, "media_mode": qa.media_mode if qa else None,
            "seconds": round(time.time() - t0, 1), "total": len(results), "passed": len(results) - len(fails) - len(skipped),
            "failed": len(fails), "skipped": len(skipped), "ok": not fails and not crash,
            "failures": [{"name": r["name"], "detail": r["detail"]} for r in fails],
            "skipped_items": [{"name": r["name"], "detail": r["detail"]} for r in skipped],
            "results": results, "traceback": crash}
    (out / "result.json").write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    # 큰 임시 파일 정리(캡처 PNG·result.json·qa.log 만 남긴다)
    shutil.rmtree(out / "_media", ignore_errors=True)
    shutil.rmtree(out / "_work", ignore_errors=True)
    for pat in ("big_*.png", "pano_*.png", "ar_a_*.jpg", "ar_b_*.png", "v4k.mp4"):
        for f in out.glob(pat):
            f.unlink(missing_ok=True)
    summary(results)
    log_f.close()
    return 0 if data["ok"] else 1
