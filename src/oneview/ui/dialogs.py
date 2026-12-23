"""단축키 목록 창: 동작 표와 현재 키 설정에서 만든다."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView, QDialog, QHeaderView, QLabel, QTableWidget, QTableWidgetItem, QVBoxLayout,
)

from . import actions as AC
from . import theme
from .actions import KM
from .i18n import tr


def shortcut_rows() -> list[tuple[str, str, str, str]]:
    """(묶음 이름, 키, 동작 이름, 설명) — 키가 있거나 마우스 안내인 동작만, 표 순서대로"""
    rows = []
    for g in AC.GROUPS:
        for a in AC.BY_ID.values():
            if a.group != g:
                continue
            if a.fixed:
                key = AC.fixed_text(a.id)
            else:
                key = KM.key_text(a.id)
            if key:
                rows.append((tr(f"menu.{g}"), key, a.list_name, a.desc))
    return rows


class ShortcutsDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.setWindowTitle(tr("help.title"))
        self.resize(620, 780)
        rows = shortcut_rows()
        t = QTableWidget(len(rows), 3)
        self.table = t
        t.setHorizontalHeaderLabels(["", tr("help.col.key"), tr("help.col.action")])
        t.verticalHeader().hide()
        t.setEditTriggers(QAbstractItemView.NoEditTriggers)
        t.setSelectionMode(QAbstractItemView.NoSelection)
        t.setFocusPolicy(Qt.NoFocus)
        t.setShowGrid(False)
        h = t.horizontalHeader()
        h.setSectionResizeMode(0, QHeaderView.Fixed)
        h.setSectionResizeMode(1, QHeaderView.ResizeToContents)
        h.setSectionResizeMode(2, QHeaderView.Stretch)
        t.setColumnWidth(0, 70)
        last = None
        for r, (g, k, n, d) in enumerate(rows):
            for c, txt in enumerate((g if g != last else "", k, n)):
                it = QTableWidgetItem(txt)
                it.setToolTip(AC.plain_tip(n, d, k))
                if c == 0:
                    it.setForeground(QColor(theme.FG_DIM))
                if c == 1:
                    it.setForeground(QColor(theme.ACCENT))
                t.setItem(r, c, it)
            last = g
            t.setRowHeight(r, 24)
        head = QLabel(tr("help.preset", name=AC.preset_label(KM.preset)))
        head.setObjectName("panelhead")
        v = QVBoxLayout(self)
        v.addWidget(head)
        v.addWidget(t)
