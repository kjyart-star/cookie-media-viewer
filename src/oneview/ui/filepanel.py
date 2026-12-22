"""왼쪽 파일 목록 패널: 현재 폴더의 파일·시퀀스(한 줄), 더블클릭 열기, 슬롯으로 끌어 넣기."""
from __future__ import annotations

import html
import json
from pathlib import Path

from PySide6.QtCore import QMimeData, QPoint, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QPainter, QPixmap, QIcon
from PySide6.QtWidgets import (
    QAbstractItemView, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QToolButton, QVBoxLayout, QWidget,
)

from . import actions as AC
from . import theme, thumbs
from ..media import disp
from .entries import Entry, list_entries
from .i18n import tr
from .icons import icon

MIME = "application/x-oneview-entries"


def badge(kind: str) -> str:
    return tr(f"badge.{kind}")


def _badge_icon(kind: str) -> QIcon:
    pm = QPixmap(16, 16)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    c = QColor(theme.ACCENT if kind == "seq" else theme.FG_DIM)
    p.setPen(c)
    p.setBrush(Qt.NoBrush)
    if kind == "video":
        p.drawRoundedRect(2, 3, 12, 10, 1, 1)
        p.setBrush(c)
        p.drawPolygon([QPoint(7, 6), QPoint(11, 8), QPoint(7, 10)])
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


def _placeholder(kind: str) -> QIcon:
    pm = QPixmap(56, 42)
    pm.fill(QColor("#1b1b1f"))
    p = QPainter(pm)
    ic = _badge_icon(kind).pixmap(16, 16)
    p.drawPixmap(20, 13, ic)
    p.end()
    return QIcon(pm)


class _List(QListWidget):
    def mimeData(self, items):
        md = QMimeData()
        es = [it.data(Qt.UserRole) for it in items]
        md.setData(MIME, json.dumps(es).encode())
        md.setUrls([QUrl.fromLocalFile(str(self.panel.entries[i].path)) for i in es])
        return md

    def mimeTypes(self):
        return [MIME, "text/uri-list"]


class FilePanel(QWidget):
    openRequested = Signal(object)  # Entry

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("panel")
        self.folder: Path | None = None
        self.entries: list[Entry] = []
        self.head = QLabel()
        self.head.setObjectName("panelhead")
        self.head.setFixedHeight(28)
        self.b_thumbs = QToolButton()
        self.b_thumbs.setObjectName("textbtn")
        self.b_thumbs.setCheckable(True)
        self.b_thumbs.setFocusPolicy(Qt.NoFocus)
        self.b_thumbs.setFixedSize(26, 22)
        self.b_thumbs.setIcon(icon("browser"))
        self.thumbs_on = False
        self.mgr = thumbs.shared()
        self._reqs: dict[int, thumbs.Req] = {}
        self._pm: dict[tuple, QIcon] = {}
        head_row = QHBoxLayout()
        head_row.setContentsMargins(0, 0, 4, 0)
        head_row.setSpacing(0)
        head_row.addWidget(self.head, 1)
        head_row.addWidget(self.b_thumbs)
        self.list = _List()
        self.list.panel = self
        self.list.setIconSize(QSize(16, 16))
        self.list.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.list.setDragEnabled(True)
        self.list.setDragDropMode(QAbstractItemView.DragOnly)
        self.list.setTextElideMode(Qt.ElideMiddle)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.list.setFocusPolicy(Qt.NoFocus)
        self.list.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)
        v.addLayout(head_row)
        v.addWidget(self.list, 1)
        self.setMinimumWidth(160)
        self.list.itemDoubleClicked.connect(lambda it: self.openRequested.emit(self.entries[it.data(Qt.UserRole)]))
        self.b_thumbs.toggled.connect(self.set_thumbs)
        self.list.verticalScrollBar().valueChanged.connect(lambda _v: self._want_soon())
        self._wt = QTimer(self)
        self._wt.setSingleShot(True)
        self._wt.setInterval(60)
        self._wt.timeout.connect(self._want_visible)
        self.mgr.ready.connect(self._on_thumb)
        self.retranslate()

    # ---- 작은 썸네일 ----
    def set_thumbs(self, on: bool):
        on = bool(on)
        self.thumbs_on = on
        if self.b_thumbs.isChecked() != on:
            self.b_thumbs.blockSignals(True)
            self.b_thumbs.setChecked(on)
            self.b_thumbs.blockSignals(False)
        self.list.setIconSize(QSize(56, 42) if on else QSize(16, 16))
        for i in range(self.list.count()):
            self._set_icon(i)
        if on:
            self._want_soon()
        else:
            self.mgr.want(self, [], priority=1)
        self.list.doItemsLayout()

    def _req(self, i: int):
        if i not in self._reqs:
            e = self.entries[i]
            self._reqs[i] = thumbs.req_for(e.path, e.kind)
        return self._reqs[i]

    def _set_icon(self, i: int):
        it = self.list.item(i)
        e = self.entries[i]
        if not self.thumbs_on:
            it.setIcon(_badge_icon(e.kind))
            return
        pm = self.mgr.pixmap(self._req(i).key) if e.kind not in ("audio",) else None
        if pm is not None:
            box = QPixmap(56, 42)   # 항목 높이가 들쭉날쭉하지 않게 늘 같은 크기의 칸에 가운데 맞춤
            box.fill(QColor("#1b1b1f"))
            sc = pm.scaled(56, 42, Qt.KeepAspectRatio, Qt.SmoothTransformation)
            qp = QPainter(box)
            qp.drawPixmap((56 - sc.width()) // 2, (42 - sc.height()) // 2, sc)
            qp.end()
            it.setIcon(QIcon(box))
        else:
            it.setIcon(_placeholder(e.kind))

    def _want_soon(self):
        if self.thumbs_on:
            self._wt.start()

    def _want_visible(self):
        if not self.thumbs_on or not self.entries:
            return
        vp = self.list.viewport()
        first = self.list.indexAt(QPoint(4, 2)).row()
        first = max(0, first)
        rows = []
        y = 2
        while y < vp.height() + 60:
            ix = self.list.indexAt(QPoint(4, y))
            if ix.isValid():
                rows.append(ix.row())
            y += 40
        last = max(rows) if rows else first
        idx = list(range(first, min(len(self.entries), last + 4)))
        self.mgr.want(self, [self._req(i) for i in idx], priority=1)
        for i in idx:
            self._set_icon(i)

    def _on_thumb(self, key, img, dur):
        if not self.thumbs_on:
            return
        for i, r in self._reqs.items():
            if r.key == key and i < self.list.count():
                self._set_icon(i)

    def retranslate(self):
        """머리글·풍선을 현재 언어로 다시 쓴다"""
        self.b_thumbs.setToolTip(AC.tip("panel_thumbs"))
        if self.folder is None:
            self.head.setText(AC.BY_ID["panel_head"].name)
            self.head.setToolTip(AC.tip("panel_head"))
        else:
            self.head.setText(tr("panel.count", name=disp(self.folder.name or str(self.folder)), n=len(self.entries)))
            self.head.setToolTip(AC.tip("panel_head") + f"<div>{html.escape(disp(self.folder))}</div>")
        for i in range(self.list.count()):
            it = self.list.item(i)
            e = self.entries[it.data(Qt.UserRole)]
            it.setToolTip(f"{badge(e.kind)}  ·  {disp(e.path)}")

    def set_folder(self, folder, entries=None):
        folder = Path(folder)
        if self.folder == folder and entries is None:
            return
        self.folder = folder
        self.entries = entries if entries is not None else list_entries(folder)
        self.list.clear()
        self._reqs = {}
        for i, e in enumerate(self.entries):
            it = QListWidgetItem(_badge_icon(e.kind), e.label)
            it.setData(Qt.UserRole, i)
            self.list.addItem(it)
        self.retranslate()
        if self.thumbs_on:
            for i in range(self.list.count()):
                self._set_icon(i)
            self._want_soon()

    def clear_list(self):
        self.folder = None
        self.entries = []
        self._reqs = {}
        self.list.clear()
        self.mgr.want(self, [], priority=1)
        self.retranslate()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._want_soon()

    def index_of(self, source) -> int:
        return next((i for i, e in enumerate(self.entries) if e.matches(source)), -1)

    def mark_current(self, sources):
        """현재 슬롯들에 열려 있는 항목을 강조"""
        cur = {self.index_of(s) for s in sources}
        for i in range(self.list.count()):
            it = self.list.item(i)
            f = it.font()
            f.setBold(i in cur)
            it.setFont(f)
            it.setForeground(QColor(theme.ACCENT if i in cur else theme.FG))
