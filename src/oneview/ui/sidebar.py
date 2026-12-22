"""썸네일 화면 왼쪽 폴더 사이드바: 위는 바로가기 목록(최근 폴더 / 즐겨찾기 / 위치), 아래는 현재 폴더까지 펼쳐지는 폴더 트리.

- 즐겨찾기·최근 폴더는 뷰어 왼쪽 파일 패널과 같은 QSettings 키를 쓴다(ui/places.py). 여기서는 읽고 쓰기만 한다.
- 없는 경로·빠진 볼륨은 목록에서 빼고(최근·위치), 사용자가 추가한 즐겨찾기가 사라졌거나 권한이 없으면 회색으로 둔다.
- 폴더 트리는 QFileSystemModel(폴더만, 지연 로딩). 표시 이름은 NFC, 경로는 원본 그대로.
- 폴더를 끌어다 놓으면(격자의 폴더·파인더의 폴더) 즐겨찾기에 더한다.
"""
from __future__ import annotations

import json
import sys
import unicodedata
from pathlib import Path

from PySide6.QtCore import QDir, QModelIndex, QPoint, QSize, QTimer, Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView, QFileIconProvider, QFileSystemModel, QHeaderView, QListWidget, QListWidgetItem, QMenu, QSplitter, QTreeView,
    QVBoxLayout, QWidget,
)

from ..media import disp
from . import actions as AC
from . import places
from .i18n import tr
from .icons import icon

R_PATH, R_KIND, R_SEC = Qt.UserRole, Qt.UserRole + 1, Qt.UserRole + 2
SECTIONS = (("recent", "sb.recent"), ("fav", "sb.favorites"), ("loc", "sb.locations"))
ROW_H, HEAD_H = 24, 26


def _key(p) -> str:
    return unicodedata.normalize("NFC", str(p))


class _Icons(QFileIconProvider):
    """트리의 폴더 아이콘을 앱 테마 색의 직접 그린 아이콘으로 통일한다(맥·윈도우 같은 모양)."""

    def icon(self, *a):
        return icon("folder", 16)


class _DirModel(QFileSystemModel):
    """폴더만(숨김 제외), 읽기 전용, 표시 이름은 NFC"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFilter(QDir.AllDirs | QDir.NoDotAndDotDot | QDir.Drives)
        self.setReadOnly(True)
        self.setIconProvider(_Icons())

    def data(self, index, role=Qt.DisplayRole):
        v = super().data(index, role)
        if role == Qt.DisplayRole and isinstance(v, str):
            return disp(v)
        return v


class Sidebar(QWidget):
    navigateRequested = Signal(object)       # Path — 항목을 눌렀다

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("sidebar")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setAcceptDrops(True)
        self.setMinimumWidth(0)
        self.cfg = None
        self._current: Path | None = None
        self._origin: tuple[str, str] | None = None   # 마지막으로 누른 (구역, 경로): 같은 폴더가 여러 구역에 있어도 누른 곳을 강조
        self._folded: set[str] = set()
        self._want: str | None = None                 # 트리에서 보여 줄 폴더(지연 로딩이 끝나는 대로 맞춘다)

        self.list = QListWidget()
        self.list.setObjectName("sblist")
        self.list.setFrameShape(QListWidget.NoFrame)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.list.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.list.setTextElideMode(Qt.ElideMiddle)
        self.list.setIconSize(QSize(16, 16))
        self.list.setContextMenuPolicy(Qt.CustomContextMenu)
        self.list.setMouseTracking(True)
        self.list.itemClicked.connect(self._item_clicked)
        self.list.customContextMenuRequested.connect(self._list_menu)

        self.model = _DirModel(self)
        self.tree = QTreeView()
        self.tree.setObjectName("sbtree")
        self.tree.setFrameShape(QTreeView.NoFrame)
        self.tree.setModel(self.model)
        self.tree.setHeaderHidden(True)
        for c in (1, 2, 3):
            self.tree.setColumnHidden(c, True)
        self.tree.header().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.tree.header().setStretchLastSection(False)
        self.tree.setUniformRowHeights(True)
        self.tree.setIndentation(14)
        self.tree.setIconSize(self.list.iconSize())
        self.tree.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.tree.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.tree.setHorizontalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.tree.setContextMenuPolicy(Qt.CustomContextMenu)
        self.tree.clicked.connect(self._tree_clicked)
        self.tree.customContextMenuRequested.connect(self._tree_menu)
        if sys.platform.startswith("win"):
            self.model.setRootPath("")
        else:
            self.model.setRootPath("/")
            self.tree.setRootIndex(self.model.index("/"))
        self.model.directoryLoaded.connect(self._dir_loaded)

        self.split = QSplitter(Qt.Vertical)
        self.split.setChildrenCollapsible(False)
        self.split.setHandleWidth(1)
        self.split.addWidget(self.list)
        self.split.addWidget(self.tree)
        self.split.setStretchFactor(0, 1)
        self.split.setStretchFactor(1, 2)
        self.split.setSizes([260, 340])
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 6, 0, 0)
        v.setSpacing(0)
        v.addWidget(self.split)

        self._rt = QTimer(self)             # 목록 다시 그리기는 한 번에 모아서(누르는 도중에 항목을 지우지 않도록 한 박자 미룬다)
        self._rt.setSingleShot(True)
        self._rt.setInterval(0)
        self._rt.timeout.connect(self.refresh)
        self._pend = QTimer(self)           # 트리가 현재 폴더를 찾는 동안만 지연 로딩 신호에 맞춰 다시 맞춘다
        self._pend.setSingleShot(True)
        self._pend.setInterval(2500)
        places.hub.changed.connect(self._rt.start)
        self.retranslate()

    def minimumSizeHint(self):
        return QSize(1, 1)        # 안쪽 목록·트리의 최소 폭이 창의 최소 폭을 키우지 않게(접기 가능)

    # ---------- 설정 ----------
    def load(self, cfg):
        self.cfg = cfg
        v = cfg.value("sb_fold", [])
        self._folded = set([v] if isinstance(v, str) else [str(x) for x in (v or [])])
        sizes = cfg.value("sb_split", None)
        try:
            a = [int(x) for x in (sizes or [])]
            if len(a) == 2 and min(a) > 40:
                self.split.setSizes(a)
        except (TypeError, ValueError):
            pass
        self.refresh()

    def save(self, cfg):
        cfg.setValue("sb_fold", sorted(self._folded))
        cfg.setValue("sb_split", self.split.sizes())

    def retranslate(self):
        T = AC.tip
        self.list.setToolTip(T("sidebar_list"))
        self.tree.setToolTip(T("sidebar_tree"))
        self.refresh()

    # ---------- 바로가기 목록 ----------
    def _rows(self):
        """구역별 (종류, 표시 이름, 경로, 아이콘, 사용 가능) 목록"""
        cfg = self.cfg
        recent = [(("recent", disp(Path(x).name or x), Path(x), "folder", places.readable(x)))
                  for x in places.recent_dirs(cfg)[:places.RECENT_MAX] if places.is_dir(x)]
        std = places.standard_places()
        fav = [("fav_default", n, p, "folder", places.readable(p)) for _k, n, p in std]
        have = {_key(p) for _k, _n, p in std}
        for x in places.favorites(cfg):
            if _key(x) not in have:
                fav.append(("fav_user", disp(Path(x).name or x), Path(x), "folder", places.readable(x)))
        loc = [("loc", n, p, "cloud" if k == "cloud" else "drive", places.readable(p)) for k, n, p in places.locations()]
        return {"recent": recent, "fav": fav, "loc": loc}

    def refresh(self):
        rows = self._rows()
        sb = self.list.verticalScrollBar().value()
        self.list.blockSignals(True)
        self.list.clear()
        for sec, tkey in SECTIONS:
            folded = sec in self._folded
            h = QListWidgetItem(("▸ " if folded else "▾ ") + tr(tkey))
            h.setData(R_KIND, "header")
            h.setData(R_SEC, sec)
            h.setFlags(Qt.ItemIsEnabled)
            f = h.font()
            f.setBold(True)
            f.setPointSizeF(max(8.0, f.pointSizeF() - 1))
            h.setFont(f)
            h.setSizeHint(QSize(10, HEAD_H))
            h.setToolTip(AC.tip("sidebar_list"))
            self.list.addItem(h)
            if folded:
                continue
            items = rows[sec]
            if not items and sec == "recent":
                n = QListWidgetItem(tr("sb.none"))
                n.setFlags(Qt.NoItemFlags)
                n.setData(R_KIND, "none")
                n.setSizeHint(QSize(10, ROW_H))
                self.list.addItem(n)
            for kind, name, path, ic, ok in items:
                it = QListWidgetItem(icon(ic, 16), name)
                it.setData(R_PATH, str(path))
                it.setData(R_KIND, kind)
                it.setData(R_SEC, sec)
                it.setToolTip(disp(path))
                it.setSizeHint(QSize(10, ROW_H))
                it.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable if ok else Qt.NoItemFlags)
                self.list.addItem(it)
        self.list.blockSignals(False)
        self.list.verticalScrollBar().setValue(sb)
        self._select_list()

    def _select_list(self):
        cur = _key(self._current) if self._current is not None else None
        best, rank = None, 99
        order = {"fav": 0, "loc": 1, "recent": 2}
        for i in range(self.list.count()):
            it = self.list.item(i)
            if it.data(R_KIND) in ("header", "none") or cur is None or _key(it.data(R_PATH)) != cur:
                continue
            sec = it.data(R_SEC)
            r = -1 if self._origin == (sec, cur) else order[sec]
            if r < rank:
                best, rank = it, r
        self.list.blockSignals(True)
        self.list.clearSelection()
        if best is not None:
            self.list.setCurrentItem(best)
            best.setSelected(True)
        self.list.blockSignals(False)

    def _item_clicked(self, it: QListWidgetItem):
        kind = it.data(R_KIND)
        if kind == "header":
            sec = it.data(R_SEC)
            self._folded.symmetric_difference_update({sec})
            QTimer.singleShot(0, self.refresh)
            return
        if kind == "none":
            return
        p = Path(it.data(R_PATH))
        if not places.is_dir(p):
            self._rt.start()
            return
        self._origin = (it.data(R_SEC), _key(p))
        self.navigateRequested.emit(p)

    # ---------- 폴더 트리 ----------
    def _tree_clicked(self, ix: QModelIndex):
        p = Path(self.model.filePath(ix))
        if places.is_dir(p):
            self._origin = None
            self._want = str(p)
            self.navigateRequested.emit(p)

    def _dir_loaded(self, _path):
        if self._pend.isActive():
            self._sync_tree()

    def _sync_tree(self):
        """현재 폴더까지 펼치고 선택한다(폴더만, 지연 로딩이라 목록이 도착할 때마다 한 번 더 맞춘다)"""
        if not self._want:
            return
        ix = self.model.index(self._want)
        if not ix.isValid():
            return
        chain = []
        q = ix
        while q.isValid() and q != self.tree.rootIndex():
            chain.append(q)
            q = q.parent()
        for q in reversed(chain):
            self.tree.expand(q)
        sm = self.tree.selectionModel()
        sm.blockSignals(True)
        self.tree.setCurrentIndex(ix)
        sm.blockSignals(False)
        self.tree.scrollTo(ix, QAbstractItemView.PositionAtCenter)

    # ---------- 현재 폴더 따라가기 ----------
    def set_current(self, path):
        self._current = Path(path) if path else None
        if self._origin is not None and self._current is not None and self._origin[1] != _key(self._current):
            self._origin = None
        self._select_list()
        self._want = str(self._current) if self._current else None
        if not self._want:
            self.tree.clearSelection()
        elif self.isVisible():          # 보일 때만, 그것도 한 박자 미뤄 폴더 이동(나열 시작)을 막지 않는다
            self._pend.start()
            QTimer.singleShot(0, self._sync_tree)

    def showEvent(self, e):
        super().showEvent(e)
        if self._want:
            self._pend.start()
            QTimer.singleShot(0, self._sync_tree)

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
        return m

    def _list_menu(self, pos: QPoint):
        it = self.list.itemAt(pos)
        if it is None or it.data(R_KIND) in ("header", "none"):
            return
        kind, path = it.data(R_KIND), it.data(R_PATH)
        if kind == "fav_default":
            return
        extra = ()
        if kind == "recent":
            extra = ((tr("sb.forget"), lambda: self._forget(path)),)
        m = self._fav_menu(path, extra)
        self._menu = m
        m.exec(self.list.viewport().mapToGlobal(pos))

    def _tree_menu(self, pos: QPoint):
        ix = self.tree.indexAt(pos)
        if not ix.isValid():
            return
        m = self._fav_menu(self.model.filePath(ix))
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
            out += [u.toLocalFile() for u in md.urls() if u.isLocalFile()]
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
