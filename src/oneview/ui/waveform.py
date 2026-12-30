"""오디오 파형: 만들기(헤드리스 mpv 의 showwavespic)·디스크 캐시·배치·그리기.

- 파일 전체를 그림 한 장(PIC_W×PIC_H)으로 뽑아 열마다의 높이를 0~255 봉우리 값으로 줄여 둔다. 색·크기는 그릴 때 정한다.
- 캐시: 썸네일 폴더의 <cache_key>.wave(JSON). 뷰어와 탐색 화면이 같이 쓴다.
- 뷰어는 WaveStore(작업 스레드 1개)로, 탐색 화면은 thumbs 의 mpv 스레드에서 load() 를 부른다.
"""
from __future__ import annotations

import base64
import json
import locale
import threading
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QObject, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QImage, QPainter

from .. import decoders
from . import theme

PIC_W, PIC_H = 1600, 200
RATE = 8000                 # 모양만 보면 되므로 낮춰 읽는다(1시간 파일도 메모리 60MB 안쪽)
SHORT_RATE = 192000         # 아주 짧은 파일은 표본이 그림 폭보다 적어 안 그려진다 -> 높여서 한 번 더
TIMEOUT = 120.0
CACHE_VER = "-wave1"
GRAPH = ("[aid1]aresample={rate},aformat=channel_layouts=mono,"
         f"showwavespic=s={PIC_W}x{PIC_H}:colors=white:draw=full:filter=peak[vo]")
REST = "#66666e"            # 아직 안 지난 부분
MIN_FULL = (260, 180)       # 칸(논리 픽셀)이 이보다 작으면 아이콘만


@dataclass(frozen=True)
class Wave:
    peaks: bytes            # 열마다 0~255 (PIC_W 개)
    duration: float = 0.0
    codec: str = ""
    rate: int = 0
    channels: int = 0


# ---------------- 만들기·캐시 ----------------
def peaks_from_bgr0(data: bytes, w: int, h: int, stride: int) -> bytes:
    """검은 바탕에 흰 파형 그림 → 열마다 칠해진 높이(0~255)"""
    green = b"".join(data[y * stride + 1:y * stride + w * 4:4] for y in range(h))
    lit = green.translate(bytes(1 if v > 64 else 0 for v in range(256)))
    return bytes(min(255, round(lit[x::w].count(1) * 255 / h)) for x in range(w))


def generate(path: Path, cancelled=lambda: False) -> Wave | None:
    w = _render(path, RATE, cancelled)
    if w is None and not cancelled():
        w = _render(path, SHORT_RATE, cancelled)
    return w


def _render(path: Path, rate: int, cancelled) -> Wave | None:
    """파형 하나 만들기. 실패(소리 없음·깨진 파일·취소)면 None."""
    from .thumbs import _Loader

    try:
        locale.setlocale(locale.LC_NUMERIC, "C")
        import mpv

        m = mpv.MPV(vo="null", ao="null", pause="yes", terminal="no", hwdec="no", keep_open="yes",
                    aid="no", sid="no", audio_display="no", lavfi_complex=GRAPH.format(rate=rate),
                    **decoders.MPV_NO_SCRIPTS)
    except Exception:  # noqa: BLE001
        return None
    try:
        if not _Loader(m).load(path, "0", TIMEOUT, cancelled):
            return None
        r = m.command("screenshot-raw", "video")
        peaks = peaks_from_bgr0(bytes(r["data"]), int(r["w"]), int(r["h"]), int(r["stride"]))
        tr = next((t for t in (m.track_list or []) if t.get("type") == "audio"), {})
        return Wave(peaks, float(m.duration or 0.0), str(tr.get("codec") or ""),
                    int(tr.get("demux-samplerate") or 0), int(tr.get("demux-channel-count") or 0))
    except Exception:  # noqa: BLE001
        return None
    finally:
        try:
            m.terminate()
        except Exception:  # noqa: BLE001
            pass


def cache_file(path: Path) -> Path:
    from .thumbs import thumb_dir

    return thumb_dir() / f"{decoders.cache_key(path, CACHE_VER)}.wave"


def cache_read(path: Path) -> Wave | None:
    try:
        d = json.loads(cache_file(path).read_text())
        return Wave(base64.b64decode(d["peaks"]), float(d["duration"]), d["codec"], int(d["rate"]), int(d["channels"]))
    except (OSError, ValueError, KeyError, TypeError):
        return None


def cache_write(path: Path, w: Wave):
    try:
        f = cache_file(path)
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps({"peaks": base64.b64encode(w.peaks).decode(), "duration": w.duration,
                                 "codec": w.codec, "rate": w.rate, "channels": w.channels}))
    except OSError:
        pass


def load(path: Path, cancelled=lambda: False) -> Wave | None:
    w = cache_read(path)
    if w is None:
        w = generate(path, cancelled)
        if w is not None:
            cache_write(path, w)
    return w


class WaveStore(QObject):
    """뷰어용. get() 은 바로 돌아오고(없으면 None), 만들어지면 ready 를 보낸다."""

    ready = Signal()
    MAX = 32
    loader = staticmethod(load)     # (path, cancelled) -> 결과. 앨범 그림 저장소(coverart)가 바꿔 끼운다

    def __init__(self, parent=None):
        super().__init__(parent)
        self._mem: OrderedDict[tuple, Wave | None] = OrderedDict()   # None = 만들 수 없음
        self._queue: list[tuple] = []
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._stop = False

    @staticmethod
    def _key(path: Path) -> tuple:
        try:
            st = path.stat()
            return str(path), st.st_mtime_ns, st.st_size
        except OSError:
            return str(path), 0, 0

    def get(self, path: Path) -> Wave | None:
        key = self._key(path)
        with self._lock:
            if key in self._mem:
                return self._mem[key]
            if key not in self._queue and not self._stop:
                self._queue.append(key)
                del self._queue[:-4]        # 보이는 칸은 4개까지 — 지나간 파일은 만들지 않는다
                if self._thread is None:
                    self._thread = threading.Thread(target=self._run, name="oneview-wave", daemon=True)
                    self._thread.start()
        return None

    def _run(self):
        while True:
            with self._lock:
                if self._stop or not self._queue:
                    self._thread = None
                    return
                key = self._queue[-1]       # 가장 최근에 연 것부터
            w = self.loader(Path(key[0]), lambda: self._stop)
            with self._lock:
                if key in self._queue:
                    self._queue.remove(key)
                self._mem[key] = w
                while len(self._mem) > self.MAX:
                    self._mem.popitem(last=False)
            if not self._stop:
                self.ready.emit()

    def shutdown(self):
        self._stop = True
        t = self._thread
        if t is not None:
            t.join(3.0)


def clock(sec: float) -> str:
    """길이 표기 0:06 · 1:00:00"""
    h, rem = divmod(int(round(sec)), 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


# ---------------- 배치·좌표 ----------------
def layout(cell: QRectF) -> dict:
    """칸 안의 자리. {'icon'} 만 있으면 작은 칸, 아니면 icon·wave·name·info."""
    cx, cy = cell.center().x(), cell.center().y()
    if cell.width() < MIN_FULL[0] or cell.height() < MIN_FULL[1]:
        s = max(16.0, min(cell.width(), cell.height()) * 0.4)
        return {"icon": QRectF(cx - s / 2, cy - s / 2, s, s)}
    w = cell.width() * 0.86
    h = max(60.0, min(cell.height() * 0.42, 280.0))
    icon, gap, name_h, info_h = 40.0, 16.0, 22.0, 18.0
    top = cy - (icon + gap + h + gap + name_h + info_h) / 2
    wave = QRectF(cx - w / 2, top + icon + gap, w, h)
    return {"icon": QRectF(cx - icon / 2, top, icon, icon), "wave": wave,
            "name": QRectF(wave.left(), wave.bottom() + gap, w, name_h),
            "info": QRectF(wave.left(), wave.bottom() + gap + name_h, w, info_h)}


def pos_to_x(t: float, duration: float, rect: QRectF) -> float:
    f = t / duration if duration > 0 else 0.0
    return rect.left() + rect.width() * min(1.0, max(0.0, f))


def x_to_frac(x: float, rect: QRectF) -> float:
    return min(1.0, max(0.0, (x - rect.left()) / rect.width())) if rect.width() > 0 else 0.0


# ---------------- 그리기 ----------------
def bars(peaks: bytes, n: int) -> list[int]:
    """peaks 를 막대 n 개로(구간 최댓값)"""
    m = len(peaks)
    if not m or n <= 0:
        return []
    return [max(peaks[i * m // n:max(i * m // n + 1, (i + 1) * m // n)]) for i in range(n)]


def draw_wave(p: QPainter, r: QRectF, peaks: bytes, played_x: float, step: float = 3.0):
    """played_x 왼쪽 막대는 강조색. 가장 큰 소리가 높이를 채우게 맞춘다(무음은 가운데 가는 선)."""
    top = max(8, max(peaks, default=0))
    n = int(r.width() // step)
    on, off = QColor(theme.ACCENT), QColor(REST)
    p.save()
    p.setPen(Qt.NoPen)
    mid = r.center().y()
    for i, v in enumerate(bars(peaks, n)):
        x = r.left() + i * r.width() / n
        h = max(1.0, v / top * r.height())
        p.setBrush(on if x < played_x else off)
        p.drawRect(QRectF(x, mid - h / 2, max(1.0, step - 1.0), h))
    p.restore()


def thumb_image(w: Wave, width: int = 256, height: int = 192) -> QImage:
    img = QImage(width, height, QImage.Format_RGB32)
    img.fill(QColor("#1b1b1f"))
    p = QPainter(img)
    r = QRectF(12, height * 0.2, width - 24, height * 0.55)
    draw_wave(p, r, w.peaks, r.right() + 1, step=4.0)
    p.end()
    return img
