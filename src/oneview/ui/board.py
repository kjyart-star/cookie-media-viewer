"""레퍼런스 보드: 참고 이미지를 한 판에 자유롭게 늘어놓고 보는 화면(QGraphicsView 기반 무한 캔버스).

- 항목 = 이미지·영상·시퀀스의 대표 프레임 스틸(원본 해상도 한 변 최대 4096). 클립보드·스냅샷은 메모리 이미지(저장 시 `<이름>_assets/` 에 PNG).
- 표시는 단계별 축소본(256·512·1024·2048·4096) 캐시: 화면 배율에 맞는 단계만 백그라운드 스레드에서 만들고, 확대하면 원본(최대 4096)을 읽는다.
- 모든 변경은 QUndoStack 명령으로 쌓는다(이동·크기·회전·뒤집기·순서·정렬·추가·삭제).
- 저장 = `.cmvboard` JSON(항목별 경로·위치·크기·회전·뒤집기·z + 보기 상태 + 배경).
Qt 객체는 화면 스레드에서만 만지고, 이미지 읽기는 작업 스레드(daemonpool)에서 QImage 로만 한다.
"""
from __future__ import annotations

import html
import json
import math
import os
import shutil
import sys
import threading
import time
import uuid
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path

import shiboken6
from PySide6.QtCore import QEvent, QObject,QPointF, QRectF, QRunnable, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QBrush, QColor, QCursor, QFont, QGuiApplication, QImage, QImageReader, QPainter, QPainterPath, QPen, QPixmap,
    QPolygonF, QUndoCommand, QUndoStack,
)
from PySide6.QtWidgets import (
    QFileDialog, QGraphicsItem, QGraphicsScene, QGraphicsView, QHBoxLayout, QInputDialog, QLabel, QMenu, QMessageBox,
    QSizePolicy, QStyleOptionGraphicsItem, QToolButton, QVBoxLayout, QWidget,
)

from .. import decoders
from ..media import IMAGE_EXT, VIDEO_EXT, classify, detect_sequence, disp
from . import actions as AC
from . import board_draw as BDraw
from . import icons, theme, thumbs
from .board_popup import BoardPopup
from .daemonpool import DaemonPool
from .entries import Entry, list_entries
from .i18n import STR, tr
from .i18n_ja import STR as JA
from .i18n_zh import STR as ZH
from .settings import as_bool

CAP = 4096                                  # 원본 해상도 한 변 최대
LEVELS = (256, 512, 1024, 2048, 4096)       # 표시용 축소본 단계(긴 변 px)
QT_EXT = frozenset("jpg jpeg png bmp gif webp tif tiff tga ico".split())
FILE_EXT = ".cmvboard"
ROW_H = 360.0                               # 새 항목의 기본 높이(장면 단위)
BG_COLORS = {"dark": "#2b2b2f", "black": "#000000", "gray": "#808080"}
BG_ORDER = ("dark", "black", "gray")
ZOOM_MIN, ZOOM_MAX = 0.02, 32.0
HANDLE = 9                                  # 모서리 핸들 크기(화면 px)
RECENT_MAX = 10
MEMO_PX = 22                                # 메모 글자 크기(배율 1 일 때 장면 px)
MEMO_SIZE = (360, 220)
SCENE_HALF = 5_000_000.0

try:
    QImageReader.setAllocationLimit(0)      # 큰 이미지도 읽는다(기본 256MB 제한 해제)
except Exception:  # noqa: BLE001
    pass

FIND_WAIT = 1.5                     # 보드 그림이 있는지 기다리는 가장 긴 시간(초): 응답 없는 드라이브
PROBED: dict[str, set] = {}         # 되살리기가 작업 스레드에서 미리 확인해 둔 것: 보드 파일 -> 있는 경로


def _candidates(d: dict, base: Path) -> list[str]:
    """이 항목의 그림이 있을 수 있는 곳(앞의 것이 먼저). 디스크는 읽지 않는다"""
    if d.get("asset"):
        return [str(base / d["asset"])]
    out = [str(d.get("path") or ""), os.path.normpath(base / d["rel"]) if d.get("rel") else ""]
    return [c for c in out if c]


def find_files(rows, base: Path, wait: float = FIND_WAIT) -> set[str]:
    """보드 항목들의 후보 중 있는 것. 폴더마다 스레드 하나: 답이 없는 폴더는 wait 초 뒤 「없음」(경로는 저장에 남는다)"""
    folders: dict[str, list[str]] = {}
    for d in rows:
        try:
            for c in _candidates(d, base):
                folders.setdefault(os.path.dirname(c), []).append(c)
        except (TypeError, ValueError, AttributeError):
            continue
    found: set[str] = set()

    def look(paths):
        for p in paths:
            try:
                os.stat(p)
            except (OSError, ValueError):
                continue
            found.add(p)

    threads = [threading.Thread(target=look, args=(p,), name="oneview-board-find", daemon=True) for p in folders.values()]
    for t in threads:
        t.start()
    end = time.monotonic() + wait
    for t in threads:
        t.join(max(0.0, end - time.monotonic()))
    return set(found.copy())


def probe(path) -> None:
    """(작업 스레드) 보드 파일을 열기 전에 그림이 있는지 확인해 둔다: 열 때 화면 스레드가 기다리지 않게"""
    try:
        rows = json.loads(Path(path).read_text(encoding="utf-8")).get("items", [])
    except (OSError, ValueError, AttributeError):
        return
    PROBED[str(Path(path))] = find_files(rows, Path(path).parent)


def level_for(px: float) -> int:
    for lv in LEVELS:
        if lv >= px:
            return lv
    return LEVELS[-1]


def _cap(w: float, h: float) -> tuple[int, int]:
    k = min(1.0, CAP / max(w, h, 1))
    return max(1, round(w * k)), max(1, round(h * k))


def _to_long(img: QImage, L: int) -> QImage:
    if max(img.width(), img.height()) > L:
        img = img.scaled(L, L, Qt.KeepAspectRatio, Qt.SmoothTransformation)
    return img


def _prep(img: QImage) -> QImage:
    fmt = QImage.Format_ARGB32_Premultiplied if img.hasAlphaChannel() else QImage.Format_RGB32
    return img if img.format() == fmt else img.convertToFormat(fmt)


def _norm(deg: float) -> float:
    d = math.fmod(deg, 360.0)
    if d > 180:
        d -= 360
    elif d <= -180:
        d += 360
    return d


# ================= 순수 배치 계산(Qt 무관) =================
def flow_layout(sizes, max_w: float, gap: float = 10.0):
    """새로 올린 항목을 왼쪽→오른쪽, 줄바꿈으로 늘어놓는다. [(x, y)] 와 전체 (폭, 높이)"""
    out, x, y, rowh, wmax = [], 0.0, 0.0, 0.0, 0.0
    for w, h in sizes:
        if x > 0 and x + w > max_w:
            x, y, rowh = 0.0, y + rowh + gap, 0.0
        out.append((x, y))
        x += w + gap
        rowh = max(rowh, h)
        wmax = max(wmax, x - gap)
    return out, (wmax, y + rowh)


def pack_layout(ratios, h0: float, aspect: float = 1.6):
    """높이를 맞춰 줄 단위로 빈틈없이 채운다(마지막 줄 말고는 줄 끝을 같은 폭에 맞춘다).
    ratios = 폭/높이. 반환 [(x, y, w, h)] (원점 0,0 기준)"""
    n = len(ratios)
    if n == 0:
        return []
    total = sum(ratios) * h0
    wt = max(max(ratios) * h0, math.sqrt(total * h0 * aspect))
    rows, cur, curw = [], [], 0.0
    for i, r in enumerate(ratios):
        w = r * h0
        if cur and curw + w > wt and (curw + w - wt) >= (wt - curw):
            rows.append(cur)
            cur, curw = [], 0.0
        cur.append(i)
        curw += w
    rows.append(cur)
    out = [None] * n
    y = 0.0
    for ri, row in enumerate(rows):
        sw = sum(ratios[i] for i in row)
        h = wt / sw
        if ri == len(rows) - 1 and h > h0 * 1.25:
            h = h0
        x = 0.0
        for i in row:
            w = ratios[i] * h
            out[i] = (x, y, w, h)
            x += w
        y += h
    return out


def grid_layout(n: int, cell: float, gap: float = 12.0):
    """n 개를 정사각 칸(cell)의 격자에. 반환 [(칸 중심 x, 칸 중심 y)] 와 열 수"""
    cols = max(1, math.ceil(math.sqrt(n)))
    return [((i % cols) * (cell + gap) + cell / 2, (i // cols) * (cell + gap) + cell / 2) for i in range(n)], cols


# ================= 이미지 원천·읽기 =================
@dataclass(eq=False)
class Src:
    key: str
    path: Path | None
    kind: str                       # image | video | seq
    mem: QImage | None = None       # 클립보드·스냅샷(원본 파일 없음)


def file_src(path: Path, kind: str) -> Src:
    try:
        mt = path.stat().st_mtime_ns
    except OSError:
        mt = 0
    return Src(f"{path}|{mt}", path, kind)


class PixCache:
    """(원천 키, 단계) → QPixmap. 바이트 한도를 넘으면 오래 안 쓴 것부터 버린다."""

    LIMIT = 700 * 1024 * 1024

    def __init__(self):
        self.d: OrderedDict = OrderedDict()
        self.bytes = 0

    def put(self, key, level, pm: QPixmap):
        k = (key, level)
        old = self.d.pop(k, None)
        if old is not None:
            self.bytes -= old.width() * old.height() * 4
        self.d[k] = pm
        self.bytes += pm.width() * pm.height() * 4
        while self.bytes > self.LIMIT and len(self.d) > 1:
            _k, v = self.d.popitem(last=False)
            self.bytes -= v.width() * v.height() * 4

    def best(self, key, want: int):
        """(그림, 정확히 want 단계인가). 없으면 (None, False). want 이상 중 가장 작은 것, 없으면 가장 큰 것."""
        pm = self.d.get((key, want))
        if pm is not None:
            self.d.move_to_end((key, want))
            return pm, True
        have = [lv for lv in LEVELS if (key, lv) in self.d]
        if not have:
            return None, False
        up = [lv for lv in have if lv >= want]
        lv = min(up) if up else max(have)
        self.d.move_to_end((key, lv))
        return self.d[(key, lv)], False

    def has(self, key) -> bool:
        return any((key, lv) in self.d for lv in LEVELS)

    def drop(self, keys):
        for k in [k for k in self.d if k[0] in keys]:
            v = self.d.pop(k)
            self.bytes -= v.width() * v.height() * 4

    def clear(self):
        self.d.clear()
        self.bytes = 0


class _Job(QRunnable):
    def __init__(self, loader, src: Src, level: int):
        super().__init__()
        self.ld, self.src, self.level = loader, src, level

    def run(self):
        try:
            img, nat = self.ld.decode(self.src, self.level)
        except Exception:  # noqa: BLE001
            img, nat = None, None
        try:
            self.ld.done.emit(self.src.key, self.level, img, nat)
        except RuntimeError:            # 앱이 먼저 끝났다
            pass


class BoardLoader(QObject):
    """백그라운드 이미지 읽기. request(src, level) → done(key, level, QImage|None, (원본 w, h)|None) 신호."""

    done = Signal(str, int, object, object)
    duration = Signal(str, float)      # 영상 읽기에서 알게 된 길이(경로, 초)

    def __init__(self):
        super().__init__()
        self.pool = DaemonPool(3)
        self._inflight: set = set()
        self._full: OrderedDict = OrderedDict()
        self._flock = threading.Lock()
        self.stats = {"jobs": 0, "mpv": 0}
        self.done.connect(self._finished)

    def _finished(self, key, level, _img, _nat):
        self._inflight.discard((key, level))

    def request(self, src: Src, level: int):
        k = (src.key, level)
        if k in self._inflight:
            return
        self._inflight.add(k)
        self.stats["jobs"] += 1
        self.pool.start(_Job(self, src, level))

    def pending(self) -> int:
        return len(self._inflight)

    # ---- 스레드에서 ----
    def decode(self, src: Src, level: int):
        if src.mem is not None:
            m = src.mem
            return _prep(_to_long(m, level)), (m.width(), m.height())
        p = src.path
        ext = p.suffix.lower().lstrip(".")
        if ext in QT_EXT:
            r = QImageReader(str(p))
            r.setAutoTransform(True)
            sz = r.size()
            if sz.isValid() and sz.width() > 0 and sz.height() > 0:
                w, h = sz.width(), sz.height()
                long_ = max(w, h)
                target = min(level, long_)
                if target < long_:
                    k = target / long_
                    r.setScaledSize(QSize(max(1, round(w * k)), max(1, round(h * k))))
                img = r.read()
                if not img.isNull():
                    if w != h and (img.width() > img.height()) != (w > h):
                        w, h = h, w          # EXIF 회전으로 가로세로가 바뀐 그림
                    return _prep(_to_long(img, target)), _cap(w, h)
        full = self._get_full(src)
        if full is None:
            return None, None
        return _prep(_to_long(full, level)), (full.width(), full.height())

    def _get_full(self, src: Src) -> QImage | None:
        """원본(최대 4096)을 한 번 풀어 둔다(Qt 가 못 여는 것: 영상·EXR·RAW·HEIC·PSD…). 최근 3장만 메모리에."""
        with self._flock:
            hit = self._full.get(src.key)
            if hit is not None:
                self._full.move_to_end(src.key)
                return hit
            p = src.path
            ext = p.suffix.lower().lstrip(".")
            q, img = p, None
            if ext in decoders.RAW_EXT or ext in decoders.HEIC_EXT or ext in decoders.PSD_EXT or ext in decoders.SVG_EXT:
                d = decoders.fallback_decode(p)
                if d is not None:
                    q = d
            if q.suffix.lower() == ".png":
                im = QImage(str(q))
                img = None if im.isNull() else im
            if img is None:
                self.stats["mpv"] += 1
                img = thumbs.grab_frame(q, "video" if src.kind == "video" else "image", CAP)
                if src.kind == "video":
                    d = thumbs.cached_duration(p)
                    if d:
                        self.duration.emit(str(p), d)
            if img is None and q is p:
                img = thumbs.decode_still(p, CAP)
            if img is None:
                return None
            img = _to_long(img, CAP)
            self._full[src.key] = img
            while len(self._full) > 3:
                self._full.popitem(last=False)
            return img


_loader: BoardLoader | None = None
_cache = PixCache()


def loader() -> BoardLoader:
    global _loader
    if _loader is None:
        _loader = BoardLoader()
    return _loader


def probe_size(path: Path) -> tuple[int, int] | None:
    """읽지 않고 크기만(Qt 리더·Pillow 헤더). 모르면 None(백그라운드 읽기에서 알게 된다)."""
    try:
        r = QImageReader(str(path))
        r.setAutoTransform(True)
        sz = r.size()
        if sz.isValid() and sz.width() > 0:
            w, h = sz.width(), sz.height()
            return _cap(w, h)
    except Exception:  # noqa: BLE001
        pass
    if path.suffix.lower() in (".heic", ".heif", ".psd", ".psb"):
        try:
            from PIL import Image

            if path.suffix.lower() in (".heic", ".heif"):
                import pillow_heif

                pillow_heif.register_heif_opener()
            with Image.open(path) as im:
                return _cap(*im.size)
        except Exception:  # noqa: BLE001
            return None
    return None


def fmt_dur(sec: float) -> str:
    """길이 표시: 0:12 / 1:05:09"""
    s = int(round(sec))
    h, m = divmod(s // 60, 60)
    return f"{h}:{m:02d}:{s % 60:02d}" if h else f"{m}:{s % 60:02d}"


# ================= 항목 =================
class BoardItem(QGraphicsItem):
    """보드의 그림 하나. 중심이 (0,0) 인 국소 좌표, pos = 중심, sc = 원본 대비 배율, 회전은 중심 기준."""

    def __init__(self, board, src: Src, nat: tuple[int, int], name: str, known: bool = True):
        super().__init__()
        self.board = board
        self.src = src
        self.nat = (max(1, int(nat[0])), max(1, int(nat[1])))
        self.nat_known = known
        self.name = name
        self.sc = 1.0
        self.fx = False
        self.fy = False
        self.missing = False
        self.kind = "image"                  # image | video | seq (seq 는 대표 프레임 한 장)
        self.dur = 0.0                       # 영상 길이(초). 0 = 아직 모름 → 배지만. 파일에 "dur" 로 덤(없어도 열린다)
        self.saved_path: str | None = None   # 없어진 파일의 원래 경로(저장 때 그대로 보존)
        self.asset: str | None = None        # 보드 옆 assets 폴더 안의 파일 이름(메모리 이미지·불러온 에셋)
        self.text = ""                       # 메모 항목(kind == "memo")의 글
        self.strokes: list = []              # 이 그림 위에서 시작한 획(board_draw.Stroke, 그림 좌표)
        self._ink_rect = QRectF()
        self.live = None                     # 긋는 중인 획
        self.ink_ver = 0
        self.ink_cache = BDraw.InkCache()
        self.setFlags(QGraphicsItem.ItemIsSelectable | QGraphicsItem.ItemIsMovable | QGraphicsItem.ItemUsesExtendedStyleOption)
        self.set_height(ROW_H)

    # ---- 붙은 획 ----
    def ink_changed(self, added=None):
        self.prepareGeometryChange()
        self.ink_ver += added is None
        self._ink_rect = self._ink_rect.united(added.rect()) if added is not None else BDraw.union_rect(self.strokes)
        self.update()

    def _ink_scale(self) -> tuple[float, float]:
        """획 좌표 → 항목 좌표 배율(뒤집기 포함)"""
        k = self.dims()[1] / BDraw.UNIT
        return (-k if self.fx else k), (-k if self.fy else k)

    # ---- 크기 ----
    def dims(self) -> tuple[float, float]:
        return self.nat[0] * self.sc, self.nat[1] * self.sc

    def set_height(self, h: float, max_w: float = 720.0):
        self.prepareGeometryChange()
        sc = h / self.nat[1]
        if self.nat[0] * sc > max_w:
            sc = max_w / self.nat[0]
        self.sc = sc
        self.update()

    def set_nat(self, nat: tuple[int, int]):
        """원본 크기를 뒤늦게 알았을 때: 보이는 높이는 그대로, 폭이 맞춰진다."""
        h = self.dims()[1]
        self.prepareGeometryChange()
        self.nat = (max(1, int(nat[0])), max(1, int(nat[1])))
        self.nat_known = True
        self.sc = h / self.nat[1]
        self.update()

    def frame_rect(self) -> QRectF:
        w, h = self.dims()
        return QRectF(-w / 2, -h / 2, w, h)

    def scene_rect(self) -> QRectF:
        """회전까지 반영한 장면 좌표의 바깥 사각형(그리기 여백 없이)"""
        return self.mapToScene(self.frame_rect()).boundingRect()

    def boundingRect(self) -> QRectF:
        r = self.frame_rect().adjusted(-1, -1, 1, 1)
        if self.strokes:                     # 그림 밖으로 나간 획이 잘리지 않게
            sx, sy = self._ink_scale()
            i = self._ink_rect
            r = r.united(QRectF(QPointF(i.left() * sx, i.top() * sy), QPointF(i.right() * sx, i.bottom() * sy)).normalized())
        return r

    def shape(self) -> QPainterPath:
        """클릭·사각형 선택은 그림 틀만(밖으로 나간 획은 대상이 아니다)"""
        p = QPainterPath()
        p.addRect(self.frame_rect())
        return p

    # ---- 상태(실행 취소용) ----
    def snap(self) -> tuple:
        return (round(self.pos().x(), 4), round(self.pos().y(), 4), round(self.sc, 6), round(self.rotation(), 4),
                self.fx, self.fy, self.zValue())

    def apply(self, st: tuple):
        x, y, sc, rot, fx, fy, z = st
        self.prepareGeometryChange()
        self.setPos(x, y)
        self.sc = sc
        self.setRotation(rot)
        self.fx, self.fy = fx, fy
        self.setZValue(z)
        self.update()

    def scale_about(self, anchor: QPointF, c0: QPointF, sc0: float, k: float):
        self.prepareGeometryChange()
        self.sc = sc0 * k
        self.setPos(anchor + (c0 - anchor) * k)
        self.update()

    # ---- 그리기 ----
    def paint(self, p: QPainter, opt: QStyleOptionGraphicsItem, widget=None):
        self._paint_body(p, opt, widget)
        if self.strokes:
            sx, sy = self._ink_scale()
            e = opt.exposedRect
            p.save()
            p.scale(sx, sy)
            seen = QRectF(QPointF(e.left() / sx, e.top() / sy), QPointF(e.right() / sx, e.bottom() / sy)).normalized()
            self.ink_cache.paint(p, self, widget, self._ink_rect, seen)
            p.restore()

    def _paint_body(self, p: QPainter, opt: QStyleOptionGraphicsItem, widget=None):
        r = self.frame_rect()
        if self.kind == "memo":
            self._paint_memo(p, r)
            return
        if self.missing:
            p.fillRect(r, QColor("#222226"))
            pen = QPen(QColor("#9a5a4a"), 2, Qt.DashLine)
            pen.setCosmetic(True)
            p.setPen(pen)
            p.drawRect(r)
            self._label(p, r, tr("board.missing") + "\n" + self.name, QColor("#d49a8a"))
            return
        lod = opt.levelOfDetailFromTransform(p.worldTransform())
        dpr = widget.devicePixelRatioF() if widget is not None else 1.0
        pm = self.board.pixmap_for(self, max(r.width(), r.height()) * lod * dpr)
        if pm is None:
            p.fillRect(r, QColor("#2a2a2f"))
            self._label(p, r, self.name, QColor(theme.FG_DIM))
            return
        if self.board.gray:
            pm = self.board.gray_pm(pm)
        p.save()
        p.setRenderHint(QPainter.SmoothPixmapTransform, True)
        if self.fx or self.fy:
            p.scale(-1.0 if self.fx else 1.0, -1.0 if self.fy else 1.0)
        p.drawPixmap(r, pm, QRectF(pm.rect()))
        p.restore()
        if self.kind == "video":
            self._paint_badge(p, r, lod)

    def _paint_badge(self, p: QPainter, r: QRectF, lod: float):
        """영상 표식: 왼쪽 아래(핸들과 겹치지 않게 안쪽)에 ▶ 와 길이. 화면 크기는 확대·축소와 무관하게 일정,
        항목이 작으면 배지만, 더 작으면 생략."""
        lod = max(lod, 1e-6)
        side = min(r.width(), r.height()) * lod        # 화면에서 보이는 짧은 변(px)
        if side < 34:
            return
        show_time = self.dur > 0 and side >= 90 and r.width() * lod >= 110
        h = 20.0
        txt = fmt_dur(self.dur) if show_time else ""
        p.save()
        p.translate(r.left() + 14 / lod, r.bottom() - 14 / lod)
        p.scale(1 / lod, 1 / lod)
        f = QFont(p.font())
        f.setPixelSize(12)
        f.setBold(True)
        p.setFont(f)
        tw = p.fontMetrics().horizontalAdvance(txt) if txt else 0
        w = 26.0 + (tw + 6 if txt else 0)
        box = QRectF(0, -h, w, h)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(0, 0, 0, 175))
        p.drawRoundedRect(box, 5, 5)
        p.setBrush(QColor(255, 255, 255, 235))
        cx, cy = 12.0, -h / 2
        p.drawPolygon(QPolygonF([QPointF(cx - 3.5, cy - 5), QPointF(cx - 3.5, cy + 5), QPointF(cx + 5, cy)]))
        if txt:
            p.setPen(QColor(255, 255, 255, 240))
            p.drawText(QRectF(22, -h, tw + 6, h), Qt.AlignVCenter | Qt.AlignLeft, txt)
        p.restore()

    def _paint_memo(self, p: QPainter, r: QRectF):
        p.save()
        p.fillRect(r, QColor("#f2e394"))
        p.setClipRect(r)
        f = QFont(p.font())
        f.setPixelSize(max(6, int(MEMO_PX * self.sc)))
        p.setFont(f)
        p.setPen(QColor("#2a2412") if self.text else QColor(0, 0, 0, 90))
        pad = 12 * self.sc
        p.drawText(r.adjusted(pad, pad, -pad, -pad), Qt.AlignTop | Qt.AlignLeft | Qt.TextWordWrap,
                   self.text or tr("board.memo.empty"))
        p.restore()

    def _label(self, p: QPainter, r: QRectF, text: str, col: QColor):
        p.save()
        f = QFont(p.font())
        f.setPixelSize(max(8, int(min(r.width(), r.height()) / 9)))
        p.setFont(f)
        p.setPen(col)
        p.drawText(r.adjusted(8, 8, -8, -8), Qt.AlignCenter | Qt.TextWordWrap, text)
        p.restore()


# ================= 실행 취소 명령 =================
class StateCmd(QUndoCommand):
    def __init__(self, text: str, rows: list):
        super().__init__(text)
        self.rows = rows            # [(item, before, after)]

    def redo(self):
        for it, _b, a in self.rows:
            it.apply(a)

    def undo(self):
        for it, b, _a in self.rows:
            it.apply(b)


class AddCmd(QUndoCommand):
    def __init__(self, board, items, text: str, remove: bool = False):
        super().__init__(text)
        self.b, self.items, self.remove = board, list(items), remove

    def _add(self):
        for it in self.items:
            if it.scene() is None:
                self.b.scene.addItem(it)
        self.b.scene.clearSelection()
        for it in self.items:
            it.setSelected(True)
        self.b._after_change()

    def _del(self):
        for it in self.items:
            if it.scene() is not None:
                self.b.scene.removeItem(it)
        self.b._after_change()

    def redo(self):
        (self._del if self.remove else self._add)()

    def undo(self):
        (self._add if self.remove else self._del)()


class CallCmd(QUndoCommand):
    def __init__(self, text: str, redo, undo):
        super().__init__(text)
        self._r, self._u = redo, undo

    def redo(self):
        self._r()

    def undo(self):
        self._u()


# ================= 보기 =================
class BoardView(QGraphicsView):
    def __init__(self, board: "Board"):
        super().__init__(board.scene)
        self.board = board
        self.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        self.setViewportUpdateMode(QGraphicsView.FullViewportUpdate)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setDragMode(QGraphicsView.RubberBandDrag)
        self.setTransformationAnchor(QGraphicsView.NoAnchor)
        self.setResizeAnchor(QGraphicsView.AnchorViewCenter)
        self.setFrameShape(QGraphicsView.NoFrame)
        self.setAcceptDrops(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setMouseTracking(True)
        self.setContextMenuPolicy(Qt.DefaultContextMenu)
        self.setSceneRect(-SCENE_HALF, -SCENE_HALF, 2 * SCENE_HALF, 2 * SCENE_HALF)
        self.centerOn(0, 0)
        self._space = False
        self._pan = None
        self._press: dict | None = None      # 이동 시작 때 선택 항목들의 상태
        self._h: dict | None = None          # 핸들 끌기 상태
        self._ink = None                     # 그리기·지우개 끌기(board_draw.Gesture)

    # ---- 그리기 ----
    def ink_cursor(self):
        key = (BDraw.PREFS["tool"], BDraw.PREFS["width"], BDraw.PREFS["color"], self.devicePixelRatioF())
        if getattr(self, "_cursor_key", None) != key:
            self._cursor_key, self._cursor = key, BDraw.brush_cursor(key[3])
        return self._cursor

    def refresh_cursor(self):
        if self._pan is not None:
            self.viewport().setCursor(Qt.ClosedHandCursor)
        elif self._space:
            self.viewport().setCursor(Qt.OpenHandCursor)
        elif self.board.drawing:
            self.viewport().setCursor(self.ink_cursor())
        else:
            self.viewport().unsetCursor()

    def _ink_press(self, pos: QPointF, pressure=None):
        if self._ink is None and self._pan is None:
            self._ink = BDraw.Gesture(self.board, pos, pressure)
            self.viewport().update()

    def _ink_move(self, pos: QPointF, pressure, mods):
        self._ink.move(pos, pressure, bool(mods & Qt.ShiftModifier))
        self.viewport().update()

    def finish_ink(self):
        """끌던 획·지우개를 지금 자리에서 끝낸다(실행 취소에 쌓는다)"""
        g, self._ink = self._ink, None
        if g is not None:
            g.finish()
            self.viewport().update()

    def viewportEvent(self, e):
        # 태블릿 펜: 필압을 받는다. 받아 두면 Qt 가 같은 입력을 마우스로 또 보내지 않는다
        if e.type() in BDraw.TABLET_EVENTS and self.board.drawing:
            t = e.type()
            if t == QEvent.TabletPress and e.button() == Qt.LeftButton and not self._space:
                self.setFocus()
                self._ink_press(e.position(), BDraw.event_pressure(e))
            elif t == QEvent.TabletMove and self._ink is not None:
                self._ink_move(e.position(), BDraw.event_pressure(e), e.modifiers())
            elif t == QEvent.TabletRelease and self._ink is not None:
                self.finish_ink()
            else:
                e.ignore()              # 펜의 다른 단추·Space 끌기는 마우스로 다시 온다
                return False
            e.accept()
            return True
        return super().viewportEvent(e)

    # ---- 확대·이동 ----
    @property
    def zoom(self) -> float:
        return self.transform().m11()

    def set_zoom(self, z: float, anchor: QPointF | None = None):
        z = max(ZOOM_MIN, min(ZOOM_MAX, z))
        f = z / self.zoom
        if abs(f - 1) < 1e-9:
            return
        pos = (anchor if anchor is not None else QPointF(self.viewport().rect().center())).toPoint()
        old = self.mapToScene(pos)
        self.scale(f, f)
        d = self.mapToScene(pos) - old
        self.translate(d.x(), d.y())
        self.board._view_changed()

    def fit_rect(self, r: QRectF, margin: float = 0.84):
        if r.isEmpty():
            self.resetTransform()
            self.centerOn(0, 0)
        else:
            vw, vh = max(1, self.viewport().width()), max(1, self.viewport().height())
            z = max(ZOOM_MIN, min(ZOOM_MAX, min(vw / r.width(), vh / r.height()) * margin))
            self.resetTransform()
            self.scale(z, z)
            self.centerOn(r.center())
        self.board._view_changed()

    def center_scene(self) -> QPointF:
        return self.mapToScene(self.viewport().rect().center())

    def wheelEvent(self, e):
        dy = e.angleDelta().y() or e.pixelDelta().y()
        if dy:
            self.set_zoom(self.zoom * (1.0016 ** dy), e.position())
        e.accept()

    # ---- 핸들 ----
    def _handles(self) -> dict[str, QPointF]:
        sel = self.board.selected()
        if not sel:
            return {}
        vt = self.viewportTransform()
        if len(sel) == 1:
            it = sel[0]
            r = it.frame_rect()
            pts = {"tl": r.topLeft(), "tr": r.topRight(), "br": r.bottomRight(), "bl": r.bottomLeft()}
            out = {k: vt.map(it.mapToScene(v)) for k, v in pts.items()}
            top = vt.map(it.mapToScene(QPointF(0, -r.height() / 2)))
            ctr = vt.map(it.mapToScene(QPointF(0, 0)))
            d = top - ctr
            n = math.hypot(d.x(), d.y()) or 1.0
            out["rot"] = top + QPointF(d.x() / n * 26, d.y() / n * 26)
            return out
        r = self.board.sel_rect(sel)
        return {"tl": vt.map(r.topLeft()), "tr": vt.map(r.topRight()), "br": vt.map(r.bottomRight()),
                "bl": vt.map(r.bottomLeft())}

    def _hit_handle(self, pos: QPointF) -> str | None:
        for name, pt in self._handles().items():
            rad = HANDLE if name == "rot" else HANDLE * 0.8
            if abs(pos.x() - pt.x()) <= rad and abs(pos.y() - pt.y()) <= rad:
                return name
        return None

    _OPP = {"tl": "br", "br": "tl", "tr": "bl", "bl": "tr"}

    def _begin_handle(self, name: str, pos: QPointF):
        items = self.board.selected()
        h = {"name": name, "items": items, "before": {i: i.snap() for i in items}}
        if name == "rot":
            it = items[0]
            c = it.pos()
            m = self.mapToScene(pos.toPoint())
            h.update(c=c, a0=math.atan2(m.y() - c.y(), m.x() - c.x()), r0=it.rotation())
        else:
            if len(items) == 1:
                it = items[0]
                r = it.frame_rect()
                loc = {"tl": r.topLeft(), "tr": r.topRight(), "br": r.bottomRight(), "bl": r.bottomLeft()}
                a0, p0 = it.mapToScene(loc[self._OPP[name]]), it.mapToScene(loc[name])
            else:
                r = self.board.sel_rect(items)
                loc = {"tl": r.topLeft(), "tr": r.topRight(), "br": r.bottomRight(), "bl": r.bottomLeft()}
                a0, p0 = loc[self._OPP[name]], loc[name]
            kmin = max(24.0 / max(max(i.dims()), 1.0) for i in items)
            h.update(a0=a0, p0=p0, c0={i: QPointF(i.pos()) for i in items}, s0={i: i.sc for i in items}, kmin=kmin)
        self._h = h

    def _drag_handle(self, pos: QPointF, mods):
        h = self._h
        m = self.mapToScene(pos.toPoint())
        if h["name"] == "rot":
            it = h["items"][0]
            ang = math.atan2(m.y() - h["c"].y(), m.x() - h["c"].x())
            new = h["r0"] + math.degrees(ang - h["a0"])
            if mods & Qt.ShiftModifier:
                new = round(new / 15.0) * 15.0
            it.setRotation(_norm(new))
            it.update()
        else:
            a0, p0 = h["a0"], h["p0"]
            v = p0 - a0
            den = v.x() ** 2 + v.y() ** 2 or 1.0
            k = max(h["kmin"], ((m.x() - a0.x()) * v.x() + (m.y() - a0.y()) * v.y()) / den)
            for it in h["items"]:
                it.scale_about(a0, h["c0"][it], h["s0"][it], k)
        self.viewport().update()

    def _end_handle(self):
        h, self._h = self._h, None
        rows = [(i, h["before"][i], i.snap()) for i in h["items"] if h["before"][i] != i.snap()]
        if rows:
            self.board.undo.push(StateCmd(tr("board.cmd.rotate" if h["name"] == "rot" else "board.cmd.resize"), rows))

    # ---- 마우스 ----
    def mousePressEvent(self, e):
        self.setFocus()
        pos = e.position()
        if e.button() == Qt.MiddleButton or (e.button() == Qt.LeftButton and self._space):
            self._pan = (pos, self.horizontalScrollBar().value(), self.verticalScrollBar().value())
            self.viewport().setCursor(Qt.ClosedHandCursor)
            e.accept()
            return
        if self.board.drawing and e.button() == Qt.LeftButton:
            self._ink_press(pos)
            e.accept()
            return
        if e.button() == Qt.LeftButton:
            hn = self._hit_handle(pos)
            if hn:
                self._begin_handle(hn, pos)
                e.accept()
                return
            it = self.itemAt(pos.toPoint())
            if it is not None and (e.modifiers() & (Qt.ShiftModifier | Qt.ControlModifier | Qt.MetaModifier)):
                it.setSelected(not it.isSelected())
                self._press = None
                e.accept()
                return
            super().mousePressEvent(e)
            self._press = {i: i.snap() for i in self.board.selected()} if it is not None else None
            return
        super().mousePressEvent(e)

    def mouseMoveEvent(self, e):
        pos = e.position()
        if self._pan is not None:
            p0, hx, hy = self._pan
            d = pos - p0
            self.horizontalScrollBar().setValue(int(hx - d.x()))
            self.verticalScrollBar().setValue(int(hy - d.y()))
            self.board._view_changed()
            e.accept()
            return
        if self._h is not None:
            self._drag_handle(pos, e.modifiers())
            e.accept()
            return
        if self.board.drawing:
            if self._ink is not None:
                self._ink_move(pos, None, e.modifiers())
            else:
                self.refresh_cursor()
            e.accept()
            return
        if not e.buttons():
            hn = self._hit_handle(pos)
            cur = {"rot": Qt.PointingHandCursor, "tl": Qt.SizeFDiagCursor, "br": Qt.SizeFDiagCursor,
                   "tr": Qt.SizeBDiagCursor, "bl": Qt.SizeBDiagCursor}.get(hn)
            if cur is not None:
                self.viewport().setCursor(cur)
            elif self._space:
                self.viewport().setCursor(Qt.OpenHandCursor)
            else:
                self.viewport().unsetCursor()
        super().mouseMoveEvent(e)
        self.viewport().update()

    def mouseReleaseEvent(self, e):
        if self._pan is not None:
            self._pan = None
            self.refresh_cursor()
            e.accept()
            return
        if self.board.drawing:
            if e.button() == Qt.LeftButton:
                self.finish_ink()
            e.accept()
            return
        if self._h is not None:
            self._end_handle()
            e.accept()
            return
        super().mouseReleaseEvent(e)
        press, self._press = self._press, None
        if press:
            rows = [(i, b, i.snap()) for i, b in press.items() if i.scene() is not None and b != i.snap()]
            if rows:
                self.board.undo.push(StateCmd(tr("board.cmd.move"), rows))
        self.viewport().update()

    def mouseDoubleClickEvent(self, e):
        if self.board.drawing:           # 빠르게 두 번 = 점 두 개(팝업을 열지 않는다)
            self.mousePressEvent(e)
            return
        it = self.itemAt(e.position().toPoint())
        if e.button() == Qt.LeftButton and it is not None and self._hit_handle(e.position()) is None:
            if it.kind == "memo":
                self.board.edit_memo(it)
            else:
                self.board.open_popup(it)
            e.accept()
            return
        super().mouseDoubleClickEvent(e)

    def keyPressEvent(self, e):
        if e.key() == Qt.Key_Space and not e.isAutoRepeat():
            self._space = True
            self.viewport().setCursor(Qt.OpenHandCursor)
            e.accept()
            return
        e.ignore()      # 나머지는 메인 창의 단축키 처리로

    def keyReleaseEvent(self, e):
        if e.key() == Qt.Key_Space and not e.isAutoRepeat():
            self._space = False
            if self._pan is None:
                self.refresh_cursor()
            e.accept()
            return
        e.ignore()

    def focusOutEvent(self, e):
        self._space = False
        self.finish_ink()
        super().focusOutEvent(e)

    # ---- 끌어다 놓기 ----
    def dragEnterEvent(self, e):
        md = e.mimeData()
        if md.hasUrls() or md.hasImage():
            e.acceptProposedAction()

    def dragMoveEvent(self, e):
        e.acceptProposedAction()

    def dropEvent(self, e):
        md = e.mimeData()
        at = self.mapToScene(e.position().toPoint())
        if self.board.drop_mime(md, at):
            e.acceptProposedAction()

    def contextMenuEvent(self, e):
        it = None if self.board.drawing else self.itemAt(e.pos())     # 그리는 동안은 선택을 바꾸지 않는다
        if it is not None and not it.isSelected():
            self.board.scene.clearSelection()
            it.setSelected(True)
        self.board.context_menu(self.mapToGlobal(e.pos()), it)

    # ---- 위 덮개(선택 테두리·핸들·안내) ----
    def drawForeground(self, p: QPainter, rect):
        b = self.board
        p.save()
        p.resetTransform()
        vt = self.viewportTransform()
        sel = b.selected()
        pen = QPen(QColor(theme.SELECT_LINE), 1.5)
        for it in sel:
            p.setPen(pen)
            p.setBrush(Qt.NoBrush)
            p.drawPolygon(vt.map(it.mapToScene(it.frame_rect())))
        hs = {} if b.drawing else self._handles()
        if len(sel) > 1:
            r = b.sel_rect(sel)
            p.setPen(QPen(QColor(theme.SELECT_LINE), 1, Qt.DashLine))
            p.drawPolygon(vt.map(QPolygonF(r)))
        for name, pt in hs.items():
            p.setPen(QPen(QColor(theme.ACCENT), 1.5))
            p.setBrush(QBrush(QColor("#ffffff")))
            if name == "rot":
                p.drawEllipse(pt, 6, 6)
            else:
                p.drawRect(QRectF(pt.x() - HANDLE / 2, pt.y() - HANDLE / 2, HANDLE, HANDLE))
        if len(sel) == 1 and "rot" in hs:
            top = vt.map(sel[0].mapToScene(QPointF(0, -sel[0].frame_rect().height() / 2)))
            p.setPen(QPen(QColor(theme.ACCENT), 1))
            p.drawLine(top, hs["rot"])
        if not b.scene.items() and self._ink is None:
            f = QFont(p.font())
            f.setPixelSize(15)
            p.setFont(f)
            p.setPen(QColor(255, 255, 255, 120))
            key = "⌘V" if sys.platform == "darwin" else "Ctrl+V"
            p.drawText(self.viewport().rect().adjusted(40, 40, -40, -40), Qt.AlignCenter | Qt.TextWordWrap,
                       tr("board.hint", key=key))
        p.restore()


# ================= 보드 위젯 =================
def _tb(text="", checkable=False) -> QToolButton:
    b = QToolButton()
    b.setObjectName("textbtn")
    b.setText(text)
    b.setCheckable(checkable)
    b.setFocusPolicy(Qt.NoFocus)
    b.setFixedHeight(24)
    return b


def cmd_name(text: str) -> str:
    """실행 취소에 쌓을 때의 언어로 적힌 동작 이름 → 지금 언어(언어를 바꿔도 풍선에 옛 말이 남지 않게)"""
    for k, v in STR.items():
        if k.startswith("board.cmd.") and text in (*v, JA.get(k), ZH.get(k)):
            return tr(k)
    return text


class Board(QWidget):
    openRequested = Signal(object)          # BoardItem (더블클릭·「뷰어로 열기」)
    compareRequested = Signal(list)         # [BoardItem] 2~4
    changed = Signal()                      # 제목·변경 표시가 바뀜
    message = Signal(str)
    topToggled = Signal(bool)
    newRequested = Signal()                 # 「새 보드」: 탭 컨테이너가 새 탭으로
    openFileRequested = Signal(object)      # 「열기…」에서 고른 Path: 어느 탭에 열지는 탭 컨테이너가

    def __init__(self, cfg=None, parent=None):
        super().__init__(parent)
        self.setObjectName("board")
        self.cfg = cfg
        self.scene = QGraphicsScene(self)
        self.undo = QUndoStack(self)
        self.drawing = False                 # 「그리기」 켜짐
        self.ink = BDraw.InkLayer(self.scene)   # 빈 곳에서 시작한 획
        BDraw.load_prefs(cfg)
        self.view = BoardView(self)
        self.loader = loader()
        self.cache = _cache
        self.path: Path | None = None
        self.bg = "dark"
        self.gray = False
        self.popup: BoardPopup | None = None
        self._batches: list[dict] = []
        self._gray_cache: OrderedDict = OrderedDict()
        self.ask_save = self._ask_save
        self.loader.done.connect(self._on_loaded)
        self.loader.duration.connect(self._on_duration)
        self.scene.selectionChanged.connect(self._sel_changed)
        # 보드가 파괴될 때 QUndoStack 소멸자도 신호를 보낸다(그때 scene 은 이미 없다)
        self.undo.cleanChanged.connect(lambda _c: shiboken6.isValid(self.scene) and self.changed.emit())
        self.undo.indexChanged.connect(lambda _i: shiboken6.isValid(self.scene) and self._after_change())

        # ---- 조작 줄(캔버스 위에는 아무것도 띄우지 않고, 꼭 필요한 것만 위쪽 한 줄. 나머지는 우클릭 메뉴) ----
        self.b_new_board, self.b_open_board, self.b_save = _tb(), _tb(), _tb()
        self.b_fit, self.b_fit_sel = _tb(), _tb()
        self.b_arrange = _tb()
        self.b_arrange.setPopupMode(QToolButton.InstantPopup)
        self.menu_arrange = QMenu(self.b_arrange)
        self.b_arrange.setMenu(self.menu_arrange)
        for aid, fn in (("board_pack", self.arrange_pack), ("board_grid", self.arrange_grid),
                        ("board_same_h", self.same_height), ("board_same_w", self.same_width)):
            self.menu_arrange.addAction(AC.BY_ID[aid].name, fn).setData(aid)
        self._top = False
        self.lbl_stats = QLabel()
        self.lbl_stats.setObjectName("brcount")
        self.b_new_board.clicked.connect(lambda _c=False: self.newRequested.emit())
        self.b_open_board.clicked.connect(self.open_dialog)
        self.b_save.clicked.connect(self.save)
        self.b_fit.clicked.connect(self.fit_all)
        self.b_fit_sel.clicked.connect(self.fit_selection)
        self.b_undo, self.b_redo, self.b_draw = _tb(), _tb(), _tb(checkable=True)
        for b, name in ((self.b_undo, "undo"), (self.b_redo, "redo"), (self.b_draw, "pen")):
            b.setIcon(icons.icon(name))
            b.setIconSize(QSize(18, 18))
        self.b_draw.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.b_undo.clicked.connect(lambda _c=False: self.step_undo())
        self.b_redo.clicked.connect(lambda _c=False: self.step_redo())
        self.b_draw.clicked.connect(self.set_draw)
        self.drawbar = BDraw.DrawBar(self)
        self.drawbar.hide()
        self.lbl_stats.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)     # 좁으면 개수 글자부터 줄인다
        self.lbl_stats.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        row1 = QHBoxLayout()
        row1.setContentsMargins(10, 6, 10, 6)
        row1.setSpacing(2)
        for w in (self.b_new_board, self.b_open_board, self.b_save):
            row1.addWidget(w)
        row1.addSpacing(10)
        for w in (self.b_undo, self.b_redo):
            row1.addWidget(w)
        row1.addSpacing(10)
        for w in (self.b_fit, self.b_fit_sel, self.b_arrange):
            row1.addWidget(w)
        row1.addSpacing(10)
        row1.addWidget(self.b_draw)
        row1.addWidget(self.lbl_stats, 1)
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)
        v.addLayout(row1)
        v.addWidget(self.drawbar)
        v.addWidget(self.view, 1)
        self.set_bg("dark")
        self.retranslate()
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)   # 조작 줄의 최소 폭이 창의 최소 폭(영상 크기에 맞추기)을 키우지 않게

    # ================= 글·풍선 =================
    def retranslate(self):
        T = AC.tip
        for b, k, t in ((self.b_new_board, "board_new", "act.board_new"), (self.b_open_board, "board_open", "board.open"), (self.b_save, "board_save", "board.save"),
                        (self.b_fit, "board_fit", "board.fit"), (self.b_fit_sel, "board_fit_sel", "board.fit_sel"),
                        (self.b_arrange, "board_pack", "board.arrange")):
            b.setText(tr(t))
            b.setToolTip(T(k))
        for a in self.menu_arrange.actions():
            a.setText(AC.BY_ID[a.data()].name)
            a.setToolTip(T(a.data()))
        self.lbl_stats.setToolTip(T("board_stats"))
        self.b_draw.setText(tr("board.draw"))
        self.b_draw.setToolTip(T("board_draw"))
        self.drawbar.retranslate()
        self._sync_draw()
        self._sync_history()
        self._stats()
        self.view.viewport().update()

    # ================= 되돌리기·다시 하기 =================
    def step_undo(self):
        self.view.finish_ink()          # 끌던 중이면 그것부터 한 단계로 마무리
        self.undo.undo()

    def step_redo(self):
        self.view.finish_ink()
        self.undo.redo()

    def _sync_history(self):
        for b, aid, can, what in ((self.b_undo, "board_undo", self.undo.canUndo(), self.undo.undoText()),
                                  (self.b_redo, "board_redo", self.undo.canRedo(), self.undo.redoText())):
            b.setEnabled(can)
            tip = AC.tip(aid)
            if can and what:
                tip += f"<div style='white-space:nowrap'>{html.escape(cmd_name(what))}</div>"
            b.setToolTip(tip)

    # ================= 그리기 =================
    def set_draw(self, on: bool):
        on = bool(on)
        if on != self.drawing:
            self.view.finish_ink()
            self.drawing = on
            self.view.setDragMode(QGraphicsView.NoDrag if on else QGraphicsView.RubberBandDrag)
            self.view.refresh_cursor()
            self.view.viewport().update()
            self.changed.emit()         # 메뉴의 체크 표시
        self._sync_draw()

    def toggle_draw(self):
        self.set_draw(not self.drawing)

    def end_draw(self) -> bool:
        """Esc: 그리기 중이었으면 끝내고 True"""
        if not self.drawing:
            return False
        self.set_draw(False)
        return True

    def _set_pref(self, key: str, value):
        """도구·색·굵기: 고르면 그리기가 켜지고, 마지막 선택을 기억한다(모든 탭·창 공통)"""
        self.view.finish_ink()
        BDraw.PREFS[key] = value
        if self.cfg is not None:
            self.cfg.setValue(f"board_draw_{key}", value)
        self.set_draw(True)
        self.view.refresh_cursor()

    def set_tool(self, tool: str):
        self._set_pref("tool", tool)

    def set_color(self, i: int):
        if BDraw.PREFS["tool"] == "eraser":
            self._set_pref("tool", "pen")       # 지우개에서 색을 고르면 펜으로
        self._set_pref("color", i)

    def set_width(self, i: int):
        self._set_pref("width", max(0, min(2, i)))

    def step_width(self, d: int):
        self.set_width(BDraw.PREFS["width"] + d)

    def has_ink(self) -> bool:
        return bool(self.ink.strokes) or any(i.strokes for i in self.items())

    def clear_ink(self):
        """모두 지우기: 한 단계"""
        self.view.finish_ink()
        rows = []
        for o in (*self.items(), self.ink):
            rows += [(o, i, s) for i, s in reversed(list(enumerate(o.strokes)))]
        if rows:
            self.undo.push(BDraw.InkCmd(self, rows, False, tr("board.cmd.clear_ink")))

    def _sync_draw(self):
        self.b_draw.setChecked(self.drawing)
        self.drawbar.setVisible(self.drawing)
        self.drawbar.sync()

    def showEvent(self, e):
        super().showEvent(e)
        self.drawbar.sync()             # 다른 탭에서 바꾼 도구·색
        self.view.refresh_cursor()

    def _stats(self):
        n = len(self.items())
        m = len(self.selected())
        self.lbl_stats.setText(tr("board.stats", n=n, m=m, z=round(self.view.zoom * 100)))
        self.b_arrange.setEnabled(n > 0)
        self.b_fit.setEnabled(n > 0 or bool(self.ink.strokes))
        self.b_fit_sel.setEnabled(m >= 1)

    # ================= 상태 질의 =================
    def items(self) -> list[BoardItem]:
        return sorted((i for i in self.scene.items() if isinstance(i, BoardItem)), key=lambda i: i.zValue())

    def selected(self) -> list[BoardItem]:
        return sorted((i for i in self.scene.selectedItems() if isinstance(i, BoardItem)), key=lambda i: i.zValue())

    def targets(self) -> list[BoardItem]:
        """선택 항목, 없으면 전체"""
        return self.selected() or self.items()

    @staticmethod
    def sel_rect(items) -> QRectF:
        r = QRectF()
        for i in items:
            r = r.united(i.scene_rect())
        return r

    @property
    def dirty(self) -> bool:
        return not self.undo.isClean()

    def title(self) -> str:
        n = self.path.stem if self.path else tr("board.untitled")
        return disp(n) + (" *" if self.dirty else "")

    def _after_change(self):
        self._stats()
        self._sync_history()
        if self.drawing:
            self.drawbar.sync()
        self.view.viewport().update()
        self.changed.emit()

    def _sel_changed(self):
        self._stats()
        self.view.viewport().update()

    def _view_changed(self):
        self._stats()
        self.view.viewport().update()

    def say(self, msg: str):
        self.message.emit(msg)

    # ================= 그림 요청·읽기 완료 =================
    @staticmethod
    def level_for_need(item: BoardItem, need_px: float) -> int:
        return level_for(min(max(need_px, 1.0), max(item.nat)))

    def pixmap_for(self, item: BoardItem, need_px: float):
        src = item.src
        want = self.level_for_need(item, need_px)
        pm, exact = self.cache.best(src.key, want)
        if not exact and not self._failed(src.key):
            self.loader.request(src, want)
        return pm

    _bad: set = set()

    def _failed(self, key) -> bool:
        return key in Board._bad

    def _on_duration(self, path: str, dur: float):
        """백그라운드 읽기에서 영상 길이를 알게 됨 → 같은 영상 항목에 채워 다시 그린다"""
        for it in self.items():
            if it.kind == "video" and it.src.path is not None and str(it.src.path) == path and it.dur != dur:
                it.dur = dur
                it.update()

    def _on_loaded(self, key, level, img, nat):
        its = [i for i in self.scene.items() if isinstance(i, BoardItem) and i.src.key == key]
        if img is None or (isinstance(img, QImage) and img.isNull()):
            Board._bad.add(key)
            for i in its:
                i.missing = True
                i.update()
        else:
            if its and (key, level) not in self.cache.d:      # 읽기는 모든 탭·창이 함께 쓴다: 그 항목이 있는 보드만, 한 번만
                self.cache.put(key, level, QPixmap.fromImage(img))
            for i in its:
                if not i.nat_known and nat:
                    i.set_nat(nat)
                i.update()
        self._batch_check()
        self.view.viewport().update()

    def loading(self) -> int:
        """아직 그림이 하나도 없는 항목 수(없어진 파일 제외)"""
        return sum(1 for i in self.items() if i.kind != "memo" and not i.missing and not self.cache.has(i.src.key))

    # ================= 추가 =================
    def _free_z(self) -> float:
        z = [i.zValue() for i in self.scene.items() if isinstance(i, BoardItem)]
        return (max(z) + 1) if z else 1.0

    def _add_items(self, items: list[BoardItem], at: QPointF | None, text: str):
        if not items:
            return
        first = not self.items()
        z = self._free_z()
        for k, it in enumerate(items):
            it.setZValue(z + k)
        center = at if at is not None else self.view.center_scene()
        for it in items:
            it.setPos(center)
        self.undo.push(AddCmd(self, items, text))
        unknown = [i for i in items if not i.nat_known]
        if unknown:
            self._batches.append({"items": items, "at": center, "first": first, "t": 0})
            QTimer.singleShot(20000, self, self._batch_check)
        else:
            self._place(items, center, first)
        for it in items:
            if it.kind != "memo":
                self.loader.request(it.src, 256)

    def _batch_check(self):
        for b in list(self._batches):
            if all(i.nat_known or i.missing or i.scene() is None for i in b["items"]):
                self._batches.remove(b)
                self._place([i for i in b["items"] if i.scene() is not None], b["at"], b["first"])

    def _place(self, items, at: QPointF, first: bool):
        """새로 올린 항목을 줄바꿈으로 늘어놓고 올린 곳에 가운데를 맞춘다(실행 취소는 추가와 한 묶음)."""
        if not items:
            return
        if len(items) > 1:
            vw = self.view.viewport().width() / max(self.view.zoom, 1e-6)
            pos, (bw, bh) = flow_layout([i.dims() for i in items], max(1200.0, vw * 0.9))
            for i, (x, y) in zip(items, pos):
                w, h = i.dims()
                i.setPos(at.x() - bw / 2 + x + w / 2, at.y() - bh / 2 + y + h / 2)
        else:
            items[0].setPos(at)
        if first:
            self.fit_all()          # 처음 올릴 때는 그리기 전에 맞춰 두어 불필요하게 큰 단계를 읽지 않는다
        self._after_change()

    def pending_batches(self) -> int:
        return len(self._batches)

    def add_paths(self, paths, at: QPointF | None = None) -> list[BoardItem]:
        """파일·폴더를 올린다. 파일은 낱장 그대로, 폴더는 안의 시퀀스를 한 항목(대표 프레임)으로 묶는다."""
        targets: list[tuple[Path, str]] = []
        skipped = 0
        for raw in paths:
            p = Path(raw)
            if p.is_dir():
                hid = as_bool(self.cfg.value("br_hidden"), False) if self.cfg is not None else False
                for e in list_entries(p, hidden=hid):
                    t = self._entry_target(e)
                    if t:
                        targets.append(t)
            elif p.is_file() and classify(p) in ("image", "video"):
                targets.append((p, classify(p)))
            else:
                skipped += 1
        items = [self._make_item(p, k) for p, k in targets]
        self._add_items(items, at, tr("board.cmd.add"))
        if items:
            self.say(tr("say.board_added", n=len(items)))
        if skipped:
            self.say(tr("say.board_skipped", n=skipped))
        return items

    def add_entries(self, entries, at: QPointF | None = None) -> list[BoardItem]:
        """썸네일 브라우저의 Entry(낱장·영상·시퀀스)를 올린다."""
        items = []
        for e in entries:
            t = self._entry_target(e)
            if t:
                items.append(self._make_item(*t))
        self._add_items(items, at, tr("board.cmd.add"))
        if items:
            self.say(tr("say.board_added", n=len(items)))
        skipped = sum(e.kind == "model" for e in entries)
        if skipped:
            self.say(tr("say.board_skipped", n=skipped))
        return items

    @staticmethod
    def _entry_target(e: Entry) -> tuple[Path, str] | None:
        if e.seq is not None:
            nums = e.seq.numbers
            return e.seq.path_for(nums[len(nums) // 2]), "seq"
        if e.kind in ("image", "video"):
            return e.path, e.kind
        return None

    def _make_item(self, path: Path, kind: str) -> BoardItem:
        src = file_src(path, "video" if kind == "video" else "image")
        nat = probe_size(path) if kind != "video" else None
        it = BoardItem(self, src, nat or (1600, 900), disp(path.name), known=nat is not None)
        it.kind = kind
        if kind == "video":
            it.dur = thumbs.cached_duration(path)   # 아는 값만(없으면 배지만, 읽기가 끝나면 채워진다)
        return it

    def add_image(self, img: QImage, name: str | None = None, at: QPointF | None = None) -> BoardItem | None:
        if img is None or img.isNull():
            return None
        img = _to_long(img, CAP)
        src = Src(f"mem:{uuid.uuid4().hex}", None, "image", img)
        it = BoardItem(self, src, (img.width(), img.height()), name or tr("board.pasted"))
        it.kind = "image"
        self._add_items([it], at, tr("board.cmd.add"))
        self.say(tr("say.board_added", n=1))
        return it

    def drop_mime(self, md, at: QPointF) -> bool:
        paths = [u.toLocalFile() for u in md.urls() if u.isLocalFile()] if md.hasUrls() else []
        if paths:
            return bool(self.add_paths(paths, at))
        if md.hasImage():
            img = QImage(md.imageData()) if not isinstance(md.imageData(), QImage) else md.imageData()
            return self.add_image(img, tr("board.pasted"), at) is not None
        return False

    def paste(self):
        """클립보드: 파일 경로(파인더에서 복사·경로 글자)와 이미지 데이터 둘 다"""
        md = getattr(self, "_paste_mime", None)  # 점검용: 시스템 클립보드를 건드리지 않고 붙여넣기 내용을 직접 준다
        image = None
        if md is None:
            cb = QGuiApplication.clipboard()
            md = cb.mimeData()
            if md is None:
                return
            image = cb.image() if md.hasImage() else None
        self.paste_mime(md, image)

    def paste_mime(self, md, image: QImage | None = None) -> bool:
        """붙여 넣을 내용(파일 경로·경로 글자·이미지 데이터)을 직접 받아 올린다. 올렸으면 True(점검은 시스템 클립보드 대신 이걸 쓴다)."""
        paths = [u.toLocalFile() for u in md.urls() if u.isLocalFile()] if md.hasUrls() else []
        if not paths and md.hasText() and not md.hasImage():
            for line in md.text().splitlines():
                t = line.strip().strip('"').strip("'")
                if t.startswith("file://"):
                    from urllib.parse import unquote, urlparse

                    t = unquote(urlparse(t).path)
                if t and os.path.exists(t):
                    paths.append(t)
        if paths:
            return bool(self.add_paths(paths))
        if md.hasImage():
            img = image if image is not None else (md.imageData() if isinstance(md.imageData(), QImage) else QImage(md.imageData()))
            return self.add_image(img, tr("board.pasted")) is not None
        return False

    def add_dialog(self):
        exts = " ".join(f"*.{e}" for e in sorted(IMAGE_EXT | VIDEO_EXT))
        files, _ = QFileDialog.getOpenFileNames(self, tr("board.dlg.add"), self._dir(),
                                                f"{tr('filter.media')} ({exts});;{tr('filter.all')} (*)")
        if files:
            self.add_paths(files)

    def _dir(self) -> str:
        if self.path:
            return str(self.path.parent)
        return str(self.cfg.value("last_dir", str(Path.home()))) if self.cfg is not None else str(Path.home())

    # ================= 항목 조작 =================
    def _change(self, items, fn, text: str):
        """fn(items) 로 상태를 바꾸고 달라졌으면 실행 취소 명령 하나로 쌓는다."""
        before = [i.snap() for i in items]
        fn(items)
        rows = [(i, b, i.snap()) for i, b in zip(items, before) if b != i.snap()]
        if rows:
            self.undo.push(StateCmd(text, rows))
        self.view.viewport().update()

    def select_all(self):
        for i in self.items():
            i.setSelected(True)

    def clear_selection(self):
        self.scene.clearSelection()

    def delete_selected(self):
        sel = self.selected()
        if sel:
            self.undo.push(AddCmd(self, sel, tr("board.cmd.delete"), remove=True))

    def duplicate(self):
        sel = self.selected()
        if not sel:
            return
        new = []
        z = self._free_z()
        for k, i in enumerate(sel):
            n = BoardItem(self, i.src, i.nat, i.name, i.nat_known)
            n.kind = getattr(i, "kind", "image")
            n.sc, n.fx, n.fy, n.missing = i.sc, i.fx, i.fy, i.missing
            n.saved_path, n.asset, n.text = i.saved_path, i.asset, i.text
            n.setRotation(i.rotation())
            n.setPos(i.pos() + QPointF(28, 28))
            n.setZValue(z + k)
            if i.strokes:
                n.strokes = list(i.strokes)
                n.ink_changed()
            new.append(n)
        self.undo.push(AddCmd(self, new, tr("board.cmd.dup")))

    def to_front(self):
        sel = self.selected()
        if sel:
            z = max(i.zValue() for i in self.items())
            self._change(sel, lambda its: [i.setZValue(z + 1 + k) for k, i in enumerate(its)], tr("board.cmd.order"))

    def to_back(self):
        sel = self.selected()
        if sel:
            z = min(i.zValue() for i in self.items())
            self._change(sel, lambda its: [i.setZValue(z - len(its) + k) for k, i in enumerate(its)],
                         tr("board.cmd.order"))

    def flip(self, horizontal: bool):
        sel = self.selected()
        if not sel:
            return
        c = self.sel_rect(sel).center()

        def fn(its):
            for i in its:
                if horizontal:
                    i.setPos(2 * c.x() - i.pos().x(), i.pos().y())
                    i.fx = not i.fx
                else:
                    i.setPos(i.pos().x(), 2 * c.y() - i.pos().y())
                    i.fy = not i.fy
                i.setRotation(_norm(-i.rotation()))
                i.update()
        self._change(sel, fn, tr("board.cmd.flip"))

    def rotate_by(self, deg: float):
        sel = self.selected()
        if not sel:
            return
        c = self.sel_rect(sel).center()
        a = math.radians(deg)
        ca, sa = math.cos(a), math.sin(a)

        def fn(its):
            for i in its:
                d = i.pos() - c
                i.setPos(c.x() + d.x() * ca - d.y() * sa, c.y() + d.x() * sa + d.y() * ca)
                i.setRotation(_norm(i.rotation() + deg))
        self._change(sel, fn, tr("board.cmd.rotate"))

    def rotate_reset(self):
        sel = self.selected()
        if sel:
            self._change(sel, lambda its: [i.setRotation(0) for i in its], tr("board.cmd.rotate"))

    def set_pos_size(self, item: BoardItem, center: QPointF | None = None, sc: float | None = None, rot: float | None = None):
        """프로그램·점검용: 항목 하나의 위치·배율·회전을 바꾸고 실행 취소에 쌓는다."""
        def fn(its):
            i = its[0]
            i.prepareGeometryChange()
            if center is not None:
                i.setPos(center)
            if sc is not None:
                i.sc = sc
            if rot is not None:
                i.setRotation(_norm(rot))
            i.update()
        self._change([item], fn, tr("board.cmd.move"))

    # ================= 정렬 =================
    def _ordered(self, items):
        hs = sorted(i.dims()[1] for i in items)
        band = max(1.0, hs[len(hs) // 2] * 0.5)
        return sorted(items, key=lambda i: (math.floor(i.pos().y() / band), i.pos().x()))

    def arrange_pack(self):
        """선택 항목(없으면 전체)을 높이를 맞춰 줄 단위로 빈틈없이 채운다(회전은 0 으로)"""
        its = self.targets()
        if not its:
            return
        its = self._ordered(its)
        org = self.sel_rect(its).topLeft()
        hs = sorted(i.dims()[1] for i in its)
        h0 = max(40.0, hs[len(hs) // 2])
        lay = pack_layout([i.nat[0] / i.nat[1] for i in its], h0)

        def fn(items):
            for i, (x, y, w, h) in zip(items, lay):
                i.prepareGeometryChange()
                i.setRotation(0)
                i.sc = h / i.nat[1]
                i.setPos(org.x() + x + w / 2, org.y() + y + h / 2)
        self._change(its, fn, tr("board.cmd.arrange"))
        self._fit_after_arrange()

    def arrange_grid(self):
        its = self.targets()
        if not its:
            return
        its = self._ordered(its)
        org = self.sel_rect(its).topLeft()
        hs = sorted(max(i.dims()) for i in its)
        cell = max(60.0, hs[len(hs) // 2])
        cen, _cols = grid_layout(len(its), cell)

        def fn(items):
            for i, (cx, cy) in zip(items, cen):
                i.prepareGeometryChange()
                i.setRotation(0)
                i.sc = cell / max(i.nat)
                i.setPos(org.x() + cx, org.y() + cy)
        self._change(its, fn, tr("board.cmd.arrange"))
        self._fit_after_arrange()

    def _fit_after_arrange(self):
        self.view.viewport().update()

    def same_height(self):
        its = self.targets()
        if len(its) < 2:
            return
        hs = sorted(i.dims()[1] for i in its)
        t = hs[len(hs) // 2]

        def fn(items):
            for i in items:
                i.prepareGeometryChange()
                i.sc = t / i.nat[1]
        self._change(its, fn, tr("board.cmd.arrange"))

    def same_width(self):
        its = self.targets()
        if len(its) < 2:
            return
        ws = sorted(i.dims()[0] for i in its)
        t = ws[len(ws) // 2]

        def fn(items):
            for i in items:
                i.prepareGeometryChange()
                i.sc = t / i.nat[0]
        self._change(its, fn, tr("board.cmd.arrange"))

    # ================= 캔버스 보기 =================
    def fit_all(self):
        its = self.items()
        r = self.sel_rect(its) if its else QRectF()
        for i in its:
            if i.strokes:
                r = r.united(i.sceneBoundingRect())
        if self.ink.strokes:
            r = r.united(self.ink.boundingRect())
        self.view.fit_rect(r)

    def fit_selection(self):
        sel = self.selected()
        if sel:
            self.view.fit_rect(self.sel_rect(sel))

    def actual_size(self):
        """100%: 선택 항목(없으면 지금 가운데)을 원본 크기(1픽셀=1화면 픽셀)로"""
        sel = self.selected()
        c = self.sel_rect(sel).center() if sel else self.view.center_scene()
        dpr = self.devicePixelRatioF()
        z = 1.0 / dpr
        if len(sel) == 1:
            z = 1.0 / (sel[0].sc * dpr)
        self.view.resetTransform()
        self.view.scale(z, z)
        self.view.centerOn(c)
        self._view_changed()

    def zoom_by(self, f: float):
        self.view.set_zoom(self.view.zoom * f)

    def gray_pm(self, pm: QPixmap) -> QPixmap:
        k = pm.cacheKey()
        hit = self._gray_cache.get(k)
        if hit is None:
            img = pm.toImage()
            g = img.convertToFormat(QImage.Format_Grayscale8).convertToFormat(QImage.Format_ARGB32_Premultiplied)
            if img.hasAlphaChannel():
                q = QPainter(g)
                q.setCompositionMode(QPainter.CompositionMode_DestinationIn)
                q.drawImage(0, 0, img)
                q.end()
            hit = (pm, QPixmap.fromImage(g))
            self._gray_cache[k] = hit
            while len(self._gray_cache) > 40:
                self._gray_cache.popitem(last=False)
        return hit[1]

    def set_gray(self, on: bool):
        """흑백 보기(보는 방식만 바꾼다: 원본·항목은 그대로, 보드 파일에는 켜짐 여부를 저장)"""
        on = bool(on)
        if on != self.gray:
            self.gray = on
            self.view.viewport().update()
            self.changed.emit()

    # ================= 메모 =================
    def add_memo(self, text: str | None = None, at: QPointF | None = None) -> BoardItem | None:
        """글 항목(메모)을 올린다. text 가 None 이면 입력창을 띄운다(취소하면 만들지 않음)."""
        if text is None:
            text, ok = QInputDialog.getMultiLineText(self, tr("board.memo.title"), tr("board.memo.label"), "")
            if not ok or not text.strip():
                return None
        it = self._memo_item(text)
        self._add_items([it], at, tr("board.cmd.memo"))
        return it

    def _memo_item(self, text: str) -> BoardItem:
        it = BoardItem(self, Src(f"memo:{uuid.uuid4().hex}", None, "image"), MEMO_SIZE, tr("board.memo"))
        it.kind = "memo"
        it.text = text
        it.sc = 1.0
        return it

    def set_memo_text(self, item: BoardItem, text: str):
        old = item.text
        if old == text:
            return

        def put(t):
            item.text = t
            item.update()
            self._after_change()
        self.undo.push(CallCmd(tr("board.cmd.memo_edit"), lambda: put(text), lambda: put(old)))

    def edit_memo(self, item: BoardItem | None = None):
        if item is None:
            item = next((i for i in reversed(self.selected()) if i.kind == "memo"), None)
        if item is None or item.kind != "memo":
            return
        text, ok = QInputDialog.getMultiLineText(self, tr("board.memo.title"), tr("board.memo.label"), item.text)
        if ok:
            self.set_memo_text(item, text)

    def set_bg(self, name: str):
        if name not in BG_COLORS:
            name = "dark"
        self.bg = name
        self.view.setBackgroundBrush(QBrush(QColor(BG_COLORS[name])))
        if self.cfg is not None:
            self.cfg.setValue("board_bg", name)
        self.view.viewport().update()
        self.changed.emit()

    # ================= 뷰어 연동 =================
    def item_entry(self, item: BoardItem) -> Entry | None:
        """뷰어·비교로 넘길 Entry(메모리 이미지는 캐시 폴더에 PNG 로 풀어서)"""
        if item.src.mem is not None:
            d = decoders.cache_dir() / "board_tmp"
            d.mkdir(parents=True, exist_ok=True)
            f = d / f"{item.src.key.split(':', 1)[-1]}.png"
            if not f.exists():
                item.src.mem.save(str(f), "PNG")
            return Entry(f, "image")
        if item.missing or item.src.path is None:
            return None
        p = item.src.path
        if getattr(item, "kind", "image") == "seq":
            seq = detect_sequence(p)
            if seq:
                return Entry(seq.path_for(seq.first), "seq", seq, seq.start_index_of(p))
        return Entry(p, classify(p) if classify(p) != "unknown" else "video")

    # ================= 크게 보기 팝업 =================
    def open_popup(self, item: BoardItem | None = None):
        """항목을 보드 위 팝업으로 크게 본다(더블클릭·Enter). 메모는 글을 고친다."""
        if item is None:
            sel = self.selected()
            item = sel[-1] if sel else None
        if item is None:
            return
        if item.kind == "memo":
            self.edit_memo(item)
            return
        if self.popup is not None:
            self.popup.close_popup()
        self.popup = BoardPopup(self)
        self.popup.open_for(item)

    def close_popup(self):
        if self.popup is not None:
            self.popup.close_popup()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if self.popup is not None:
            self.popup.setGeometry(self.rect())

    def open_in_viewer(self, item: BoardItem):
        e = self.item_entry(item)
        if e is None:
            self.say(tr("say.board_nofile", name=item.name))
            return
        self.openRequested.emit(e)

    def open_selected(self):
        sel = self.selected()
        if sel:
            self.open_in_viewer(sel[-1])

    def send_compare(self):
        sel = self.selected()
        es = [self.item_entry(i) for i in sel]
        es = [e for e in es if e is not None]
        if 2 <= len(es) <= 4:
            self.compareRequested.emit(es)
        else:
            self.say(tr("say.board_compare_n"))

    def relink(self, item: BoardItem | None = None):
        if item is None:
            sel = [i for i in self.selected() if i.missing or i.src.path is None or not i.src.path.exists()]
            item = sel[0] if sel else None
        if item is None:
            self.say(tr("say.board_relink_none"))
            return
        f, _ = QFileDialog.getOpenFileName(self, tr("board.dlg.relink"), self._dir())
        if f:
            self.relink_to(item, Path(f))

    def relink_to(self, item: BoardItem, path: Path):
        k = classify(path)
        if k not in ("image", "video"):
            return
        old = (item.src, item.missing, item.saved_path, item.nat, item.nat_known, item.sc, getattr(item, "kind", "image"), item.name)
        h = item.dims()[1]

        def do():
            Board._bad.discard(item.src.key)
            item.src = file_src(path, "video" if k == "video" else "image")
            item.kind = k
            item.name = disp(path.name)
            item.missing = False
            item.saved_path = None
            nat = probe_size(path) if k != "video" else None
            item.prepareGeometryChange()
            item.nat, item.nat_known = nat or item.nat, nat is not None
            item.sc = h / item.nat[1]
            self.loader.request(item.src, 256)
            item.update()
            self._after_change()

        def undo():
            item.prepareGeometryChange()
            (item.src, item.missing, item.saved_path, item.nat, item.nat_known, item.sc, item.kind, item.name) = old
            item.update()
            self._after_change()
        self.undo.push(CallCmd(tr("board.cmd.relink"), do, undo))

    def set_top(self, on: bool):
        """「항상 위」 표시만 맞춘다(창 동작은 메인 창이)"""
        self._top = bool(on)

    def context_menu(self, gpos, item: BoardItem | None):
        m = self.build_menu(item)
        self._menu_obj = m
        m.exec(gpos)

    def build_menu(self, item: BoardItem | None) -> QMenu:
        m = QMenu(self)
        m.setToolTipsVisible(True)
        T = AC.tip

        def add(menu, text, fn, aid, enabled=True, check=None):
            a = menu.addAction(text, fn)
            a.setToolTip(T(aid))
            a.setEnabled(enabled)
            if check is not None:
                a.setCheckable(True)
                a.setChecked(check)
            return a
        N = lambda aid: AC.BY_ID[aid].name  # noqa: E731
        sel = self.selected()
        add(m, N("board_open_viewer"), self.open_selected, "board_open_viewer", bool(sel) and not any(i.kind == "memo" for i in sel))
        add(m, N("board_compare"), self.send_compare, "board_compare", 2 <= len(sel) <= 4)
        add(m, N("board_relink"), lambda: self.relink(item), "board_relink",
            item is not None and (item.missing or (item.src.path is not None and not item.src.path.exists())))
        if item is not None and item.kind == "memo":
            add(m, N("board_memo_edit"), lambda: self.edit_memo(item), "board_memo_edit")
        m.addSeparator()
        for aid, fn in (("board_front", self.to_front), ("board_back", self.to_back), ("board_dup", self.duplicate),
                        ("board_flip_h", lambda: self.flip(True)), ("board_flip_v", lambda: self.flip(False)),
                        ("board_rot_cw", lambda: self.rotate_by(90)), ("board_delete", self.delete_selected)):
            add(m, N(aid), fn, aid, bool(sel))
        m.addSeparator()
        sm = m.addMenu(tr("sub.boardarrange"))
        for aid, fn in (("board_pack", self.arrange_pack), ("board_grid", self.arrange_grid),
                        ("board_same_h", self.same_height), ("board_same_w", self.same_width)):
            add(sm, N(aid), fn, aid, bool(self.items()))
        m.addSeparator()
        add(m, N("board_paste"), self.paste, "board_paste")
        add(m, N("board_add"), self.add_dialog, "board_add")
        add(m, N("board_memo"), self.add_memo, "board_memo")
        m.addSeparator()
        add(m, N("board_draw"), self.toggle_draw, "board_draw", check=self.drawing)
        add(m, N("board_draw_clear"), self.clear_ink, "board_draw_clear", self.has_ink())
        m.addSeparator()
        vm = m.addMenu(tr("sub.boardzoom"))
        add(vm, N("board_fit"), self.fit_all, "board_fit", bool(self.items()))
        add(vm, N("board_fit_sel"), self.fit_selection, "board_fit_sel", bool(sel))
        add(vm, N("board_actual"), self.actual_size, "board_actual")
        add(m, N("board_gray"), lambda: self.set_gray(not self.gray), "board_gray", check=self.gray)
        bm = m.addMenu(tr("sub.boardbg"))
        for k in BG_ORDER:
            add(bm, N(f"board_bg_{k}"), lambda k=k: self.set_bg(k), f"board_bg_{k}", check=self.bg == k)
        add(m, AC.BY_ID["ontop"].name, lambda: self.topToggled.emit(not self._top), "ontop", check=self._top)
        m.addSeparator()
        add(m, N("board_new"), self.newRequested.emit, "board_new")
        add(m, N("board_open"), self.open_dialog, "board_open")
        add(m, N("board_save"), self.save, "board_save")
        add(m, N("board_save_as"), self.save_as, "board_save_as")
        return m

    # ================= 저장·불러오기 =================
    def _ask_save(self) -> str:
        box = QMessageBox(self)
        box.setWindowTitle(tr("board.ask.title"))
        box.setText(tr("board.ask.text", name=self.title().rstrip(" *")))
        s = box.addButton(tr("board.ask.save"), QMessageBox.AcceptRole)
        d = box.addButton(tr("board.ask.discard"), QMessageBox.DestructiveRole)
        box.addButton(tr("board.ask.cancel"), QMessageBox.RejectRole)
        box.setDefaultButton(s)
        box.exec()
        b = box.clickedButton()
        return "save" if b is s else "discard" if b is d else "cancel"

    def confirm_discard(self) -> bool:
        """저장 안 된 변경이 있으면 묻는다. 계속해도 되면 True"""
        if not self.dirty:
            return True
        r = self.ask_save()
        if r == "save":
            return self.save()
        return r == "discard"

    def new_board(self) -> bool:
        if not self.confirm_discard():
            return False
        self._clear()
        self.path = None
        self.undo.clear()
        self.undo.setClean()
        self.view.fit_rect(QRectF())
        self.changed.emit()
        return True

    def _clear(self):
        self._batches.clear()
        self.view._ink = None
        self.scene.clear()
        self.ink = BDraw.InkLayer(self.scene)       # 장면에 있던 층은 clear 로 지워졌다
        self._after_change()

    def save(self) -> bool:
        if self.path is None:
            return self.save_as()
        return self.save_to(self.path)

    def save_as(self) -> bool:
        f, _ = QFileDialog.getSaveFileName(self, tr("board.dlg.save"), self._dir(), f"{tr('board.filter')} (*{FILE_EXT})")
        if not f:
            return False
        if not f.lower().endswith(FILE_EXT):
            f += FILE_EXT
        return self.save_to(Path(f))

    def save_to(self, path: Path) -> bool:
        self.view.finish_ink()
        path = Path(path)
        assets = path.with_name(path.stem + "_assets")
        rows = []
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            used = {i.asset for i in self.items() if i.asset}
            for it in self.items():
                d = {"kind": getattr(it, "kind", "image"), "x": it.pos().x(), "y": it.pos().y(), "scale": it.sc,
                     "rot": it.rotation(), "fx": it.fx, "fy": it.fy, "z": it.zValue(), "nat": list(it.nat),
                     "name": it.name}
                if it.kind == "video" and it.dur > 0:
                    d["dur"] = round(it.dur, 3)
                if it.kind == "memo":
                    d["text"] = it.text
                elif it.src.mem is not None or it.asset:
                    if not it.asset:
                        n = 1
                        while f"{n:03d}.png" in used:
                            n += 1
                        it.asset = f"{n:03d}.png"
                        used.add(it.asset)
                    assets.mkdir(exist_ok=True)
                    dst = assets / it.asset
                    if it.src.mem is not None:
                        it.src.mem.save(str(dst), "PNG")
                    elif it.src.path is not None and it.src.path.exists() and it.src.path != dst:
                        shutil.copy2(it.src.path, dst)
                    if it.src.mem is None and it.src.path is not None and not it.missing:
                        it.src.path = dst
                    d["asset"] = f"{assets.name}/{it.asset}"
                else:
                    p = it.saved_path if (it.missing and it.saved_path) else str(it.src.path)
                    d["path"] = p
                    try:
                        d["rel"] = os.path.relpath(p, path.parent)
                    except ValueError:
                        pass
                if it.strokes:
                    d["strokes"] = [s.to_json() for s in it.strokes]
                rows.append(d)
            c = self.view.center_scene()
            data = {"format": "cmvboard", "version": 1, "bg": self.bg, "gray": self.gray,
                    "view": {"cx": c.x(), "cy": c.y(), "zoom": self.view.zoom}, "items": rows}
            if self.ink.strokes:
                data["ink"] = [s.to_json() for s in self.ink.strokes]
            tmp = path.with_name(path.name + ".tmp")
            # 점 배열을 한 줄에 하나씩 풀면 파일이 몇 배로 커진다: 획이 있으면 들여쓰기 없이
            inked = "ink" in data or any("strokes" in d for d in rows)
            tmp.write_text(json.dumps(data, ensure_ascii=False, indent=None if inked else 1,
                                      separators=(",", ":") if inked else None), encoding="utf-8")
            os.replace(tmp, path)
        except OSError as ex:
            self.say(tr("say.board_save_fail", err=str(ex)))
            return False
        self.path = path
        self.undo.setClean()
        self._add_recent(path)
        self.changed.emit()
        self.say(tr("say.board_saved", path=disp(str(path))))
        return True

    def open_dialog(self):
        f, _ = QFileDialog.getOpenFileName(self, tr("board.dlg.open"), self._dir(), f"{tr('board.filter')} (*{FILE_EXT})")
        if f:
            self.openFileRequested.emit(Path(f))

    def open_board(self, path: Path) -> bool:
        if not self.confirm_discard():
            return False
        return self.load_from(Path(path))

    def load_from(self, path: Path) -> bool:
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8"))
            rows = data.get("items", [])
        except (OSError, ValueError, AttributeError):
            self.say(tr("say.board_load_fail", name=disp(Path(path).name)))
            return False
        self._clear()
        base = Path(path).parent
        n_missing = 0
        found = PROBED.pop(str(Path(path)), None)
        if found is None:
            found = find_files(rows, base)
        for d in rows:
            try:
                it = self._item_from(d, base, found)
            except (KeyError, TypeError, ValueError):
                continue
            it.strokes = BDraw.strokes_from_json(d.get("strokes"))
            if it.strokes:
                it.ink_changed()
            self.scene.addItem(it)
            n_missing += 1 if it.missing else 0
            if not it.missing and it.kind != "memo":
                self.loader.request(it.src, 256)
        self.ink.strokes = BDraw.strokes_from_json(data.get("ink"))
        self.ink.ink_changed()
        self.path = Path(path)
        self.set_bg(str(data.get("bg", "dark")))
        self.gray = bool(data.get("gray", False))
        self.undo.clear()
        self.undo.setClean()
        v = data.get("view") or {}
        try:
            self.view.resetTransform()
            z = max(ZOOM_MIN, min(ZOOM_MAX, float(v.get("zoom", 1.0))))
            self.view.scale(z, z)
            self.view.centerOn(float(v.get("cx", 0.0)), float(v.get("cy", 0.0)))
        except (TypeError, ValueError):
            self.fit_all()
        self._add_recent(self.path)
        self._after_change()
        self.say(tr("say.board_loaded", name=disp(self.path.name), n=len(self.items())))
        return True

    def _item_from(self, d: dict, base: Path, existing: set[str]) -> BoardItem:
        nat = (int(d["nat"][0]), int(d["nat"][1]))
        kind = str(d.get("kind", "image"))
        if kind == "memo":
            it = self._memo_item(str(d.get("text", "")))
            it.nat = nat
            it.sc = float(d.get("scale", 1.0))
            it.setRotation(float(d.get("rot", 0.0)))
            it.setPos(float(d["x"]), float(d["y"]))
            it.setZValue(float(d.get("z", 0.0)))
            return it
        asset = d.get("asset")
        found: Path | None = None
        orig = None
        if not asset:
            orig = str(d.get("path") or "")
        found = next((Path(c) for c in _candidates(d, base) if c in existing), None)
        name = str(d.get("name") or (disp(Path(found or orig or asset or "?").name)))
        src = file_src(found, "video" if kind == "video" else "image") if found else Src(f"missing:{uuid.uuid4().hex}", None, "image")
        it = BoardItem(self, src, nat, name, known=True)
        it.kind = kind
        if kind == "video":
            try:
                it.dur = float(d.get("dur") or 0.0) or (thumbs.cached_duration(found) if found else 0.0)
            except (TypeError, ValueError):
                it.dur = 0.0
        it.sc = float(d.get("scale", 1.0))
        it.fx, it.fy = bool(d.get("fx")), bool(d.get("fy"))
        it.setRotation(float(d.get("rot", 0.0)))
        it.setPos(float(d["x"]), float(d["y"]))
        it.setZValue(float(d.get("z", 0.0)))
        if asset:
            it.asset = Path(asset).name
        if found is None:
            it.missing = True
            it.saved_path = orig or None
            if asset:
                it.saved_path = None
        return it

    # ---- 최근 보드 ----
    def recent(self) -> list[str]:
        if self.cfg is None:
            return []
        v = self.cfg.value("board_recent", [])
        return [v] if isinstance(v, str) else list(v or [])

    def _add_recent(self, path: Path):
        if self.cfg is None:
            return
        r = [p for p in self.recent() if p != str(path)]
        self.cfg.setValue("board_recent", ([str(path)] + r)[:RECENT_MAX])

    def clear_recent(self):
        if self.cfg is not None:
            self.cfg.setValue("board_recent", [])

    def release(self):
        """탭·창을 닫을 때: 공유 읽기 스레드의 신호를 끊고 장면·실행 취소를 비운다"""
        self.close_popup()
        self.loader.done.disconnect(self._on_loaded)
        self.loader.duration.disconnect(self._on_duration)
        self.undo.cleanChanged.disconnect()
        self.undo.indexChanged.disconnect()
        self.scene.selectionChanged.disconnect(self._sel_changed)
        self._batches.clear()
        self.view._ink = None
        self.undo.clear()
        self.scene.clear()
        self.ink = BDraw.InkLayer(self.scene)

    def shutdown(self):
        """마지막 창을 닫을 때(읽기 스레드는 모든 보드가 함께 쓴다)"""
        self.loader.pool.clear()
        self.loader.pool.waitForDone(2000)
