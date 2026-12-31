"""썸네일 생성·캐시. 화면(브라우저·파일 목록)은 `want()` 로 지금 보이는 항목만 알려 주고, 결과는 `ready` 신호로 받는다.

- 디스크 캐시: decoders.cache_dir()/thumbs, 키 = 경로+수정시각+크기(decoders.cache_key), 긴 변 256px 의 JPEG(투명하면 PNG)
- 이미지: QImageReader(크기 지정 디코딩) → Pillow(HEIC 등) → rawpy 내장 미리보기 → 그래도 안 되면 mpv
- 영상·EXR·PSD 등 못 여는 것: **mpv 헤드리스 인스턴스 1개**(vo=null + screenshot-raw, 영상은 10% 지점 프레임)
- 보이는 항목 우선: `want()` 가 부를 때마다 대기 목록을 통째로 바꾼다(스크롤하면 안 보이게 된 일은 자연히 취소)
"""
from __future__ import annotations

import os
import queue
import sys
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QBuffer, QByteArray, QObject, QRunnable, QSize, Qt, Signal
from PySide6.QtGui import QImage, QImageReader, QPainter, QPixmap

from .. import decoders
from . import coverart, waveform
from .daemonpool import DaemonPool
from ..media import AUDIO_EXT

SIZE = 256
MEM_MAX = 700               # 메모리에 두는 썸네일 수
DISK_MAX = 400 * 1024 * 1024
MPV_TIMEOUT = 12.0
M3D_TIMEOUT = 20.0         # 3D 한 파일 읽기
_NO_THUMB = ("folder",)


def thumb_dir() -> Path:
    d = os.environ.get("ONEVIEW_THUMB_DIR")
    return Path(d) if d else decoders.cache_dir() / "thumbs"


@dataclass(eq=False)
class Req:
    key: tuple            # (경로, 수정시각 ns, 크기) — 메모리 캐시·결과 구분
    path: Path            # 파일, 또는 시퀀스의 첫 프레임
    kind: str             # video image seq audio folder
    mpv: bool = False     # 이미지 디코더가 못 열어 mpv 로 넘어간 것


def req_for(path: Path, kind: str, mtime_ns: int = 0, size: int = 0) -> Req:
    if not mtime_ns:
        try:
            st = path.stat()
            mtime_ns, size = st.st_mtime_ns, st.st_size
        except OSError:
            pass
    return Req((str(path), mtime_ns, size), path, kind, kind in ("video", "audio"))


# ---------------- 이미지 디코드 ----------------
_heif_ready = False


def _fit(img: QImage, size: int) -> QImage:
    if img.isNull():
        return img
    if max(img.width(), img.height()) > size:
        img = img.scaled(size, size, Qt.KeepAspectRatio, Qt.SmoothTransformation)
    return img


def _qt_read(path: Path, size: int) -> QImage | None:
    r = QImageReader(str(path))
    r.setAutoTransform(True)
    sz = r.size()
    if sz.isValid() and sz.width() > 0 and sz.height() > 0:
        k = min(1.0, size / max(sz.width(), sz.height()))
        # 한 번에 줄여 읽는다(JPEG 은 디코더가 1/2·1/4·1/8 로 바로 풀어 빠름). 너무 작게 읽혀 화질이 깨지지 않게 2배 여유
        if k < 1.0:
            r.setScaledSize(QSize(max(1, round(sz.width() * k * 2)), max(1, round(sz.height() * k * 2))))
    img = r.read()
    return None if img.isNull() else _fit(img, size)


def _pil_read(path: Path, size: int) -> QImage | None:
    global _heif_ready
    try:
        from PIL import Image
    except Exception:  # noqa: BLE001
        return None
    if path.suffix.lower() in (".heic", ".heif") and not _heif_ready:
        try:
            import pillow_heif

            pillow_heif.register_heif_opener()
        except Exception:  # noqa: BLE001
            pass
        _heif_ready = True
    with Image.open(path) as im:
        try:
            im.draft("RGB", (size * 2, size * 2))
        except Exception:  # noqa: BLE001
            pass
        im.thumbnail((size, size))
        im = im.convert("RGBA" if (im.mode in ("RGBA", "LA") or "transparency" in im.info) else "RGB")
        fmt = QImage.Format_RGBA8888 if im.mode == "RGBA" else QImage.Format_RGB888
        w, h = im.size
        data = im.tobytes()
        return QImage(data, w, h, w * (4 if im.mode == "RGBA" else 3), fmt).copy()


def _psd_read(path: Path, size: int) -> QImage | None:
    if decoders.psd_tools is None:
        return None
    im = decoders.psd_tools.PSDImage.open(str(path)).composite()
    if im is None:
        return None
    im.thumbnail((size, size))
    im = im.convert("RGBA")
    w, h = im.size
    return QImage(im.tobytes(), w, h, w * 4, QImage.Format_RGBA8888).copy()


def _raw_read(path: Path, size: int) -> QImage | None:
    if decoders.rawpy is None:
        return None
    with decoders.rawpy.imread(str(path)) as r:
        t = r.extract_thumb()
    if t.format == decoders.rawpy.ThumbFormat.JPEG:
        img = QImage.fromData(QByteArray(bytes(t.data)))
        return None if img.isNull() else _fit(img, size)
    return None


def decode_still(path: Path, size: int = SIZE) -> QImage | None:
    """mpv 를 안 쓰고 읽을 수 있으면 QImage, 아니면 None(→ mpv)"""
    ext = path.suffix.lower().lstrip(".")
    steps = []
    if ext in decoders.RAW_EXT:
        steps = [_raw_read]
    elif ext in decoders.PSD_EXT:
        steps = [_psd_read]
    elif ext in decoders.HEIC_EXT:
        steps = [_pil_read]
    elif ext in ("exr", "hdr", "dpx", "cin", "pfm", "jxl", "avif", "jp2", "j2k", "sgi", "pbm", "pgm", "ppm", "pnm"):
        steps = []  # Qt·Pillow 가 못 읽는 것이 많다 -> 곧장 mpv
    else:
        steps = [_qt_read, _pil_read]
    for fn in steps:
        try:
            img = fn(path, size)
        except Exception:  # noqa: BLE001
            img = None
        if img is not None and not img.isNull():
            return img
    return None


# ---------------- mpv 로 파일 열기 ----------------
class _Loader:
    """mpv 에 파일을 열고 **그 파일의** 첫 화면이 준비될 때까지 기다린다.
    갈아 끼우면 이전 파일의 end-file 이 먼저 오고, 그때 m.path 는 이미 새 파일일 수 있다 — path 로 판정하면
    이전 파일의 화면을 새 파일 것으로 저장한다. 그래서 재생 목록 항목 id 로 맞춰 본다."""

    def __init__(self, m):
        self.m = m
        self.ev = threading.Event()
        self.cur = self.shown = self.ended = None     # 지금 읽는 / 화면이 준비된 / 끝난 항목 id
        m.event_callback("start-file")(self._start)
        m.event_callback("playback-restart")(self._restart)
        m.event_callback("end-file")(self._end)

    def _start(self, e):
        self.cur = e.data.playlist_entry_id

    def _restart(self, _e):
        self.shown = self.cur
        self.ev.set()

    def _end(self, e):
        self.ended = e.data.playlist_entry_id
        self.ev.set()

    def load(self, path: Path, start: str, timeout: float = MPV_TIMEOUT, cancelled=lambda: False) -> bool:
        self.ev.clear()
        self.m.loadfile(str(path), start=start)
        want = self.m.playlist[0]["id"]
        end = time.time() + timeout
        while time.time() < end and not cancelled():
            if self.shown == want:
                return True
            if self.ended == want:
                return False
            self.ev.wait(0.1)
            self.ev.clear()
        return False


# ---------------- 디스크 캐시 ----------------
CACHE_VER = "-2"      # 2: 이전 파일의 화면이 저장됐을 수 있는 옛 캐시는 쓰지 않는다(용량 정리 때 지워진다)
M3D_VER = "-m3d2"     # 3D 썸네일의 그리는 방식(시점·바탕·크기)을 바꾸면 올린다
M3D_FILL = 0.85       # 3D 썸네일에서 물체가 차지하는 비율


def _framed(img: QImage) -> QImage:
    """투명 바탕에 그린 3D 에서 물체만 잘라 긴 변이 칸의 M3D_FILL 이 되는 정사각 그림으로"""
    import numpy as np

    a = np.frombuffer(img.constBits(), np.uint8).reshape(img.height(), img.width(), 4)[:, :, 3]
    ys, xs = np.nonzero(a > 8)
    if not len(ys):
        return img
    w, h = int(xs.max() - xs.min()) + 1, int(ys.max() - ys.min()) + 1
    side = round(max(w, h) / M3D_FILL)
    out = QImage(side, side, QImage.Format_ARGB32_Premultiplied)
    out.fill(Qt.transparent)
    p = QPainter(out)
    p.drawImage((side - w) // 2 - int(xs.min()), (side - h) // 2 - int(ys.min()), img)
    p.end()
    return out.scaled(SIZE, SIZE, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)


def _paths(req: Req) -> tuple[Path, Path, Path]:
    base = thumb_dir() / decoders.cache_key(req.path, M3D_VER if req.kind == "model" else CACHE_VER)
    return base.with_suffix(".jpg"), base.with_suffix(".png"), base.with_suffix(".dur")


def _cache_read(req: Req) -> tuple[QImage, float] | None:
    jpg, png, dur = _paths(req)
    for f in (jpg, png):
        if f.is_file():
            if req.kind == "video" and not dur.is_file():
                return None
            img = QImage(str(f))
            if img.isNull():
                return None
            d = 0.0
            if dur.is_file():
                try:
                    d = float(dur.read_text())
                except (OSError, ValueError):
                    d = 0.0
            try:
                os.utime(f)
            except OSError:
                pass
            return img, d
    return None


_writes = 0


def _cache_write(req: Req, img: QImage, duration: float = 0.0):
    global _writes
    jpg, png, dur = _paths(req)
    try:
        jpg.parent.mkdir(parents=True, exist_ok=True)
        alpha = img.hasAlphaChannel() and _uses_alpha(img)
        tmp = jpg.with_suffix(f".{threading.get_ident()}.part")     # 쓰는 중에 앱이 꺼져도 반쪽 그림이 남지 않게
        if img.save(str(tmp), "PNG") if alpha else img.convertToFormat(QImage.Format_RGB32).save(str(tmp), "JPEG", 88):
            os.replace(tmp, png if alpha else jpg)
        if req.kind == "video":
            dur.write_text(f"{duration:.3f}")
        _writes += 1
        if _writes % 60 == 0:
            decoders.prune_cache(jpg.parent, DISK_MAX)
    except Exception:  # noqa: BLE001
        pass


def _uses_alpha(img: QImage) -> bool:
    step = max(1, img.width() // 24)
    for y in range(0, img.height(), max(1, img.height() // 24)):
        for x in range(0, img.width(), step):
            if img.pixelColor(x, y).alpha() < 250:
                return True
    return False


# ---------------- 관리자 ----------------
class _Worker(QRunnable):
    def __init__(self, mgr):
        super().__init__()
        self.mgr = mgr
        self.setAutoDelete(True)

    def run(self):
        m = self.mgr
        try:
            while True:
                req = m._take(mpv=False)
                if req is None:
                    break
                m._do_image(req)
        finally:
            m._worker_done()


class ThumbManager(QObject):
    """ready(key, QImage|None, duration)"""

    ready = Signal(object, object, float)

    def __init__(self, parent=None, threads: int | None = None):
        super().__init__(parent)
        self.pool = DaemonPool(threads or max(2, min(4, (os.cpu_count() or 4) // 2)))
        self._lock = threading.Lock()
        self._cond = threading.Condition(self._lock)
        self._wants: dict[object, tuple[int, list[Req]]] = {}   # 주인 -> (우선순위, 요청들)
        self._inflight: set[tuple] = set()
        self._done: set[tuple] = set()     # 끝낸 것(성공·실패) — 메모리에서 밀려나면 want 에서 다시 걸린다
        self._failed: set[tuple] = set()
        self._mpv_keys: set[tuple] = set()  # 이미지 디코더가 못 열어 mpv 로 가야 하는 것
        self._running = 0
        self._mpv_thread: threading.Thread | None = None
        self._m3d_thread: threading.Thread | None = None   # 3D 썸네일 전용(GL 그리기는 한 스레드)
        self._m3d_off = None                               # Offscreen(화면 스레드에서 만든다)
        self._stop = False
        self.mem: OrderedDict[tuple, QPixmap] = OrderedDict()
        self.durations: dict[tuple, float] = {}
        self.stats = {"made": 0, "cached": 0, "failed": 0, "mpv": 0}
        self.ready.connect(self._on_ready)

    # ---- 화면 쪽 ----
    def pixmap(self, key) -> QPixmap | None:
        pm = self.mem.get(key)
        if pm is not None:
            self.mem.move_to_end(key)
        return pm

    def failed(self, key) -> bool:
        return key in self._failed

    def want(self, owner, reqs: list[Req], priority: int = 0):
        """owner 가 지금 필요한 요청들(우선순위 순). 이미 메모리에 있는 것은 뺀다."""
        reqs = [r for r in reqs if r.kind not in _NO_THUMB and r.key not in self.mem and r.key not in self._failed]
        for r in reqs:
            if r.key in self._mpv_keys:
                r.mpv = True
        with self._cond:
            self._wants[owner] = (priority, reqs)
            need = len(reqs)
            if need:
                for r in reqs:
                    if r.mpv:
                        self._ensure_mpv_thread()
                        break
                if any(r.kind == "model" for r in reqs):
                    self._ensure_m3d_thread()
                n = min(self.pool.maxThreadCount() - self._running, need)
                for _ in range(max(0, n)):
                    self._running += 1
                    self.pool.start(_Worker(self))
                self._cond.notify_all()

    def _take(self, mpv: bool) -> Req | None:
        with self._lock:
            for _owner, (_p, reqs) in sorted(self._wants.items(), key=lambda kv: kv[1][0]):
                for r in reqs:
                    if r.key in self._inflight or r.key in self.mem or r.key in self._failed:
                        continue
                    if r.mpv != mpv or r.kind == "model":   # 3D 는 전용 스레드(_m3d_loop)
                        continue
                    self._inflight.add(r.key)
                    return r
        return None

    def _worker_done(self):
        with self._lock:
            self._running -= 1

    # ---- 일 하나 ----
    def _finish(self, req: Req, img: QImage | None, duration: float = 0.0):
        self.ready.emit(req.key, img, duration)   # inflight 는 화면 스레드가 결과를 받은 뒤(_on_ready)에 푼다

    def _do_image(self, req: Req):
        try:
            hit = _cache_read(req)
            if hit:
                self.stats["cached"] += 1
                return self._finish(req, hit[0], hit[1])
            if req.kind == "image" or req.kind == "seq":
                img = decode_still(req.path)
                if img is not None:
                    _cache_write(req, img)
                    self.stats["made"] += 1
                    return self._finish(req, img)
            # 못 읽음 -> mpv 로 넘김(같은 요청을 mpv 쪽이 집어 가게 표시)
            req.mpv = True
            self._mpv_keys.add(req.key)
            with self._cond:
                self._inflight.discard(req.key)
                self._ensure_mpv_thread()
                self._cond.notify_all()
        except Exception:  # noqa: BLE001
            self._finish(req, None)

    def _on_ready(self, key, img, duration):  # 화면 스레드
        with self._lock:
            self._inflight.discard(key)
        self._done.add(key)
        if img is None:
            self._failed.add(key)
            self.stats["failed"] += 1
            return
        self.mem[key] = QPixmap.fromImage(img)
        if duration:
            self.durations[key] = duration
        while len(self.mem) > MEM_MAX:
            self.mem.popitem(last=False)

    # ---- 3D ----
    def retry(self, path):
        """못 만들었던 썸네일을 다시 만들 수 있게(BLEND 를 열어 변환 결과가 생긴 뒤)"""
        with self._lock:
            for s in (self._failed, self._done):
                s.difference_update({k for k in s if k[0] == str(path)})

    def _ensure_m3d_thread(self):
        if self._m3d_thread is None or not self._m3d_thread.is_alive():
            if self._m3d_off is None:
                from ..model3d.offscreen import Offscreen

                self._m3d_off = Offscreen()      # 표면은 화면 스레드에서만 만들 수 있다
            self._m3d_thread = threading.Thread(target=self._m3d_loop, name="oneview-thumb-3d", daemon=True)
            self._m3d_thread.start()

    def _take_locked_m3d(self) -> Req | None:
        for _owner, (_p, reqs) in sorted(self._wants.items(), key=lambda kv: kv[1][0]):
            for r in reqs:
                if r.kind == "model" and r.key not in self._inflight and r.key not in self.mem and r.key not in self._failed:
                    self._inflight.add(r.key)
                    return r
        return None

    def _m3d_loop(self):
        from ..model3d.worker import Loader

        box: queue.Queue = queue.Queue()
        loader = Loader(lambda *msg: box.put(msg))     # 읽기는 별도 프로세스(손상 파일이 앱을 죽이지 않게)
        idle_since, resting = time.time(), True
        try:
            while not self._stop:
                with self._cond:
                    req = self._take_locked_m3d()
                    if req is None:
                        self._cond.wait(0.5)
                if req is None:
                    if not resting and time.time() - idle_since > 20:     # 오래 쉬면 읽기 프로세스와 GL 메모리를 돌려준다
                        loader.close()
                        self._m3d_off.end()
                        resting = True
                    continue
                resting = False
                try:
                    hit = _cache_read(req)
                    if hit:
                        self.stats["cached"] += 1
                        self._finish(req, hit[0])
                    else:
                        img = self._m3d_image(loader, box, req.path)
                        if img is not None:
                            _cache_write(req, img)
                            self.stats["made"] += 1
                        if not self._stop:
                            self._finish(req, img)
                except Exception:  # noqa: BLE001  (손상 파일·GL 없음: 종류 아이콘)
                    if not self._stop:
                        self._finish(req, None)
                idle_since = time.time()
        finally:
            loader.close()
            self._m3d_off.end()

    def _m3d_image(self, loader, box, path: Path) -> QImage | None:
        """BLEND 는 이미 변환해 둔 것이나 파일 안 미리보기만 쓴다(폴더를 여는 것만으로 Blender 를 띄우지 않는다)."""
        if path.suffix.lower() == ".blend":
            from ..model3d import blend
            from .model_view import cache_dir

            done = cache_dir() / decoders.cache_key(path, blend.CACHE_EXT)
            if done.is_file():
                return self._m3d_draw(blend.read_cache(done))
        rid = loader.request(path)
        end = time.time() + M3D_TIMEOUT
        got = None
        while not self._stop:
            try:
                r, kind, meta, arr = box.get(timeout=0.1)
            except queue.Empty:
                if time.time() > end:
                    loader.cancel()
                    return None
                continue
            if r != rid:
                continue
            if kind == "model":
                got = (meta, arr)
            elif kind in ("done", "error"):     # done 까지 기다려야 다음 요청이 프로세스를 새로 띄우지 않는다
                break
        if got is None or self._stop:
            return None
        meta, arr = got
        if meta.get("preview_only"):
            a = arr.get("preview")
            if a is None:
                return None
            h, w = a.shape[:2]
            return _fit(QImage(a.tobytes(), w, h, w * 4, QImage.Format_RGBA8888).copy(), SIZE)
        from ..model3d.scene import Model

        return self._m3d_draw(Model(meta, arr))

    def _m3d_draw(self, model) -> QImage | None:
        img = self._m3d_off.render(model, SIZE * 2, bg="none")      # 크게 그려 잘라 낸 뒤 줄인다
        return None if img is None else _framed(img)

    # ---- mpv 헤드리스 ----
    def _ensure_mpv_thread(self):
        if self._mpv_thread is None or not self._mpv_thread.is_alive():
            self._mpv_thread = threading.Thread(target=self._mpv_loop, name="oneview-thumb-mpv", daemon=True)
            self._mpv_thread.start()

    def _mpv_loop(self):
        import locale

        locale.setlocale(locale.LC_NUMERIC, "C")
        try:
            import mpv

            m = mpv.MPV(vo="null", ao="null", pause="yes", terminal="no", hwdec="no", keep_open="yes",
                        image_display_duration="inf", hr_seek="yes", aid="no", sid="no",
                        demuxer_max_bytes="16MiB", demuxer_max_back_bytes="1MiB", **decoders.MPV_NO_SCRIPTS)
            loader = _Loader(m)
        except Exception:  # noqa: BLE001
            self._mpv_dead()
            return
        idle_since = time.time()
        try:
            while not self._stop:
                req = None
                with self._cond:
                    req = self._take_locked_mpv()
                    if req is None:
                        if time.time() - idle_since > 20:   # 오래 쉬면 인스턴스를 닫아 메모리를 돌려준다
                            break
                        self._cond.wait(0.5)
                        continue
                idle_since = time.time()
                self._mpv_one(loader, req)
                idle_since = time.time()
        finally:
            try:
                m.terminate()
            except Exception:  # noqa: BLE001
                pass
            self._mpv_thread = None

    def _take_locked_mpv(self) -> Req | None:
        for _owner, (_p, reqs) in sorted(self._wants.items(), key=lambda kv: kv[1][0]):
            for r in reqs:
                if r.mpv and r.key not in self._inflight and r.key not in self.mem and r.key not in self._failed:
                    self._inflight.add(r.key)
                    return r
        return None

    def _mpv_dead(self):
        with self._lock:
            for _o, (_p, reqs) in self._wants.items():
                for r in reqs:
                    if r.mpv:
                        self._failed.add(r.key)

    def _do_audio(self, req: Req):
        """앨범 그림이 있으면 그것, 없으면 파형 썸네일(파형 그림은 캐시하지 않고 값(.wave)에서 그때 그린다)."""
        art = coverart.thumb(req.path, SIZE, lambda: self._stop)
        if art is not None:
            img, dur, hit = art
            self.stats["cached" if hit else "made"] += 1
            return self._finish(req, img, dur)
        hit = waveform.cache_read(req.path)
        w = hit or waveform.load(req.path, lambda: self._stop)
        if w is None:
            return self._finish(req, None)
        self.stats["cached" if hit else "made"] += 1
        self._finish(req, waveform.thumb_image(w), w.duration)

    def _mpv_one(self, loader: _Loader, req: Req):
        try:
            if req.kind == "audio":
                return self._do_audio(req)
            hit = _cache_read(req)
            if hit:
                self.stats["cached"] += 1
                return self._finish(req, hit[0], hit[1])
            video = req.kind == "video"
            m = loader.m
            if not loader.load(req.path, "10%" if video else "0"):
                return self._finish(req, None)
            dur = float(m.duration or 0.0) if video else 0.0
            r = m.command("screenshot-raw", "video")
            w, h, stride = int(r["w"]), int(r["h"]), int(r["stride"])
            img = QImage(bytes(r["data"]), w, h, stride, QImage.Format_RGB32).copy()
            if sys.platform == "win32":
                m.command("stop")        # 파일을 쥐고 있으면 그 영상을 옮기거나 이름을 바꿀 수 없다
            img = _fit(img, SIZE)
            _cache_write(req, img, dur)
            self.stats["made"] += 1
            self.stats["mpv"] += 1
            self._finish(req, img, dur)
        except Exception:  # noqa: BLE001
            self._finish(req, None)

    def shutdown(self):
        self._stop = True
        with self._cond:
            self._wants.clear()
            self._cond.notify_all()
        for t in (self._mpv_thread, self._m3d_thread):
            if t is not None:
                t.join(3.0)
        self.pool.clear()
        self.pool.waitForDone(2000)
        shutdown_grab()


_shared: ThumbManager | None = None


def shared() -> ThumbManager:
    global _shared
    if _shared is None:
        _shared = ThumbManager()
    return _shared


def shutdown_shared():
    """마지막 창을 닫을 때. 그 뒤에 창을 또 만들면 새 관리자를 쓴다."""
    global _shared
    shared().shutdown()
    _shared = None


# ---------------- 원본 해상도 한 장 뽑기(보드용) ----------------
_grab_lock = threading.Lock()
_grab_loader: _Loader | None = None


_grab_durs: dict[str, float] = {}   # grab_frame 이 영상을 열면서 알게 된 길이(경로 -> 초)


def cached_duration(path: Path) -> float:
    """이미 아는 영상 길이(썸네일 디스크 캐시 → 보드 읽기에서 알게 된 값). 모르면 0 — 디코드하지 않는다."""
    d = _grab_durs.get(str(path), 0.0)
    if d:
        return d
    try:
        dur = _paths(req_for(path, "video"))[2]
        return float(dur.read_text()) if dur.is_file() else 0.0
    except (OSError, ValueError):
        return 0.0


def grab_frame(path: Path, kind: str = "image", max_side: int = 4096) -> QImage | None:
    """mpv 헤드리스 인스턴스(보드 전용 1개, 호출은 직렬화)로 원본 해상도 한 장을 뽑는다.
    영상은 10% 지점, 그 밖(EXR·시퀀스 프레임 등)은 첫 장. 긴 변이 max_side 를 넘으면 줄인다. 실패하면 None."""
    global _grab_loader
    import locale

    with _grab_lock:
        try:
            locale.setlocale(locale.LC_NUMERIC, "C")
            if _grab_loader is None:
                import mpv

                _grab_loader = _Loader(mpv.MPV(vo="null", ao="null", pause="yes", terminal="no", hwdec="no", keep_open="yes",
                                               image_display_duration="inf", hr_seek="yes", aid="no", sid="no",
                                               demuxer_max_bytes="64MiB", demuxer_max_back_bytes="1MiB",
                                               **decoders.MPV_NO_SCRIPTS))
            m = _grab_loader.m
            if not _grab_loader.load(path, "10%" if kind == "video" else "0"):
                return None
            if kind == "video":
                try:
                    _grab_durs[str(path)] = float(m.duration or 0.0)
                except Exception:  # noqa: BLE001
                    pass
            r = m.command("screenshot-raw", "video")
            w, h, stride = int(r["w"]), int(r["h"]), int(r["stride"])
            img = QImage(bytes(r["data"]), w, h, stride, QImage.Format_RGB32).copy()
            return _fit(img, max_side)
        except Exception:  # noqa: BLE001
            return None


def shutdown_grab():
    global _grab_loader
    with _grab_lock:
        if _grab_loader is not None:
            try:
                _grab_loader.m.terminate()
            except Exception:  # noqa: BLE001
                pass
            _grab_loader = None


def encode_png(img: QImage) -> bytes:
    b = QBuffer()
    b.open(QBuffer.WriteOnly)
    img.save(b, "PNG")
    return bytes(b.data())
