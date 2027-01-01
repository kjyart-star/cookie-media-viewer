"""썸네일 화면 왼쪽 폴더 사이드바: 스크롤 하나짜리 트리 한 개.

최상위 구역 = 최근 / 즐겨찾기 / 위치. 즐겨찾기·위치의 각 항목을 펼치면 하위 폴더가 바로 내려온다.
- 하위 폴더는 펼칠 때만 읽는다(작업 스레드에서 scandir, 이름순·숨김은 「숨김 보기」를 켰을 때만). 메인 스레드는 결과 항목만 붙인다.
- 현재 폴더(set_current)는 그 폴더를 품은 가장 깊은 즐겨찾기/위치 아래로 경로 구성요소를 한 단계씩 비동기로 펼쳐 한 곳만 선택한다.
- 즐겨찾기·최근 폴더는 뷰어 왼쪽 파일 패널과 같은 QSettings 키를 쓴다(ui/places.py).
- 없는 경로·빠진 볼륨은 최근·위치에서 빼고, 사용자가 추가한 즐겨찾기가 사라졌거나 권한이 없으면 회색으로 둔다.
- 폴더를 끌어다 놓으면(격자의 폴더·파인더의 폴더) 즐겨찾기에 더한다.
"""
from __future__ import annotations

import json
import os
import re
import sys
import unicodedata
from pathlib import Path, PurePath

from PySide6.QtCore import (
    QFileSystemWatcher, QObject, QPersistentModelIndex, QPoint, QRect, QRunnable, QSize, QTimer, Qt, Signal,
)
from PySide6.QtGui import QColor, QFontMetrics, QIcon, QPainter, QPalette, QPen, QStandardItem, QStandardItemModel
from PySide6.QtWidgets import QAbstractItemView, QMenu, QStyle, QStyledItemDelegate, QTreeView, QVBoxLayout, QWidget

from ..hidden import check, skip_name
from ..media import disp
from . import actions as AC
from . import fileops, places, shellmenu
from .daemonpool import DaemonPool
from .i18n import language, tr
from .icons import icon
from .promo import Promo
from .theme import ACCENT, BG1, BG2, BG3, FG, FG_DIM, FG_OFF, HIDDEN_OPACITY

R_PATH, R_KIND, R_SEC, R_STATE = Qt.UserRole, Qt.UserRole + 1, Qt.UserRole + 2, Qt.UserRole + 3
R_HIDDEN = Qt.UserRole + 4
SECTIONS = (("recent", "sb.recent"), ("fav", "sb.favorites"), ("loc", "sb.locations"))
ROW_H, HEAD_H = 24, 26
INDENT = 13                     # 단계당 들여쓰기(px)
RECENT_SHOW = 5                 # 최근은 5개만, 나머지는 「더 보기」
CHUNK = 100                     # 폴더가 아주 많을 때 한 번에 붙이는 항목 수
_SKIP_SUFFIX = (".app", ".bundle", ".framework", ".plugin", ".photoslibrary", ".lrlibrary", ".xcodeproj")
_NUM = re.compile(r"(\d+)")
ST_NONE, ST_LOADING, ST_DONE = 0, 1, 2


def _key(p) -> str:
    return unicodedata.normalize("NFC", str(p))


def _sortkey(name: str):
    s = unicodedata.normalize("NFC", name).casefold()
    return [int(t) if t.isdigit() else t for t in _NUM.split(s)]


def _is_sub(e: os.DirEntry, show: bool = False) -> bool | None:
    """하위 폴더로 보일 것이면 숨김 여부(True/False), 아니면 None"""
    n = e.name
    if skip_name(n, show) or n.lower().endswith(_SKIP_SUFFIX):
        return None
    try:
        if not e.is_dir():
            return None
        return check(e, e.stat(), show)
    except OSError:
        return None


class _Bridge(QObject):
    done = Signal(int, object)          # (작업 번호, [(이름, 경로, 읽기 가능, 숨김)] | None)


class _Scan(QRunnable):
    """폴더 하나의 하위 폴더 이름순 목록을 작업 스레드에서 읽는다."""

    def __init__(self, jid: int, path: str, bridge: _Bridge, show: bool = False):
        super().__init__()
        self.jid, self.path, self.bridge, self.show = jid, path, bridge, show

    def run(self):
        out = None
        try:
            with os.scandir(self.path) as it:
                out = [(e.name, e.path, os.access(e.path, os.R_OK | os.X_OK), h) for e in it
                       if (h := _is_sub(e, self.show)) is not None]
            out.sort(key=lambda x: _sortkey(x[0]))
        except OSError:
            out = None
        try:
            self.bridge.done.emit(self.jid, out)
        except RuntimeError:            # 창이 먼저 닫혔다
            pass


class _Delegate(QStyledItemDelegate):
    """한 줄 그리기: 펼침 화살표 + 아이콘 + 말줄임 이름. 선택 강조 하나, 호버는 약하게."""

    def sizeHint(self, option, index):
        return QSize(10, HEAD_H if index.data(R_KIND) == "header" else ROW_H)

    def paint(self, p: QPainter, option, index):
        kind = index.data(R_KIND)
        view = option.widget
        r = option.rect
        row = QRect(0, r.y(), view.viewport().width(), r.height())
        sel = bool(option.state & QStyle.State_Selected)
        enabled = bool(index.flags() & Qt.ItemIsEnabled)
        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        x = r.left()
        if view.model().hasChildren(index) and kind != "loading":
            cx, cy = x + 9, r.center().y()
            pen = QPen(QColor(FG_DIM), 1.4)
            pen.setCapStyle(Qt.RoundCap)
            pen.setJoinStyle(Qt.RoundJoin)
            p.setPen(pen)
            if view.isExpanded(index):
                p.drawPolyline([QPoint(cx - 3, cy - 1), QPoint(cx, cy + 2), QPoint(cx + 3, cy - 1)])
            else:
                p.drawPolyline([QPoint(cx - 1, cy - 3), QPoint(cx + 2, cy), QPoint(cx - 1, cy + 3)])
        if index.data(R_HIDDEN):
            p.setOpacity(HIDDEN_OPACITY)
        tx = x + 19
        text = index.data(Qt.DisplayRole) or ""
        f = option.font
        if kind == "header":
            f.setBold(True)
            col = FG_DIM
        else:
            ic = index.data(Qt.DecorationRole)
            if ic is not None:
                ic.paint(p, QRect(tx, r.center().y() - 8, 16, 16), Qt.AlignCenter,
                         QIcon.Normal if enabled else QIcon.Disabled)
                tx += 22
            col = ACCENT if sel else (FG_DIM if kind == "more" else (FG if enabled else FG_OFF))
        p.setFont(f)
        p.setPen(QColor(col))
        fm = QFontMetrics(f)
        avail = max(0, row.right() - 8 - tx)
        p.drawText(QRect(tx, r.y(), avail, r.height()), Qt.AlignVCenter | Qt.AlignLeft,
                   fm.elidedText(text, Qt.ElideMiddle if kind != "header" else Qt.ElideRight, avail))
        p.restore()


class _View(QTreeView):
    """들여쓰기 칸까지 한 줄 전체에 선택(강조)·호버(약하게) 바탕을 깐다"""

    def __init__(self):
        super().__init__()
        self.press_x = 0
        self._hover = QPersistentModelIndex()
        pal = self.palette()
        for role in (QPalette.Highlight, QPalette.HighlightedText):
            pal.setColor(QPalette.Active, role, Qt.transparent)
            pal.setColor(QPalette.Inactive, role, Qt.transparent)
        self.setPalette(pal)

    def drawRow(self, painter, option, index):
        kind = index.data(R_KIND)
        row = QRect(4, option.rect.y() + 1, self.viewport().width() - 8, option.rect.height() - 2)
        if self.selectionModel().isSelected(index):
            painter.fillRect(row, QColor(BG3))
        elif self._hover.isValid() and QPersistentModelIndex(index) == self._hover and kind not in ("header", "none", "loading") \
                and index.flags() & Qt.ItemIsEnabled:
            painter.fillRect(row, QColor(BG2))
        super().drawRow(painter, option, index)

    def mouseMoveEvent(self, e):
        ix = self.indexAt(e.position().toPoint())
        h = QPersistentModelIndex(ix) if ix.isValid() else QPersistentModelIndex()
        if h != self._hover:
            self._hover = h
            self.viewport().update()
        super().mouseMoveEvent(e)

    def leaveEvent(self, e):
        self._hover = QPersistentModelIndex()
        self.viewport().update()
        super().leaveEvent(e)

    def mousePressEvent(self, e):
        self.press_x = int(e.position().x())
        super().mousePressEvent(e)


class Sidebar(QWidget):
    navigateRequested = Signal(object)       # Path — 항목을 눌렀다
    fsChanged = Signal(str, object, object)  # (rename|trash|mkdir, 경로, 새 경로|None) — 우클릭 메뉴로 폴더를 바꿨다

    def __init__(self, parent=None, promo: bool = False):
        super().__init__(parent)
        self.setObjectName("sidebar")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setAcceptDrops(True)
        self.setMinimumWidth(0)
        self.cfg = None
        self._current: Path | None = None
        self._origin: QPersistentModelIndex | None = None   # 마지막으로 누른 항목: 같은 폴더가 여러 곳에 있어도 누른 곳을 강조
        self._folded: set[str] = set()
        self._recent_all = False
        self._sig: dict[str, object] = {}
        self._building = False
        self._walk = False                          # 현재 폴더까지 펼치는 중
        self._jobs: dict[int, QPersistentModelIndex] = {}
        self._jid = 0
        self.show_hidden = False                    # 「숨김 보기」(격자 단추와 같은 상태)
        self._hgen = 0                              # 바뀌면 나눠 붙이던 옛 목록은 버린다
        self._relocate = False
        self._want: set = set()                     # 되살릴 펼친 폴더 (구역, 경로): 항목이 생기면 펼친다
        self._pool = DaemonPool(3)
        self._bridge = _Bridge()          # 부모 없음: 창이 닫힌 뒤에 끝난 작업도 살아 있는 객체로 신호를 보낸다
        self._bridge.done.connect(self._scanned)

        self.model = QStandardItemModel(self)
        self.tree = _View()
        self.tree.setObjectName("sbtree")
        self.tree.setFrameShape(QTreeView.NoFrame)
        self.tree.setModel(self.model)
        self.tree.setItemDelegate(_Delegate(self.tree))
        self.tree.setHeaderHidden(True)
        self.tree.setRootIsDecorated(False)
        self.tree.setIndentation(INDENT)
        self.tree.setUniformRowHeights(False)
        self.tree.setExpandsOnDoubleClick(False)
        self.tree.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.tree.setSelectionMode(QAbstractItemView.SingleSelection)
        self.tree.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.tree.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.tree.setTextElideMode(Qt.ElideMiddle)
        self.tree.setMouseTracking(True)
        self.tree.setContextMenuPolicy(Qt.CustomContextMenu)
        self.tree.setStyleSheet(f"QTreeView#sbtree {{ background: {BG1}; border: none; outline: none; }}"
                                "QTreeView#sbtree::branch { background: transparent; image: none; border-image: none; }")
        self.tree.clicked.connect(self._clicked)
        self.tree.expanded.connect(self._expanded)
        self.tree.collapsed.connect(self._collapsed)
        self.tree.customContextMenuRequested.connect(self._menu_at)
        self.heads: dict[str, QStandardItem] = {}
        for sec, _k in SECTIONS:
            h = QStandardItem()
            h.setFlags(Qt.ItemIsEnabled)
            h.setData("header", R_KIND)
            h.setData(sec, R_SEC)
            self.model.appendRow(h)
            self.heads[sec] = h
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 6, 0, 0)
        v.setSpacing(0)
        v.addWidget(self.tree)
        self.promo = Promo() if promo else None      # 맨 아래 배너(메인 창 사이드바만)
        if self.promo is not None:
            v.addWidget(self.promo)

        self._rt = QTimer(self)             # 다시 그리기는 한 번에 모아서(누르는 도중에 항목을 지우지 않도록 한 박자 미룬다)
        self._rt.setSingleShot(True)
        self._rt.setInterval(0)
        self._rt.timeout.connect(self.refresh)
        places.hub.changed.connect(self._rt.start)
        self._at = None                     # _locate 가 기준으로 삼은 항목 (구역, 종류, 경로)
        if sys.platform == "darwin":        # 드라이브 꽂기·빼기(윈도우는 메인 창의 WM_DEVICECHANGE)
            self._volwatch = QFileSystemWatcher(["/Volumes"], self)
            self._volwatch.directoryChanged.connect(lambda _p: places.recheck())
        self.retranslate()

    def minimumSizeHint(self):
        return QSize(1, 1)        # 안쪽 트리의 최소 폭이 창의 최소 폭을 키우지 않게(접기 가능)

    # ---------- 설정 ----------
    def load(self, cfg):
        self.cfg = cfg
        v = cfg.value("sb_fold", [])
        self._folded = set([v] if isinstance(v, str) else [str(x) for x in (v or [])])
        self._sig.clear()
        places.recheck()
        self.refresh()

    def save(self, cfg):
        cfg.setValue("sb_fold", sorted(self._folded))

    def retranslate(self):
        self.tree.setToolTip(AC.tip("sidebar_list"))
        for sec, k in SECTIONS:
            self.heads[sec].setText(tr(k))
            self.heads[sec].setToolTip(AC.tip("sidebar_list"))
        self._sig.pop("recent", None)
        self.refresh()
        if self.promo is not None:
            self.promo.retranslate()

    # ---------- 항목 만들기 ----------
    @staticmethod
    def _mk(kind, name, path, ic, ok, sec, lazy):
        it = QStandardItem(icon(ic, 16), name)
        it.setData(str(path), R_PATH)
        it.setData(kind, R_KIND)
        it.setData(sec, R_SEC)
        it.setData(ST_NONE, R_STATE)
        it.setToolTip(disp(path))
        it.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable if ok else Qt.NoItemFlags)
        if lazy and ok:
            it.appendRow(Sidebar._placeholder())
        return it

    @staticmethod
    def _placeholder():
        ph = QStandardItem("")
        ph.setData("loading", R_KIND)
        ph.setFlags(Qt.NoItemFlags)
        return ph

    def _rows(self):
        """구역별 (종류, 표시 이름, 경로, 아이콘, 사용 가능) 목록"""
        cfg = self.cfg
        recent = []
        for x in places.recent_dirs(cfg):
            there, ok = places.dir_state(x)
            if there:
                recent.append(("recent", disp(Path(x).name or x), Path(x), "folder", ok))
        std = places.cached_standard_places()
        fav = [("fav_default", n, p, "folder", ok) for _k, n, p, ok in std]
        have = {_key(p) for _k, _n, p, _o in std}
        mine = places.favorites(cfg)
        skip = have | {_key(x) for x in mine}
        fav += [("fav_finder", n, p, "folder", True) for n, p in places.finder_favorites() if _key(p) not in skip]
        for x in mine:
            if _key(x) not in have:
                fav.append(("fav_user", disp(Path(x).name or x), Path(x), "folder", places.dir_state(x)[1]))
        loc = [("loc", n, p, k if k in ("cloud", "trash") else "drive", ok) for k, n, p, ok in places.cached_locations()]
        return {"recent": recent, "fav": fav, "loc": loc}

    def refresh(self):
        if self.cfg is None:
            return
        rows = self._rows()
        changed = False
        seen = self._current_in_view()
        self._building = True
        try:
            for sec, _k in SECTIONS:
                items = rows[sec]
                if sec == "recent":
                    sig = (tuple((r[2], r[1]) for r in items), self._recent_all, language())
                else:
                    sig = tuple((r[0], r[1], str(r[2]), r[4]) for r in items)
                if self._sig.get(sec) == sig:
                    continue
                self._sig[sec] = sig
                changed = True
                if sec == "recent":
                    self._fill_recent(items)
                else:
                    self._sync_section(sec, items)
            for sec, _k in SECTIONS:
                self.tree.setExpanded(self.heads[sec].index(), sec not in self._folded)
        finally:
            self._building = False
        self._expand_wanted()
        if changed:
            # 뒤늦게 온 결과로 선택·스크롤·펼침이 바뀌지 않게: 선택이 사라졌거나 더 알맞은 곳이 생겼을 때만 다시 찾는다
            if not self.tree.selectionModel().hasSelection() or self._where(self._best()) != self._at:
                self._locate()
            elif seen and not self._current_in_view():
                self.tree.scrollTo(self.tree.currentIndex(), QAbstractItemView.EnsureVisible)

    def _current_in_view(self) -> bool:
        ix = self.tree.currentIndex()
        return ix.isValid() and self.tree.viewport().rect().intersects(self.tree.visualRect(ix))

    def _sync_section(self, sec, items):
        """즐겨찾기·위치: 바뀐 항목만 넣고 뺀다(남은 항목의 하위 트리·선택은 그대로)."""
        h = self.heads[sec]
        keys = [(kind, str(path)) for kind, _n, path, _i, _o in items]
        for r in reversed(range(h.rowCount())):
            if (h.child(r).data(R_KIND), h.child(r).data(R_PATH)) not in keys:
                h.removeRow(r)
        for row, (kind, name, path, ic, ok) in enumerate(items):
            at = next((r for r in range(row, h.rowCount())
                       if (h.child(r).data(R_KIND), h.child(r).data(R_PATH)) == keys[row]), None)
            if at is None:
                h.insertRow(row, [self._mk(kind, name, path, ic, ok, sec, True)])
                continue
            if at != row:
                was_open = self.tree.isExpanded(h.child(at).index())
                h.insertRow(row, h.takeRow(at))
                if was_open:
                    self.tree.setExpanded(h.child(row).index(), True)
            c = h.child(row)
            if c.text() != name:
                c.setText(name)
            if bool(c.flags() & Qt.ItemIsEnabled) != ok:
                c.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable if ok else Qt.NoItemFlags)
                if not ok:
                    self.tree.setExpanded(c.index(), False)
                    c.removeRows(0, c.rowCount())
                    c.setData(ST_NONE, R_STATE)
                elif not c.rowCount():
                    c.appendRow(self._placeholder())
        self._jobs = {j: ix for j, ix in self._jobs.items() if ix.isValid()}

    def _fill_recent(self, items):
        sec = "recent"
        h = self.heads[sec]
        org = self._origin if self._origin is not None and self._origin.isValid() else None
        origin = (org.data(R_KIND), org.data(R_PATH), org.data(R_SEC)) if org is not None else None
        h.removeRows(0, h.rowCount())
        self._jobs = {j: ix for j, ix in self._jobs.items() if ix.isValid()}
        new_origin = None
        if not items:
            n = QStandardItem(tr("sb.none"))
            n.setFlags(Qt.NoItemFlags)
            n.setData("none", R_KIND)
            h.appendRow(n)
        shown = items if self._recent_all else items[:RECENT_SHOW]
        for kind, name, path, ic, ok in shown:
            h.appendRow(self._mk(kind, name, path, ic, ok, sec, False))
        if len(items) > RECENT_SHOW:
            m = QStandardItem(tr("sb.less") if self._recent_all else tr("sb.more", n=len(items) - RECENT_SHOW))
            m.setData("more", R_KIND)
            m.setData(sec, R_SEC)
            m.setFlags(Qt.ItemIsEnabled)
            h.appendRow(m)
        for r in range(h.rowCount()):
            c = h.child(r)
            if origin is not None and origin[2] == sec and origin[:2] == (c.data(R_KIND), c.data(R_PATH)):
                new_origin = QPersistentModelIndex(c.index())
        if origin is not None and origin[2] == sec:
            self._origin = new_origin

    # ---------- 누르기 ----------
    def _item(self, ix):
        return self.model.itemFromIndex(ix) if ix.isValid() else None

    def _clicked(self, ix):
        it = self._item(ix)
        if it is None:
            return
        kind = it.data(R_KIND)
        if kind == "header":
            self.tree.setExpanded(ix, not self.tree.isExpanded(ix))
            return
        if kind == "more":
            self._recent_all = not self._recent_all
            QTimer.singleShot(0, self.refresh)
            return
        if kind in ("none", "loading"):
            return
        x = self.tree.press_x
        if self.model.hasChildren(ix) and x < self.tree.visualRect(ix).left() + 18:
            self.tree.setExpanded(ix, not self.tree.isExpanded(ix))      # 화살표 영역: 펼침/접힘만
            return
        p = Path(it.data(R_PATH))
        if not places.known_dir(p):
            self._rt.start()
            return
        self._origin = QPersistentModelIndex(ix)
        self.navigateRequested.emit(p)

    def _expanded(self, ix):
        it = self._item(ix)
        if it is None:
            return
        if it.data(R_KIND) == "header":
            if not self._building:
                self._folded.discard(it.data(R_SEC))
                self._save_fold()
            return
        self._load(it)

    def _collapsed(self, ix):
        it = self._item(ix)
        if it is not None and it.data(R_KIND) == "header" and not self._building:
            self._folded.add(it.data(R_SEC))
            self._save_fold()

    def _save_fold(self):
        if self.cfg is not None:
            self.cfg.setValue("sb_fold", sorted(self._folded))

    # ---------- 하위 폴더 지연 로딩(스레드) ----------
    def _load(self, it: QStandardItem):
        if it.data(R_STATE) == ST_LOADING or not it.data(R_PATH):
            return
        pix = QPersistentModelIndex(it.index())
        if any(v == pix for v in self._jobs.values()):
            return
        it.setData(ST_LOADING, R_STATE)
        self._jid += 1
        self._jobs[self._jid] = pix
        self._pool.start(_Scan(self._jid, str(it.data(R_PATH)), self._bridge, self.show_hidden))

    def set_show_hidden(self, on: bool):
        """읽어 둔 폴더를 다시 읽어 맞춘다(남는 항목의 펼침·선택은 그대로). 읽는 중이던 것도 새로 읽는다."""
        on = bool(on)
        if on == self.show_hidden:
            return
        self.show_hidden = on
        self._hgen += 1
        self._jobs.clear()
        todo = []

        def walk(parent):
            for r in range(parent.rowCount()):
                c = parent.child(r)
                if c is not None and c.data(R_STATE) in (ST_LOADING, ST_DONE):
                    todo.append(c)
                if c is not None:
                    walk(c)
        for h in self.heads.values():
            walk(h)
        self._relocate = bool(todo)
        for c in todo:
            c.setData(ST_NONE, R_STATE)
            self._load(c)

    def _scanned(self, jid: int, names):
        pix = self._jobs.pop(jid, None)
        if pix is None or not pix.isValid():
            return
        it = self.model.itemFromIndex(self.model.index(pix.row(), 0, pix.parent()))
        if it is None:
            return
        self._merge(it, names or [], first=(it.rowCount() == 0 or it.child(0).data(R_KIND) == "loading"))
        if self._relocate and not self._jobs:
            # 선택해 둔 항목이 사라졌거나(숨김 폴더) 지금 폴더가 이제 보일 수 있을 때만 다시 찾는다
            self._relocate = False
            ix = self.tree.currentIndex()
            if self._current is not None and (not self.tree.selectionModel().hasSelection()
                                              or _key(ix.data(R_PATH)) != _key(self._current)):
                self._locate()

    def _merge(self, it: QStandardItem, subs: list, first: bool):
        sec = it.data(R_SEC)
        if first:
            it.removeRows(0, it.rowCount())          # 자리표시 지우기
            pix = QPersistentModelIndex(it.index())
            self._fill_chunk(pix, sec, subs, 0)
            return
        have = {}
        for r in range(it.rowCount()):
            c = it.child(r)
            have[_key(c.data(R_PATH))] = c
        want = {_key(p) for _n, p, _o, _h in subs}
        for k in [k for k in have if k not in want]:
            it.removeRow(have.pop(k).row())
        row = 0
        for n, p, ok, hid in subs:
            k = _key(p)
            c = have.get(k)
            if c is not None and c.parent() is it:
                row = c.row() + 1
                c.setData(hid, R_HIDDEN)
                continue
            it.insertRow(row, [self._sub(n, p, ok, sec, hid)])   # 목록으로 넘겨야 Qt 가 소유한다(항목 하나로 넘기면 곧 지워져 빈 줄이 된다)
            row += 1
        it.setData(ST_DONE, R_STATE)
        self._after_load()

    @staticmethod
    def _sub(name, path, ok, sec, hidden=False):
        it = Sidebar._mk("sub", disp(name), path, "folder", ok, sec, True)
        it.setData(hidden, R_HIDDEN)
        return it

    def _fill_chunk(self, pix, sec, subs, at, hgen=None):
        hgen = self._hgen if hgen is None else hgen
        if not pix.isValid() or hgen != self._hgen:
            return
        it = self.model.itemFromIndex(self.model.index(pix.row(), 0, pix.parent()))
        if it is None:
            return
        part = subs[at:at + CHUNK]
        if part:
            it.appendRows([self._sub(n, p, ok, sec, hid) for n, p, ok, hid in part])
        if at + CHUNK < len(subs):
            QTimer.singleShot(0, lambda: self._fill_chunk(pix, sec, subs, at + CHUNK, hgen))
            return
        it.setData(ST_DONE, R_STATE)
        self._after_load()

    def _after_load(self):
        self._expand_wanted()
        if self._walk:
            self._advance()

    # ---------- 펼쳐 둔 폴더(ui/session) ----------
    def open_state(self) -> list:
        out = []

        def walk(sec, parent):
            for r in range(parent.rowCount()):
                c = parent.child(r)
                if c is not None and c.data(R_PATH) and self.tree.isExpanded(c.index()):
                    out.append([sec, str(c.data(R_PATH))])
                    walk(sec, c)
        for sec, h in self.heads.items():
            walk(sec, h)
        return out + sorted([list(x) for x in self._want if list(x) not in out])

    def restore_open(self, items):
        self._want = set(items)
        self._expand_wanted()

    def follow(self, remap):
        """옮긴 폴더(ui/movectl): 펼쳐 둔 것을 새 자리에서도 펼친다. 옮긴 곳을 다시 읽기 시작한 뒤에 부른다."""
        state = [tuple(x) for x in self.open_state()]
        self._want = {(sec, str(remap(p) or p)) for sec, p in self._want}
        self._want |= {(sec, str(new)) for sec, p in state if (new := remap(p)) is not None}
        self._expand_wanted()

    def _expand_wanted(self):
        if not self._want:
            return

        def walk(sec, parent):
            for r in range(parent.rowCount()):
                c = parent.child(r)
                if c is None or not c.data(R_PATH):
                    continue
                key = (sec, str(c.data(R_PATH)))
                if key in self._want and c.flags() & Qt.ItemIsEnabled:
                    self._want.discard(key)
                    self.tree.expand(c.index())      # 펼치면 작업 스레드가 읽고, 끝나면 다시 여기로
                if self.tree.isExpanded(c.index()):
                    walk(sec, c)
            if parent.data(R_STATE) == ST_DONE:      # 다 읽었는데 없는 것은 없어진 폴더
                up = str(parent.data(R_PATH))
                self._want -= {k for k in self._want if k[0] == sec and os.path.dirname(k[1]) == up}
        for sec, h in self.heads.items():
            walk(sec, h)

    # ---------- 현재 폴더 따라가기 ----------
    def set_current(self, path):
        self._current = Path(path) if path else None
        if self._origin is not None:
            oi = self._item(self.model.index(self._origin.row(), 0, self._origin.parent())) if self._origin.isValid() else None
            if oi is not None and self._current is not None and _key(oi.data(R_PATH)) == _key(self._current):
                self._select(oi)
                self._at = self._where(self._best())      # 누른 곳 강조를 다음 갱신이 옮기지 않게
                return
            self._origin = None
        if self.isVisible():
            self._locate()

    def showEvent(self, e):
        super().showEvent(e)
        places.recheck()
        self.refresh()
        self._locate()

    def _select(self, it):
        sm = self.tree.selectionModel()
        sm.blockSignals(True)
        if it is None:
            self.tree.clearSelection()
            self.tree.setCurrentIndex(self.model.index(-1, -1))
        else:
            self.tree.setCurrentIndex(it.index())
        sm.blockSignals(False)
        self.tree.viewport().update()

    def _roots(self):
        for sec in ("fav", "loc"):
            h = self.heads[sec]
            for r in range(h.rowCount()):
                c = h.child(r)
                if c.flags() & Qt.ItemIsEnabled:
                    yield sec, c

    def _locate(self):
        """현재 폴더를 한 곳에서만 강조: 품은 가장 깊은 즐겨찾기/위치 아래로 펼쳐 선택(없으면 최근 항목, 그것도 없으면 해제)"""
        self._walk = False
        cur = self._current
        if cur is None:
            self._select(None)
            return
        best = self._best()
        self._at = self._where(best)
        if best is None:
            h = self.heads["recent"]
            for r in range(h.rowCount()):
                c = h.child(r)
                if c.data(R_KIND) == "recent" and _key(c.data(R_PATH)) == _key(cur):
                    self._select(c)
                    return
            self._select(None)
            return
        self._root, self._parts = best[1], best[2]
        self._reread = set()                # 이번 걷기에서 다시 읽은 폴더
        self._walk = True
        self._advance()

    @staticmethod
    def _where(best):
        return None if best is None else (best[1].data(R_SEC), best[1].data(R_KIND), best[1].data(R_PATH))

    def _best(self):
        """현재 폴더를 품은 가장 깊은 즐겨찾기/위치: (점수, 항목, 남은 경로 구성요소) 또는 None"""
        cur = self._current
        if cur is None:
            return None
        ck = PurePath(_key(cur))
        best = None
        for sec, c in self._roots():
            try:
                rel = ck.relative_to(PurePath(_key(c.data(R_PATH))))
            except ValueError:
                continue
            rank = 0 if c.data(R_KIND) == "fav_finder" else (2 if sec == "fav" else 1)   # 같은 경로면 Finder 항목보다 「위치」
            score = len(PurePath(_key(c.data(R_PATH))).parts) * 3 + rank
            if best is None or score > best[0]:
                best = (score, c, rel.parts)
        return best

    def _advance(self):
        it = self._root
        if not it.index().isValid():
            return
        for part in self._parts:
            if it.data(R_STATE) != ST_DONE:
                if not self.tree.isExpanded(it.index()):
                    self.tree.expand(it.index())            # 펼치면 읽기 시작
                self._load(it)
                self._select(it)
                return                                      # 읽기가 끝나면 _after_load 가 다시 부른다
            self.tree.expand(it.index())
            nxt = None
            for r in range(it.rowCount()):
                c = it.child(r)
                if _key(os.path.basename(str(c.data(R_PATH)))) == part:
                    nxt = c
                    break
            if nxt is None:
                if it.data(R_PATH) not in self._reread:     # 읽은 뒤에 생긴 폴더일 수 있다: 한 번만 다시 읽는다
                    self._reread.add(it.data(R_PATH))
                    self._load(it)
                    self._select(it)
                    return
                break                                      # 숨김 폴더 등 목록에 없다: 가장 가까운 윗 폴더를 선택
            it = nxt
        self._walk = False
        self._select(it)
        self.tree.scrollTo(it.index(), QAbstractItemView.EnsureVisible)

    # ---------- 점검·바깥에서 항목 찾기 ----------
    def find_item(self, path, sec=None, kind=None):
        """보이는 트리에서 경로가 같은 첫 항목(구역 sec·종류 kind 로 좁힐 수 있다)"""
        k = _key(path)

        def walk(parent):
            for r in range(parent.rowCount()):
                c = parent.child(r)
                if c is None:
                    continue
                if c.data(R_PATH) and _key(c.data(R_PATH)) == k and (sec is None or c.data(R_SEC) == sec) \
                        and (kind is None or c.data(R_KIND) == kind):
                    return c
                if self.tree.isExpanded(c.index()):
                    f = walk(c)
                    if f is not None:
                        return f
            return None
        for s in ("recent", "fav", "loc"):
            h = self.heads[s]
            if self.tree.isExpanded(h.index()):
                f = walk(h)
                if f is not None:
                    return f
        return None

    def selected_paths(self) -> list[str]:
        return [str(self.model.itemFromIndex(i).data(R_PATH)) for i in self.tree.selectionModel().selectedIndexes()]

    # ---------- 우클릭 ----------
    def _fav_menu(self, path: str, extra=()):
        T = AC.tip
        m = QMenu(self)
        m.setToolTipsVisible(True)
        is_fav = path in places.favorites(self.cfg)
        std = {_key(p) for _k, _n, p in places.standard_places()}
        if is_fav:
            a = m.addAction(tr("sb.remove"), lambda: places.remove_favorite(self.cfg, path))
            a.setToolTip(T("sidebar_list"))
        else:
            a = m.addAction(tr("fav.add_item"), lambda: places.add_favorite(self.cfg, path))
            a.setToolTip(T("panel_add_fav"))
            a.setEnabled(_key(path) not in std and places.is_dir(path))
        for text, fn in extra:
            m.addAction(text, fn).setToolTip(T("sidebar_list"))
        m.addSeparator()
        mac = sys.platform == "darwin"
        m.addAction(tr("br.menu.reveal_mac" if mac else "br.menu.reveal_win"), lambda: self.reveal_folder(path)).setToolTip(T("browser_reveal"))
        m.addAction(tr("br.menu.copy"), lambda: self.copy_path(path)).setToolTip(T("browser_copy"))
        m.addSeparator()
        ok = places.is_dir(path)
        a = m.addAction(tr("sb.new_folder"), lambda: self.make_folder(path))
        a.setEnabled(ok and os.access(path, os.W_OK))
        a.setToolTip(T("sidebar_list"))
        prot = not ok or self.is_protected(path)
        a = m.addAction(tr("br.menu.rename"), lambda: self.rename_folder(path))
        a.setEnabled(not prot)
        a.setToolTip(T("browser_rename"))
        a = m.addAction(tr("br.menu.trash"), lambda: self.trash_folder(path))
        a.setEnabled(not prot)
        a.setToolTip(T("browser_trash"))
        shellmenu.add_folder(m, self, path)
        return m

    # ---------- 파일 작업(우클릭) ----------
    def is_protected(self, path) -> bool:
        """이름 바꾸기·휴지통을 막는 폴더: 기본 폴더·홈·볼륨 뿌리·파일시스템 뿌리"""
        k = _key(path)
        keep = {_key(p) for _k, _n, p in places.standard_places()} | {_key(p) for _k, _n, p in places.locations()}
        keep.add(_key(Path.home()))
        return k in keep or Path(path).parent == Path(path)

    def reveal_folder(self, path):
        from .browser import reveal
        reveal(Path(path))

    def copy_path(self, path):
        fileops.copy_paths([path])

    def make_folder(self, path):
        new = fileops.new_folder(self, Path(path))
        if new is not None:
            self.rescan(path)
            self.fsChanged.emit("mkdir", Path(path), new)

    def rename_folder(self, path):
        old = Path(path)
        new = fileops.rename_path(self, old)
        if new is not None:
            fileops.places_follow(self.cfg, old, new)
            self.rescan(old.parent)
            self.fsChanged.emit("rename", old, new)

    def trash_folder(self, path):
        old = Path(path)
        ok, bad = fileops.trash_paths(self, [old], fileops.trash_text([(disp(old.name or str(old)), 0, True)]))
        if ok:
            fileops.note_undo(self, [[old]])
            fileops.places_follow(self.cfg, old, None)
            self.rescan(old.parent)
            self.fsChanged.emit("trash", old, None)
        elif bad:
            fileops.warn(self, fileops.fail_text(old))

    def rescan(self, path):
        """이미 펼쳐 읽은 같은 경로의 항목들(여러 구역에 있을 수 있다)의 하위 폴더를 다시 읽는다"""
        k = _key(path)

        def walk(parent):
            for r in range(parent.rowCount()):
                c = parent.child(r)
                if c is None:
                    continue
                if c.data(R_PATH) and _key(c.data(R_PATH)) == k and c.data(R_STATE) == ST_DONE:
                    self._load(c)
                walk(c)
        for h in self.heads.values():
            walk(h)

    def _menu_at(self, pos: QPoint):
        it = self._item(self.tree.indexAt(pos))
        if it is None or it.data(R_KIND) in ("header", "none", "more", "loading", "fav_default"):
            return
        kind, path = it.data(R_KIND), it.data(R_PATH)
        extra = ()
        if kind == "recent":
            extra = ((tr("sb.forget"), lambda: self._forget(path)),)
        m = self._fav_menu(path, extra)
        self._menu = m
        m.exec(self.tree.viewport().mapToGlobal(pos))

    def _forget(self, path):
        if self.cfg is not None:
            self.cfg.setValue(places.RECENT_KEY, [x for x in places.recent_dirs(self.cfg) if x != str(path)])
            places.hub.changed.emit()

    # ---------- 끌어다 놓기: 폴더 -> 즐겨찾기 ----------
    @staticmethod
    def dropped_dirs(md) -> list[str]:
        out: list[str] = []
        if md.hasFormat(places.FOLDERS_MIME):
            try:
                out += [str(x) for x in json.loads(bytes(md.data(places.FOLDERS_MIME)).decode())]
            except ValueError:
                pass
        if md.hasUrls():
            # str(Path): 윈도우의 toLocalFile 은 「/」 표기라 그대로 두면 같은 폴더를 다르게 본다(즐겨찾기 중복 등)
            out += [str(Path(u.toLocalFile())) for u in md.urls() if u.isLocalFile()]
        seen, res = set(), []
        for x in out:
            if x not in seen and places.is_dir(x):
                seen.add(x)
                res.append(x)
        return res

    def _hot(self, on: bool):
        self.setProperty("hot", on)
        self.style().unpolish(self)
        self.style().polish(self)

    def dragEnterEvent(self, e):
        if self.dropped_dirs(e.mimeData()):
            self._hot(True)
            e.acceptProposedAction()

    def dragMoveEvent(self, e):
        e.acceptProposedAction()

    def dragLeaveEvent(self, e):
        self._hot(False)

    def dropEvent(self, e):
        self._hot(False)
        dirs = self.dropped_dirs(e.mimeData())
        std = {_key(p) for _k, _n, p in places.standard_places()}
        for d in dirs:
            if _key(d) not in std:
                places.add_favorite(self.cfg, d)
        if dirs:
            e.acceptProposedAction()
