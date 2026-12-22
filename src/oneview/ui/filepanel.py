"""왼쪽 파일 목록 패널: 현재 폴더의 파일·시퀀스(한 줄), 더블클릭 열기, 슬롯으로 끌어 넣기."""
from __future__ import annotations

import html
import json
from pathlib import Path

from PySide6.QtCore import QMimeData, QPoint, QSize, Qt, QUrl, Signal
from PySide6.QtGui import QColor, QPainter, QPixmap, QIcon
from PySide6.QtWidgets import QAbstractItemView, QLabel, QListWidget, QListWidgetItem, QVBoxLayout, QWidget

from . import actions as AC
from . import theme
from ..media import disp
from .entries import Entry, list_entries
from .i18n import tr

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
        self.list = _List()
        self.list.panel = self
        self.list.setIconSize(QSize(16, 16))
        self.list.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.list.setDragEnabled(True)
        self.list.setDragDropMode(QAbstractItemView.DragOnly)
        self.list.setTextElideMode(Qt.ElideMiddle)
        self.list.setFocusPolicy(Qt.NoFocus)
        self.list.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)
        v.addWidget(self.head)
        v.addWidget(self.list, 1)
        self.setMinimumWidth(160)
        self.list.itemDoubleClicked.connect(lambda it: self.openRequested.emit(self.entries[it.data(Qt.UserRole)]))
        self.retranslate()

    def retranslate(self):
        """머리글·풍선을 현재 언어로 다시 쓴다"""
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
        for i, e in enumerate(self.entries):
            it = QListWidgetItem(_badge_icon(e.kind), e.label)
            it.setData(Qt.UserRole, i)
            self.list.addItem(it)
        self.retranslate()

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
