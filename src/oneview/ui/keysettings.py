"""「단축키 설정…」 창: 프리셋 선택, 동작 표, 행을 눌러 새 키 입력(동작당 2개), 충돌 처리, 기본값 복원."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QKeySequence
from PySide6.QtWidgets import (
    QAbstractItemView, QDialog, QHBoxLayout, QHeaderView, QKeySequenceEdit, QLabel, QLineEdit, QMessageBox,
    QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout,
)

from . import actions as AC
from .combo import Combo
from . import theme
from .actions import KM, MAX_KEYS
from .i18n import tr


class KeySettingsDialog(QDialog):
    def __init__(self, parent=None, save=None):
        super().__init__(parent)
        self._save = save or (lambda: None)
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.setWindowTitle(tr("ks.title"))
        self.resize(760, 680)
        self.rows = [a for a in AC.BY_ID.values() if a.cb is not None and not a.fixed]
        self.rows.sort(key=lambda a: (AC.GROUPS.index(a.group) if a.group in AC.GROUPS else 9))

        self.combo = Combo()
        for p in AC.PRESETS:
            self.combo.addItem(AC.preset_label(p), p)
        self.combo.setCurrentIndex(AC.PRESETS.index(KM.preset))
        self.combo.setToolTip(AC.plain_tip(tr("ks.preset"), tr("ks.preset.d")))
        lbl = QLabel(tr("ks.preset"))
        top = QHBoxLayout()
        top.addWidget(lbl)
        top.addWidget(self.combo)
        top.addStretch(1)

        self.table = QTableWidget(len(self.rows), 4)
        t = self.table
        t.setHorizontalHeaderLabels(["", tr("ks.col.action"), tr("ks.col.keys"), tr("ks.col.ctx")])
        t.verticalHeader().hide()
        t.setEditTriggers(QAbstractItemView.NoEditTriggers)
        t.setSelectionBehavior(QAbstractItemView.SelectRows)
        t.setSelectionMode(QAbstractItemView.SingleSelection)
        t.setShowGrid(False)
        h = t.horizontalHeader()
        h.setSectionResizeMode(0, QHeaderView.Fixed)
        h.setSectionResizeMode(1, QHeaderView.Stretch)
        h.setSectionResizeMode(2, QHeaderView.ResizeToContents)
        h.setSectionResizeMode(3, QHeaderView.ResizeToContents)
        t.setColumnWidth(0, 70)

        self.hint = QLabel(tr("ks.hint"))
        self.hint.setWordWrap(True)
        self.hint.setObjectName("panelhead")
        self.edits = []
        er = QHBoxLayout()
        for i in range(MAX_KEYS):
            e = QKeySequenceEdit()
            e.setMaximumSequenceLength(1)
            e.setEnabled(False)
            le = e.findChild(QLineEdit)
            if le:
                le.setPlaceholderText(tr("ks.placeholder"))
            e.setToolTip(AC.plain_tip(tr("ks.key_n", n=i + 1), tr("ks.key.d")))
            e.editingFinished.connect(lambda i=i: self._edited(i))
            self.edits.append(e)
            er.addWidget(QLabel(tr("ks.key_n", n=i + 1)))
            er.addWidget(e, 1)
        self.b_row = QPushButton(tr("ks.reset_row"))
        self.b_row.setToolTip(AC.plain_tip(tr("ks.reset_row"), tr("ks.reset_row.d")))
        self.b_all = QPushButton(tr("ks.reset_all"))
        self.b_all.setToolTip(AC.plain_tip(tr("ks.reset_all"), tr("ks.reset_all.d")))
        self.b_close = QPushButton(tr("btn.close"))
        self.b_close.setToolTip(AC.plain_tip(tr("btn.close"), tr("btn.close.d")))
        self.b_close.setDefault(True)
        br = QHBoxLayout()
        br.addWidget(self.b_row)
        br.addWidget(self.b_all)
        br.addStretch(1)
        br.addWidget(self.b_close)

        v = QVBoxLayout(self)
        v.addLayout(top)
        v.addWidget(t, 1)
        v.addWidget(self.hint)
        v.addLayout(er)
        v.addLayout(br)

        self.combo.activated.connect(self._preset)
        t.itemSelectionChanged.connect(self._select)
        self.b_row.clicked.connect(self._reset_row)
        self.b_all.clicked.connect(self._reset_all)
        self.b_close.clicked.connect(self.accept)
        KM.changed.connect(self._fill)
        self.finished.connect(lambda _r: KM.changed.disconnect(self._fill))
        self._fill()

    # ---- 표 ----
    def current_id(self) -> str | None:
        r = self.table.currentRow()
        return self.rows[r].id if 0 <= r < len(self.rows) else None

    def _fill(self):
        keep = self.current_id()
        t = self.table
        t.blockSignals(True)
        last = None
        for r, a in enumerate(self.rows):
            g = tr(f"menu.{a.group}") if a.group in AC.GROUPS else ""
            cells = (g if g != last else "", a.list_name, KM.key_text(a.id), tr(f"ctx.{a.ctx}") if a.ctx != AC.ANY else "")
            last = g
            for c, txt in enumerate(cells):
                it = t.item(r, c)
                new = it is None
                if new:
                    it = QTableWidgetItem()
                it.setText(txt)
                it.setToolTip(AC.plain_tip(a.list_name, a.desc, KM.key_text(a.id)))
                it.setForeground(QColor(theme.FG_DIM if c in (0, 3) else (theme.ACCENT if c == 2 else theme.FG)))
                if not KM.is_default(a.id) and c == 2:
                    f = it.font()
                    f.setBold(True)
                    it.setFont(f)
                elif c == 2:
                    f = it.font()
                    f.setBold(False)
                    it.setFont(f)
                if new:
                    t.setItem(r, c, it)
            t.setRowHeight(r, 24)
        t.blockSignals(False)
        if keep:
            t.selectRow(next(i for i, a in enumerate(self.rows) if a.id == keep))
        self._select()

    def _select(self):
        aid = self.current_id()
        for i, e in enumerate(self.edits):
            e.blockSignals(True)
            e.setEnabled(aid is not None)
            ks = KM.keys(aid) if aid else []
            e.setKeySequence(QKeySequence(ks[i], QKeySequence.PortableText) if i < len(ks) else QKeySequence())
            e.blockSignals(False)
        self.b_row.setEnabled(aid is not None and not KM.is_default(aid))

    # ---- 편집 ----
    def _confirm_replace(self, key: str, other: str) -> bool:
        box = QMessageBox(self)
        box.setWindowTitle(tr("ks.conflict.title"))
        box.setText(tr("ks.conflict.text", key=AC.pretty(key), other=other))
        yes = box.addButton(tr("ks.conflict.yes"), QMessageBox.AcceptRole)
        box.addButton(tr("ks.conflict.no"), QMessageBox.RejectRole)
        box.exec()
        return box.clickedButton() is yes

    def assign(self, aid: str, index: int, key: str) -> bool:
        """aid 의 index 번째 키를 key 로 바꾼다(빈 문자열이면 비움). 충돌하면 물어본다. 바뀌면 True."""
        key = AC.canon(key)
        cur = KM.keys(aid)
        if key:
            others = KM.conflicts(aid, key)
            if others and not self._confirm_replace(key, ", ".join(AC.BY_ID[o].list_name for o in others)):
                return False
            for o in others:
                KM.set_keys(o, [k for k in KM.keys(o) if k != key])
        new = (cur + [""] * MAX_KEYS)[:MAX_KEYS]
        new[index] = key
        KM.set_keys(aid, [k for i, k in enumerate(new) if k and k not in new[:i]])
        self._save()
        return True

    def _edited(self, i: int):
        aid = self.current_id()
        if not aid:
            return
        seq = self.edits[i].keySequence()
        key = seq.toString(QKeySequence.PortableText) if seq.count() else ""
        if not self.assign(aid, i, key):
            self._select()

    def _preset(self, _i=None):
        KM.set_preset(self.combo.currentData())
        self._save()
        self._fill()

    def _reset_row(self):
        aid = self.current_id()
        if aid:
            KM.reset(aid)
            self._save()

    def _reset_all(self):
        KM.reset_all()
        self._save()
