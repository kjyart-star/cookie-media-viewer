"""썸네일 브라우저: 폴더를 격자로 펼쳐 확인한 뒤 골라서 본다. 메인 창의 같은 자리에서 뷰어와 번갈아 보인다.

- 목록 나열은 스레드(QThreadPool)에서, 점진 표시. 시퀀스는 한 묶음, 하위 폴더는 폴더 아이콘.
- 썸네일은 ui/thumbs.py 가 만든다(보이는 항목 우선, 스크롤하면 취소).
- 표시 이름은 NFC, 파일을 여는 경로는 원본(NFD 일 수 있음) 그대로.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import (
    QAbstractListModel, QItemSelectionModel as SM, QModelIndex, QMimeData, QObject, QPoint, QRect, QRectF, QRunnable, QSize, Qt, QThreadPool,
    QTimer, QUrl, Signal,
)
from PySide6.QtGui import (
    QBrush, QColor, QFont, QFontMetrics, QGuiApplication, QKeySequence, QPainter, QPainterPath, QPen, QPixmap,
    QShortcut,
)
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QHBoxLayout, QLabel, QLineEdit, QListView, QMenu, QSlider,
    QStyle, QStyledItemDelegate, QToolButton, QVBoxLayout, QWidget,
)

from ..media import Sequence, classify, disp, natural_key
from . import actions as AC
from . import theme, thumbs
from .entries import Entry, seq_label
from .i18n import tr

ITEMS_MIME = "application/x-oneview-items"
SORTS = ("name", "mtime", "size", "kind")
KIND_ORDER = {"folder": 0, "video": 1, "seq": 2, "image": 3, "audio": 4}
_SEQ_RE = re.compile(r"^(?P<prefix>.*?)(?P<sep>[._-]?)(?P<num>\d+)$")
PAD = 10
THUMB_MIN, THUMB_MAX, THUMB_DEFAULT = 96, 256, 160
BATCH = 300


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


def _human(n: int) -> str:
    v = float(n)
    for u in ("B", "KB", "MB", "GB", "TB"):
        if v < 1024 or u == "TB":
            return f"{v:.0f} {u}" if u == "B" else f"{v:.1f} {u}"
        v /= 1024
    return str(n)


def _clock(sec: float) -> str:
    s = int(round(sec))
    h, rem = divmod(s, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


# ================= 폴더 나열(스레드) =================
class _ScanSignals(QObject):
    progress = Signal(int, int)    # 세대, 지금까지 찾은 수
    batch = Signal(int, list)
    done = Signal(int, bool)


class _Scan(QRunnable):
    def __init__(self, gen: int, folder: Path, holder):
        super().__init__()
        self.gen, self.folder, self.holder = gen, folder, holder
        self.sig = _ScanSignals()
        self.setAutoDelete(False)

    def alive(self) -> bool:
        return self.holder._gen == self.gen

    def run(self):
        sig, gen = self.sig, self.gen
        folders: list[Item] = []
        files: list[tuple[str, str, int, float, int]] = []   # (이름, 종류, 크기, 수정시각, mtime_ns)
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
                if name.startswith("."):
                    continue
                try:
                    if e.is_dir():
                        st = e.stat()
                        folders.append(Item("folder", self.folder / name, disp(name), st.st_mtime, 0,
                                            tm=st.st_mtime_ns))
                        n += 1
                    else:
                        k = classify(name)
                        if k == "unknown":
                            continue
                        st = e.stat()
                        files.append((name, k, st.st_size, st.st_mtime, st.st_mtime_ns))
                        n += 1
                except OSError:
                    continue
                if n % BATCH == 0:
                    sig.progress.emit(gen, n)
        # 시퀀스 묶기: 이름 + 구분자 + 숫자 + 확장자 가 3장 이상(media.detect_sequence 와 같은 규칙)
        groups: dict[tuple, list] = {}
        singles: list[Item] = []
        for name, k, size, mt, mns in files:
            if k == "image":
                p = Path(name)
                m = _SEQ_RE.match(p.stem)
                if m:
                    num = m["num"]
                    padded = num.startswith("0") and len(num) > 1
                    key = (m["prefix"], m["sep"], p.suffix.lower(), len(num) if padded else 0)
                    groups.setdefault(key, []).append((int(num), name, size, mt, mns, p.suffix))
                    continue
            singles.append(Item(k, self.folder / name, disp(name), mt, size, tm=mns, ts=size))
        out: list[Item] = folders + singles
        for (prefix, sep, _ext, padding), lst in groups.items():
            if len(lst) < 3:
                for _num, name, size, mt, mns, _s in lst:
                    out.append(Item("image", self.folder / name, disp(name), mt, size, tm=mns, ts=size))
                continue
            lst.sort(key=lambda t: t[0])
            nums = sorted({t[0] for t in lst})
            seq = Sequence(self.folder, prefix, sep, lst[0][5], padding, nums)
            first = lst[0]
            out.append(Item("seq", seq.path_for(seq.first), seq_label(seq), max(t[3] for t in lst),
                            sum(t[2] for t in lst), seq, tm=first[4], ts=first[2]))
        out.sort(key=lambda i: (i.kind != "folder", natural_key(i.name)))
        for i in range(0, len(out), BATCH):
            if not self.alive():
                return
            sig.batch.emit(gen, out[i:i + BATCH])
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
        if index.isValid() and self.items[index.row()].kind != "folder":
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
            line2 = "  ·  ".join(x for x in (kind, extra, size, when) if x)
            return f"<b>{_esc(it.name)}</b><br>{_esc(line2)}<br><span style='color:{theme.FG_DIM}'>{_esc(disp(it.path))}</span>"
        return None

    def mimeTypes(self):
        return [ITEMS_MIME, "text/uri-list"]

    def mimeData(self, indexes):
        its = [self.items[i.row()] for i in indexes if i.isValid() and self.items[i.row()].kind != "folder"]
        md = QMimeData()
        md.setData(ITEMS_MIME, json.dumps([{"path": str(i.path), "kind": i.kind, "seq": bool(i.seq)} for i in its]).encode())
        md.setUrls([QUrl.fromLocalFile(str(i.path)) for i in its])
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

    def cell(self) -> QSize:
        w = max(self.thumb + 2 * PAD, self.cellw)
        h = round(self.thumb * 0.75) + 2 * PAD + (22 if self.show_names else 0)
        return QSize(w, h)

    def sizeHint(self, option, index):
        return self.cell()

    def paint(self, p: QPainter, option, index):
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
        # 바탕
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#1b1b1f"))
        p.drawRoundedRect(box, 6, 6)
        if it.kind == "seq":  # 겹친 카드 느낌
            p.setPen(QPen(QColor(theme.LINE), 1))
            p.setBrush(Qt.NoBrush)
            p.drawLine(QPoint(round(box.left() + 5), round(box.top() - 3)), QPoint(round(box.right() - 5), round(box.top() - 3)))
        img_rect = box
        if it.kind == "folder":
            draw_folder(p, box)
        elif it.kind == "audio":
            draw_audio(p, box)
        else:
            pm = self.mgr.pixmap(it.req.key)
            if pm is not None and not pm.isNull():
                s = min(box.width() / pm.width(), box.height() / pm.height())
                iw, ih = pm.width() * s, pm.height() * s
                img_rect = QRectF(box.center().x() - iw / 2, box.center().y() - ih / 2, iw, ih)
                clip = QPainterPath()
                clip.addRoundedRect(img_rect, 4, 4)
                p.save()
                p.setClipPath(clip)
                if pm.hasAlphaChannel():
                    p.drawTiledPixmap(img_rect.toRect(), _checker_pm())
                p.drawPixmap(img_rect, pm, QRectF(pm.rect()))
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
            p.setPen(QPen(QColor(theme.ACCENT), 2))
            p.drawRoundedRect(img_rect.adjusted(1, 1, -1, -1), 5, 5)
        else:
            p.setPen(QPen(QColor(theme.LINE), 1))
            p.drawRoundedRect(img_rect, 5, 5)
        # 칩(영상 길이·시퀀스 범위)
        chip = ""
        if it.kind == "video":
            d = self.mgr.durations.get(it.req.key)
            chip = _clock(d) if d else ""
        elif it.kind == "seq" and it.seq:
            chip = tr("br.chip.seq", a=it.seq.first, b=it.seq.last, n=it.seq.count)
        if it.kind in ("video", "seq"):
            f = QFont(p.font())
            f.setPixelSize(10)
            p.setFont(f)
            fm = QFontMetrics(f)
            tag = "▶" if it.kind == "video" else "▤"
            text = f"{tag} {chip}".strip()
            cw = min(img_rect.width() - 8, fm.horizontalAdvance(text) + 10)
            cr = QRectF(img_rect.right() - cw - 4, img_rect.bottom() - 17, cw, 14)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(0, 0, 0, 170))
            p.drawRoundedRect(cr, 3, 3)
            p.setPen(QColor("#e6e6ea"))
            p.drawText(cr, Qt.AlignCenter, fm.elidedText(text, Qt.ElideRight, int(cw - 4)))
        # 이름
        if self.show_names:
            f = QFont(p.font())
            f.setPixelSize(11)
            p.setFont(f)
            fm = QFontMetrics(f)
            nr = QRect(round(box.left()), round(box.bottom()) + 5, tw, 16)
            p.setPen(QColor(theme.ACCENT if sel else theme.FG))
            p.drawText(nr, Qt.AlignHCenter | Qt.AlignVCenter, fm.elidedText(it.name, Qt.ElideMiddle, tw))
        p.restore()


# ================= 보기 =================
class GridView(QListView):
    activatedItem = Signal(object)
    upRequested = Signal()
    backRequested = Signal()
    forwardRequested = Signal()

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

    def keyPressEvent(self, e):
        k, m = e.key(), e.modifiers()
        if k in (Qt.Key_Return, Qt.Key_Enter) and not m & (Qt.ControlModifier | Qt.AltModifier):
            ix = self.currentIndex()
            if ix.isValid():
                self.activatedItem.emit(ix)
            e.accept()
            return
        if k == Qt.Key_Backspace or (k == Qt.Key_Up and m & Qt.ControlModifier):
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
        ix = self.indexAt(e.position().toPoint())
        if ix.isValid() and e.button() == Qt.LeftButton:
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
        widths = [fm.horizontalAdvance(self._label(p)) + 16 + 12 for p in self.parts]
        avail = self.width() - 8
        start = 0
        while start < len(self.parts) - 1 and sum(widths[start:]) + (30 if start else 0) > avail:
            start += 1
        if start:
            b = _tb("…", obj="crumb")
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
            b.setToolTip(disp(p))
            self.h.addWidget(b)
            if not last:
                s = QLabel("›")
                s.setObjectName("crumbsep")
                self.h.addWidget(s)
        self.h.addStretch(1)


# ================= 브라우저 =================
class Browser(QWidget):
    openRequested = Signal(object)       # Entry
    compareRequested = Signal(list)      # [Entry]
    viewerRequested = Signal()
    slotDropped = Signal(int, list)      # (슬롯 0~3, [Entry])
    folderChanged = Signal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("browser")
        self.mgr = thumbs.shared()
        self.folder: Path | None = None
        self._all: list[Item] = []
        self._gen = 0
        self._scan: _Scan | None = None
        self._loading = False
        self._scanned_at = 0.0
        self._back: list[Path] = []
        self._fwd: list[Path] = []
        self._select_src = None
        self.sort_key, self.sort_desc = "name", False
        self.query = ""
        self.pool = QThreadPool(self)
        self.pool.setMaxThreadCount(3)

        # ---- 위 줄: 이동 + 경로 ----
        self.b_back, self.b_fwd, self.b_up = _tb("←", obj="navbtn"), _tb("→", obj="navbtn"), _tb("↑", obj="navbtn")
        for b in (self.b_back, self.b_fwd, self.b_up):
            b.setFixedSize(28, 26)
        self.crumbs = Crumbs()
        self.b_compare = _tb()
        self.b_viewer = _tb()
        self.b_back.clicked.connect(self.go_back)
        self.b_fwd.clicked.connect(self.go_forward)
        self.b_up.clicked.connect(self.go_up)
        self.crumbs.navigate.connect(lambda p: self.navigate(p))
        self.b_compare.clicked.connect(self.send_compare)
        self.b_viewer.clicked.connect(self.viewerRequested)
        top = QHBoxLayout()
        top.setContentsMargins(10, 8, 10, 2)
        top.setSpacing(2)
        for w in (self.b_back, self.b_fwd, self.b_up):
            top.addWidget(w)
        top.addSpacing(8)
        top.addWidget(self.crumbs, 1)
        top.addSpacing(8)
        top.addWidget(self.b_compare)
        top.addWidget(self.b_viewer)

        # ---- 아래 줄: 크기·정렬·이름·검색 ----
        self.lbl_size = QLabel()
        self.slider = QSlider(Qt.Horizontal)
        self.slider.setRange(THUMB_MIN, THUMB_MAX)
        self.slider.setValue(THUMB_DEFAULT)
        self.slider.setFixedWidth(120)
        self.slider.setFocusPolicy(Qt.NoFocus)
        self.combo_sort = QComboBox()
        self.combo_sort.setFocusPolicy(Qt.NoFocus)
        self.b_order = _tb(obj="textbtn")
        self.chk_names = QCheckBox()
        self.chk_names.setChecked(True)
        self.chk_names.setFocusPolicy(Qt.NoFocus)
        self.search = _Search()
        self.search.setClearButtonEnabled(True)
        self.search.setMinimumWidth(120)
        self.search.setMaximumWidth(260)
        self.lbl_count = QLabel()
        self.lbl_count.setObjectName("brcount")
        self.slider.valueChanged.connect(self.set_thumb_size)
        self.combo_sort.activated.connect(lambda _i: self.set_sort(self.combo_sort.currentData(), self.sort_desc))
        self.b_order.clicked.connect(lambda: self.set_sort(self.sort_key, not self.sort_desc))
        self.chk_names.toggled.connect(self.set_show_names)
        self.search.textChanged.connect(self.set_filter)
        self.search.escaped.connect(lambda: self.view.setFocus())
        bar = QHBoxLayout()
        bar.setContentsMargins(10, 2, 10, 6)
        bar.setSpacing(8)
        bar.addWidget(self.lbl_size)
        bar.addWidget(self.slider)
        bar.addSpacing(6)
        bar.addWidget(self.combo_sort)
        bar.addWidget(self.b_order)
        bar.addWidget(self.chk_names)
        bar.addStretch(1)
        bar.addWidget(self.search)
        bar.addWidget(self.lbl_count)

        # ---- 격자 ----
        self.model = GridModel(self)
        self.view = GridView()
        self.view.setModel(self.model)
        self.delegate = ThumbDelegate(self.view)
        self.view.setItemDelegate(self.delegate)
        self.view.resized.connect(self._apply_cell)
        self.view.activatedItem.connect(self._activate)
        self.view.upRequested.connect(self.go_up)
        self.view.backRequested.connect(self.go_back)
        self.view.forwardRequested.connect(self.go_forward)
        self.view.customContextMenuRequested.connect(self._menu)
        self.view.selectionModel().selectionChanged.connect(lambda *_: self._update_state())
        self.view.verticalScrollBar().valueChanged.connect(lambda _v: self._want_soon())
        self.empty = QLabel()
        self.empty.setObjectName("brempty")
        self.empty.setAlignment(Qt.AlignCenter)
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
        v.addLayout(top)
        v.addLayout(bar)
        v.addWidget(self.view, 1)
        v.addWidget(self.tray)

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
        QShortcut(QKeySequence.SelectAll, self, activated=self.view.selectAll, context=Qt.WidgetWithChildrenShortcut)
        self.retranslate()
        self._apply_cell()

    # ---------- 글·풍선 ----------
    def retranslate(self):
        T = AC.tip
        self.b_back.setToolTip(T("browser_back"))
        self.b_fwd.setToolTip(T("browser_forward"))
        self.b_up.setToolTip(T("browser_up"))
        self.b_compare.setText(tr("br.compare"))
        self.b_compare.setToolTip(T("browser_compare"))
        self.b_viewer.setText(tr("br.to_viewer"))
        self.b_viewer.setToolTip(T("browser_toggle"))
        self.lbl_size.setText(tr("br.size"))
        self.lbl_size.setToolTip(T("browser_size"))
        self.slider.setToolTip(T("browser_size"))
        cur = self.sort_key
        self.combo_sort.blockSignals(True)
        self.combo_sort.clear()
        for k in SORTS:
            self.combo_sort.addItem(tr(f"br.sort.{k}"), k)
        self.combo_sort.setCurrentIndex(SORTS.index(cur))
        self.combo_sort.blockSignals(False)
        self.combo_sort.setToolTip(T("browser_sort"))
        self.b_order.setToolTip(T("browser_order"))
        self._order_text()
        self.chk_names.setText(tr("br.names"))
        self.chk_names.setToolTip(T("browser_names"))
        self.search.setPlaceholderText(tr("br.search"))
        self.search.setToolTip(T("browser_search"))
        for b in self.search.findChildren(QToolButton):  # 입력칸의 지우기 단추
            b.setToolTip(T("browser_search"))
        self.lbl_tray.setText(tr("br.tray"))
        self.lbl_tray.setToolTip(T("browser_slots"))
        for s in self.slots:
            s.setToolTip(T("browser_slots"))
        self.set_slot_text(None)
        self.empty.setText(tr("br.empty"))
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
        self.b_order.setText(tr("br.desc") if self.sort_desc else tr("br.asc"))

    # ---------- 설정 ----------
    def load(self, cfg):
        from .settings import as_bool, as_int

        self.sort_key = str(cfg.value("br_sort", "name"))
        if self.sort_key not in SORTS:
            self.sort_key = "name"
        self.sort_desc = as_bool(cfg.value("br_desc"), False)
        self.slider.blockSignals(True)
        self.slider.setValue(max(THUMB_MIN, min(THUMB_MAX, as_int(cfg.value("br_size"), THUMB_DEFAULT))))
        self.slider.blockSignals(False)
        self.chk_names.blockSignals(True)
        self.chk_names.setChecked(as_bool(cfg.value("br_names"), True))
        self.chk_names.blockSignals(False)
        self.delegate.show_names = self.chk_names.isChecked()
        self.delegate.thumb = self.slider.value()
        self.retranslate()
        self._apply_cell()

    def save(self, cfg):
        cfg.setValue("br_sort", self.sort_key)
        cfg.setValue("br_desc", self.sort_desc)
        cfg.setValue("br_size", self.slider.value())
        cfg.setValue("br_names", self.chk_names.isChecked())

    # ---------- 이동 ----------
    def navigate(self, folder, select=None, push: bool = True):
        folder = Path(folder)
        if push and self.folder is not None and folder != self.folder:
            self._back.append(self.folder)
            self._fwd.clear()
        self._start(folder, select)

    def _start(self, folder: Path, select):
        self._gen += 1
        self.folder = folder
        self._all = []
        self._select_src = select
        self._loading = True
        self.model.set_items([])
        self.crumbs.set_path(folder)
        self.search.blockSignals(True)
        self.search.clear()
        self.query = ""
        self.search.blockSignals(False)
        sc = _Scan(self._gen, folder, self)
        sc.sig.progress.connect(self._on_progress)
        sc.sig.batch.connect(self._on_batch)
        sc.sig.done.connect(self._on_done)
        self._scan = sc
        self.pool.start(sc)
        self.folderChanged.emit(folder)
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
        if self.folder == folder and not self._loading and time.time() - self._scanned_at < 5.0:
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

    def _on_done(self, gen, ok):
        if gen != self._gen:
            return
        self._loading = False
        self._scanned_at = time.time()
        if not ok:
            self.empty.setText(tr("br.err"))
        else:
            self.empty.setText(tr("br.empty"))
        self._rt.stop()
        self._rebuild()

    # ---------- 정렬·필터 ----------
    def set_sort(self, key: str, desc: bool):
        self.sort_key, self.sort_desc = (key if key in SORTS else "name"), bool(desc)
        self.combo_sort.blockSignals(True)
        self.combo_sort.setCurrentIndex(SORTS.index(self.sort_key))
        self.combo_sort.blockSignals(False)
        self._order_text()
        self._rebuild()

    def set_filter(self, text: str):
        self.query = unicodedata.normalize("NFC", text).strip().lower()
        self._rebuild()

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
        scroll = self.view.verticalScrollBar().value()
        q = self.query
        items = [i for i in self._all if not q or q in i.name.lower()]
        fol = sorted([i for i in items if i.kind == "folder"], key=self._sort_key(), reverse=self.sort_desc)
        fil = sorted([i for i in items if i.kind != "folder"], key=self._sort_key(), reverse=self.sort_desc)
        self.model.set_items(fol + fil)
        self._restore(sel, cur.path if cur else None, scroll)
        self.empty.setVisible(not self.model.items and not self._loading)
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
        self.empty.setGeometry(0, 0, self.view.viewport().width(), 80)

    # ---------- 선택 ----------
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
                self.view.selectionModel().clearSelection()
                self.view.setCurrentIndex(ix)
                self.view.selectionModel().select(ix, SM.ClearAndSelect)
                self.view.scrollTo(ix, QAbstractItemView.PositionAtCenter)
                self._select_src = None
                return
        if not self._loading:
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
            self.openRequested.emit(it.entry)

    def open_current(self):
        ix = self.view.currentIndex()
        self._activate(ix)

    def compare_entries(self) -> list[Entry]:
        its = [i for i in self.selected_items() if i.kind in ("video", "image", "seq")]
        return [i.entry for i in its]

    def send_compare(self):
        es = self.compare_entries()
        if 2 <= len(es) <= 4:
            self.compareRequested.emit(es)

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
        a = m.addAction(tr("br.menu.compare"), self.send_compare)
        a.setEnabled(2 <= len(self.compare_entries()) <= 4)
        a.setToolTip(T("browser_compare"))
        m.addSeparator()
        a = m.addAction(tr("br.menu.reveal_mac" if sys.platform == "darwin" else "br.menu.reveal_win"), lambda: reveal(sel[0].path))
        a.setToolTip(T("browser_reveal"))
        a = m.addAction(tr("br.menu.copy"), lambda: QGuiApplication.clipboard().setText("\n".join(str(i.path) for i in sel)))
        a.setToolTip(T("browser_copy"))
        self._menu_obj = m
        m.exec(self.view.viewport().mapToGlobal(pos))

    # ---------- 크기·이름 ----------
    def set_thumb_size(self, v: int):
        self.delegate.thumb = max(THUMB_MIN, min(THUMB_MAX, int(v)))
        if self.slider.value() != self.delegate.thumb:
            self.slider.setValue(self.delegate.thumb)
        self._apply_cell()

    def set_show_names(self, on: bool):
        self.delegate.show_names = bool(on)
        if self.chk_names.isChecked() != bool(on):
            self.chk_names.setChecked(bool(on))
        self._apply_cell()

    def _apply_cell(self):
        base = self.delegate.thumb + 2 * PAD
        vw = self.view.viewport().width()
        cols = max(1, vw // base)
        self.delegate.cellw = vw // cols if vw > 0 else 0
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

    def _want_visible(self):
        a, b, cols = self.visible_range()
        its = self.model.items
        order = list(range(a, b)) + list(range(b, min(len(its), b + cols * 2))) + list(range(max(0, a - cols * 2), a))
        self.mgr.want(self, [its[i].req for i in order if its[i].kind not in ("folder", "audio")], priority=0)

    def _on_thumb(self, key, img, dur):
        if not self._pt.isActive():
            self._pt.start()

    # ---------- 상태 ----------
    def _update_state(self):
        n = len(self.model.items)
        sel = len(self.selected_items()) if self.model.items else 0
        if self._loading:
            self.lbl_count.setText(tr("br.loading", n=len(self._all)))
        elif sel:
            self.lbl_count.setText(tr("br.count_sel", n=n, m=sel))
        else:
            self.lbl_count.setText(tr("br.count", n=n))
        self.b_back.setEnabled(bool(self._back))
        self.b_fwd.setEnabled(bool(self._fwd))
        self.b_up.setEnabled(self.folder is not None and self.folder.parent != self.folder)
        self.b_compare.setEnabled(2 <= len(self.compare_entries()) <= 4)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._place_empty()
        self._want_soon()

    def shutdown(self):
        self._gen += 1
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
