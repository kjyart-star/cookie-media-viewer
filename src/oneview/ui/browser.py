"""썸네일 브라우저: 폴더를 격자로 펼쳐 확인한 뒤 골라서 본다. 메인 창의 같은 자리에서 뷰어와 번갈아 보인다.

- 목록 나열은 작업 스레드(daemonpool)에서, 점진 표시. 시퀀스는 한 묶음, 하위 폴더는 폴더 아이콘.
- 썸네일은 ui/thumbs.py 가 만든다(보이는 항목 우선, 스크롤하면 취소).
- 표시 이름은 NFC, 파일을 여는 경로는 원본(NFD 일 수 있음) 그대로.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import time
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import (
    QAbstractListModel, QEvent, QItemSelection, QItemSelectionModel as SM, QModelIndex, QMimeData, QObject, QPoint, QPointF, QRect, QRectF,
    QRunnable, QSize, Qt, QTimer, QUrl, Signal,
)
from PySide6.QtGui import (
    QBrush, QColor, QDrag, QFont, QFontMetrics, QGuiApplication, QImageReader, QKeySequence, QMouseEvent, QPainter, QPainterPath, QPen, QPixmap,
    QShortcut, QStandardItem, QStandardItemModel,
)
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QButtonGroup,QCheckBox, QFrame, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QListView, QMenu, QSlider,
    QLayout, QSizePolicy, QSplitter, QStyle, QStyledItemDelegate, QTabBar, QToolButton, QToolTip, QVBoxLayout, QWidget,
)

from ..hidden import check, skip_name
from ..media import Sequence, classify, disp, group_sequences, natural_key
from . import actions as AC
from . import fileops, places, shellmenu, theme, thumbs, waveform
from .combo import Combo
from .daemonpool import DaemonPool
from .icons import hidden_icon, icon
from .entries import Entry, FolderPrefs, folder_prefs, seq_id, seq_label, split_sequences
from .i18n import language, tr
from .sidebar import Sidebar

ITEMS_MIME = "application/x-oneview-items"
FOLDERS_MIME = places.FOLDERS_MIME
SORTS = ("name", "mtime", "size", "kind")
SORT_DESC_FIRST = {"name": False, "mtime": True, "size": True, "kind": False}   # 고르면 처음 방향: 날짜·용량은 최신·큰 것부터
# 종류 거르기(도구 줄 단추·보기 메뉴):고른 값 -> 보이는 항목 종류. 시퀀스는 동영상처럼 재생되므로 양쪽 모두
KIND_FILTERS = {"all": None, "image": ("folder", "image", "seq"), "video": ("folder", "video", "seq"), "model": ("folder", "model")}
KIND_ORDER = {"folder": 0, "video": 1, "seq": 2, "image": 3, "model": 4, "audio": 5}
SENDABLE = ("video", "image", "seq")     # 비교·보드로 보낼 수 있는 종류(3D·오디오는 빠진다)
PAD = 10
THUMB_MIN, THUMB_MAX, THUMB_DEFAULT = 96, 256, 160
BATCH = 300
MAX_COMPARE = 4                          # 비교 슬롯 수
LIST_ROW, LIST_COL = 26, 190             # 패널 목록 보기: 줄 높이, 한 열의 최소 폭(넓히면 여러 열)
VIEW_MODES = ("list", "small", "large")
VIEW_THUMB = {"small": 64, "large": 128}  # 패널 격자 보기의 썸네일 크기
TABLE_ROW, TCHK = 28, 30                  # 목록(표) 보기: 줄 높이, 왼쪽 체크 동그라미 자리
COLS = ("name", "mtime", "kind", "size")  # 표의 열 = 정렬 기준과 같은 이름
COL_DEFAULT = [300, 150, 120, 80]
COL_MIN = [120, 90, 60, 64]               # 마지막(크기) 열은 남는 폭을 채운다


# ================= 항목 =================
@dataclass(eq=False)
class Item:
    kind: str                       # folder video image seq audio
    path: Path                      # 파일 / 시퀀스 첫 프레임 / 폴더
    name: str                       # 표시 이름(NFC)
    mtime: float = 0.0
    size: int = 0
    seq: Sequence | None = None
    tm: int = 0                     # 썸네일 원본(첫 프레임) 수정시각 ns
    ts: int = 0                     # 썸네일 원본 크기
    is_open: bool = False           # 지금 슬롯에 열려 있는 항목(패널에서 강조)
    grp: tuple | None = None        # 낱장으로 펼쳐 둔 시퀀스에서 나온 낱장이면 그 시퀀스의 seq_id
    res: tuple | None = None        # 시퀀스 첫 프레임의 (가로, 세로) — 읽을 수 있을 때만
    hidden: bool = False            # 숨김 항목(「숨김 보기」로 보이는 것): 흐리게 그린다
    _req: thumbs.Req | None = field(default=None, repr=False)
    _entry: Entry | None = field(default=None, repr=False)

    @property
    def req(self) -> thumbs.Req:
        if self._req is None:
            self._req = thumbs.req_for(self.path, self.kind, self.tm, self.ts)
        return self._req

    @property
    def entry(self) -> Entry | None:
        if self.kind == "folder":
            return None
        if self._entry is None:
            self._entry = Entry(self.path, "seq", self.seq) if self.seq else Entry(self.path, self.kind)
        return self._entry

    @property
    def source(self):
        return self.seq if self.seq else self.path


def kind_ok(flt: str, kind: str) -> bool:
    return KIND_FILTERS[flt] is None or kind in KIND_FILTERS[flt]


def _human(n: int) -> str:
    v = float(n)
    for u in ("B", "KB", "MB", "GB", "TB"):
        if v < 1024 or u == "TB":
            return f"{v:.0f} {u}" if u == "B" else f"{v:.1f} {u}"
        v /= 1024
    return str(n)


def _image_size(path) -> tuple | None:
    """이미지 파일 머리만 읽어 (가로, 세로). 읽을 수 없는 형식(EXR 등)이면 None"""
    try:
        sz = QImageReader(str(path)).size()
        if sz.isValid():
            return sz.width(), sz.height()
        from PIL import Image
        with Image.open(path) as im:
            return im.size
    except Exception:
        return None


def fmt_date(ts: float) -> str:
    """수정한 날짜 열의 글: 한국어는 파인더식(2026. 11. 11. 오후 2:53), 그 밖은 2026-11-11 14:53"""
    if not ts:
        return ""
    d = datetime.fromtimestamp(ts)
    if language() == "ko":
        return f"{d.year}. {d.month}. {d.day}. {tr('br.am' if d.hour < 12 else 'br.pm')} {d.hour % 12 or 12}:{d.minute:02d}"
    return d.strftime("%Y-%m-%d %H:%M")


def fmt_free(n: int) -> str:
    """여유 공간(OS 표기와 같은 10진 단위): 27.19 GB"""
    if n >= 10 ** 9:
        return f"{n / 10 ** 9:.2f} GB" if n < 10 ** 12 else f"{n / 10 ** 12:.2f} TB"
    return f"{n / 10 ** 6:.1f} MB" if n >= 10 ** 6 else f"{n / 10 ** 3:.0f} KB"


def kind_text(it) -> str:
    if it.kind in ("folder", "seq", "audio") or not it.path.suffix:
        return tr(f"badge.{it.kind}")
    return f"{it.path.suffix[1:].upper()} {tr(f'badge.{it.kind}')}"


def size_text(it) -> str:
    return "--" if it.kind == "folder" else _human(it.size)


def elide_name(fm, name: str, width: int) -> str:
    """긴 이름을 가운데 줄이되 확장자는 끝에 남긴다(앞부분…끝부분.확장자)"""
    if fm.horizontalAdvance(name) <= width:
        return name
    stem, dot, ext = name.rpartition(".")
    if not dot or not stem or len(ext) > 8:
        return fm.elidedText(name, Qt.ElideMiddle, width)
    tail = "." + ext
    best, lo, hi = "", 2, len(stem) - 1          # 남길 글자 수를 이분 탐색(그릴 때마다 불리므로 빠르게)
    while lo <= hi:
        k = (lo + hi) // 2
        t = min(k - 1, max(3, k * 2 // 5))
        cand = stem[:k - t] + "…" + stem[len(stem) - t:] + tail
        if fm.horizontalAdvance(cand) <= width:
            best, lo = cand, k + 1
        else:
            hi = k - 1
    if best:
        return best
    return fm.elidedText(name, Qt.ElideMiddle, width)


# ================= 폴더 나열(스레드) =================
class _ScanSignals(QObject):
    progress = Signal(int, int)    # 세대, 지금까지 찾은 수
    batch = Signal(int, list)
    done = Signal(int, bool)
    space = Signal(int, object)    # 세대, 이 폴더가 있는 볼륨의 여유 바이트(모르면 -1)


def _dir_stamp(folder) -> int:
    try:
        return os.stat(folder).st_mtime_ns
    except OSError:
        return -1


class _StatSignals(QObject):
    done = Signal(object, object)    # 폴더, 수정 시각 ns(없으면 -1)


class _Stat(QRunnable):
    def __init__(self, folder: Path, sig: _StatSignals):
        super().__init__()
        self.folder, self.sig = folder, sig

    def run(self):
        self.sig.done.emit(self.folder, _dir_stamp(self.folder))


class _Scan(QRunnable):
    def __init__(self, gen: int, folder: Path, holder, group: bool = True, expand=(), hidden: bool = False):
        super().__init__()
        self.gen, self.folder, self.holder = gen, folder, holder
        self.group, self.expand, self.hidden = group, frozenset(expand), hidden
        self.sig = _ScanSignals()
        self.setAutoDelete(False)
        self.stamp = -1               # 읽기 직전의 폴더 수정 시각(그 뒤에 바뀌면 다시 읽는다)

    def alive(self) -> bool:
        return self.holder._gen == self.gen

    def run(self):
        sig, gen = self.sig, self.gen
        self.stamp = _dir_stamp(self.folder)
        folders: list[Item] = []
        files: list[tuple[str, str, int, float, int, bool]] = []   # (이름, 종류, 크기, 수정시각, mtime_ns, 숨김)
        try:
            it = os.scandir(self.folder)
        except OSError:
            sig.done.emit(gen, False)
            return
        n = 0
        with it:
            for e in it:
                if not self.alive():
                    return
                name = e.name
                if skip_name(name, self.hidden):
                    continue
                try:
                    if e.is_dir():
                        st = e.stat()
                        hid = check(e, st, self.hidden)
                        if hid is None:
                            continue
                        folders.append(Item("folder", self.folder / name, disp(name), st.st_mtime, 0,
                                            tm=st.st_mtime_ns, hidden=hid))
                        n += 1
                    else:
                        k = classify(name)
                        if k == "unknown":
                            continue
                        st = e.stat()
                        hid = check(e, st, self.hidden)
                        if hid is None:
                            continue
                        files.append((name, k, st.st_size, st.st_mtime, st.st_mtime_ns, hid))
                        n += 1
                except OSError:
                    continue
                if n % BATCH == 0:
                    sig.progress.emit(gen, n)
        # 시퀀스 묶기: media.group_sequences 와 같은 규칙(detect_sequence 와 단일 구현) + 폴더별 설정(묶지 않기·펼치기)
        info = {f[0]: f for f in files}
        seqs, rest, opened = split_sequences(self.folder, [f[0] for f in files if f[1] == "image"], self.group, self.expand)
        out: list[Item] = folders + [Item(f[1], self.folder / f[0], disp(f[0]), f[3], f[2], tm=f[4], ts=f[2],
                                          grp=opened.get(f[0]), hidden=f[5])
                                     for f in files if f[1] != "image" or f[0] in rest]
        for seq, members in seqs:
            first = info[members[0]]
            out.append(Item("seq", seq.path_for(seq.first), seq_label(seq), max(info[m][3] for m in members),
                            sum(info[m][2] for m in members), seq, tm=first[4], ts=first[2],
                            res=_image_size(seq.path_for(seq.first)), hidden=all(info[m][5] for m in members)))
        out.sort(key=lambda i: (i.kind != "folder", natural_key(i.name)))
        for i in range(0, len(out), BATCH):
            if not self.alive():
                return
            sig.batch.emit(gen, out[i:i + BATCH])
        try:
            free = shutil.disk_usage(self.folder).free
        except OSError:
            free = -1
        sig.space.emit(gen, free)
        sig.done.emit(gen, True)


# ================= 모델 =================
class GridModel(QAbstractListModel):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.items: list[Item] = []

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.items)

    def set_items(self, items):
        self.beginResetModel()
        self.items = items
        self.endResetModel()

    def flags(self, index):
        f = Qt.ItemIsEnabled | Qt.ItemIsSelectable
        if index.isValid():
            f |= Qt.ItemIsDragEnabled
        return f

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        it = self.items[index.row()]
        if role == Qt.DisplayRole:
            return it.name
        if role == Qt.UserRole:
            return it
        if role == Qt.ToolTipRole:
            when = datetime.fromtimestamp(it.mtime).strftime("%Y-%m-%d %H:%M") if it.mtime else ""
            kind = tr(f"badge.{it.kind}")
            size = _human(it.size) if it.size else ""
            extra = f"{it.seq.first}-{it.seq.last}  ({it.seq.count})" if it.seq else ""
            res = f"{it.res[0]}×{it.res[1]}" if it.res else ""
            miss = tr("br.seq.missing", n=it.seq.missing_count) if it.seq and it.seq.missing_count else ""
            line2 = "  ·  ".join(x for x in (kind, extra, res, miss, size, when) if x)
            return f"<b>{_esc(it.name)}</b><br>{_esc(line2)}<br><span style='color:{theme.FG_DIM}'>{_esc(disp(it.path))}</span>"
        return None

    def mimeTypes(self):
        return [ITEMS_MIME, FOLDERS_MIME, "text/uri-list"]

    def mimeData(self, indexes):
        """파일·시퀀스는 ITEMS_MIME(+주소), 폴더는 FOLDERS_MIME(사이드바에 놓으면 즐겨찾기). 한쪽이 비면 그 형식은 넣지 않는다."""
        sel = [self.items[i.row()] for i in indexes if i.isValid()]
        its = [i for i in sel if i.kind != "folder"]
        dirs = [i for i in sel if i.kind == "folder"]
        md = QMimeData()
        if its:
            md.setData(ITEMS_MIME, json.dumps([{"path": str(i.path), "kind": i.kind, "seq": bool(i.seq)} for i in its]).encode())
            md.setUrls([QUrl.fromLocalFile(str(i.path)) for i in its])
        if dirs:
            md.setData(FOLDERS_MIME, json.dumps([str(i.path) for i in dirs]).encode())
        return md


def _esc(s: str) -> str:
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def entries_from_mime(md) -> list[Entry]:
    """끌어 놓은 ITEMS_MIME -> Entry 목록(시퀀스는 다시 인식)"""
    from ..media import detect_sequence

    out = []
    try:
        arr = json.loads(bytes(md.data(ITEMS_MIME)).decode())
    except ValueError:
        return out
    for d in arr:
        p = Path(d["path"])
        if d.get("seq"):
            seq = detect_sequence(p)
            if seq:
                out.append(Entry(seq.path_for(seq.first), "seq", seq))
                continue
        out.append(Entry(p, d.get("kind") or classify(p)))
    return out


# ================= 그리기 =================
def badge_icon(kind: str):
    """파일 종류 작은 아이콘(목록 보기·패널 공용)"""
    from PySide6.QtGui import QIcon

    pm = QPixmap(16, 16)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    c = QColor(theme.ACCENT if kind in ("seq", "audio") else theme.FG_DIM)
    p.setPen(c)
    p.setBrush(Qt.NoBrush)
    if kind == "video":
        p.drawRoundedRect(2, 3, 12, 10, 1, 1)
        p.setBrush(c)
        p.drawPolygon([QPoint(7, 6), QPoint(11, 8), QPoint(7, 10)])
    elif kind == "model":
        p.drawPolygon([QPoint(8, 2), QPoint(14, 5), QPoint(14, 11), QPoint(8, 14), QPoint(2, 11), QPoint(2, 5)])
        p.drawPolyline([QPoint(2, 5), QPoint(8, 8), QPoint(14, 5)])
        p.drawLine(8, 8, 8, 14)
    elif kind == "seq":
        for k in (0, 2, 4):
            p.drawRect(2 + k, 7 - k, 8, 7)
    elif kind == "audio":
        for k, h in enumerate((3, 7, 10, 6, 4)):
            p.drawLine(3 + k * 2, 8 - h // 2, 3 + k * 2, 8 + h // 2)
    else:
        p.drawRect(2, 3, 12, 10)
        p.drawLine(3, 12, 7, 8)
        p.drawLine(7, 8, 10, 11)
        p.drawLine(10, 11, 13, 7)
    p.end()
    return QIcon(pm)


_badges: dict = {}


def badge_cached(kind: str):
    if kind not in _badges:
        _badges[kind] = badge_icon(kind)
    return _badges[kind]


_checker: QPixmap | None = None


def _checker_pm() -> QPixmap:
    global _checker
    if _checker is None:
        pm = QPixmap(16, 16)
        pm.fill(QColor("#2b2b30"))
        p = QPainter(pm)
        p.fillRect(0, 0, 8, 8, QColor("#34343a"))
        p.fillRect(8, 8, 8, 8, QColor("#34343a"))
        p.end()
        _checker = pm
    return _checker


def draw_folder(p: QPainter, r: QRectF):
    w = min(r.width(), r.height() * 1.3) * 0.5
    h = w * 0.78
    x, y = r.center().x() - w / 2, r.center().y() - h / 2
    path = QPainterPath()
    path.moveTo(x, y + h * 0.12)
    path.lineTo(x + w * 0.38, y + h * 0.12)
    path.lineTo(x + w * 0.46, y + h * 0.26)
    path.lineTo(x + w, y + h * 0.26)
    path.lineTo(x + w, y + h)
    path.lineTo(x, y + h)
    path.closeSubpath()
    p.setPen(QPen(QColor(theme.FG_OFF), 1.2))
    p.setBrush(QColor(theme.BG3))
    p.drawPath(path)
    p.drawLine(QPoint(round(x), round(y + h * 0.4)), QPoint(round(x + w), round(y + h * 0.4)))


def draw_model(p: QPainter, r: QRectF):
    """3D 썸네일이 없을 때(만들기 전·BLEND 에 미리보기 없음·GL 없음): 정육면체"""
    p.setPen(QPen(QColor(theme.FG_OFF), 2.0, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    p.setBrush(Qt.NoBrush)
    c, k = r.center(), min(r.width(), r.height()) / 64
    top, ul, ur, mid, ll, lr, bot = (QPointF(c.x() + x * k, c.y() + y * k)
                                     for x, y in ((0, -18), (-16, -9), (16, -9), (0, 0), (-16, 9), (16, 9), (0, 18)))
    p.drawPolygon([top, ur, lr, bot, ll, ul])
    p.drawPolyline([ul, mid, ur])
    p.drawLine(mid, bot)


def draw_audio(p: QPainter, r: QRectF):
    p.setPen(QPen(QColor(theme.FG_OFF), 2.2, Qt.SolidLine, Qt.RoundCap))
    c = r.center()
    k = min(r.width(), r.height()) / 64
    for i, hh in enumerate((10, 22, 34, 18, 26, 12, 20)):
        x = c.x() + (i - 3) * 8 * k
        p.drawLine(QPoint(round(x), round(c.y() - hh * k / 2)), QPoint(round(x), round(c.y() + hh * k / 2)))


class ThumbDelegate(QStyledItemDelegate):
    def __init__(self, view):
        super().__init__(view)
        self.view = view
        self.mgr = thumbs.shared()
        self.show_names = True
        self.thumb = THUMB_DEFAULT
        self.cellw = 0   # 보기 폭에 맞춰 칸을 넓혀 남는 폭을 칸 사이로 나눈다(0 이면 기본)
        self.mode = "grid"   # grid(썸네일 격자) | list(이름만, 폭에 맞춰 여러 열)
        self.seq_line = False  # 이 폴더에 시퀀스가 있어 이름 아래 정보 줄(장수·해상도·빠짐)을 한 줄 더 둔다
        self.checks = False  # 왼쪽 위 체크 동그라미(브라우저만 켠다. 패널은 한 번 클릭 = 열기 그대로)
        self.cols = list(COL_DEFAULT)   # mode == "table" 일 때 열 너비(이름·수정한 날짜·종류·크기)

    def check_rect(self, r: QRect) -> QRect:
        """칸 r 안에서 체크 동그라미를 누를 수 있는 범위(그림 상자의 왼쪽 위 모서리)"""
        if self.mode == "table":
            return QRect(r.x() + 1, r.y() + (r.height() - 28) // 2, 28, 28)
        tw = min(self.thumb, r.width() - 2 * PAD)
        return QRect(r.x() + (r.width() - tw) // 2 + 2, r.y() + PAD + 2, 28, 28)

    def _paint_check(self, p: QPainter, r: QRect, sel: bool, hot_circle: bool):
        c = QRectF(self.check_rect(r)).center()
        cr = QRectF(c.x() - 10, c.y() - 10, 20, 20)
        if sel:
            p.setPen(QPen(QColor("#1a1a1a"), 1))
            p.setBrush(QColor(theme.ACCENT))
            p.drawEllipse(cr)
            p.setPen(QPen(QColor("#1a1a1a"), 2.2, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            p.setBrush(Qt.NoBrush)
            p.drawPolyline([QPointF(c.x() - 4.5, c.y() + 0.5), QPointF(c.x() - 1.5, c.y() + 3.5), QPointF(c.x() + 4.5, c.y() - 3.5)])
        else:
            p.setPen(QPen(QColor(255, 255, 255, 240 if hot_circle else 190), 1.8))
            p.setBrush(QColor(0, 0, 0, 160 if hot_circle else 110))
            p.drawEllipse(cr)

    def cell(self) -> QSize:
        if self.mode == "table":
            return QSize(max(self.cellw, 300), TABLE_ROW)
        if self.mode == "list":
            return QSize(max(self.cellw, 120), LIST_ROW)
        w = max(self.thumb + 2 * PAD, self.cellw)
        h = round(self.thumb * 0.75) + 2 * PAD + (22 + (14 if self.seq_line else 0) if self.show_names else 0)
        return QSize(w, h)

    def sizeHint(self, option, index):
        return self.cell()

    def _paint_list(self, p: QPainter, option, index):
        it: Item = index.data(Qt.UserRole)
        r = option.rect
        sel = bool(option.state & QStyle.State_Selected)
        hot = bool(option.state & QStyle.State_MouseOver)
        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        if sel or hot:
            c = QColor(theme.ACCENT if sel else theme.BG2)
            if sel:
                c.setAlpha(34)
            p.setPen(Qt.NoPen)
            p.setBrush(c)
            p.drawRoundedRect(QRectF(r).adjusted(2, 1, -2, -1), 5, 5)
        if it.hidden:
            p.setOpacity(theme.HIDDEN_OPACITY)
        ir = QRect(r.x() + 8, r.y() + (r.height() - 16) // 2, 16, 16)
        if it.kind == "folder":
            draw_folder(p, QRectF(ir).adjusted(-8, -8, 8, 8))
        else:
            badge_icon(it.kind).paint(p, ir)
        f = QFont(p.font())
        f.setPixelSize(12)
        f.setBold(it.is_open)
        p.setFont(f)
        fm = QFontMetrics(f)
        p.setPen(QColor(theme.ACCENT if (sel or it.is_open) else theme.FG))
        nr = QRect(r.x() + 32, r.y(), r.width() - 40, r.height())
        p.drawText(nr, Qt.AlignLeft | Qt.AlignVCenter, fm.elidedText(it.name, Qt.ElideMiddle, nr.width()))
        p.restore()

    def _paint_table(self, p: QPainter, option, index):
        it: Item = index.data(Qt.UserRole)
        r = option.rect
        sel = bool(option.state & QStyle.State_Selected)
        hot = bool(option.state & QStyle.State_MouseOver)
        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        if sel or hot:
            c = QColor(theme.ACCENT if sel else theme.BG2)
            if sel:
                c.setAlpha(34)
            p.setPen(Qt.NoPen)
            p.setBrush(c)
            p.drawRoundedRect(QRectF(r).adjusted(2, 1, -2, -1), 5, 5)
        elif index.row() & 1:
            p.fillRect(r, QColor(255, 255, 255, 8))
        if it.hidden:
            p.setOpacity(theme.HIDDEN_OPACITY)
        w0, w1, w2, w3 = self.cols
        ir = QRect(r.x() + TCHK, r.y() + (r.height() - 18) // 2, 18, 18)
        pm = None
        if it.kind in ("video", "image", "seq", "model"):   # 이미 만들어 둔 썸네일이 있을 때만 쓴다(목록 보기는 새로 만들지 않는다)
            pm = self.mgr.pixmap(it.req.key)
            if pm is not None and pm.isNull():
                pm = None
        if it.kind == "folder":
            draw_folder(p, QRectF(ir).adjusted(-10, -10, 10, 10))
        elif pm is not None:
            s = min(ir.width() / pm.width(), ir.height() / pm.height())
            fr = QRectF(ir.center().x() - pm.width() * s / 2, ir.center().y() - pm.height() * s / 2, pm.width() * s, pm.height() * s)
            p.drawPixmap(fr, pm, QRectF(pm.rect()))
            if it.kind != "model":      # 3D 는 투명 바탕의 물체만
                p.setBrush(Qt.NoBrush)
                p.setPen(QPen(QColor(theme.LINE), 1))
                p.drawRect(fr)
        elif it.kind == "audio":   # 목록에서도 또렷하게(벡터로 바로 그린다)
            p.setPen(QPen(QColor(theme.ACCENT), 2.0, Qt.SolidLine, Qt.RoundCap))
            c = QRectF(ir).center()
            for k, h in enumerate((5, 11, 15, 9, 6)):
                x = c.x() + (k - 2) * 3.6
                p.drawLine(QPointF(x, c.y() - h / 2), QPointF(x, c.y() + h / 2))
        else:
            badge_cached(it.kind).paint(p, ir.adjusted(1, 1, -1, -1))
        f = QFont(p.font())
        f.setPixelSize(12)
        f.setBold(it.is_open)
        p.setFont(f)
        fm = QFontMetrics(f)
        nx = r.x() + TCHK + 18 + 8
        nw = r.x() + w0 - 8 - nx
        tail = ""
        if it.kind == "audio" and self.mgr.durations.get(it.req.key):   # 길이
            tail = "  " + waveform.clock(self.mgr.durations[it.req.key])
            nw -= min(fm.horizontalAdvance(tail), nw // 3)
        elif it.kind == "seq" and it.seq:
            tail = "  " + tr("br.seq.frames", n=it.seq.count)
            nw -= min(fm.horizontalAdvance(tail), nw // 3)
        p.setPen(QColor(theme.ACCENT if (sel or it.is_open) else theme.FG))
        name = elide_name(fm, it.name, max(20, nw))
        nr = QRect(nx, r.y(), max(20, nw), r.height())
        p.drawText(nr, Qt.AlignLeft | Qt.AlignVCenter, name)
        if tail:
            p.setPen(QColor(theme.FG_DIM))
            p.drawText(QRect(nx + fm.horizontalAdvance(name), r.y(), r.x() + w0 - 8 - nx - fm.horizontalAdvance(name), r.height()),
                       Qt.AlignLeft | Qt.AlignVCenter, fm.elidedText(tail, Qt.ElideRight, max(0, r.x() + w0 - 8 - nx - fm.horizontalAdvance(name))))
        f.setBold(False)
        p.setFont(f)
        fm = QFontMetrics(f)
        p.setPen(QColor(theme.FG_DIM))
        x1 = r.x() + w0
        x2 = x1 + w1
        x3 = x2 + w2
        for x, w, text, al in ((x1, w1, fmt_date(it.mtime), Qt.AlignLeft), (x2, w2, kind_text(it), Qt.AlignLeft),
                               (x3, w3, size_text(it), Qt.AlignRight)):
            rr = QRect(x + 8, r.y(), max(0, w - 16), r.height())
            p.drawText(rr, al | Qt.AlignVCenter, fm.elidedText(text, Qt.ElideRight, rr.width()))
        if self.checks and it.kind != "folder" and (sel or hot or self.view._hover_row == index.row() or self.view.select_mode):
            p.setOpacity(1.0)
            self._paint_check(p, r, sel, self.view._circle_hot == index.row())
        p.restore()

    def paint(self, p: QPainter, option, index):
        if self.mode == "table":
            return self._paint_table(p, option, index)
        if self.mode == "list":
            return self._paint_list(p, option, index)
        it: Item = index.data(Qt.UserRole)
        r = option.rect
        sel = bool(option.state & QStyle.State_Selected)
        hot = bool(option.state & QStyle.State_MouseOver)
        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        tw = min(self.thumb, r.width() - 2 * PAD)
        th = round(tw * 0.75)
        box = QRectF(r.x() + (r.width() - tw) / 2, r.y() + PAD, tw, th)
        if sel:
            c = QColor(theme.ACCENT)
            c.setAlpha(28)
            p.setPen(Qt.NoPen)
            p.setBrush(c)
            p.drawRoundedRect(QRectF(r).adjusted(3, 3, -3, -3), 8, 8)
        elif hot:
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(theme.BG2))
            p.drawRoundedRect(QRectF(r).adjusted(3, 3, -3, -3), 8, 8)
        pm = None if it.kind == "folder" else self.mgr.pixmap(it.req.key)
        if pm is not None and pm.isNull():
            pm = None
        if it.hidden:
            p.setOpacity(theme.HIDDEN_OPACITY)
        fit = box   # 그림이 차지하는 사각형(상자 안에서 비율 맞춤)
        if pm is not None:
            s = min(box.width() / pm.width(), box.height() / pm.height())
            fit = QRectF(box.center().x() - pm.width() * s / 2, box.center().y() - pm.height() * s / 2, pm.width() * s, pm.height() * s)
        if it.kind == "seq":  # 겹친 장: 뒤에 한두 장이 어긋나 있는 사각 윤곽
            p.setPen(QPen(QColor(theme.FG_OFF), 1))
            p.setBrush(QColor("#141417"))
            for d in (8, 4):
                p.drawRoundedRect(fit.translated(d, -d * 0.75), 5, 5)
        # 바탕
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#1b1b1f"))
        p.drawRoundedRect(box, 6, 6)
        img_rect = box
        if it.kind == "folder":
            draw_folder(p, box)
        elif it.kind == "audio" and pm is None:   # 파형을 만들기 전·만들 수 없음: 소리 아이콘
            draw_audio(p, box)
        elif it.kind == "model" and pm is None and (not self.mgr.failed(it.req.key) or it.path.suffix.lower() == ".blend"):
            draw_model(p, box)
        else:
            if pm is not None:
                if it.kind != "model":      # 3D 는 다른 칸 바탕 그대로 두고 물체만 얹는다
                    img_rect = fit
                clip = QPainterPath()
                clip.addRoundedRect(img_rect, 4, 4)
                p.save()
                p.setClipPath(clip)
                if pm.hasAlphaChannel() and it.kind != "model":
                    p.drawTiledPixmap(img_rect.toRect(), _checker_pm())
                p.drawPixmap(fit, pm, QRectF(pm.rect()))
                p.restore()
            elif self.mgr.failed(it.req.key):
                p.setPen(QColor(theme.FG_OFF))
                f = QFont(p.font())
                f.setPixelSize(max(12, round(tw * 0.18)))
                p.setFont(f)
                p.drawText(box, Qt.AlignCenter, "!")
            else:
                p.setPen(QColor(theme.FG_OFF))
                f = QFont(p.font())
                f.setPixelSize(10)
                p.setFont(f)
                p.drawText(box, Qt.AlignCenter, "…")
        # 테두리
        p.setBrush(Qt.NoBrush)
        if sel:
            p.setPen(QPen(QColor(theme.SELECT_LINE), 2))
            p.drawRoundedRect(img_rect.adjusted(1, 1, -1, -1), 5, 5)
        else:
            p.setPen(QPen(QColor(theme.LINE), 1))
            p.drawRoundedRect(img_rect, 5, 5)
        # 칩(영상 길이·시퀀스 범위)
        chip = ""
        if it.kind in ("video", "audio"):
            d = self.mgr.durations.get(it.req.key)
            chip = waveform.clock(d) if d else ""
        elif it.kind == "seq" and it.seq:
            chip = tr("br.chip.seq", a=it.seq.first, b=it.seq.last, n=it.seq.count)
        if it.kind in ("video", "seq") or (it.kind == "audio" and chip):
            f = QFont(p.font())
            f.setPixelSize(10)
            p.setFont(f)
            fm = QFontMetrics(f)
            tag = {"video": "▶", "audio": "♪"}.get(it.kind, "▤")
            text = f"{tag} {chip}".strip()
            cw = min(img_rect.width() - 8, fm.horizontalAdvance(text) + 10)
            cr = QRectF(img_rect.right() - cw - 4, img_rect.bottom() - 17, cw, 14)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(0, 0, 0, 170))
            p.drawRoundedRect(cr, 3, 3)
            p.setPen(QColor("#e6e6ea"))
            p.drawText(cr, Qt.AlignCenter, fm.elidedText(text, Qt.ElideRight, int(cw - 4)))
        if it.kind in ("seq", "model") and img_rect.width() >= 64:   # 「시퀀스」·「3D」 배지(오른쪽 위)
            f = QFont(p.font())
            f.setPixelSize(9)
            f.setBold(True)
            p.setFont(f)
            fm = QFontMetrics(f)
            txt = tr(f"badge.{it.kind}")
            bw = fm.horizontalAdvance(txt) + 10
            br_ = QRectF(img_rect.right() - bw - 4, img_rect.top() + 4, bw, 14)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(theme.ACCENT))
            p.drawRoundedRect(br_, 3, 3)
            p.setPen(QColor("#1a1a1a"))
            p.drawText(br_, Qt.AlignCenter, txt)
        # 이름
        if self.show_names:
            f = QFont(p.font())
            f.setPixelSize(11)
            f.setBold(False)           # 배지의 굵은 글꼴이 이름까지 이어지지 않게
            p.setFont(f)
            fm = QFontMetrics(f)
            nr = QRect(round(box.left()), round(box.bottom()) + 5, tw, 16)
            p.setPen(QColor(theme.ACCENT if (sel or it.is_open) else theme.FG))
            p.drawText(nr, Qt.AlignHCenter | Qt.AlignVCenter, elide_name(fm, it.name, tw))
            if it.kind == "seq" and it.seq:   # 장수 · 해상도(첫 프레임) · 빠진 장수(있을 때만)
                f2 = QFont(p.font())
                f2.setPixelSize(10)
                p.setFont(f2)
                fm2 = QFontMetrics(f2)
                miss = tr("br.seq.missing", n=it.seq.missing_count) if it.seq.missing_count else ""
                base = "  ·  ".join(x for x in (tr("br.seq.frames", n=it.seq.count),
                                                 f"{it.res[0]}×{it.res[1]}" if it.res else "") if x)
                mw = fm2.horizontalAdvance("  ·  " + miss) if miss else 0
                base = fm2.elidedText(base, Qt.ElideRight, max(20, tw - mw))
                total = fm2.horizontalAdvance(base) + mw
                x0 = nr.left() + max(0, (tw - total) // 2)
                ir_ = QRect(x0, nr.bottom() + 1, total + 4, 13)
                p.setPen(QColor(theme.FG_DIM))
                p.drawText(ir_, Qt.AlignLeft | Qt.AlignVCenter, base)
                if miss:
                    p.setPen(QColor("#e0675a"))
                    p.drawText(ir_.adjusted(fm2.horizontalAdvance(base), 0, 0, 0), Qt.AlignLeft | Qt.AlignVCenter, "  ·  " + miss)
        if self.checks and it.kind != "folder" and (sel or hot or self.view._hover_row == index.row() or self.view.select_mode):
            p.setOpacity(1.0)
            self._paint_check(p, r, sel, self.view._circle_hot == index.row())
        p.restore()


# ================= 보기 =================
DRAG_SIDE = 72      # 끌 때 따라오는 그림의 긴 변(논리 px)
DRAG_GAP = 12       # 커서와 그림 사이


def drag_pixmap(item, count: int, mgr, dpr: float) -> QPixmap:
    """끌기 그림: 썸네일(아직 없으면 종류 아이콘)을 작고 약간 투명하게, 여러 개면 개수 배지"""
    thumb = None if item.kind == "folder" else mgr.pixmap(item.req.key)
    if thumb is not None and not thumb.isNull():
        s = DRAG_SIDE / max(thumb.width(), thumb.height())
        size = QSize(max(1, round(thumb.width() * s)), max(1, round(thumb.height() * s)))
    else:
        thumb, size = None, QSize(DRAG_SIDE, DRAG_SIDE)
    out = QPixmap(size * dpr)
    out.setDevicePixelRatio(dpr)
    out.fill(Qt.transparent)
    p = QPainter(out)
    p.setRenderHint(QPainter.Antialiasing)
    p.setRenderHint(QPainter.SmoothPixmapTransform)
    p.setOpacity(0.8)
    box = QRectF(0, 0, size.width(), size.height())
    if thumb is not None:
        p.drawPixmap(box, thumb, QRectF(thumb.rect()))
    elif item.kind == "folder":
        draw_folder(p, box)
    else:
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(theme.BG2))
        p.drawRoundedRect(box, 6, 6)
        badge_icon(item.kind).paint(p, box.adjusted(20, 20, -20, -20).toRect())
    if count > 1:
        p.setOpacity(1.0)
        f = QFont(p.font())
        f.setPixelSize(12)
        f.setBold(True)
        p.setFont(f)
        text = str(count)
        w = max(20, QFontMetrics(f).horizontalAdvance(text) + 10)
        badge = QRectF(max(0, size.width() - w - 2), 2, min(w, size.width()), min(20, size.height()))
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(theme.ACCENT))
        p.drawRoundedRect(badge, badge.height() / 2, badge.height() / 2)
        p.setPen(QColor("#1a1a1a"))
        p.drawText(badge, Qt.AlignCenter, text)
    p.end()
    return out


class GridView(QListView):
    activatedItem = Signal(object)
    upRequested = Signal()
    backRequested = Signal()
    forwardRequested = Signal()
    dragState = Signal(bool)       # 끌기 시작 True / 끝 False (비교 슬롯 받침을 그동안만 보여 주려고)
    enterPressed = Signal()        # Enter(수식 키 없이): 2개 이상 골라 놓았으면 비교, 아니면 열기는 브라우저가 정한다

    def startDrag(self, actions):
        """Qt 기본 동작과 같되, 따라오는 그림만 작게 만들어 커서 오른쪽 아래에 둔다(놓을 폴더를 가리지 않게)"""
        ix = [i for i in self.selectedIndexes() if i.flags() & Qt.ItemIsDragEnabled]
        if not ix:
            return
        cur = self.currentIndex()
        lead = cur if cur in ix else ix[0]
        drag = QDrag(self)
        drag.setMimeData(self.model().mimeData(ix))
        drag.setPixmap(drag_pixmap(lead.data(Qt.UserRole), len(ix), self.itemDelegate().mgr, self.devicePixelRatioF()))
        drag.setHotSpot(QPoint(-DRAG_GAP, -DRAG_GAP))
        default = self.defaultDropAction()
        if not actions & default:
            default = Qt.CopyAction if actions & Qt.CopyAction else Qt.IgnoreAction
        self.dragState.emit(True)
        try:
            drag.exec(actions, default)
        finally:
            self.dragState.emit(False)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setViewMode(QListView.IconMode)
        self.setResizeMode(QListView.Adjust)
        self.setMovement(QListView.Static)
        self.setWrapping(True)
        self.setUniformItemSizes(True)
        self.setSpacing(0)
        self.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.setDragEnabled(True)
        self.setDragDropMode(QAbstractItemView.DragOnly)
        self.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.setMouseTracking(True)
        self.setFrameShape(QListView.NoFrame)
        self.setContextMenuPolicy(Qt.CustomContextMenu)
        self._anchor = -1           # Shift+클릭 범위의 기준(마지막으로 일반·Cmd/Ctrl 클릭한 행)
        self.circles = False        # 체크 동그라미(브라우저만 켠다)
        self.circle_tip = ""
        self.select_mode = False    # 사용자가 직접 고르는 중(동그라미·Cmd/Ctrl/Shift 클릭·사각형 끌기): 일반 클릭도 선택 토글
        self._circle_hot = -1       # 마우스가 올라가 있는 체크 동그라미의 행
        self._hover_row = -1        # 마우스가 올라가 있는 칸의 행(Qt 의 호버 상태가 안 오는 환경에서도 동그라미를 보이려고 직접 추적)
        self._press_multi = False   # 이번 누름이 선택용(수식 키·빈 곳에서 시작한 사각형 끌기)이었나
        self._sel_press = False     # 이번 누름이 선택 모드의 일반 클릭(= Cmd/Ctrl 누름으로 바꿔 처리)이었나

    def focusNextPrevChild(self, _next):
        return False                # Tab 은 포커스 이동이 아니라 창 단축키(사이드바 접기/펴기)로 쓴다

    def _on_circle(self, ix, pos: QPoint) -> bool:
        if not (self.circles and ix.isValid() and ix.row() < len(self.model().items) and self.model().items[ix.row()].kind != "folder"):
            return False
        return self.itemDelegate().check_rect(self.visualRect(ix)).contains(pos)

    def toggle_row(self, ix):
        """한 칸의 선택을 뒤집는다(열지 않음)"""
        sm = self.selectionModel()
        sm.select(ix, SM.Toggle)
        sm.setCurrentIndex(ix, SM.NoUpdate)
        self._anchor = ix.row()
        self.select_mode = sm.hasSelection()
        self.viewport().update()

    def _ctrl(self, e: QMouseEvent) -> QMouseEvent:
        """수식 키 없는 누름을 Cmd/Ctrl 누름으로 바꿔 Qt 의 토글·끌기 처리를 그대로 쓴다(선택 모드의 일반 클릭)"""
        return QMouseEvent(e.type(), e.position(), e.scenePosition(), e.globalPosition(), e.button(), e.buttons(),
                           e.modifiers() | Qt.ControlModifier)

    def mousePressEvent(self, e):
        mods = e.modifiers() & (Qt.ControlModifier | Qt.ShiftModifier | Qt.MetaModifier | Qt.AltModifier)
        pos = e.position().toPoint()
        ix = self.indexAt(pos)
        if e.button() == Qt.LeftButton:
            self._press_multi = bool(mods & (Qt.ControlModifier | Qt.ShiftModifier | Qt.MetaModifier)) or not ix.isValid()
            if not ix.isValid():
                if not mods:
                    self.clearSelection()       # 빈 곳을 누르면 전체 해제
                    self.setCurrentIndex(QModelIndex())
                    self.select_mode = False
                self._anchor = -1
                super().mousePressEvent(e)
                return
            if self._on_circle(ix, pos):        # 체크 동그라미: 열지 않고 선택/해제(수식 키 없이도 여러 개)
                self._press_multi = False
                self.toggle_row(ix)
                e.accept()
                return
            if mods & Qt.ShiftModifier and not mods & (Qt.AltModifier | Qt.MetaModifier):
                # 아이콘 보기의 기본 Shift 선택은 그림 위치의 사각형이라, 이름 순서대로 앵커~누른 곳 범위를 직접 고른다
                a = self._anchor if self._anchor >= 0 else (self.currentIndex().row() if self.currentIndex().isValid() else ix.row())
                lo, hi = sorted((a, ix.row()))
                sel = QItemSelection(self.model().index(lo, 0), self.model().index(hi, 0))
                sm = self.selectionModel()
                sm.select(sel, SM.Select if mods & Qt.ControlModifier else SM.ClearAndSelect)
                sm.setCurrentIndex(ix, SM.NoUpdate)
                self.select_mode = sm.hasSelection()
                e.accept()
                return
            if self.select_mode and not mods and self.circles:
                self._press_multi = False             # 선택 모드: 일반 클릭은 토글
                self._sel_press = True
                if self.model().items[ix.row()].kind == "folder":
                    self._sel_press = False
                    e.accept()
                    return
                self._anchor = ix.row()
                super().mousePressEvent(self._ctrl(e))
                return
            self._anchor = ix.row()
        super().mousePressEvent(e)

    def mouseMoveEvent(self, e):
        if self.circles:
            ix = self.indexAt(e.position().toPoint())
            row = ix.row() if self._on_circle(ix, e.position().toPoint()) else -1
            if row != self._circle_hot or ix.row() != self._hover_row:
                self._circle_hot, self._hover_row = row, ix.row()
                self.viewport().setCursor(Qt.PointingHandCursor if row >= 0 else Qt.ArrowCursor)
                self.viewport().update()
        super().mouseMoveEvent(e)

    def leaveEvent(self, e):
        if self._circle_hot != -1 or self._hover_row != -1:
            self._circle_hot = self._hover_row = -1
            self.viewport().update()
        super().leaveEvent(e)

    def viewportEvent(self, e):
        if e.type() == QEvent.ToolTip and self.circles and self.circle_tip:
            pos = e.pos()
            if self._on_circle(self.indexAt(pos), pos):
                QToolTip.showText(e.globalPos(), self.circle_tip, self.viewport())
                return True
        return super().viewportEvent(e)

    def mouseReleaseEvent(self, e):
        if self._sel_press and e.button() == Qt.LeftButton:
            self._sel_press = False
            super().mouseReleaseEvent(self._ctrl(e))    # 선택 모드 일반 클릭의 뗌(눌러 둔 선택 항목은 여기서 해제된다)
        else:
            super().mouseReleaseEvent(e)
        if e.button() == Qt.LeftButton:
            if self._press_multi and self.circles:      # 수식 키 클릭·사각형 끌기로 골랐으면 선택 모드
                self.select_mode = self.selectionModel().hasSelection()
                self.viewport().update()
            self._press_multi = False

    def keyPressEvent(self, e):
        k, m = e.key(), e.modifiers()
        if k in (Qt.Key_Return, Qt.Key_Enter) and not m & (Qt.ControlModifier | Qt.AltModifier):
            if self.circles:
                self.enterPressed.emit()
            else:
                ix = self.currentIndex()
                if ix.isValid():
                    self.activatedItem.emit(ix)
            e.accept()
            return
        if (k == Qt.Key_Backspace and not m & Qt.ControlModifier) or (k == Qt.Key_Up and m & Qt.ControlModifier):   # ⌘⌫ 는 휴지통 키
            self.upRequested.emit()
            e.accept()
            return
        if k == Qt.Key_Left and m & Qt.AltModifier or k == Qt.Key_BracketLeft and m & Qt.ControlModifier:
            self.backRequested.emit()
            e.accept()
            return
        if k == Qt.Key_Right and m & Qt.AltModifier or k == Qt.Key_BracketRight and m & Qt.ControlModifier:
            self.forwardRequested.emit()
            e.accept()
            return
        if k in (Qt.Key_Escape, Qt.Key_Tab, Qt.Key_Space) and not m:
            e.ignore()  # Esc·Tab 은 창 단축키로, Space 는 아무것도 안 함
            return
        super().keyPressEvent(e)

    resized = Signal()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.resized.emit()

    def mouseDoubleClickEvent(self, e):
        pos = e.position().toPoint()
        ix = self.indexAt(pos)
        if e.button() == Qt.LeftButton and self._on_circle(ix, pos):
            self.mousePressEvent(e)     # 체크 동그라미를 빠르게 두 번 누르면 열지 않고 선택 토글
        elif ix.isValid() and e.button() == Qt.LeftButton:
            self.activatedItem.emit(ix)
        else:
            super().mouseDoubleClickEvent(e)


class _Search(QLineEdit):
    escaped = Signal()

    def keyPressEvent(self, e):
        if e.key() == Qt.Key_Escape:
            self.clear()
            self.escaped.emit()
            e.accept()
            return
        super().keyPressEvent(e)


class _SlotDrop(QLabel):
    dropped = Signal(int, list)

    def __init__(self, n: int, parent=None):
        super().__init__(parent)
        self.n = n
        self.setObjectName("slotdrop")
        self.setAcceptDrops(True)
        self.setMinimumWidth(110)
        self.setFixedHeight(24)
        self.setTextInteractionFlags(Qt.NoTextInteraction)

    def dragEnterEvent(self, e):
        if e.mimeData().hasFormat(ITEMS_MIME):
            e.acceptProposedAction()
            self.setProperty("hot", True)
            self.style().polish(self)

    def dragLeaveEvent(self, e):
        self.setProperty("hot", False)
        self.style().polish(self)

    def dropEvent(self, e):
        self.setProperty("hot", False)
        self.style().polish(self)
        es = entries_from_mime(e.mimeData())
        if es:
            self.dropped.emit(self.n, es)
            e.acceptProposedAction()


def _tb(text="", tip="", obj="textbtn") -> QToolButton:
    b = QToolButton()
    b.setObjectName(obj)
    b.setText(text)
    b.setFocusPolicy(Qt.NoFocus)
    b.setFixedHeight(24)
    return b


class Crumbs(QWidget):
    """경로 조각(눌러서 이동). 폭이 모자라면 앞쪽을 「…」 메뉴로 접는다."""

    navigate = Signal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.parts: list[Path] = []
        self.h = QHBoxLayout(self)
        self.h.setContentsMargins(0, 0, 0, 0)
        self.h.setSpacing(0)
        self.setMinimumWidth(120)
        self.setFixedHeight(26)

    def set_path(self, p: Path):
        p = Path(p)
        self.parts = [Path(*p.parts[:i + 1]) for i in range(len(p.parts))]
        self._build()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._build()

    def _label(self, path: Path) -> str:
        return disp(path.name or str(path))

    def _build(self):
        while self.h.count():
            it = self.h.takeAt(0)
            w = it.widget()
            if w:
                w.hide()
                w.setParent(None)
                w.deleteLater()
        if not self.parts:
            return
        fm = self.fontMetrics()
        widths = [fm.horizontalAdvance(self._label(p)) + 20 + 12 for p in self.parts]
        avail = self.width() - 8
        start = 0
        while start < len(self.parts) - 1 and sum(widths[start:]) + (30 if start else 0) > avail:
            start += 1
        if start:
            b = _tb("…", obj="crumb")
            b.setToolTip(tr("br.crumb_more"))
            m = QMenu(b)
            for p in self.parts[:start][::-1]:
                m.addAction(self._label(p), lambda p=p: self.navigate.emit(p))
            b.setMenu(m)
            b.setPopupMode(QToolButton.InstantPopup)
            self.h.addWidget(b)
        for i in range(start, len(self.parts)):
            p = self.parts[i]
            last = i == len(self.parts) - 1
            b = _tb(self._label(p), obj="crumb_last" if last else "crumb")
            b.clicked.connect(lambda _c=False, p=p: self.navigate.emit(p))
            b.setToolTip(tr("br.crumb_go", p=disp(p)))
            self.h.addWidget(b)
            if not last:
                s = QLabel("›")
                s.setObjectName("crumbsep")
                self.h.addWidget(s)
        self.h.addStretch(1)


class _PathEdit(QLineEdit):
    """경로 칸: Enter = 이동 요청(returnPressed), Esc = 취소(escaped), 포커스를 잃으면 lost"""
    escaped = Signal()
    lost = Signal()

    def keyPressEvent(self, e):
        if e.key() == Qt.Key_Escape:
            self.escaped.emit()
            e.accept()
            return
        super().keyPressEvent(e)

    def focusOutEvent(self, e):
        super().focusOutEvent(e)
        self.lost.emit()


@dataclass(eq=False)
class _Tab:
    """탭 하나의 상태: 폴더·뒤로/앞으로 기록·스크롤·선택. items 는 떠날 때 나열이 끝나 있던 목록(바로 되살리려고)."""
    folder: Path | None = None
    back: list = field(default_factory=list)
    fwd: list = field(default_factory=list)
    sel: list = field(default_factory=list)
    cur: Path | None = None
    scroll: int = 0
    select_mode: bool = False
    items: list | None = None
    at: float = 0.0
    stamp: int | None = None    # items 를 읽을 때의 폴더 수정 시각
    free: int = -1
    lazy: bool = False       # 되살린 탭을 아직 다 읽은 적 없다: 화면 스레드에서 있는지 확인하지 않는다(응답 없는 드라이브)


def tab_row(on_new):
    """탭 줄(폴더 탭·보드 탭 공용): (줄 위젯, QTabBar, 「+」 단추)"""
    bar = QTabBar()
    bar.setObjectName("brtabbar")
    bar.setExpanding(False)
    bar.setMovable(False)
    bar.setDrawBase(False)
    bar.setElideMode(Qt.ElideRight)
    bar.setFocusPolicy(Qt.NoFocus)
    plus = _tb("+", obj="navbtn")
    plus.setFixedSize(26, 24)
    plus.clicked.connect(lambda _c=False: on_new())
    h = QHBoxLayout()
    h.setContentsMargins(10, 0, 10, 4)
    h.setSpacing(2)
    h.addWidget(bar)
    h.addWidget(plus)
    h.addStretch(1)
    row = QWidget()
    row.setObjectName("brtabs")
    row.setLayout(h)
    row.setFixedHeight(28)
    return row, bar, plus


def tab_close_button(tip: str, fn) -> QToolButton:
    b = _tb("×", obj="tabclose")
    b.setFixedSize(16, 16)
    b.setToolTip(tip)
    b.clicked.connect(lambda _c=False: fn())
    return b


# ================= 브라우저 =================
class Browser(QWidget):
    batchRenameRequested = Signal()
    moveRequested = Signal()             # 우클릭 「다른 폴더로 옮기기…」(고른 항목)
    openRequested = Signal(object)       # Entry
    compareRequested = Signal(list)      # [Entry]
    viewerRequested = Signal()
    _order_arrow = False                 # 도구 줄이 좁아 정렬 방향 단추를 화살표만으로 줄였는지(_relayout_bar)
    viewModeChanged = Signal(str)
    boardRequested = Signal(list)        # [Entry]
    slotOpenRequested = Signal(int, list)  # (슬롯 0~3, [Entry]) — 패널 우클릭 「슬롯 N 에 열기」
    slotDropped = Signal(int, list)      # (슬롯 0~3, [Entry])
    folderChanged = Signal(object)
    sidebarToggled = Signal(bool)        # 사이드바를 접거나 폈다(메뉴 체크·단추 동기)
    leftPanesRequested = Signal()        # external_sidebar: 사이드바 단추 = 창의 왼쪽 두 칸 접기/펴기
    sortChanged = Signal()
    loaded = Signal()                    # 지금 폴더를 다 읽어 보여 줬다
    folderPicked = Signal(object)        # 바깥에 놓인 사이드바에서 폴더를 골랐다(external_sidebar=True 일 때)
    pathsGone = Signal(list)             # [경로 문자열] — 이름이 바뀌었거나 휴지통으로 간 파일·폴더(열려 있던 것은 창이 닫는다)
    notice = Signal(str)                 # 상태 줄에 띄울 알림(예: 5개 이상 골라 앞의 4개만 비교로 보냄)
    kindFilterChanged = Signal(str)
    modelsFound = Signal()               # 지금 폴더에 3D 파일이 있다
    hiddenChanged = Signal(bool)         # 「숨김 보기」를 켜거나 껐다(창이 다른 목록·다른 창을 맞춘다)
    seqPrefsChanged = Signal(object)     # 폴더(Path) — 그 폴더의 시퀀스 묶기·펼치기 설정이 바뀌었다(패널 등 다른 목록이 refresh_seq_prefs 로 따라간다)

    def __init__(self, parent=None, compact: bool = False, external_sidebar: bool = False):
        """compact=True 는 뷰어 왼쪽 파일 패널용 축소판: 같은 모델·나열·썸네일·시퀀스 묶기를 쓰고,
        머리(이동·즐겨찾기·경로·검색·정렬·보기 방식)와 한 번 클릭 열기만 다르다(전체 화면은 더블클릭·Enter)."""
        super().__init__(parent)
        self.setObjectName("panelbrowser" if compact else "browser")
        self.compact = compact
        self.split = None                # 사이드바를 이 안에 둘 때만 있는 가로 스플리터
        self.external_sidebar = bool(external_sidebar) and not compact   # True 면 사이드바는 메인 창 스플리터가 맡는다
        self._sb_want = True
        self.cfg = None
        self.prefs: FolderPrefs = folder_prefs(None)   # 폴더별 시퀀스 설정(load 에서 cfg 에 연결)
        self.mode = "list" if compact else "grid"
        self._open_srcs: list = []
        self.mgr = thumbs.shared()
        self.folder: Path | None = None
        self._all: list[Item] = []
        self._gen = 0
        self._scan: _Scan | None = None
        self._loading = False
        self._scan_ok = True
        self._scanned_at = 0.0
        self.seq_only = False            # 「시퀀스」 모드: 폴더와 시퀀스 묶음만 보인다(표시 필터, 폴더별 저장 설정은 그대로)
        self.tabs: list[_Tab] = [_Tab()]
        self.tab_i = 0
        self._back: list[Path] = self.tabs[0].back     # 지금 탭의 기록(탭을 바꾸면 그 탭 것으로 바뀐다)
        self._fwd: list[Path] = self.tabs[0].fwd
        self.tabbar = None
        self.show_hidden = False
        self.view_kind = "grid"          # 썸네일 화면의 보기: grid(아이콘) | table(목록)
        self._free = -1                  # 이 폴더가 있는 볼륨의 여유 바이트
        self._tab_restore = None
        self._restore_when_shown = False     # 화면에 없을 때 되살린 탭: 선택·스크롤은 보일 때
        self._cols_ready = False
        self._cols_vw = 0
        self._hdr_guard = False
        self._select_src = None
        self._kept: list[Path] = []      # 방금 비교로 보낸 항목들: 뷰어에서 돌아오면 이 선택을 되살린다
        self.sort_key, self.sort_desc = "name", False
        self.query = ""
        self.kind_filter = "all"         # 종류 거르기: 폴더·탭을 옮겨도 유지, 저장하지 않아 다시 켜면 「모든 파일」
        self.pool = DaemonPool(3)
        # 제자리 갱신: 보이는 폴더의 수정 시각을 뒤에서 보고, 바뀌면 300ms 모아 다시 읽어 달라진 것만 반영
        self._stamp: int | None = None   # 지금 목록을 읽을 때의 폴더 수정 시각
        self._fresh: tuple | None = None # 진행 중인 다시 읽기 (_Scan, 항목)
        self._fresh_again = False
        self._fresh_t0 = self._next_ok = 0.0
        self._reveal: set = set()        # 다시 읽은 뒤 골라 보일 경로(되돌리기)
        self._dragging = False
        self._statting: Path | None = None
        self._stat_pool = DaemonPool(2)  # 응답 없는 드라이브가 나열 스레드를 붙잡지 않게 따로
        self._stat_sig = _StatSignals()
        self._stat_sig.done.connect(self._on_stat)
        self._dt = QTimer(self)
        self._dt.setSingleShot(True)
        self._dt.setInterval(300)
        self._dt.timeout.connect(self._refresh_later)
        self._poll_t = QTimer(self)
        self._poll_t.setInterval(500)
        self._poll_t.timeout.connect(self._poll_folder)
        self._poll_t.start()

        # ---- 위 줄: 이동 + 경로 ----
        self.b_back, self.b_fwd, self.b_up = _tb("←", obj="navbtn"), _tb("→", obj="navbtn"), _tb("↑", obj="navbtn")
        for b in (self.b_back, self.b_fwd, self.b_up):
            b.setFixedSize(28, 26)
        self.crumbs = Crumbs()
        self.b_sidebar = _tb(obj="navbtn")
        self.b_sidebar.setIcon(icon("panel"))
        self.b_sidebar.setCheckable(True)
        self.b_sidebar.setFixedSize(28, 26)
        self.b_compare = _tb()
        self.b_board = _tb()
        self.b_viewer = _tb()
        self.b_refresh, self.b_computer = _tb(obj="navbtn"), _tb(obj="navbtn")
        self.b_refresh.setIcon(icon("refresh"))
        self.b_computer.setIcon(icon("computer"))
        self.b_hidden, self.b_vlist, self.b_vgrid = _tb(obj="navbtn"), _tb(obj="navbtn"), _tb(obj="navbtn")
        self.b_hidden.setIcon(hidden_icon())
        self.b_vlist.setIcon(icon("vm_list"))
        self.b_vgrid.setIcon(icon("vm_small"))
        for b in (self.b_hidden, self.b_vlist, self.b_vgrid):
            b.setCheckable(True)
        for b in (self.b_refresh, self.b_computer, self.b_hidden, self.b_vlist, self.b_vgrid):
            b.setFixedSize(28, 26)
        self.path_edit = _PathEdit()
        self.path_edit.setObjectName("pathedit")
        self.path_edit.setFixedHeight(26)
        self.path_icon = QLabel()
        self.path_icon.setPixmap(icon("folder").pixmap(16, 16))
        self.pathbar = QWidget()
        pbl = QHBoxLayout(self.pathbar)
        pbl.setContentsMargins(0, 0, 0, 0)
        pbl.setSpacing(6)
        pbl.addWidget(self.path_icon)
        pbl.addWidget(self.path_edit, 1)
        self.pathbar.setMinimumWidth(60)
        self.b_refresh.clicked.connect(self.reload)
        self.b_computer.clicked.connect(self.show_computer_menu)
        self.b_hidden.clicked.connect(lambda _c=False: self.set_show_hidden(self.b_hidden.isChecked()))
        self.b_vlist.clicked.connect(lambda _c=False: self.set_view_kind("table"))
        self.b_vgrid.clicked.connect(lambda _c=False: self.set_view_kind("grid"))
        self.path_edit.returnPressed.connect(lambda: self.go_path(self.path_edit.text()))
        self.path_edit.escaped.connect(self._path_escape)
        self.path_edit.lost.connect(self._show_path)
        self.path_edit.textEdited.connect(lambda _t: self._path_bad(False))
        self.b_back.clicked.connect(self.go_back)
        self.b_fwd.clicked.connect(self.go_forward)
        self.b_up.clicked.connect(self.go_up)
        self.crumbs.navigate.connect(lambda p: self.navigate(p))
        self.b_compare.clicked.connect(self.send_compare)
        self.b_board.clicked.connect(self.send_board)
        self.b_viewer.clicked.connect(self.viewerRequested)
        top = QHBoxLayout()
        top.setContentsMargins(10, 8, 10, 2)
        top.setSpacing(2)
        if not compact:
            top.addWidget(self.b_sidebar)
            top.addSpacing(6)
        for w in (self.b_back, self.b_fwd, self.b_up):
            top.addWidget(w)
        if not compact:
            top.addWidget(self.b_refresh)
            top.addWidget(self.b_computer)
        top.addSpacing(8)
        top.addWidget(self.crumbs if compact else self.pathbar, 1)
        top.addSpacing(8)
        if not compact:
            for w in (self.b_hidden, self.b_vlist, self.b_vgrid):
                top.addWidget(w)
            top.addSpacing(8)
        top.addWidget(self.b_compare)
        top.addWidget(self.b_board)
        top.addWidget(self.b_viewer)

        # ---- 아래 줄: 크기·정렬·이름·검색 ----
        self.lbl_size = QLabel()
        self.slider = QSlider(Qt.Horizontal)
        self.slider.setRange(THUMB_MIN, THUMB_MAX)
        self.slider.setValue(THUMB_DEFAULT)
        self.slider.setFixedWidth(120)
        self.slider.setFocusPolicy(Qt.NoFocus)
        self.combo_sort = Combo()
        self.combo_sort.setFocusPolicy(Qt.NoFocus)
        self.lbl_sort = QLabel()   # 정렬 아이콘(↕): 칸 앞에 붙여 정렬 칸임을 알린다(좁으면 글 대신 이것만 남는다)
        self.lbl_sort.setPixmap(icon("sort", 18).pixmap(18, 18))
        self.b_order = _tb(obj="textbtn")
        self.chk_names = QCheckBox()
        self.chk_names.setChecked(True)
        self.chk_names.setFocusPolicy(Qt.NoFocus)
        self.chk_seq = QCheckBox()   # 시퀀스 묶기(폴더별 기억) — 썸네일 화면 도구 줄
        self.chk_seq.setChecked(True)
        self.chk_seq.setFocusPolicy(Qt.NoFocus)
        self.chk_seq.toggled.connect(self.set_seq_group)
        for c in (self.chk_names, self.chk_seq):
            c.setAttribute(Qt.WA_LayoutUsesWidgetRect)   # 맥 스타일 여백만큼 옆 칸과 겹치지 않게
        if not compact:
            self.kindw = QWidget()           # 종류 거르기: 붙어 있는 단추 3개(하나만 선택)
            self.kind_btns: dict[str, QToolButton] = {}
            row = QHBoxLayout(self.kindw)
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(0)
            grp = QButtonGroup(self.kindw)
            for k, seg in zip(KIND_FILTERS, ("first", "mid", "mid2", "last")):
                b = self.kind_btns[k] = _tb(obj="kindbtn")
                b.setProperty("seg", seg)
                b.setCheckable(True)
                b.setChecked(k == self.kind_filter)
                b.clicked.connect(lambda _c=False, k=k: self.set_kind_filter(k))
                grp.addButton(b)
                row.addWidget(b)
        self.search = _Search()
        self.search.setClearButtonEnabled(True)
        self.search.setMinimumWidth(120)
        self.search.setMaximumWidth(260)
        self.lbl_count = QLabel()
        self.lbl_count.setObjectName("brcount")
        self.slider.valueChanged.connect(self.set_thumb_size)
        self.combo_sort.activated.connect(self._pick_sort)
        self.b_order.clicked.connect(lambda: self.set_sort(self.sort_key, not self.sort_desc))
        self.chk_names.toggled.connect(self.set_show_names)
        self.search.textChanged.connect(self.set_filter)
        self.search.escaped.connect(lambda: self.view.setFocus())
        bar = QHBoxLayout()   # 크기·정렬·이름·검색: 보통 화면에서는 위 줄 오른쪽에 이어 붙여 한 줄로 쓴다
        bar.setContentsMargins(0, 0, 0, 0)
        bar.setSpacing(8)
        if not compact:
            bar.addWidget(self.kindw)
            bar.addSpacing(6)
        bar.addWidget(self.lbl_size)
        bar.addWidget(self.slider)
        bar.addSpacing(6)
        bar.addWidget(self.lbl_sort)
        bar.addWidget(self.combo_sort)
        bar.addWidget(self.b_order)
        bar.addWidget(self.chk_names)
        if not compact:
            bar.addWidget(self.chk_seq)
        if compact:
            bar.addWidget(self.search)
            bar.addWidget(self.lbl_count)
        else:
            bar.addStretch(1)
        if not compact:
            self.barw = QWidget()    # 폭이 모자라면 위 줄에서 아래 줄로 옮겨 가는 도구 묶음(_relayout_bar)
            # 더 좁으면 종류 단추만 묶음 안의 윗줄로: 부모가 안 바뀌어 보임·숨김(시퀀스 화면)이 그대로다
            self.bar_row, self.row_kind = bar, QHBoxLayout()
            col = QVBoxLayout(self.barw)
            col.setContentsMargins(0, 0, 0, 0)
            col.setSpacing(4)
            col.addLayout(self.row_kind)
            col.addLayout(bar)
            top.insertWidget(top.indexOf(self.b_compare), self.barw)
            top.insertSpacing(top.indexOf(self.b_compare), 8)
            top.setContentsMargins(10, 8, 10, 6)
            top.setSpacing(2)

        # ---- 격자 ----
        self.model = GridModel(self)
        self.view = GridView()
        self.view.setModel(self.model)
        self.delegate = ThumbDelegate(self.view)
        self.view.setItemDelegate(self.delegate)
        self.view.circles = self.delegate.checks = not compact   # 체크 동그라미·선택 모드(패널은 한 번 클릭 = 열기 그대로)
        self.view.resized.connect(self._apply_cell)
        self.view.activatedItem.connect(self._activate)
        self.view.enterPressed.connect(self._enter)
        self.view.upRequested.connect(self.go_up)
        self.view.backRequested.connect(self.go_back)
        self.view.forwardRequested.connect(self.go_forward)
        self.view.customContextMenuRequested.connect(self._menu)
        self.view.selectionModel().selectionChanged.connect(self._sel_changed)
        self.view.dragState.connect(self._set_dragging)
        self.view.verticalScrollBar().valueChanged.connect(lambda _v: self._want_soon())
        self.empty = QLabel()
        self.empty.setObjectName("brempty")
        self.empty.setAlignment(Qt.AlignCenter)
        self.empty.setWordWrap(True)
        self.empty.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.empty.setParent(self.view.viewport())
        self.empty.hide()

        # ---- 슬롯 받침 ----
        self.lbl_tray = QLabel()
        self.lbl_tray.setObjectName("brcount")
        self.slots = [_SlotDrop(i) for i in range(4)]
        tray = QHBoxLayout()
        tray.setContentsMargins(10, 4, 10, 8)
        tray.setSpacing(6)
        tray.addWidget(self.lbl_tray)
        for s in self.slots:
            s.dropped.connect(self.slotDropped)
            tray.addWidget(s, 1)
        self.tray = QWidget()
        self.tray.setObjectName("brtray")
        self.tray.setLayout(tray)

        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)
        self.sidebar_w = 220
        if not compact:
            right = QWidget()
            rv = QVBoxLayout(right)
            rv.setContentsMargins(0, 0, 0, 0)
            rv.setSpacing(0)
            topw = QWidget()   # 좁아져도 창의 최소 폭을 키우지 않게(넘치면 오른쪽이 잘림) 최소 폭 0 으로 싼다
            self.topw = topw
            self.top_row = top
            self.top_outer = QVBoxLayout(topw)
            self.top_outer.setContentsMargins(0, 0, 0, 0)
            self.top_outer.setSpacing(0)
            self.top_outer.addLayout(top)
            self.act_rows = [QHBoxLayout() for _ in self._action_groups()]   # 좁을 때 단추가 내려오는 줄
            self.row2 = QHBoxLayout()                    # 도구 묶음이 내려오면 여백을 준다(_relayout_bar)
            for lay in (*self.act_rows, self.row2):
                lay.setContentsMargins(0, 0, 0, 0)
                lay.setSpacing(2)
                self.top_outer.addLayout(lay)
            top.setSizeConstraint(QLayout.SetNoConstraint)
            topw.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
            self._row_h = top.sizeHint().height()
            topw.setFixedHeight(self._row_h)
            self.crumbs.setMinimumWidth(60)
            topw.installEventFilter(self)   # 도구 줄 배치는 이 폭이 실제로 바뀐 뒤에 다시 잰다
            self._build_finder_parts()
            rv.addWidget(topw)
            rv.addWidget(self.tabw)
            rv.addWidget(self.hdr_wrap)
            rv.addWidget(self.view, 1)
            rv.addWidget(self.tray)
            rv.addWidget(self.statusw)
            self.tray.setVisible(False)   # 썸네일을 끌고 있을 때만 보인다(비교 슬롯에 놓으려고 끌 때)
            self.view.dragState.connect(self.tray.setVisible)
            self.sidebar = Sidebar(promo=self.external_sidebar)
            self.sidebar.navigateRequested.connect(self._sidebar_go)
            self.sidebar.fsChanged.connect(self._sidebar_fs)
            self.b_sidebar.setChecked(True)
            if self.external_sidebar:
                self.b_sidebar.clicked.connect(lambda _c=False: self.leftPanesRequested.emit())
                self.b_sidebar.setContextMenuPolicy(Qt.CustomContextMenu)
            else:
                self.b_sidebar.clicked.connect(lambda _c=False: self.set_sidebar(self.b_sidebar.isChecked()))
            if self.external_sidebar:
                v.addWidget(right, 1)    # 사이드바는 메인 창의 가로 스플리터 맨 왼쪽에 놓인다(폭·보이기는 창이 맡음)
            else:
                self.split = QSplitter(Qt.Horizontal)
                self.split.setChildrenCollapsible(True)
                self.split.setHandleWidth(1)
                self.split.addWidget(self.sidebar)
                self.split.addWidget(right)
                self.split.setCollapsible(1, False)
                self.split.setStretchFactor(0, 0)
                self.split.setStretchFactor(1, 1)
                self.split.setSizes([self.sidebar_w, 1000])
                self.split.splitterMoved.connect(self._sidebar_moved)
                v.addWidget(self.split, 1)
        else:
            self._build_compact(v)

        self._ct = QTimer(self)
        self._ct.setSingleShot(True)
        self._ct.setInterval(0)
        self._ct.timeout.connect(self._apply_cell)
        self.view.verticalScrollBar().rangeChanged.connect(lambda *_: self._ct.start() if self.delegate.mode == "table" else None)
        self._wt = QTimer(self)
        self._wt.setSingleShot(True)
        self._wt.setInterval(40)
        self._wt.timeout.connect(self._want_visible)
        self._rt = QTimer(self)
        self._rt.setSingleShot(True)
        self._rt.setInterval(80)
        self._rt.timeout.connect(self._rebuild)
        self._pt = QTimer(self)
        self._pt.setSingleShot(True)
        self._pt.setInterval(40)
        self._pt.timeout.connect(self.view.viewport().update)
        self.mgr.ready.connect(self._on_thumb)
        QShortcut(QKeySequence.Find, self, activated=self.focus_search, context=Qt.WidgetWithChildrenShortcut)
        QShortcut(QKeySequence("F5"), self, activated=self.reload, context=Qt.WidgetWithChildrenShortcut)
        QShortcut(QKeySequence.SelectAll, self, activated=self.select_all, context=Qt.WidgetWithChildrenShortcut)
        self.retranslate()
        if compact:
            self.set_view_mode(self.mode, save=False)
        self._apply_cell()

    def _build_finder_parts(self):
        """파인더식 부품: 폴더 탭 줄, 목록 보기의 열 머리, 아래 상태 줄(항목 수·여유 공간 + 이름 필터)"""
        self.tabw, self.tabbar, self.b_newtab = tab_row(lambda: self.new_tab())
        self.tabbar.addTab("")
        self.tabbar.currentChanged.connect(self._tab_clicked)
        self.hdr_model = QStandardItemModel(0, 4)
        self.header = QHeaderView(Qt.Horizontal)
        self.header.setObjectName("brhdr")
        self.header.setModel(self.hdr_model)
        self.header.setSectionsClickable(True)
        self.header.setSectionsMovable(False)
        self.header.setHighlightSections(False)
        self.header.setSortIndicatorShown(False)
        self.header.setStretchLastSection(True)
        self.header.setMinimumSectionSize(40)
        self.header.setSectionResizeMode(QHeaderView.Interactive)
        self.header.setFixedHeight(24)
        self.header.setFocusPolicy(Qt.NoFocus)
        self.header.sectionClicked.connect(self._hdr_click)
        self.header.sectionResized.connect(self._hdr_resized)
        self.hdr_wrap = QWidget()
        self.hdr_wrap.setObjectName("brhdr")
        hl = QHBoxLayout(self.hdr_wrap)
        hl.setContentsMargins(0, 0, 0, 0)
        hl.addWidget(self.header, 0, Qt.AlignLeft)
        hl.addStretch(1)
        self.hdr_wrap.setFixedHeight(24)
        self.hdr_wrap.setVisible(False)
        self.search.setMinimumWidth(140)
        self.search.setMaximumWidth(220)
        self.lbl_count.setContentsMargins(0, 0, 0, 0)
        sl = QHBoxLayout()
        sl.setContentsMargins(12, 4, 10, 4)
        sl.addWidget(self.lbl_count)
        sl.addStretch(1)
        sl.addWidget(self.search)
        self.statusw = QWidget()
        self.statusw.setObjectName("brstatus")
        self.statusw.setLayout(sl)

    def _build_compact(self, v: QVBoxLayout):
        """패널 머리: 이동·즐겨찾기·보기 방식 / 경로 / 검색·정렬, 아래에 목록, 맨 아래에 개수"""
        self.b_fav = _tb(obj="navbtn")
        self.b_fav.setIcon(icon("star"))
        self.b_fav.setFixedSize(28, 26)
        self.b_fav.clicked.connect(self.show_fav_menu)
        self.vm_btns: dict[str, QToolButton] = {}
        for m in VIEW_MODES:
            b = _tb(obj="navbtn")
            b.setIcon(icon(f"vm_{m}"))
            b.setCheckable(True)
            b.setFixedSize(26, 26)
            b.clicked.connect(lambda _c=False, m=m: self.set_view_mode(m))
            self.vm_btns[m] = b
        self.search.setMinimumWidth(40)
        self.search.setMaximumWidth(16777215)
        self.combo_sort.setMinimumWidth(40)
        self.b_order.setFixedWidth(26)
        self.crumbs.setMinimumWidth(40)
        r1 = QHBoxLayout()
        r1.setContentsMargins(6, 6, 6, 0)
        r1.setSpacing(1)
        for w in (self.b_back, self.b_fwd, self.b_up, self.b_fav):
            r1.addWidget(w)
        r1.addStretch(1)
        for b in (self.b_back, self.b_fwd, self.b_up, self.b_fav, self.b_hidden):
            b.setFixedSize(26, 26)
        self.head_views = QWidget()      # 숨김 보기 + 보기 방식: 폭이 모자라면 다음 줄로 내린다(_relayout_head)
        hv = QHBoxLayout(self.head_views)
        hv.setContentsMargins(0, 0, 0, 0)
        hv.setSpacing(1)
        for b in (self.b_hidden, *self.vm_btns.values()):
            hv.addWidget(b)
        r1.addWidget(self.head_views)
        self.head_row1 = r1
        self.head_row1b = QHBoxLayout()
        self.head_row1b.setContentsMargins(6, 0, 6, 0)
        self.head_row1b.addStretch(1)
        self.setMinimumWidth(1)          # 머리 줄의 최소 폭에 막히지 않고 좁아져야 다시 배치할 수 있다
        r2 = QHBoxLayout()
        r2.setContentsMargins(8, 2, 6, 0)
        r2.addWidget(self.crumbs, 1)
        r3 = QHBoxLayout()
        r3.setContentsMargins(6, 0, 6, 4)
        r3.setSpacing(4)
        r3.addWidget(self.search, 1)
        r3.addWidget(self.lbl_sort)
        r3.addWidget(self.combo_sort)
        r3.addWidget(self.b_order)
        self.lbl_count.setContentsMargins(10, 2, 10, 3)
        v.addLayout(r1)
        v.addLayout(self.head_row1b)
        v.addLayout(r2)
        v.addLayout(r3)
        v.addWidget(self.view, 1)
        v.addWidget(self.lbl_count)
        self.view.clicked.connect(self._clicked)

    # ---------- 폴더 사이드바(썸네일 화면 전용) ----------
    @property
    def sidebar_on(self) -> bool:
        if self.compact:
            return False
        return self._sb_want if self.split is None else not self.sidebar.isHidden()

    def set_sidebar(self, on: bool, save: bool = True):
        """사이드바 보이기/숨기기. 숨기면 마지막 폭을 기억해 다시 폈을 때 그 폭으로 돌아온다."""
        if self.compact:
            return
        on = bool(on)
        if self.split is None:   # 바깥 스플리터(메인 창)가 폭·보이기를 맡는다: 여기서는 원하는 상태만 기록하고 알린다
            self._sb_want = on
            if on and self.folder is not None:
                self.sidebar.set_current(self.folder)
        else:
            if not on and not self.sidebar.isHidden():
                self.sidebar_w = max(self.sidebar_w, self.split.sizes()[0]) if self.split.sizes()[0] > 60 else self.sidebar_w
            self.sidebar.setVisible(on)
            if on:
                total = max(self.split.width(), 600)
                self.split.setSizes([self.sidebar_w, max(100, total - self.sidebar_w)])
                if self.folder is not None:
                    self.sidebar.set_current(self.folder)
        self.b_sidebar.blockSignals(True)
        self.b_sidebar.setChecked(on)
        self.b_sidebar.blockSignals(False)
        if self.cfg is not None and save:
            self.cfg.setValue("sb_on", on)
            self.cfg.setValue("sb_width", self.sidebar_w)
        self.sidebarToggled.emit(on)

    def _sidebar_moved(self, _pos, _index):
        """손잡이를 끌어 폭을 바꾼다. 끝까지 끌면 접힌 것으로 본다(손잡이가 사라지므로 단추·F7 로 다시 편다)."""
        w = self.split.sizes()[0]
        if w < 90:
            self.set_sidebar(False)
        elif w != self.sidebar_w:
            self.sidebar_w = w
            if self.cfg is not None:
                self.cfg.setValue("sb_width", w)

    def _sidebar_go(self, p):
        p = Path(p)
        if self.external_sidebar:    # 뷰어 화면에서도 눌릴 수 있으니 어느 화면으로 갈지는 메인 창이 정한다
            self.folderPicked.emit(p)
            return
        if p != self.folder or self._loading:
            self.navigate(p)
        self.view.setFocus()

    # ---------- 패널: 보기 방식·즐겨찾기·클릭 열기 ----------
    def set_view_mode(self, mode: str, save: bool = True):
        """목록(이름만, 폭에 맞춰 여러 열) / 작은 썸네일 격자 / 큰 썸네일 격자"""
        self.mode = mode if mode in VIEW_MODES else "list"
        for m, b in self.vm_btns.items():
            b.blockSignals(True)
            b.setChecked(m == self.mode)
            b.blockSignals(False)
        self.delegate.mode = "list" if self.mode == "list" else "grid"
        if self.mode != "list":
            self.delegate.thumb = VIEW_THUMB[self.mode]
        self.view.setSpacing(0)
        self._apply_cell()
        if self.cfg is not None and save:
            self.cfg.setValue("pn_mode", self.mode)
        self.viewModeChanged.emit(self.mode)

    def _clicked(self, ix):
        """파일을 한 번 클릭하면 선택 슬롯에 열기(Ctrl/Shift/Cmd 클릭은 다중 선택용이라 열지 않는다). 폴더는 더블클릭·Enter 로 들어간다."""
        if not ix.isValid() or ix.row() >= len(self.model.items):
            return
        if QGuiApplication.keyboardModifiers() & (Qt.ControlModifier | Qt.ShiftModifier | Qt.MetaModifier | Qt.AltModifier):
            return
        it = self.model.items[ix.row()]
        if it.kind != "folder" and it.entry is not None and it.kind != "audio":
            self.openRequested.emit(it.entry)

    def favorites(self) -> list[str]:
        return places.favorites(self.cfg)

    def add_favorite(self, path=None):
        places.add_favorite(self.cfg, path if path is not None else self.folder)

    def remove_favorite(self, path):
        places.remove_favorite(self.cfg, path)

    def recent_dirs(self) -> list[str]:
        return places.recent_dirs(self.cfg)

    def _note_dir(self, folder: Path):
        places.note_dir(self.cfg, folder)

    @staticmethod
    def places() -> list[tuple[str, Path]]:
        """바로가기: 홈·문서·데스크탑·응용 프로그램·다운로드·동영상·사진 중 있는 것(places.standard_places)"""
        return [(n, p) for _k, n, p in places.standard_places()]

    @staticmethod
    def volumes() -> list[tuple[str, Path]]:
        """연결된 볼륨(/Volumes/*, 윈도우는 드라이브)"""
        return places.volumes()

    def show_fav_menu(self):
        m = self.build_fav_menu()
        self._fav_menu = m
        m.exec(self.b_fav.mapToGlobal(QPoint(0, self.b_fav.height())))

    def build_fav_menu(self) -> QMenu:
        T = AC.tip
        m = QMenu(self)
        m.setToolTipsVisible(True)

        def add(menu, text, path, tip=None):
            a = menu.addAction(text, lambda p=path: self.navigate(p))
            a.setToolTip(tip or disp(path))
            return a
        for name, p in self.places():
            add(m, name, p)
        vols = self.volumes()
        if vols:
            m.addSeparator()
            for name, p in vols:
                add(m, name, p)
        rec = [x for x in self.recent_dirs() if Path(x).is_dir()]
        sub = m.addMenu(tr("fav.recent"))
        sub.setToolTipsVisible(True)
        sub.menuAction().setToolTip(tr("fav.recent.d"))
        for x in rec:
            add(sub, disp(Path(x).name or x), Path(x))
        if not rec:
            sub.addAction(tr("recent.none")).setEnabled(False)
        m.addSeparator()
        favs = [x for x in self.favorites()]
        for x in favs:
            add(m, "★ " + disp(Path(x).name or x), Path(x))
        a = m.addAction(tr("fav.add"), lambda: self.add_favorite())
        a.setToolTip(T("panel_add_fav"))
        a.setEnabled(self.folder is not None and str(self.folder) not in favs)
        rm = m.addMenu(tr("fav.remove"))
        rm.setToolTipsVisible(True)
        rm.menuAction().setToolTip(tr("fav.remove.d"))
        for x in favs:
            rm.addAction(disp(Path(x).name or x), lambda x=x: self.remove_favorite(x)).setToolTip(disp(x))
        rm.setEnabled(bool(favs))
        return m

    def mark_open(self, sources):
        """지금 슬롯들에 열려 있는 항목을 강조(패널)"""
        self._open_srcs = [s for s in sources if s is not None]
        self._apply_open()

    def _apply_open(self):
        for it in self._all:
            it.is_open = any(self._match(it, s) for s in self._open_srcs)
        self.view.viewport().update()

    def clear_view(self):
        """폴더·목록을 비운다(재생 중단 후 목록 비우기)"""
        self._gen += 1
        self.folder = None
        self._fresh, self._stamp, self._reveal = None, None, set()
        self._all = []
        self._loading = False
        self.model.set_items([])
        self.crumbs.parts = []
        self.crumbs._build()
        self.mgr.want(self, [], priority=1)
        self._update_state()

    # ---------- 글·풍선 ----------
    def retranslate(self):
        T = AC.tip
        self.crumbs._build()      # 「…」 단추 풍선을 현재 언어로 다시 만든다
        if self.compact:
            self.b_fav.setToolTip(T("panel_fav"))
            for m, b in self.vm_btns.items():
                b.setToolTip(T(f"panel_view_{m}"))
            self.crumbs.setToolTip(T("panel_head") + (f"<div>{disp(self.folder)}</div>" if self.folder else ""))
        if not self.compact:
            if self.external_sidebar:
                from .controls import left_panes_tip
                self.b_sidebar.setToolTip(left_panes_tip())
            else:
                self.b_sidebar.setToolTip(T("sidebar_toggle"))
            self.sidebar.retranslate()
        self._hidden_tip()
        self.b_back.setToolTip(T("browser_back"))
        self.b_fwd.setToolTip(T("browser_forward"))
        self.b_up.setToolTip(T("browser_up"))
        self.b_compare.setToolTip(T("browser_compare"))
        self.view.circle_tip = AC.plain_tip(tr("br.check"), tr("br.check.d"))
        self.b_board.setText(tr("br.to_board"))
        self.b_board.setToolTip(T("board_send"))
        self.b_viewer.setText(tr("br.to_viewer"))
        self.b_viewer.setToolTip(T("browser_toggle"))
        self.lbl_size.setText(tr("br.size"))
        self.lbl_size.setToolTip(T("browser_size"))
        self.slider.setToolTip(T("browser_size"))
        cur = self.sort_key
        self.combo_sort.blockSignals(True)
        self.combo_sort.clear()
        for k in SORTS:
            self.combo_sort.addItem(tr(f"br.pick.{k}"), k)
        self.combo_sort.setCurrentIndex(SORTS.index(cur))
        self.combo_sort.blockSignals(False)
        self.combo_sort.fit_to_text()
        self.combo_sort.setToolTip(T("browser_sort"))
        self.lbl_sort.setToolTip(T("browser_sort"))
        self.b_order.setToolTip(T("browser_order"))
        self._order_text()
        if not self.compact:
            for k, b in self.kind_btns.items():
                b.setText(tr(f"br.kind.{k}"))
                b.setToolTip(T(f"kind_{k}"))
                b.setMinimumWidth(0)
                b.setMinimumWidth(b.sizeHint().width())   # 좁은 창에서도 글자가 잘리지 않게
            self.kindw.setFixedWidth(sum(b.minimumWidth() for b in self.kind_btns.values()))   # 바로 아래 폭 계산에 새 글자 폭이 들어가게
            self.b_order.setMinimumWidth(self.b_order.sizeHint().width() + 4)
        self.chk_names.setText(tr("br.names"))
        self.chk_names.setMinimumWidth(self.chk_names.sizeHint().width() + 8)   # 한 줄 도구에서 옆 검색칸에 글자가 가려지지 않게
        self.chk_seq.setText(tr("br.seq.group"))
        self.chk_seq.setMinimumWidth(self.chk_seq.sizeHint().width() + 8)
        self.chk_seq.setToolTip(AC.plain_tip(tr("br.seq.group"), tr("br.seq.group.d")))
        if not self.compact:
            self._relayout_bar()         # 글자를 다 바꾼 뒤의 폭으로 잰다
        self.chk_names.setToolTip(T("browser_names"))
        self.search.setPlaceholderText(tr("br.search" if self.compact else "br.filter"))
        self.search.setToolTip(T("browser_search"))
        if not self.compact:
            self.b_refresh.setToolTip(T("browser_refresh"))
            self.b_computer.setToolTip(T("browser_computer"))
            self.b_vlist.setToolTip(T("browser_view_list"))
            self.b_vgrid.setToolTip(T("browser_view_grid"))
            self.path_edit.setPlaceholderText(tr("br.path.ph"))
            self.path_edit.setToolTip(T("browser_path"))
            self.b_newtab.setToolTip(T("browser_new_tab"))
            self.tabbar.setToolTip(tr("br.tab.title"))
            self.header.setToolTip(tr("br.col.more"))
            for btn in self.tabbar.findChildren(QToolButton):   # 탭이 많을 때 나타나는 좌우 이동 단추
                btn.setToolTip(AC.tip("browser_prev_tab" if btn.objectName() == "ScrollLeftButton" else "browser_next_tab"))
            self._sync_hdr()
            self._refresh_tab_buttons()
        for b in self.search.findChildren(QToolButton):  # 입력칸의 지우기 단추
            b.setToolTip(T("browser_search"))
        self.lbl_tray.setText(tr("br.tray"))
        self.lbl_tray.setToolTip(T("browser_slots"))
        for s in self.slots:
            s.setToolTip(T("browser_slots"))
        self.set_slot_text(None)
        self.empty.setText(self._empty_text())
        self._update_state()
        self.view.viewport().update()

    def set_slot_text(self, names: list[str] | None):
        """받침의 슬롯 칸 글(names[i] 가 비면 「슬롯 i」 만)"""
        for i, s in enumerate(self.slots):
            n = names[i] if names and i < len(names) else ""
            s.setText(f"{i + 1}  {n}" if n else tr("br.slot_empty", n=i + 1))
            s.setProperty("full", bool(n))
            s.style().polish(s)

    def _order_text(self):
        if self.compact or self._order_arrow:
            self.b_order.setText("↓" if self.sort_desc else "↑")
        else:
            self.b_order.setText(tr("br.desc") if self.sort_desc else tr("br.asc"))

    # ---------- 설정 ----------
    def load(self, cfg):
        from .settings import as_bool, as_int

        self.cfg = cfg
        self.prefs = folder_prefs(cfg)
        self._sync_seq_check()
        if self.compact:
            self.sort_key = str(cfg.value("pn_sort", "name"))
            if self.sort_key not in SORTS:
                self.sort_key = "name"
            self.sort_desc = as_bool(cfg.value("pn_desc"), False)
            self.set_show_hidden(as_bool(cfg.value("br_hidden"), False), save=False)
            self.set_view_mode(str(cfg.value("pn_mode", "list")), save=False)
            self.retranslate()
            return
        self.sort_key = str(cfg.value("br_sort", "name"))
        if self.sort_key not in SORTS:
            self.sort_key = "name"
        self.sort_desc = as_bool(cfg.value("br_desc"), False)
        try:
            w = [int(x) for x in json.loads(str(cfg.value("br_cols", "") or "[]"))]
            if len(w) == 3 and all(a >= b for a, b in zip(w, COL_MIN[1:])):
                self._saved_cols = w
        except (ValueError, TypeError):
            pass
        self.slider.blockSignals(True)
        self.slider.setValue(max(THUMB_MIN, min(THUMB_MAX, as_int(cfg.value("br_size"), THUMB_DEFAULT))))
        self.slider.blockSignals(False)
        self.chk_names.blockSignals(True)
        self.chk_names.setChecked(as_bool(cfg.value("br_names"), True))
        self.chk_names.blockSignals(False)
        self.delegate.show_names = self.chk_names.isChecked()
        self.delegate.thumb = self.slider.value()
        self.sidebar_w = max(140, min(480, as_int(cfg.value("sb_width"), 220)))
        self.sidebar.load(cfg)
        self.set_sidebar(as_bool(cfg.value("sb_on"), True), save=False)
        self.set_show_hidden(as_bool(cfg.value("br_hidden"), False), save=False)
        self.retranslate()
        self.set_view_kind(str(cfg.value("br_view", "grid")), save=False)
        self._apply_cell()

    def save(self, cfg):
        if self.compact:
            cfg.setValue("pn_sort", self.sort_key)
            cfg.setValue("pn_desc", self.sort_desc)
            cfg.setValue("pn_mode", self.mode)
            return
        cfg.setValue("br_sort", self.sort_key)
        cfg.setValue("br_desc", self.sort_desc)
        cfg.setValue("br_size", self.slider.value())
        cfg.setValue("br_names", self.chk_names.isChecked())
        cfg.setValue("br_hidden", self.show_hidden)
        cfg.setValue("br_view", self.view_kind)
        if self._cols_ready:
            cfg.setValue("br_cols", json.dumps([self.header.sectionSize(i) for i in (1, 2, 3)]))
        cfg.setValue("sb_on", self.sidebar_on)
        cfg.setValue("sb_width", self.sidebar_w)
        self.sidebar.save(cfg)

    # ---------- 이동 ----------
    def navigate(self, folder, select=None, push: bool = True):
        folder = Path(folder)
        if push and self.folder is not None and folder != self.folder:
            self._back.append(self.folder)
            self._fwd.clear()
        self._start(folder, select)

    def _start(self, folder: Path, select):
        if folder != self.folder:
            self._kept = []
            self._tab_restore = None
        self._gen += 1
        self.folder = folder
        self._fresh, self._stamp, self._reveal, self._fresh_again, self._next_ok = None, None, set(), False, 0.0
        self._note_dir(folder)
        self._all = []
        self._select_src = select
        self._loading = True
        self.model.set_items([])
        self._free = -1
        self.crumbs.set_path(folder)
        self._tab_touch(folder)
        self._show_path()
        self.search.blockSignals(True)
        self.search.clear()
        self.query = ""
        self.search.blockSignals(False)
        self._sync_seq_check()
        group, expand = (True, ()) if self.seq_only else (self.prefs.group(folder), self.prefs.expand(folder))
        sc = _Scan(self._gen, folder, self, group, expand, self.show_hidden)
        sc.sig.progress.connect(self._on_progress)
        sc.sig.space.connect(self._on_space)
        sc.sig.batch.connect(self._on_batch)
        sc.sig.done.connect(self._on_done)
        self._scan = sc
        self.pool.start(sc)
        self.folderChanged.emit(folder)
        if not self.compact:
            self.sidebar.set_current(folder)
        self._update_state()

    def reload(self):
        if self.folder is not None:
            cur = self.current_item()
            self._start(self.folder, cur.source if cur else None)

    def go_back(self):
        if self._back and self.folder is not None:
            self._fwd.append(self.folder)
            self._start(self._back.pop(), None)

    def go_forward(self):
        if self._fwd and self.folder is not None:
            self._back.append(self.folder)
            self._start(self._fwd.pop(), None)

    def go_up(self):
        if self.folder is not None and self.folder.parent != self.folder:
            self.navigate(self.folder.parent, select=self.folder)

    def show_folder(self, folder, select=None):
        """이미 같은 폴더를 보여 주는 중이면 다시 나열하지 않고 선택만 옮긴다(5초 넘었으면 새로 나열)"""
        folder = Path(folder)
        if self.folder == folder and not self._loading and self._scan_ok:
            if time.time() - self._scanned_at >= 5.0:
                self.refresh()          # 목록을 비우지 않고 뒤에서 맞춘다(스크롤 유지)
            self.select_source(select)
            return
        if self.folder == folder:
            self._start(folder, select)
        else:
            self.navigate(folder, select)

    # ---------- 나열 결과 ----------
    def _on_progress(self, gen, n):
        if gen == self._gen:
            self.lbl_count.setText(tr("br.loading", n=n))

    def _on_batch(self, gen, items):
        if gen != self._gen:
            return
        self._all.extend(items)
        if not self._rt.isActive():
            self._rt.start()

    def _on_space(self, gen, free):
        if gen == self._gen:
            self._free = free
            self._update_state()

    def _on_done(self, gen, ok):
        if gen != self._gen:
            return
        self._loading = False
        self._scanned_at = time.time()
        self._scan_ok = ok
        self._stamp = self._scan.stamp
        self.empty.setText(self._empty_text())
        self._rt.stop()
        self._rebuild()
        if ok:                  # 못 읽었으면 되살릴 선택·스크롤을 남겨 둔다
            self.tabs[self.tab_i].lazy = False
            self._apply_tab_restore()
        if self._fresh_again:
            self._fresh_again = False
            self._dt.start()
        else:
            self._apply_reveal()
        if any(i.kind == "model" for i in self._all):
            self.modelsFound.emit()      # 곧 3D 를 열 수 있다: 본 앱이 읽기 프로세스를 미리 띄운다
        self.loaded.emit()

    def _empty_text(self) -> str:
        if not self._scan_ok:
            return tr("br.err")
        if self.seq_only:
            return tr("br.empty_seq")
        return tr("br.empty" if self.kind_filter == "all" else f"br.empty_only.{self.kind_filter}")

    def set_seq_only(self, on: bool):
        """「시퀀스」 모드 켜기/끄기: 모든 탭의 나열을 버리고 지금 폴더를 다시 나열한다(이름 필터·선택은 유지)."""
        on = bool(on)
        if on == self.seq_only:
            return
        self.seq_only = on
        for t in self.tabs:
            t.items = None
        if not self.compact:
            self.chk_seq.setVisible(not on)      # 이 모드에서는 묶기가 항상 켜짐
            self.kindw.setVisible(not on)        # 이 모드에서는 종류로 거르지 않는다
            self._relayout_bar()
        self.empty.setText(self._empty_text())
        if self.folder is not None:
            cur, text = self.current_item(), self.search.text()
            self._start(self.folder, cur.source if cur else None)
            self.search.setText(text)

    # ---------- 정렬·필터 ----------
    def _pick_sort(self, _i: int):
        """칸에서 새 항목을 고르면 그 항목의 처음 방향으로(같은 항목을 다시 고르면 방향은 그대로)"""
        key = self.combo_sort.currentData()
        desc = self.sort_desc if key == self.sort_key else SORT_DESC_FIRST.get(key, False)
        self.set_sort(key, desc)

    def set_sort(self, key: str, desc: bool):
        self.sort_key, self.sort_desc = (key if key in SORTS else "name"), bool(desc)
        self.combo_sort.blockSignals(True)
        self.combo_sort.setCurrentIndex(SORTS.index(self.sort_key))
        self.combo_sort.blockSignals(False)
        self._order_text()
        if not self.compact:
            self._sync_hdr()
        self._rebuild()
        self.sortChanged.emit()

    def set_filter(self, text: str):
        self.query = unicodedata.normalize("NFC", text).strip().lower()
        self._rebuild()

    def set_kind_filter(self, kind: str):
        """모든 파일 / 이미지만 / 영상만. 이미 나열한 목록에서 거른다(디스크를 다시 읽지 않음)."""
        kind = kind if kind in KIND_FILTERS else "all"
        if kind == self.kind_filter:
            return
        self.kind_filter = kind
        if not self.compact:
            self.kind_btns[kind].setChecked(True)
        self._rebuild()
        self.kindFilterChanged.emit(kind)

    def _sort_key(self):
        k = self.sort_key
        if k == "mtime":
            return lambda i: (i.mtime, natural_key(i.name))
        if k == "size":
            return lambda i: (i.size, natural_key(i.name))
        if k == "kind":
            return lambda i: (KIND_ORDER[i.kind], i.path.suffix.lower(), natural_key(i.name))
        return lambda i: natural_key(i.name)

    def _rebuild(self):
        sel = [i.path for i in self.selected_items()]
        cur = self.current_item()
        mode = self.view.select_mode
        scroll = self.view.verticalScrollBar().value()
        q = self.query
        had = self.delegate.seq_line
        self.delegate.seq_line = any(i.kind == "seq" for i in self._all)
        if had != self.delegate.seq_line:
            self._apply_cell()
        items = [i for i in self._all if not q or q in i.name.lower()]
        if self.seq_only:
            items = [i for i in items if i.kind in ("folder", "seq")]
        else:
            items = [i for i in items if kind_ok(self.kind_filter, i.kind)]
        fol = sorted([i for i in items if i.kind == "folder"], key=self._sort_key(), reverse=self.sort_desc)
        fil = sorted([i for i in items if i.kind != "folder"], key=self._sort_key(), reverse=self.sort_desc)
        self.model.set_items(fol + fil)
        self._restore(sel, cur.path if cur else None, scroll)
        self.view.select_mode = mode and bool(self.selected_items())
        if self._open_srcs:
            self._apply_open()
        no_seq = self.seq_only and not any(i.kind == "seq" for i in self._all)   # 폴더만 있어도 안내를 띄운다
        no_kind = not self.seq_only and self.kind_filter != "all" and not fil   # 폴더만 남아도 이유를 알린다
        self.empty.setText(self._empty_text())
        self.empty.setVisible((not self.model.items or no_seq or no_kind) and not self._loading)
        self._place_empty()
        self._apply_pending_select()
        self._update_state()
        self._want_soon()

    def _restore(self, sel, cur, scroll):
        if not self.model.items:
            return
        by = {i.path: n for n, i in enumerate(self.model.items)}
        sm = self.view.selectionModel()
        for p in sel:
            n = by.get(p)
            if n is not None:
                sm.select(self.model.index(n), SM.Select)
        if cur in by:
            sm.setCurrentIndex(self.model.index(by[cur]), SM.NoUpdate)
        self.view.verticalScrollBar().setValue(scroll)

    def _place_empty(self):
        vp = self.view.viewport()
        below = (self.seq_only or self.kind_filter != "all") and bool(self.model.items)     # 폴더 칸을 가리지 않게 아래쪽에
        self.empty.setGeometry(0, max(0, vp.height() - 80) if below else 0, vp.width(), 80)

    # ---------- 선택 ----------
    def clear_selection(self):
        """Esc·빈 곳 클릭: 선택을 모두 푼다(선택 모드도 끝)"""
        self._kept = []
        self.view.clearSelection()
        self.view.select_mode = False
        self._update_state()
        self.view.viewport().update()

    def select_all(self):
        self.view.selectAll()
        self.view.select_mode = bool(self.selected_items())
        self.view.viewport().update()

    def _sel_changed(self, *_):
        if not self.view.selectionModel().hasSelection():
            self.view.select_mode = False
        self._update_state()

    def selected_items(self) -> list[Item]:
        rows = sorted(i.row() for i in self.view.selectionModel().selectedIndexes())
        return [self.model.items[r] for r in rows]

    def current_item(self) -> Item | None:
        ix = self.view.currentIndex()
        return self.model.items[ix.row()] if ix.isValid() and ix.row() < len(self.model.items) else None

    def _match(self, it: Item, src) -> bool:
        if src is None:
            return False
        if isinstance(src, Entry):
            src = src.source
        if isinstance(src, Sequence):
            return it.seq is not None and (it.seq.prefix, it.seq.sep, it.seq.ext.lower(), it.seq.padding) == \
                (src.prefix, src.sep, src.ext.lower(), src.padding)
        return it.seq is None and it.path == Path(src)

    def select_source(self, src):
        """파일·시퀀스·폴더 하나를 선택하고 가운데로 스크롤(아직 안 나열됐으면 나열된 뒤에)"""
        self._select_src = src
        self._apply_pending_select()

    def _apply_pending_select(self):
        src = self._select_src
        if src is None:
            return
        for n, it in enumerate(self.model.items):
            if self._match(it, src):
                ix = self.model.index(n)
                sm = self.view.selectionModel()
                sm.clearSelection()
                self.view.setCurrentIndex(ix)
                sm.select(ix, SM.ClearAndSelect)
                kept = [m for m, x in enumerate(self.model.items) if x.path in self._kept]
                if len(kept) >= 2 and n in kept:     # 비교에서 돌아왔다: 방금 비교한 항목들을 계속 선택해 둔다
                    for m in kept:
                        sm.select(self.model.index(m), SM.Select)
                else:
                    self._kept = []
                self.view.select_mode = False       # 한 장을 누르면 그 한 장만 선택되게(토글이 아니라)
                self.view.scrollTo(ix, QAbstractItemView.PositionAtCenter)
                self._select_src = None
                return
        if not self._loading and self._fresh is None:
            self._select_src = None

    def entries_in_order(self) -> list[Entry]:
        """지금 보이는 순서(정렬·검색 반영)의 파일·시퀀스. 뷰어에서 화살표로 넘기는 순서가 된다."""
        return [i.entry for i in self.model.items if i.kind != "folder"]

    def focus_search(self):
        self.search.setFocus()
        self.search.selectAll()

    # ---------- 열기·비교·메뉴 ----------
    def _activate(self, ix):
        if not ix.isValid():
            return
        it: Item = self.model.items[ix.row()]
        if it.kind == "folder":
            self.navigate(it.path)
        else:
            self._kept = []
            self.openRequested.emit(it.entry)

    def _enter(self):
        """Enter: 2개 이상 골라 놓았으면 비교로 보내고, 아니면 현재 항목을 연다(폴더는 들어간다)"""
        if len(self.compare_entries()) >= 2:
            self.send_compare()
        else:
            self.open_current()

    def open_current(self):
        ix = self.view.currentIndex()
        self._activate(ix)

    def compare_entries(self) -> list[Entry]:
        its = [i for i in self.selected_items() if i.kind in SENDABLE]
        return [i.entry for i in its]

    def _note_models(self, sent: bool):
        """고른 것에 3D 가 있으면 알린다(비교·보드는 3D 를 다루지 않는다)"""
        n = sum(i.kind == "model" for i in self.selected_items())
        if n:
            self.notice.emit(tr("br.m3d_skip", n=n) if sent else tr("br.m3d_only"))

    def send_compare(self):
        """2개 이상 골랐으면 비교로(2개 좌우, 3~4개 2x2). 5개 이상이면 앞의 4개만 올리고 알린다."""
        its = [i for i in self.selected_items() if i.kind in SENDABLE]
        if len(its) < 2:
            self._note_models(False)
            return
        self._kept = [i.path for i in its]
        if len(its) > MAX_COMPARE:
            self.notice.emit(tr("br.compare_cap", n=len(its), m=MAX_COMPARE))
        self.compareRequested.emit([i.entry for i in its[:MAX_COMPARE]])
        self._note_models(True)

    def send_board(self):
        its = [i for i in self.selected_items() if i.kind in SENDABLE]
        if its:
            self.boardRequested.emit([i.entry for i in its])
        self._note_models(bool(its))

    def _menu(self, pos):
        ix = self.view.indexAt(pos)
        if not ix.isValid():
            return
        if not self.view.selectionModel().isSelected(ix):
            self.view.selectionModel().select(ix, SM.ClearAndSelect)
            self.view.setCurrentIndex(ix)
        sel = self.selected_items()
        T = AC.tip
        m = QMenu(self)
        m.setToolTipsVisible(True)
        a = m.addAction(tr("br.menu.open"), lambda: self._activate(self.view.currentIndex()))
        a.setToolTip(T("browser_open"))
        its_seq = [i for i in sel if i.kind == "seq"]
        if len(sel) == 1 and its_seq:
            s = its_seq[0].seq
            a = m.addAction(tr("menu.open_single"), lambda: self.openRequested.emit(Entry(s.path_for(s.first), "image")))
            a.setToolTip(tr("menu.open_single.d"))
        its_open = [i for i in sel if i.grp is not None]
        if its_seq and not self.seq_only:
            a = m.addAction(tr("br.menu.seq_expand"), lambda: self.expand_seqs(its_seq))
            a.setToolTip(tr("br.menu.seq_expand.d"))
        if its_open and not self.seq_only:
            a = m.addAction(tr("br.menu.seq_regroup"), lambda: self.regroup_seqs(its_open))
            a.setToolTip(tr("br.menu.seq_regroup.d"))
        # 묶기 켜기/끄기: 폴더를 골랐으면 그 폴더에, 시퀀스·번호 이어진 낱장을 골랐으면 보고 있는 폴더에. 그 밖의 파일에서는 뺀다
        targets, stem = [i.path for i in sel if i.kind == "folder"], "br.menu.seq_"
        if not targets and self.folder is not None and (its_seq or its_open or self._numbered(sel)):
            targets, stem = [self.folder], "br.menu.seqf_"
        if targets and not self.seq_only:
            key = stem + ("off" if self.prefs.group(targets[0]) else "on")
            a = m.addAction(tr(key), lambda: self.toggle_folder_group(targets))
            a.setToolTip(tr(key + ".d"))
        a = m.addAction(tr("br.menu.compare"), self.send_compare)
        a.setEnabled(len(self.compare_entries()) >= 2)
        a.setToolTip(T("browser_compare"))
        a = m.addAction(tr("br.menu.to_board"), self.send_board)
        a.setEnabled(any(i.kind in SENDABLE for i in sel))
        a.setToolTip(T("board_send"))
        if self.compact:
            files = [i.entry for i in sel if i.kind != "folder" and i.entry is not None]
            sm = m.addMenu(tr("panel.open_slot"))
            sm.setToolTipsVisible(True)
            sm.menuAction().setToolTip(T("panel_slot_open"))
            sm.setEnabled(bool(files))
            for n in range(4):
                sm.addAction(tr("slot.n", n=n + 1), lambda n=n: self.slotOpenRequested.emit(n, files)).setToolTip(T("panel_slot_open"))
        folders = [i for i in sel if i.kind == "folder"]
        a = m.addAction(tr("fav.add_item"), lambda: [self.add_favorite(i.path) for i in folders])
        a.setToolTip(T("panel_add_fav"))
        a.setEnabled(bool(folders))
        m.addSeparator()
        a = m.addAction(tr("br.menu.reveal_mac" if sys.platform == "darwin" else "br.menu.reveal_win"), lambda: reveal(sel[0].path))
        a.setToolTip(T("browser_reveal"))
        a = m.addAction(tr("br.menu.copy"), lambda: self.copy_selected_paths(sel))
        a.setToolTip(T("browser_copy"))
        shellmenu.add_browser(m, self, sel, self.model.items[ix.row()])
        m.addSeparator()
        a = m.addAction(tr("br.menu.rename"), self.rename_selected)
        a.setEnabled(len(sel) == 1 and sel[0].kind != "seq")     # 시퀀스 묶음은 파일 여러 개라 이름 바꾸기 없음(낱장으로 펼치면 가능)
        a.setToolTip(T("browser_rename"))
        if not self.compact and (len(sel) > 1 or its_seq):
            m.addAction(tr("br.menu.batch_rename"), self.batchRenameRequested.emit).setToolTip(T("batch_rename"))
        if not self.compact:
            m.addAction(tr("br.menu.move"), self.moveRequested.emit).setToolTip(T("browser_move"))
        a = m.addAction(tr("br.menu.trash"), self.trash_selected)
        a.setToolTip(T("browser_trash"))
        self._menu_obj = m
        m.exec(self.view.viewport().mapToGlobal(pos))

    def _numbered(self, sel) -> bool:
        """고른 낱장 중에 번호가 이어지는 이미지(묶을 수 있는 것)가 있는가. 나열해 둔 이름만 본다(디스크를 읽지 않는다)"""
        picked = {i.path.name for i in sel if i.kind == "image"}
        if not picked:
            return False
        seqs, _rest = group_sequences(self.folder, [i.path.name for i in self._all if i.kind == "image"])
        return any(picked.intersection(members) for _seq, members in seqs)

    # ---------- 파일 작업(우클릭·키): 이름 바꾸기·휴지통·경로 복사 ----------
    def copy_selected_paths(self, sel=None):
        sel = self.selected_items() if sel is None else sel
        if sel:
            fileops.copy_paths([i.path for i in sel])
            self.notice.emit(tr("fo.copied"))

    def rename_selected(self) -> bool:
        sel = self.selected_items()
        if len(sel) != 1 or sel[0].kind == "seq" or self.folder is None:
            return False
        old = sel[0].path
        new = fileops.rename_path(self, old)
        if new is None:
            return False
        if sel[0].kind == "folder":
            fileops.places_follow(self.cfg, old, new)
        self.pathsGone.emit([str(old)])
        self.notice.emit(tr("fo.rename.done", name=disp(new.name)))
        self._start(self.folder, new)
        if not self.compact:
            self.sidebar.rescan(self.folder)
        return True

    def trash_selected(self) -> bool:
        sel = self.selected_items()
        if not sel or self.folder is None:
            return False
        paths: list[Path] = []
        groups: list[list[Path]] = []          # 고른 항목 하나 = 묶음 하나(되돌리기 단위)
        info: list[tuple[str, int, bool]] = []
        for it in sel:
            if it.kind == "seq" and it.seq is not None:
                fr = [it.seq.path_for(n) for n in it.seq.numbers]
                info.append((it.name, len(fr), False))
            else:
                fr = [it.path]
                info.append((it.name, 0, it.kind == "folder"))
            groups.append(fr)
            paths += fr
        before = list(self.model.items)
        first = min(before.index(it) for it in sel)
        ok, bad = fileops.trash_paths(self, paths, fileops.trash_text(info))
        if bad:
            self.notice.emit(fileops.fail_text(bad[0]))
        if not ok:
            return False
        for it in sel:
            if it.kind == "folder" and it.path in ok:
                fileops.places_follow(self.cfg, it.path, None)
        fileops.note_undo(self, groups)
        self.drop_paths(ok)                    # 다시 읽지 않고 그 항목만 뺀다(스크롤 유지)
        if not self.selected_items():
            self._select_neighbor(before, first)
        self.pathsGone.emit([str(p) for p in ok])
        if not bad:
            self.notice.emit(fileops.trash_done_text(self, len(sel)))
        if not self.compact:
            self.sidebar.rescan(self.folder)
        return True

    def _select_neighbor(self, before: list, first: int):
        """지운 자리에 온 다음 항목(없으면 앞 항목)을 고른다. 열지 않고, 화면도 움직이지 않는다"""
        rows = {it: n for n, it in enumerate(self.model.items)}
        it = next((x for x in before[first:] if x in rows), None) or next((x for x in reversed(before[:first]) if x in rows), None)
        if it is None:
            return
        bar = self.view.verticalScrollBar()
        scroll = bar.value()
        self.view.selectionModel().setCurrentIndex(self.model.index(rows[it]), SM.ClearAndSelect)
        self.view._anchor = rows[it]
        bar.setValue(scroll)

    # ---------- 제자리 갱신(삭제·복원·밖에서 바뀐 것) ----------
    def drop_paths(self, gone):
        """없어진 경로들을 지금 목록과 탭에 맡겨 둔 목록에서 뺀다. 디스크를 읽지 않는다(확인은 곧이어 뒤에서)"""
        gone = {Path(p) for p in gone}

        def dead(it) -> bool:
            if it.path not in gone:
                return False
            return it.seq is None or all(it.seq.path_for(n) in gone for n in it.seq.numbers)

        def under(folder) -> bool:
            return folder is not None and (folder in gone or any(p in gone for p in folder.parents))

        for t in self.tabs:
            if t.items is not None:
                t.items = None if under(t.folder) else [i for i in t.items if not dead(i)]
        if self.folder is None:
            return
        left = [] if under(self.folder) else [i for i in self._all if not dead(i)]
        if len(left) != len(self._all):
            self._all = left
            self._rebuild_in_place()
        if under(self.folder) or any(self.folder in p.parents for p in gone):
            if self._fresh is not None:
                self._fresh_again = True       # 읽는 중인 결과에는 지운 것이 남아 있을 수 있다
            self._dt.start()

    def restored(self, paths):
        """휴지통에서 되돌아온 것: 그 폴더를 보던 목록만 뒤에서 다시 읽는다. paths 중 보이는 것은 고른다"""
        folders = {p.parent for p in paths}
        for t in self.tabs:
            if t.folder in folders:
                t.items = None
        if self.folder in folders:
            self._reveal = {p for p in paths if p.parent == self.folder}
            self.refresh()

    def _rebuild_in_place(self):
        """목록을 다시 채우되 스크롤을 그 자리에 둔다"""
        bar = self.view.verticalScrollBar()
        y, pending = bar.value(), self._select_src is not None
        self._rebuild()
        if not pending:                   # 골라 보이기로 한 것이 있으면 그쪽 위치를 둔다
            self.view.doItemsLayout()     # 배치 전에는 스크롤 범위가 0 이라 맨 위로 간다
            bar.setValue(y)

    def _apply_reveal(self):
        want = self._reveal
        if not want or self._loading or self._fresh is not None:
            return
        self._reveal = set()
        hit = [n for n, it in enumerate(self.model.items)
               if it.path in want or (it.seq is not None and any(it.seq.path_for(x) in want for x in it.seq.numbers))]
        if not hit:
            return
        sm = self.view.selectionModel()
        sm.clearSelection()
        for n in hit:
            sm.select(self.model.index(n), SM.Select)
        sm.setCurrentIndex(self.model.index(hit[0]), SM.NoUpdate)
        self.view.select_mode = False
        self.view.scrollTo(self.model.index(hit[0]))     # 이미 보이면 움직이지 않는다

    def refresh(self):
        """지금 폴더를 뒤에서 다시 읽어 달라진 것만 반영한다(목록을 비우지 않고 스크롤·선택 유지)"""
        if self.folder is None:
            return
        if self._loading or self._fresh is not None:
            self._fresh_again = True
            return
        group, expand = (True, ()) if self.seq_only else (self.prefs.group(self.folder), self.prefs.expand(self.folder))
        sc = _Scan(self._gen, self.folder, self, group, expand, self.show_hidden)
        sc.sig.batch.connect(self._on_fresh_batch)
        sc.sig.space.connect(self._on_space)
        sc.sig.done.connect(self._on_fresh_done)
        self._fresh, self._fresh_t0 = (sc, []), time.monotonic()
        self.pool.start(sc)

    def _on_fresh_batch(self, gen, items):
        if gen == self._gen and self._fresh is not None:
            self._fresh[1].extend(items)

    def _on_fresh_done(self, gen, ok):
        if gen != self._gen or self._fresh is None:
            return
        sc, items = self._fresh
        self._fresh = None
        now = time.monotonic()
        self._next_ok = now + max(1.0, 5 * (now - self._fresh_t0))     # 계속 바뀌는 폴더를 너무 자주 읽지 않게
        if self._fresh_again or self._ui_busy():
            self._fresh_again = False
            self._dt.start()
            return
        self._stamp, self._scanned_at, self._scan_ok = sc.stamp, time.time(), ok
        self._apply_fresh(items)
        self._apply_pending_select()
        self._apply_reveal()

    def _apply_fresh(self, new: list):
        def key(i):
            return (i.kind, i.path, i.name, i.mtime, i.size, i.tm, i.ts, i.hidden, i.res, i.grp,
                    tuple(i.seq.numbers) if i.seq else None)

        old = {key(i): i for i in self._all}
        merged = [old.get(key(i), i) for i in new]
        empty = self._empty_text()
        if len(merged) == len(self._all) and set(merged) == set(self._all) and self.empty.text() == empty:
            return                              # 같으면 다시 그리지 않는다
        dirs = {i.path for i in self._all if i.kind == "folder"}
        models = any(i.kind == "model" for i in self._all)
        seqs = [i.seq for i in self.selected_items() if i.seq is not None]
        self._all = merged
        self._rebuild_in_place()
        for n, it in enumerate(self.model.items):   # 첫 장이 바뀐 시퀀스도 계속 선택
            if it.seq is not None and any(self._match(it, s) for s in seqs):
                self.view.selectionModel().select(self.model.index(n), SM.Select)
        if not self.compact and dirs != {i.path for i in merged if i.kind == "folder"}:
            self.sidebar.rescan(self.folder)
        if not models and any(i.kind == "model" for i in merged):
            self.modelsFound.emit()

    def _ui_busy(self) -> bool:
        """이름 입력·대화상자·끌기·옮기기 중에는 목록을 바꾸지 않는다"""
        mover = getattr(self.window(), "mover", None)
        return (self._dragging or QApplication.activeModalWidget() is not None or QGuiApplication.mouseButtons() != Qt.NoButton
                or (mover is not None and (mover.job is not None or bool(mover._drag))))

    def _set_dragging(self, on: bool):
        self._dragging = on

    def _refresh_later(self):
        if self._ui_busy():
            self._dt.start()
        else:
            self.refresh()

    def on_activated(self):
        """창이 다시 앞에 왔다: 폴더 수정 시각이 안 바뀌는 곳(FAT·일부 네트워크)도 있어 뒤에서 한 번 맞춰 본다"""
        if self.isVisible() and self.folder is not None:
            self._dt.start()

    def _poll_folder(self):
        """보이는 목록의 폴더 수정 시각을 뒤 스레드에서 본다. 감시 핸들을 걸지 않아 윈도우에서도 폴더를 붙잡지 않는다"""
        f = self.folder
        if (f is None or self._stamp is None or self._loading or self._fresh is not None or self._statting == f
                or self._dt.isActive() or time.monotonic() < self._next_ok or not self.isVisible()):
            return
        self._statting = f
        self._stat_pool.start(_Stat(f, self._stat_sig))

    def _on_stat(self, folder, stamp):
        if self._statting == folder:
            self._statting = None
        if folder == self.folder and self._stamp is not None and stamp != self._stamp:
            self._dt.start()                    # 잠깐 모았다가 다시 읽는다

    def _sidebar_fs(self, kind: str, path, new):
        """사이드바 우클릭으로 폴더를 만들거나 이름을 바꾸거나 휴지통으로 보냈다: 보고 있던 폴더가 영향받으면 따라간다."""
        path = Path(path)
        here = self.folder
        if kind == "mkdir":
            self.notice.emit(tr("fo.newfolder.done", name=disp(Path(new).name)))
            if here == path:
                self.reload()
            return
        self.pathsGone.emit([str(path)])
        inside = here is not None and (here == path or path in here.parents)
        if kind == "rename":
            self.notice.emit(tr("fo.rename.done", name=disp(Path(new).name)))
            if inside:
                self._start(Path(new) / here.relative_to(path), None)
            elif here == path.parent:
                self.reload()
        else:
            self.notice.emit(fileops.trash_done_text(self, 1))
            if inside:
                self.navigate(path.parent, push=False)

    # ---------- 크기·이름 ----------
    def set_thumb_size(self, v: int):
        self.delegate.thumb = max(THUMB_MIN, min(THUMB_MAX, int(v)))
        if self.slider.value() != self.delegate.thumb:
            self.slider.setValue(self.delegate.thumb)
        self._apply_cell()

    # ---------- 시퀀스 묶기·펼치기(폴더별 기억) ----------
    def _sync_seq_check(self):
        on = self.folder is not None and self.prefs.group(self.folder)
        self.chk_seq.blockSignals(True)
        self.chk_seq.setChecked(on)
        self.chk_seq.blockSignals(False)

    def _seq_prefs_changed(self, folder):
        self.seqPrefsChanged.emit(Path(folder))
        if Path(folder) == self.folder:
            self.reload()

    def refresh_seq_prefs(self, folder=None):
        """다른 목록(브라우저↔패널)이 같은 폴더의 시퀀스 설정을 바꿨을 때: 같은 폴더를 보고 있으면 다시 나열한다."""
        if self.folder is not None and (folder is None or Path(folder) == self.folder):
            self.reload()

    def set_seq_group(self, on: bool):
        """이 폴더의 시퀀스 묶기 켜기/끄기(기본은 끔 = 전부 낱장)"""
        if self.folder is None:
            return
        self.prefs.set_group(self.folder, bool(on))
        self._sync_seq_check()
        self._seq_prefs_changed(self.folder)

    def toggle_folder_group(self, folders):
        """우클릭 「이 폴더를 시퀀스로 묶기/묶지 않기」: 첫 폴더의 현재 상태 반대로 모두 맞춘다"""
        folders = [Path(f) for f in folders]
        if not folders:
            return
        on = not self.prefs.group(folders[0])
        for f in folders:
            self.prefs.set_group(f, on)
            self._seq_prefs_changed(f)
        self._sync_seq_check()

    def expand_seqs(self, items):
        """우클릭 「낱장으로 펼치기」: 고른 시퀀스만 낱장으로"""
        its = [i for i in items if i.kind == "seq" and i.seq is not None]
        for i in its:
            self.prefs.set_expanded(self.folder, seq_id(i.seq), True)
        if its:
            self._seq_prefs_changed(self.folder)

    def regroup_seqs(self, items):
        """우클릭 「시퀀스로 묶기」: 펼쳐 둔 시퀀스를 다시 하나로"""
        ids = {i.grp for i in items if i.grp is not None}
        for sid in ids:
            self.prefs.set_expanded(self.folder, sid, False)
        if ids:
            self._seq_prefs_changed(self.folder)

    def set_show_names(self, on: bool):
        self.delegate.show_names = bool(on)
        if self.chk_names.isChecked() != bool(on):
            self.chk_names.setChecked(bool(on))
        self._apply_cell()

    def _apply_cell(self):
        tbl = self.delegate.mode == "table"
        base = LIST_COL if self.delegate.mode == "list" else self.delegate.thumb + 2 * PAD
        vw = self.view.viewport().width()
        if not tbl:   # 세로 스크롤바가 나중에 생겨 폭을 줄여도 칸이 한 줄 덜 들어가 오른쪽이 비지 않게 스크롤바 폭을 미리 뺀다
            vw = self.view.width() - self.view.verticalScrollBar().sizeHint().width() - 2
        cols = 1 if tbl else max(1, vw // base)
        self.delegate.cellw = vw // cols if vw > 0 else 0
        if tbl:
            self._sync_cols()
        c = self.delegate.cell()
        if c == self.view.gridSize():
            self._want_soon()
            return
        self.view.setGridSize(c)
        self.view.doItemsLayout()
        self.view.viewport().update()
        self._want_soon()

    # ---------- 썸네일 요청 ----------
    def _want_soon(self):
        self._wt.start()

    def visible_range(self) -> tuple[int, int, int]:
        """(첫 보이는 번호, 마지막 보이는 번호 + 1, 한 줄 칸 수)"""
        c = self.delegate.cell()
        vp = self.view.viewport()
        cols = max(1, vp.width() // c.width())
        y0 = self.view.verticalScrollBar().value()
        r0 = y0 // c.height()
        r1 = (y0 + vp.height() - 1) // c.height()
        n = len(self.model.items)
        return min(n, r0 * cols), min(n, (r1 + 1) * cols), cols

    def showEvent(self, e):
        super().showEvent(e)
        self._want_soon()
        if self._restore_when_shown:
            QTimer.singleShot(0, self._apply_tab_restore)

    def _want_visible(self):
        if not self.view.isVisible() or (self.compact and self.delegate.mode == "list"):
            self.mgr.want(self, [], priority=1 if self.compact else 0)   # 안 보이거나 이름만 보는 중이면 썸네일을 요청하지 않는다
            return
        a, b, cols = self.visible_range()
        its = self.model.items
        order = list(range(a, b)) + list(range(b, min(len(its), b + cols * 2))) + list(range(max(0, a - cols * 2), a))
        table = self.delegate.mode == "table"   # 목록 보기는 길이를 알아야 하는 오디오만 만든다
        self.mgr.want(self, [its[i].req for i in order if (its[i].kind == "audio" if table else its[i].kind != "folder")],
                     priority=1 if self.compact else 0)

    def _on_thumb(self, key, img, dur):
        if not self._pt.isActive():
            self._pt.start()

    # ---------- 상태 ----------
    def _update_state(self):
        n = len(self.model.items)
        sel = len(self.selected_items()) if self.model.items else 0
        if self._loading:
            self.lbl_count.setText(tr("br.loading", n=len(self._all)))
        else:
            txt = tr("br.count_sel", n=n, m=sel) if sel else tr("br.count" if self.compact else "br.items", n=n)
            if not self.compact and self._free >= 0:
                txt += " · " + tr("br.free", x=fmt_free(self._free))
            self.lbl_count.setText(txt)
        self.b_back.setEnabled(bool(self._back))
        self.b_fwd.setEnabled(bool(self._fwd))
        self.b_up.setEnabled(self.folder is not None and self.folder.parent != self.folder)
        nc = len(self.compare_entries())
        self.b_compare.setEnabled(nc >= 2)
        label = tr("br.compare_n", n=nc) if nc >= 2 else tr("br.compare")
        if label != self.b_compare.text():
            self.b_compare.setText(label)
            if not self.compact:
                self._relayout_bar()         # 단추 폭이 바뀌면 줄 배치를 다시 잰다
        if bool(self.b_compare.property("ready")) != (nc >= 2):   # 2개 이상 고르면 눈에 띄는 색(theme: [ready="true"])
            self.b_compare.setProperty("ready", nc >= 2)
            self.b_compare.style().polish(self.b_compare)
        self.b_board.setEnabled(any(i.kind in SENDABLE for i in self.selected_items()))

    def _relayout_bar(self):
        """썸네일 도구 줄: 한 줄에 다 들어가면 위 줄 오른쪽에, 모자라면 크기·정렬·검색 묶음을 아래 줄로 내린다(글자가 「…」 로 잘리지 않게)."""
        if self.compact:
            self._relayout_head()
            return
        if not hasattr(self, "barw"):
            return
        top = self.top_row
        # 줄 배치와 묶음 폭은 늘 아이콘 보기 기준으로 잰다: 보기 방식을 바꿔도 종류 단추가 같은 자리에 있게
        only_grid = (self.lbl_size, self.slider, self.chk_names)
        self._unwrap_bar()
        self.barw.setMinimumWidth(0)
        self._fit_sort_bar(False)
        fixed = sum(w.sizeHint().width() for w in (self.b_sidebar, self.b_back, self.b_fwd, self.b_up, self.b_refresh, self.b_computer,
                                                  self.b_hidden, self.b_vlist, self.b_vgrid, self.b_compare, self.b_board, self.b_viewer))
        need = fixed + 20 + 6 + 8 + 8 + 8 + 12 + 320 + self.barw.sizeHint().width()   # 여백·간격 + 경로 최소 150
        two = self.topw.width() < need
        if two:
            top.removeWidget(self.barw)
            self.row2.addWidget(self.barw)
            self._fit_sort_bar(True)
            if not self.kindw.isHidden() and self.barw.sizeHint().width() + 20 > self.topw.width():   # 그래도 넘치면 종류 단추를 윗줄로
                self.bar_row.removeWidget(self.kindw)
                self.row_kind.addWidget(self.kindw)
                self.row_kind.addStretch(1)
                self._fit_sort_bar(True)
        width = self.barw.sizeHint().width()
        if self.view_kind != "grid":   # 크기 조절·파일명 표시는 아이콘 보기에서만. 빈 자리는 묶음 끝에 남는다(왼쪽 정렬)
            for w in only_grid:
                w.setVisible(False)
        self.barw.setMinimumWidth(0 if two else width)
        top.setContentsMargins(10, 8, 10, 4 if two else 6)
        # 빈 아래 줄은 여백도 없앤다(남으면 그만큼 위 줄이 눌려 종류 단추 아래가 잘린다)
        self.row2.setContentsMargins(*((10, 0, 10, 6) if two else (0, 0, 0, 0)))
        self._wrap_actions()
        rows = (top, *self.act_rows, self.row2)
        for lay in (self.row_kind, self.bar_row, self.barw.layout(), *rows, self.top_outer):
            lay.invalidate()          # 방금 옮긴 위젯까지 넣어 높이를 다시 잰다(안 하면 줄이 눌려 겹친다)
        h = sum(lay.sizeHint().height() for lay in rows)
        self.topw.setFixedHeight(h if two else max(self._row_h, h))
        # 지금 바로 자리를 잡는다: 다음 이벤트로 미루면 창 가장자리를 끄는 동안 옛 자리가 그려져 깜박인다
        for lay in (self.topw.parentWidget().layout(), self.top_outer, self.barw.layout(), self.row_kind, self.bar_row):
            lay.invalidate()
            lay.activate()
        self.crumbs._build()

    def _action_groups(self):
        return (self.b_hidden, self.b_vlist, self.b_vgrid), (self.b_compare,), (self.b_board,), (self.b_viewer,)

    def _unwrap_bar(self):
        """아래로 내린 것을 모두 위 줄로 되돌린다(넓어졌을 때의 배치가 기준)"""
        top = self.top_row
        if any(row.count() for row in self.act_rows):
            for row in self.act_rows:
                while row.count():
                    row.takeAt(0)
                row.setContentsMargins(0, 0, 0, 0)
            views, *send = self._action_groups()
            at = top.indexOf(self.pathbar) + 2      # 경로 칸 뒤 간격 다음
            for i, w in enumerate(views):
                top.insertWidget(at + i, w)
            for g in send:
                top.addWidget(g[0])
        if self.row_kind.count():
            while self.row_kind.count():
                self.row_kind.takeAt(0)
            self.bar_row.insertWidget(0, self.kindw)
        if self.row2.indexOf(self.barw) >= 0:
            self.row2.removeWidget(self.barw)
            top.insertWidget(top.indexOf(self.b_compare) - 1, self.barw)

    def _wrap_actions(self):
        """위 줄에 다 안 들어가면 보기 단추·보내기 단추를 아래 줄(들)로 넘긴다(눌려서 서로 겹치지 않게)"""
        top = self.top_row
        top.invalidate()
        if top.minimumSize().width() <= self.topw.width():
            return
        avail = self.topw.width() - 20
        row, used = 0, 0
        for group in self._action_groups():
            gw = sum(w.sizeHint().width() for w in group) + 2 * (len(group) - 1)
            if used and used + 8 + gw > avail:
                row, used = row + 1, 0
            lay = self.act_rows[row]
            if used:
                lay.addSpacing(8)
            for w in group:
                top.removeWidget(w)
                lay.addWidget(w)
            used += gw + (8 if used else 0)
        for lay in self.act_rows:
            if lay.count():
                lay.addStretch(1)
                lay.setContentsMargins(10, 0, 10, 4)

    def _fit_sort_bar(self, two: bool):
        """크기·정렬 묶음: 아래 줄(two)에서도 넘치면 슬라이더 → 표시 칸 → 정렬 방향 글자 순으로 줄인다"""
        self.slider.setFixedWidth(120)
        for w in (self.lbl_size, self.slider, self.chk_names):
            w.setVisible(True)
        self.chk_seq.setVisible(not self.seq_only)   # 좁을 때 숨긴 「묶기」를 다시 잰다(seq_only 면 원래 숨김)
        self._set_order_arrow(False)

        def over() -> int:             # 묶음이 줄 폭을 넘는 px(방금 바꾼 것까지 다시 잰다)
            for lay in (self.row_kind, self.bar_row, self.barw.layout()):
                lay.invalidate()
            return self.barw.sizeHint().width() + 20 - self.topw.width()

        o = over()
        if two and o > 60:             # 그래도 넘치면(좁은 창의 긴 글자 언어) 크기 조절은 잠시 숨긴다
            self.slider.setVisible(False)
            self.lbl_size.setVisible(False)
        elif two and o > 0:
            self.slider.setFixedWidth(120 - o)
        if two and over() > 0:         # 그래도 넘치면 파일명·묶기 표시를 잠시 숨긴다(글자·단추가 겹치거나 창 밖으로 나가지 않게)
            self.chk_names.setVisible(False)
            self.chk_seq.setVisible(False)
        if two and over() > 0:         # 그래도 넘치면 정렬 방향을 글 대신 화살표로
            self._set_order_arrow(True)

    def _set_order_arrow(self, arrow: bool):
        if arrow != self._order_arrow:
            self._order_arrow = arrow
            self._order_text()
        if arrow:
            self.b_order.setFixedWidth(26)
        else:
            self.b_order.setMaximumWidth(16777215)
            self.b_order.setMinimumWidth(self.b_order.sizeHint().width() + 4)

    def _relayout_head(self):
        """패널 머리: 이동·즐겨찾기 4개와 숨김·보기 방식 4개가 한 줄에 안 들어가면 뒤의 묶음을 다음 줄로."""
        if not hasattr(self, "head_views"):
            return
        two = self.width() < 8 * 26 + 7 + 12     # 단추 8개 + 사이 + 좌우 여백
        if two == (self.head_row1b.indexOf(self.head_views) >= 0):
            return
        src, dst = (self.head_row1, self.head_row1b) if two else (self.head_row1b, self.head_row1)
        src.removeWidget(self.head_views)
        dst.addWidget(self.head_views)

    # ---------- 경로 칸 ----------
    def _path_bad(self, bad: bool):
        if bool(self.path_edit.property("bad")) != bad:
            self.path_edit.setProperty("bad", bad)
            self.path_edit.style().polish(self.path_edit)

    def _show_path(self):
        """경로 칸에 지금 폴더의 전체 경로를 보인다(고치던 글은 버린다)"""
        if self.compact:
            return
        self._path_bad(False)
        self.path_edit.setText(disp(self.folder) if self.folder is not None else "")
        self.path_edit.setCursorPosition(0)

    def _path_escape(self):
        self._show_path()
        self.view.setFocus()

    def edit_path(self):
        """경로 칸으로 가서 전체 경로를 골라 둔다(직접 입력·붙여넣기)"""
        if not self.compact:
            self.path_edit.setFocus()
            self.path_edit.selectAll()

    def go_path(self, text: str) -> bool:
        """입력한 경로로 이동. ~ 와 따옴표·공백·한글 경로 처리. 폴더면 들어가고, 파일이면 그 폴더에서 그 파일을 고른다.
        없는 경로면 이동하지 않고 칸을 빨갛게 하며 알린다(False)."""
        t = text.strip()
        if len(t) > 1 and t[0] == t[-1] and t[0] in "\"'":
            t = t[1:-1].strip()
        if t.startswith("file://"):
            from urllib.parse import unquote
            t = unquote(t[7:])
        if not t:
            return False
        p = Path(os.path.expanduser(t))
        if not p.is_absolute():
            p = (self.folder or Path.home()) / p
        p = Path(os.path.normpath(str(p)))
        try:
            is_dir, is_file = p.is_dir(), p.is_file()
        except OSError:
            is_dir = is_file = False
        if not (is_dir or is_file):
            self._path_bad(True)
            self.notice.emit(tr("br.path.none", p=disp(p)))
            return False
        if is_dir:
            self.navigate(p)
        else:
            self.navigate(p.parent, select=p)
        self.view.setFocus()
        return True

    def show_computer_menu(self):
        """컴퓨터 단추: 홈·바로가기 폴더·연결된 볼륨"""
        m = QMenu(self)
        m.setToolTipsVisible(True)
        for name, p in self.places() + self.volumes():
            m.addAction(name, lambda p=p: self.navigate(p)).setToolTip(disp(p))
        self._menu_obj = m
        m.exec(self.b_computer.mapToGlobal(QPoint(0, self.b_computer.height())))

    # ---------- 숨김 파일·보기 방식·열 ----------
    def _hidden_tip(self):
        a = AC.BY_ID["browser_hidden"]
        state = tr("br.hidden.on" if self.show_hidden else "br.hidden.off")
        self.b_hidden.setToolTip(AC.plain_tip(a.name, f"{state} {a.desc}", AC.KM.first_key("browser_hidden")))

    def set_show_hidden(self, on: bool, save: bool = True):
        """숨김 보기 켜기/끄기. 지금 폴더를 다시 나열하되 검색·선택·스크롤은 지킨다."""
        on = bool(on)
        self.b_hidden.blockSignals(True)
        self.b_hidden.setChecked(on)
        self.b_hidden.blockSignals(False)
        if on == self.show_hidden:
            return
        self.show_hidden = on
        self._hidden_tip()
        for t in self.tabs:
            t.items = None
        if self.cfg is not None and save:
            self.cfg.setValue("br_hidden", on)
        if not self.compact:
            self.sidebar.set_show_hidden(on)
        if self.folder is not None:
            cur, text = self.current_item(), self.search.text()
            keep = self._tab_restore if self._loading and self._tab_restore is not None else (
                [i.path for i in self.selected_items()], cur.path if cur else None,
                self.view.verticalScrollBar().value(), self.view.select_mode)
            self._start(self.folder, None)
            self.search.setText(text)
            self._tab_restore = keep
        self.hiddenChanged.emit(on)

    def toggle_hidden(self):
        self.set_show_hidden(not self.show_hidden)

    def set_view_kind(self, kind: str, save: bool = True):
        """아이콘(썸네일 격자) / 목록(열 표) 전환. 같은 모델·선택을 쓰므로 선택·열린 항목은 그대로다."""
        if self.compact:
            return
        kind = "table" if kind == "table" else "grid"
        anchor = self.view.indexAt(QPoint(5, 5)).row()
        self.view_kind = kind
        self.delegate.mode = kind
        for b, k in ((self.b_vlist, "table"), (self.b_vgrid, "grid")):
            b.blockSignals(True)
            b.setChecked(kind == k)
            b.blockSignals(False)
        self.hdr_wrap.setVisible(kind == "table")
        self.view.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff if kind == "table" else Qt.ScrollBarAsNeeded)
        self._apply_cell()
        self.view.doItemsLayout()
        rows = [i.row() for i in self.view.selectionModel().selectedIndexes()]
        target = min(rows) if rows else anchor
        if 0 <= target < len(self.model.items):
            self.view.scrollTo(self.model.index(target), QAbstractItemView.PositionAtCenter if rows else QAbstractItemView.PositionAtTop)
        if self.cfg is not None and save:
            self.cfg.setValue("br_view", kind)
        self._relayout_bar()
        self.view.viewport().update()
        self._want_soon()

    def _sync_hdr(self):
        names = (tr("br.sort.name"), tr("br.sort.mtime"), tr("br.sort.kind"), tr("br.size"))
        for i, t in enumerate(names):
            if COLS[i] == self.sort_key:
                t += " ↓" if self.sort_desc else " ↑"
            self.hdr_model.setHeaderData(i, Qt.Horizontal, t)
        self.hdr_model.setHeaderData(3, Qt.Horizontal, int(Qt.AlignRight | Qt.AlignVCenter), Qt.TextAlignmentRole)
        for i in (0, 1, 2):
            self.hdr_model.setHeaderData(i, Qt.Horizontal, int(Qt.AlignLeft | Qt.AlignVCenter), Qt.TextAlignmentRole)
        self.header.viewport().update()

    def _hdr_click(self, col: int):
        key = COLS[col]
        self.set_sort(key, (not self.sort_desc) if key == self.sort_key else False)

    def _set_sec(self, i: int, w: int):
        self._hdr_guard = True
        try:
            self.header.resizeSection(i, max(COL_MIN[i], int(w)))
        finally:
            self._hdr_guard = False

    def _clamp_cols(self, vw: int):
        sz = [self.header.sectionSize(i) for i in range(3)]
        over = sum(sz) + COL_MIN[3] - vw
        for i in (0, 1, 2):
            if over <= 0:
                break
            cut = min(over, sz[i] - COL_MIN[i])
            if cut > 0:
                self._set_sec(i, sz[i] - cut)
                over -= cut

    def _push_cols(self, vw: int):
        sz = [self.header.sectionSize(i) for i in range(3)]
        self.delegate.cols = sz + [max(COL_MIN[3], vw - sum(sz))]
        if self.header.sectionSize(3) != self.delegate.cols[3]:
            self._set_sec(3, self.delegate.cols[3])
        self.view.viewport().update()

    def _sync_cols(self):
        """열 머리의 너비를 보기 폭에 맞추고 델리게이트에 알린다. 창 폭이 바뀌면 이름 열이 늘고 줄며, 나머지 열은 사용자가 정한 폭을 지킨다."""
        if self.compact or self.delegate.mode != "table":
            return
        vw = self.view.viewport().width()
        if vw <= 0:
            return
        if self.header.width() != vw:
            self.header.setFixedWidth(vw)
            self.header.resize(vw, self.header.height())
        if not self._cols_ready:
            w = [COL_DEFAULT[0]] + getattr(self, "_saved_cols", COL_DEFAULT[1:])
            if vw >= 420:
                self._set_sec(0, vw - sum(w[1:]))
                for i in (1, 2):
                    self._set_sec(i, w[i])
                self._cols_ready = True
                self._cols_vw = vw
        elif vw != self._cols_vw:
            self._set_sec(0, self.header.sectionSize(0) + vw - self._cols_vw)
            self._cols_vw = vw
        self._clamp_cols(vw)
        self._push_cols(vw)

    def _hdr_resized(self, i: int, _old: int, new: int):
        if self._hdr_guard or self.delegate.mode != "table":
            return
        vw = self.view.viewport().width()
        if i < 3:
            others = sum(self.header.sectionSize(k) for k in range(3) if k != i)
            over = new + others + COL_MIN[3] - vw
            if i > 0 and over > 0:       # 날짜·종류 열을 넓히면 먼저 이름 열이 양보한다
                self._set_sec(0, self.header.sectionSize(0) - over)
                others = sum(self.header.sectionSize(k) for k in range(3) if k != i)
            allowed = vw - COL_MIN[3] - others
            if new > allowed or new < COL_MIN[i]:
                self._set_sec(i, max(COL_MIN[i], min(new, allowed)))
        self._push_cols(vw)

    # ---------- 탭 ----------
    @staticmethod
    def _tab_title(folder) -> str:
        return disp(folder.name or str(folder)) if folder is not None else ""

    def _tab_touch(self, folder: Path):
        """지금 탭이 가리키는 폴더(= 이름)를 갱신"""
        t = self.tabs[self.tab_i]
        t.folder = folder
        if self.tabbar is not None:
            self.tabbar.setTabText(self.tab_i, self._tab_title(folder))
            self.tabbar.setTabToolTip(self.tab_i, disp(folder))

    def _tab_capture(self):
        t = self.tabs[self.tab_i]
        sel = self.selected_items()
        cur = self.current_item()
        t.folder = self.folder
        if self._tab_restore is None and not self._loading:     # 아직 되살리기 전·읽는 중의 빈 값으로 덮지 않는다
            t.sel = [i.path for i in sel]
            t.cur = cur.path if cur else None
            t.scroll = self.view.verticalScrollBar().value()
            t.select_mode = self.view.select_mode
        t.items =None if self._loading else self._all
        t.at = self._scanned_at
        t.stamp = self._stamp
        t.free = self._free

    def _refresh_tab_buttons(self):
        """탭이 2개 이상일 때만 각 탭에 × 닫기 단추를 단다"""
        if self.tabbar is None:
            return
        for i, t in enumerate(self.tabs):
            if len(self.tabs) > 1:
                b = tab_close_button(AC.tip("browser_close_tab"), lambda t=t: self.close_tab(self.tabs.index(t)))
                self.tabbar.setTabButton(i, QTabBar.RightSide, b)
            else:
                self.tabbar.setTabButton(i, QTabBar.RightSide, None)

    def _tab_clicked(self, i: int):
        if 0 <= i < len(self.tabs) and i != self.tab_i:
            self._switch_tab(i)

    def new_tab(self, folder=None):
        """지금 폴더(또는 folder)로 새 탭을 만들어 그리로 간다"""
        if self.compact or self.tabbar is None:
            return
        self._tab_capture()
        src = self.tabs[self.tab_i]
        f = Path(folder) if folder is not None else self.folder
        t = _Tab(folder=f)
        if f is not None and f == src.folder and src.items is not None:
            t.items, t.at, t.free, t.stamp = src.items, src.at, src.free, src.stamp
        self.tabs.append(t)
        self.tabbar.blockSignals(True)
        self.tabbar.addTab(self._tab_title(f))
        self.tabbar.setTabToolTip(len(self.tabs) - 1, disp(f) if f else "")
        self.tabbar.blockSignals(False)
        self._switch_tab(len(self.tabs) - 1)

    def close_tab(self, i: int | None = None) -> bool:
        if self.compact or self.tabbar is None or len(self.tabs) < 2:
            return False
        i = self.tab_i if i is None else i
        if not 0 <= i < len(self.tabs):
            return False
        was = i == self.tab_i
        self.tabbar.blockSignals(True)
        self.tabbar.removeTab(i)
        self.tabbar.blockSignals(False)
        self.tabs.pop(i)
        if was:
            self.tab_i = -1
            self._switch_tab(min(i, len(self.tabs) - 1))
        else:
            if i < self.tab_i:
                self.tab_i -= 1
            self._refresh_tab_buttons()
        return True

    def next_tab(self):
        if len(self.tabs) > 1:
            self._switch_tab((self.tab_i + 1) % len(self.tabs))

    def prev_tab(self):
        if len(self.tabs) > 1:
            self._switch_tab((self.tab_i - 1) % len(self.tabs))

    def _switch_tab(self, i: int):
        """i 번 탭으로: 떠나는 탭의 폴더·기록·스크롤·선택을 맡겨 두고, 가는 탭의 것을 되살린다.
        떠날 때 나열이 끝나 있었고 5초 안이면 다시 나열하지 않고 바로 보인다(느려지지 않게)."""
        if i == self.tab_i or not 0 <= i < len(self.tabs):
            return
        if self.tab_i >= 0:
            self._tab_capture()
        self._tab_restore = None
        self.tab_i = i
        t = self.tabs[i]
        self._back, self._fwd = t.back, t.fwd
        self.tabbar.blockSignals(True)
        self.tabbar.setCurrentIndex(i)
        self.tabbar.blockSignals(False)
        self._refresh_tab_buttons()
        if t.folder is None:
            return
        if not t.lazy and not t.folder.is_dir():        # 그사이 지워졌거나 이름이 바뀐 폴더: 남아 있는 위 폴더를 보인다
            t.folder = next((p for p in t.folder.parents if p.is_dir()), Path.home())
            t.items = None
            self.tabbar.setTabText(i, self._tab_title(t.folder))
        if t.items is not None and time.time() - t.at < 5.0:
            self._show_cached(t)
        else:
            self._start(t.folder, None)
            self._tab_restore = (list(t.sel), t.cur, t.scroll, t.select_mode)

    def _show_cached(self, t: _Tab):
        self._gen += 1                      # 진행 중이던 나열은 버린다
        self.folder = t.folder
        self._all = t.items
        self._select_src = None
        self._loading = False
        self._scanned_at = t.at
        self._fresh, self._stamp, self._reveal, self._fresh_again, self._next_ok = None, t.stamp, set(), False, 0.0
        self._free = t.free
        self._kept = []
        self.model.set_items([])
        self.crumbs.set_path(t.folder)
        self._show_path()
        self.search.blockSignals(True)
        self.search.clear()
        self.query = ""
        self.search.blockSignals(False)
        self._sync_seq_check()
        self.folderChanged.emit(t.folder)
        self.sidebar.set_current(t.folder)
        self._rebuild()
        self._tab_restore = (list(t.sel), t.cur, t.scroll, t.select_mode)
        self._apply_tab_restore()

    def _apply_tab_restore(self):
        """탭을 바꾼 뒤 그 탭의 선택·현재 항목·스크롤을 되살린다(나열이 끝났을 때)"""
        r = self._tab_restore
        if r is None or self._loading or (self._restore_when_shown and not self.view.isVisible()):
            return
        self._tab_restore, self._restore_when_shown = None, False
        sel, cur, scroll, mode = r
        self.view.selectionModel().clearSelection()
        self.view.doItemsLayout()
        self._restore(sel, cur, scroll)
        self.view.select_mode = mode and bool(self.selected_items())
        self._update_state()
        self.view.viewport().update()

    # ---------- 끝낸 상태 되살리기(ui/session) ----------
    def tab_states(self) -> list[dict]:
        if self.folder is not None:
            self._tab_capture()
        return [{"f": str(t.folder), "back": [str(p) for p in t.back[-50:]], "fwd": [str(p) for p in t.fwd[-50:]],
                 "sel": [str(p) for p in t.sel[:1000]], "cur": str(t.cur) if t.cur else None,
                 "scroll": t.scroll, "sm": t.select_mode} for t in self.tabs if t.folder is not None]

    def restore_tabs(self, states: list[dict], i: int, hidden: bool = False) -> list:
        """저장해 둔 탭들로 바꾼다. 지금 탭만 바로 읽는다(작업 스레드)"""
        self.tabs = [_Tab(folder=Path(s["f"]), back=[Path(p) for p in s["back"]], fwd=[Path(p) for p in s["fwd"]],
                          sel=[Path(p) for p in s["sel"]], cur=Path(s["cur"]) if s["cur"] else None,
                          scroll=s["scroll"], select_mode=s["sm"], lazy=True) for s in states]
        self.tabbar.blockSignals(True)
        while self.tabbar.count():
            self.tabbar.removeTab(0)
        for n, t in enumerate(self.tabs):
            self.tabbar.addTab(self._tab_title(t.folder))
            self.tabbar.setTabToolTip(n, disp(t.folder))
        self.tabbar.setCurrentIndex(i)
        self.tabbar.blockSignals(False)
        self.tab_i = i
        t = self.tabs[i]
        self._back, self._fwd = t.back, t.fwd
        self._refresh_tab_buttons()
        self._restore_when_shown = hidden
        self._start(t.folder, None)
        self._tab_restore = (list(t.sel), t.cur, t.scroll, t.select_mode)
        return self.tabs

    def drop_tab(self, t: _Tab, folder: Path):
        """되살린 탭의 폴더가 없어졌다: 그 탭만 뺀다. 하나뿐이면 기본 폴더로"""
        if t not in self.tabs or t.folder != folder:      # 그사이 닫았거나 다른 폴더로 갔다
            return
        if len(self.tabs) > 1:
            self.close_tab(self.tabs.index(t))
            return
        t.back.clear()
        t.fwd.clear()
        self._start(Path.home(), None)

    def show_in_tab(self, folder: Path):
        """그 폴더의 탭으로 간다. 없으면 새 탭"""
        i = next((n for n, t in enumerate(self.tabs) if t.folder == folder), None)
        if i is None:
            self.new_tab(folder)
        else:
            self._switch_tab(i)

    def eventFilter(self, obj, e):
        if e.type() == QEvent.Resize and obj is getattr(self, "topw", None) and e.size().width() != e.oldSize().width():
            self._relayout_bar()
        return super().eventFilter(obj, e)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._relayout_bar()
        self._place_empty()
        self._want_soon()

    def shutdown(self):
        self._gen += 1
        self._poll_t.stop()
        self._dt.stop()
        self._stat_pool.clear()
        self.mgr.want(self, [], priority=1)      # 다른 창이 함께 쓰는 썸네일 일감에서 빠진다
        self.pool.clear()
        self.pool.waitForDone(1500)


def reveal(path: Path):
    """파인더/탐색기에서 그 파일을 선택해 보여 준다"""
    p = str(path)
    try:
        if sys.platform == "darwin":
            subprocess.Popen(["open", "-R", p])
        elif sys.platform.startswith("win"):
            subprocess.Popen(["explorer", f"/select,{p}"])
        else:
            subprocess.Popen(["xdg-open", str(Path(p).parent)])
    except OSError:
        pass
