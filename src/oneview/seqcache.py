"""시퀀스 프레임 캐시: 디코드가 느린 시퀀스(4K JPG·EXR 등)를 비압축 PPM 으로 미리 풀어 두면 mpv 가 디코드 없이 60fps 로 읽는다.
(근거: docs/seq-cache-design.md — 설계안 A, 실측.) 이 모듈은 Qt·mpv 와 무관한 핵심: 변환 풀·진행률·취소·용량 계산·청소.
화면 연결(Player 목록 교체, 상태줄, 설정)은 seqcachectl.py.

- 앱에 들어 있는 것만 쓴다: Pillow(JPG·PNG 등), exrread.py(numpy+zlib, EXR). 외부 ffmpeg 실행 파일은 쓰지 않는다.
- 스레드 풀: Pillow 는 디코드·축소·쓰기 중 GIL 을 놓아 스레드로 코어를 다 쓴다(측정은 docs/seq-cache-design.md §6) -> 프로세스 풀·freeze_support 불필요.
- 캐시 폴더 <캐시 위치>/seqcache-<해시>/ 안에 fr_000000.ppm …, .pid(소유 프로세스). 닫을 때·종료할 때 지우고 시작할 때 옛 폴더를 청소한다.
- mpv 의 mf 목록은 첫 파일 확장자로 디코더를 정해 JPG 와 PPM 을 섞을 수 없다(실측) -> 전부 만든 뒤 한 번 교체한다. 변환 순서는 재생 위치부터(prioritize).
"""
from __future__ import annotations

import hashlib
import os
import shutil
import sys
import tempfile
import threading
import time
from collections import deque
from dataclasses import dataclass
from pathlib import Path

from . import exrread

GB = 1024 ** 3
LEVELS = (1, 2, 4)                  # 캐시 해상도: 전체 / 1/2 / 1/4(한 변 기준)
MODES = ("auto", "always", "off")
DEFAULT_MODE = "auto"
DEFAULT_LIMIT_BYTES = 4 * GB
FREE_FRACTION = 0.30                # 한도의 상한 = 캐시 볼륨 빈 공간의 30%
MIN_FREE = 2 * GB                   # 빈 공간이 이보다 작으면 캐시하지 않는다
PREFIX = "seqcache-"
PPM_HEADER = 24                     # 헤더 바이트 수(용량 계산용 여유)
_8BIT_EXT = frozenset("jpg jpeg png tif tiff bmp tga webp ppm pgm".split())

# 환경변수로 캐시 위치를 격리한다(점검·테스트용, ONEVIEW_SETTINGS_DIR 와 같은 방식)
ENV_DIR = "ONEVIEW_CACHE_DIR"


def cache_root() -> Path:
    """캐시 폴더들의 부모. ONEVIEW_CACHE_DIR > QStandardPaths.CacheLocation > 임시 폴더"""
    d = os.environ.get(ENV_DIR)
    if d:
        return Path(d)
    try:
        from PySide6.QtCore import QStandardPaths

        loc = QStandardPaths.writableLocation(QStandardPaths.CacheLocation)
        if loc:
            return Path(loc)
    except Exception:  # noqa: BLE001
        pass
    return Path(tempfile.gettempdir()) / "cookiemediaviewer-seqcache"


def free_bytes(path: Path) -> int:
    p = Path(path)
    while not p.exists() and p != p.parent:
        p = p.parent
    try:
        return shutil.disk_usage(p).free
    except OSError:
        return 0


def effective_limit(limit_bytes: int, root: Path | None = None) -> int:
    """용량 한도(바이트). limit_bytes 가 0(자동)이면 min(4GB, 빈 공간 30%). 지정했어도 빈 공간 - 2GB 를 넘지 않는다."""
    free = free_bytes(root or cache_root())
    auto = min(DEFAULT_LIMIT_BYTES, int(free * FREE_FRACTION))
    if limit_bytes <= 0:
        return auto
    return max(0, min(int(limit_bytes), free - MIN_FREE))


# ---------------- 프레임 점검 ----------------
@dataclass
class Probe:
    ok: bool
    w: int = 0
    h: int = 0
    deep: bool = False      # 16bit PPM 으로 만든다(지금은 쓰지 않음 — EXR 도 8bit)
    exr: bool = False
    reason: str = ""        # ok 가 False 일 때 이유(상태줄용 짧은 글)


def probe(path) -> Probe:
    """첫 프레임으로 캐시할 수 있는 형식인지, 크기와 비트 수는 얼마인지 본다."""
    p = Path(path)
    ext = p.suffix.lower().lstrip(".")
    try:
        if ext == "exr":
            ex = exrread.probe(p)
            if not ex.ok:
                return Probe(False, ex.w, ex.h, True, True, ex.reason)
            return Probe(True, ex.w, ex.h, False, True)   # 8bit 비압축 PPM 으로 쓴다(전체 해상도 60fps 용)
        if ext not in _8BIT_EXT:
            return Probe(False, reason=f".{ext} 형식")
        from PIL import Image

        with Image.open(p) as im:
            w, h = im.size
            if ext == "png":
                with open(p, "rb") as f:
                    head = f.read(26)
                if len(head) >= 26 and head[24] > 8:
                    return Probe(False, w, h, reason="16bit PNG")
            if im.mode in ("I;16", "I;16B", "I;16L", "I", "F") or "A" in im.getbands() or "transparency" in im.info:
                return Probe(False, w, h, reason="알파·고비트 이미지")
            if im.mode not in ("RGB", "L", "P", "1"):
                return Probe(False, w, h, reason=f"{im.mode} 모드")
            if ext in ("tif", "tiff"):
                bits = im.tag_v2.get(258) if hasattr(im, "tag_v2") else None
                if bits and max(bits if isinstance(bits, tuple) else (bits,)) > 8:
                    return Probe(False, w, h, reason="16bit TIFF")
            return Probe(True, w, h)
    except Exception as e:  # noqa: BLE001
        return Probe(False, reason=f"읽기 실패({type(e).__name__})")


def level_size(w: int, h: int, level: int) -> tuple[int, int]:
    return -(-w // level), -(-h // level)


def frame_bytes(w: int, h: int, level: int, deep: bool) -> int:
    cw, ch = level_size(w, h, level)
    return cw * ch * 3 * (2 if deep else 1) + PPM_HEADER


def pick_level(w: int, h: int, deep: bool, nframes: int, budget: int) -> int | None:
    """장수 x 장당 바이트가 budget 안에 드는 가장 큰 해상도(1·2·4). 1/4 도 안 되면 None."""
    for lv in LEVELS:
        if nframes * frame_bytes(w, h, lv, deep) <= budget:
            return lv
    return None


# ---------------- 변환 ----------------
_LUT = None
_LUT_LOCK = threading.Lock()


def _lut():
    global _LUT
    if _LUT is None:
        with _LUT_LOCK:
            if _LUT is None:
                _LUT = exrread.display_lut8()
    return _LUT


def _write_ppm(dst: Path, data: bytes | memoryview, w: int, h: int, maxval: int):
    tmp = dst.with_name(dst.name + ".part")
    with open(tmp, "wb") as f:
        f.write(f"P6\n{w} {h}\n{maxval}\n".encode("ascii"))
        f.write(data)
    os.replace(tmp, dst)


def convert_frame(src: Path, dst: Path, level: int, exr: bool) -> bool:
    """src 한 장을 level 해상도의 PPM(8bit, EXR 은 감마 2.2 적용한 8bit)으로 dst 에 쓴다. 반환: 1.0 을 넘는 값이 잘렸는가(EXR 만)"""
    if exr:
        import numpy as np

        bits = exrread.read_bits(src)
        clipped = exrread.exceeds_one(bits)
        out = _lut()[bits]                       # (h, w, 3) uint8 — 감마 2.2 를 적용한 8bit 화면 값
        for _ in range({1: 0, 2: 1, 4: 2}[level]):
            h2, w2 = out.shape[0] // 2 * 2, out.shape[1] // 2 * 2
            a = out[:h2, :w2].astype(np.uint16)
            out = ((a[0::2, 0::2] + a[0::2, 1::2] + a[1::2, 0::2] + a[1::2, 1::2] + 2) >> 2).astype(np.uint8)
        h, w = out.shape[:2]
        _write_ppm(dst, memoryview(np.ascontiguousarray(out)).cast("B"), w, h, 255)
        return clipped
    from PIL import Image

    with Image.open(src) as im:
        full = im.size
        tw, th = level_size(*full, level)
        if level > 1 and im.format == "JPEG":
            im.draft("RGB", (tw, th))              # DCT 단계에서 줄여 읽기(빠름)
        im.load()
        if im.mode != "RGB":
            im = im.convert("RGB")
        if level > 1 and im.size == full:
            im = im.reduce(level)                  # 칸 평균(ceil 크기)
        if im.size != (tw, th):
            im = im.resize((tw, th), Image.BOX)
        _write_ppm(dst, im.tobytes(), tw, th, 255)
    return False


def _lower_thread_priority():
    """변환 스레드가 재생(디코드·화면 그리기)을 굶기지 않게 우선순위를 낮춘다(맥 QoS utility, 윈도우 BELOW_NORMAL). 실패해도 무시."""
    try:
        if sys.platform == "darwin":
            import ctypes
            import ctypes.util

            lib = ctypes.CDLL(ctypes.util.find_library("pthread") or "libpthread.dylib")
            lib.pthread_set_qos_class_self_np(0x11, 0)      # QOS_CLASS_UTILITY
        elif os.name == "nt":
            import ctypes

            k = ctypes.windll.kernel32
            k.SetThreadPriority(k.GetCurrentThread(), -1)   # THREAD_PRIORITY_BELOW_NORMAL
    except Exception:  # noqa: BLE001
        pass


class SeqCache:
    """시퀀스 하나의 캐시. frames = 프레임 인덱스 순서의 원본 파일(누락 프레임은 직전 파일이 반복) — Sequence.frame_files()."""

    def __init__(self, frames: list[Path], pr: Probe, level: int, root: Path | None = None, threads: int | None = None):
        self.frames = list(frames)
        self.probe = pr
        self.level = level
        self.root = Path(root) if root else cache_root()
        key = hashlib.sha1(f"{os.getpid()}|{self.frames[0]}|{time.time_ns()}".encode()).hexdigest()[:12]
        self.folder = self.root / f"{PREFIX}{key}"
        self.uniq: list[Path] = list(dict.fromkeys(self.frames))      # 같은 파일(누락 채움)은 한 번만 만든다
        self._uidx = {p: i for i, p in enumerate(self.uniq)}
        self.cache_files = [self.folder / f"fr_{self._uidx[p]:06d}.ppm" for p in self.frames]
        self._ready = bytearray(len(self.uniq))
        self._ndone = 0
        self._lock = threading.Lock()
        self._todo: deque[int] = deque(range(len(self.uniq)))
        self._threads: list[threading.Thread] = []
        self._n = threads or max(2, (os.cpu_count() or 4) - 2)
        if threads is None and pr.exr:
            self._n = min(self._n, 6)       # 4K EXR 는 장당 작업 메모리가 250MB 쯤이라 스레드를 줄인다
        self._stop = False
        self._paused = False
        self.error = ""
        self.clipped = False       # 1.0 을 넘는 값(EXR 하이라이트)이 잘려 들어갔는가
        self.bytes_done = 0
        self.started = False
        self.t_start = 0.0
        self.t_done = 0.0
        cw, ch = level_size(pr.w, pr.h, level)
        self.cw, self.ch = cw, ch

    # ---- 용량 ----
    @property
    def total(self) -> int:
        return len(self.uniq)

    @property
    def planned_bytes(self) -> int:
        return self.total * frame_bytes(self.probe.w, self.probe.h, self.level, self.probe.deep)

    # ---- 진행 ----
    @property
    def done(self) -> int:
        return self._ndone

    @property
    def complete(self) -> bool:
        return not self.error and self.done >= self.total

    @property
    def failed(self) -> bool:
        return bool(self.error)

    def frame_done(self, i: int) -> bool:
        """프레임 인덱스 i 의 캐시 파일이 만들어졌는가"""
        return 0 <= i < len(self.frames) and bool(self._ready[self._uidx[self.frames[i]]])

    def done_frames(self) -> list[bool]:
        r = self._ready
        return [bool(r[self._uidx[p]]) for p in self.frames]

    def progress_text_args(self) -> tuple[int, int, int]:
        """(만든 장수, 전체 장수, 지금까지 쓴 바이트)"""
        return self.done, self.total, self.bytes_done

    # ---- 제어 ----
    def start(self, near: int = 0):
        if self.started:
            return
        self.started = True
        self.t_start = time.monotonic()
        self.folder.mkdir(parents=True, exist_ok=True)
        try:
            (self.folder / ".pid").write_text(str(os.getpid()))
        except OSError:
            pass
        self.prioritize(near)
        for _ in range(self._n):
            t = threading.Thread(target=self._work, name="seqcache", daemon=True)
            self._threads.append(t)
            t.start()

    def prioritize(self, frame: int):
        """frame 부터(끝까지, 그다음 앞쪽) 아직 안 만든 것을 먼저 변환하게 순서를 다시 짠다."""
        if not self.frames:
            return
        f = max(0, min(len(self.frames) - 1, int(frame)))
        u0 = self._uidx[self.frames[f]]
        with self._lock:
            n = len(self.uniq)
            self._todo = deque(u for u in (list(range(u0, n)) + list(range(0, u0))) if not self._ready[u])

    def pause(self, on: bool):
        self._paused = bool(on)

    def _next(self) -> int | None:
        with self._lock:
            return self._todo.popleft() if self._todo else None

    def _work(self):
        _lower_thread_priority()
        while not self._stop and not self.error:
            if self._paused:
                time.sleep(0.05)
                continue
            u = self._next()
            if u is None:
                return
            try:
                clipped = convert_frame(self.uniq[u], self.folder / f"fr_{u:06d}.ppm", self.level, self.probe.exr)
            except Exception as e:  # noqa: BLE001
                if not self._stop:
                    self.error = f"{self.uniq[u].name}: {type(e).__name__} {e}"
                return
            if self._stop:
                return
            try:
                sz = (self.folder / f"fr_{u:06d}.ppm").stat().st_size
            except OSError:
                sz = 0
            with self._lock:
                self._ready[u] = 1
                self._ndone += 1
                self.bytes_done += sz
                self.clipped = self.clipped or clipped
                if self._ndone >= len(self.uniq):
                    self.t_done = time.monotonic()

    def write_list(self, path: Path) -> Path:
        """mpv mf 목록 파일(프레임 인덱스 순서, 누락 프레임은 직전 캐시 파일 반복)"""
        Path(path).write_text("\n".join(str(p) for p in self.cache_files) + "\n", encoding="utf-8")
        return Path(path)

    def stop(self, delete: bool = True):
        """변환을 멈추고(진행 중인 장 하나씩만 끝내고 돌아온다) 폴더를 지운다."""
        self._stop = True
        for t in self._threads:
            if t is not threading.current_thread():
                t.join(2.0)
        if delete:
            shutil.rmtree(self.folder, ignore_errors=True)


# ---------------- 청소 ----------------
def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        try:
            import ctypes

            k = ctypes.windll.kernel32
            h = k.OpenProcess(0x1000, False, pid)   # PROCESS_QUERY_LIMITED_INFORMATION
            if not h:
                return False
            code = ctypes.c_ulong()
            ok = k.GetExitCodeProcess(h, ctypes.byref(code))
            k.CloseHandle(h)
            return bool(ok) and code.value == 259    # STILL_ACTIVE
        except Exception:  # noqa: BLE001
            return True
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


def cleanup_stale(root: Path | None = None) -> int:
    """시작 때: 소유 프로세스가 없는(앱이 죽어서 남은) seqcache-* 폴더를 지운다. 지운 수."""
    root = Path(root) if root else cache_root()
    n = 0
    try:
        for d in root.iterdir():
            if not (d.is_dir() and d.name.startswith(PREFIX)):
                continue
            pid = 0
            try:
                pid = int((d / ".pid").read_text().strip())
            except (OSError, ValueError):
                pass
            if pid == os.getpid() or (pid and _pid_alive(pid)):
                continue
            shutil.rmtree(d, ignore_errors=True)
            n += 1
    except OSError:
        pass
    return n


def dir_bytes(folder: Path) -> int:
    t = 0
    try:
        for f in Path(folder).iterdir():
            try:
                t += f.stat().st_size
            except OSError:
                pass
    except OSError:
        pass
    return t
