"""「일괄 이름 바꾸기」 창과 창 연결(대상 고르기·실행·되돌리기). 규칙·검사·실행 자체는 renaming.py."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QAbstractTableModel, QItemSelectionModel, QModelIndex, Qt, QTimer, Signal
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QDialog, QFormLayout, QHBoxLayout, QHeaderView, QLabel, QLineEdit,
    QMessageBox, QPushButton, QSpinBox, QTableView, QTabWidget, QVBoxLayout, QWidget,
)

from .. import renaming as R
from ..canvas import MAX_SLOTS
from ..media import Sequence, detect_sequence, disp, group_sequences
from . import actions as AC
from . import fileops, theme
from .entries import FolderPrefs, _as_list, seq_id
from .i18n import tr
from .seqfps import SeqFpsMemory

RED = "#e5615a"
MODES = (R.NUMBER, R.RENUMBER, R.REPLACE)
MAX_LINES = 20   # 실패 알림에 적는 파일 수


# ================= 미리보기 표 =================
class PreviewModel(QAbstractTableModel):
    """보이는 줄만 그리는 모델(수천 장 시퀀스도 바로 갱신)"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.rows: list[R.Row] = []

    def set_rows(self, rows):
        self.beginResetModel()
        self.rows = rows
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else 3

    def headerData(self, sec, orient, role=Qt.DisplayRole):
        if orient == Qt.Horizontal and role == Qt.DisplayRole:
            return tr(("bn.col.old", "bn.col.new", "bn.col.problem")[sec])
        return None

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        r, c = self.rows[index.row()], index.column()
        if role in (Qt.DisplayRole, Qt.ToolTipRole):
            return (disp(r.src.name), disp(r.new), tr(f"bn.err.{r.error}") if r.error else "")[c]
        if role == Qt.ForegroundRole:
            if r.error:
                return QBrush(QColor(RED))
            if c == 1:
                return QBrush(QColor(theme.ACCENT if r.changed else theme.FG_DIM))
        if role == Qt.BackgroundRole and r.error:
            return QBrush(QColor(229, 97, 90, 45))
        return None


# ================= 창 =================
_QSS = f"""
QLabel#bnscope {{ color: {theme.ACCENT}; font-weight: 600; }}
QTabWidget::pane {{ border: 1px solid {theme.LINE}; border-radius: 4px; top: -1px; }}
QTabBar::tab {{ background: {theme.BG1}; color: {theme.FG_DIM}; border: 1px solid {theme.LINE}; padding: 5px 12px; }}
QTabBar::tab:selected {{ background: {theme.BG3}; color: {theme.ACCENT}; }}
QPushButton:disabled {{ color: {theme.FG_OFF}; border: 1px solid {theme.LINE}; background: {theme.BG1}; }}
"""


def _tip(w: QWidget, key: str):
    w.setToolTip(AC.plain_tip(tr(key), tr(f"{key}.d")))
    return w


class RenameDialog(QDialog):
    """run(pairs) 는 「바꾸기」를 눌렀고 문제가 하나도 없을 때"""
    run = Signal(list)

    def __init__(self, parent, files: list[Path], scope: str):
        super().__init__(parent)
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.setWindowTitle(tr("bn.title"))
        self.resize(980, 560)
        self.files = files
        self.names = R.listing(files)      # 미리보기용(실행 직전에 다시 읽는다)

        banner = QLabel(scope)
        banner.setObjectName("bnscope")
        banner.setWordWrap(True)
        self.setStyleSheet(_QSS)

        # 첫 파일의 번호 모양에서 처음 값을 가져온다(그대로면 「바뀌는 것 없음」)
        m = R._SEQ_RE.match(files[0].stem)
        base, sep, num = (m["prefix"], m["sep"], m["num"]) if m else (files[0].stem, "_", "")
        start = int(num) if num else 1
        digits = len(num) if num else max(3, len(str(len(files))))

        self.tabs = QTabWidget()
        self.base = _tip(QLineEdit(R.nfc(base)), "bn.base")
        self.sep = _tip(QComboBox(), "bn.sep")
        for text, v in (("_", "_"), (".", "."), ("-", "-"), (tr("bn.sep.space"), " "), (tr("bn.sep.none"), "")):
            self.sep.addItem(text, v)
        self.sep.setCurrentIndex(max(0, self.sep.findData(sep)))
        self.num = self._numbers(start, digits)
        self.renum = self._numbers(start, digits)
        self.find = _tip(QLineEdit(), "bn.find")
        self.repl = _tip(QLineEdit(), "bn.repl")
        self.case = _tip(QCheckBox(tr("bn.case")), "bn.case")
        self.prefix = _tip(QLineEdit(), "bn.prefix")
        self.suffix = _tip(QLineEdit(), "bn.suffix")

        def page(rows, title):
            w = QWidget()
            f = QFormLayout(w)
            f.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
            for label, field in rows:
                f.addRow(label, field)
            self.tabs.addTab(w, tr(title))

        page([(tr("bn.base"), self.base), (tr("bn.sep"), self.sep), *self._num_rows(self.num)], "bn.tab.number")
        hint = QLabel(tr("bn.renumber.hint"))
        hint.setWordWrap(True)
        hint.setObjectName("panelhead")
        page([*self._num_rows(self.renum), ("", hint)], "bn.tab.renumber")
        page([(tr("bn.find"), self.find), (tr("bn.repl"), self.repl), ("", self.case),
              (tr("bn.prefix"), self.prefix), (tr("bn.suffix"), self.suffix)], "bn.tab.replace")

        self.ext = _tip(QComboBox(), "bn.ext")
        for v in ("keep", "lower", "upper"):
            self.ext.addItem(tr(f"bn.ext.{v}"), v)
        extf = QFormLayout()
        extf.setFormAlignment(Qt.AlignLeft)
        extf.addRow(tr("bn.ext"), self.ext)
        left = QVBoxLayout()
        left.addWidget(self.tabs, 1)
        left.addLayout(extf)
        lw = QWidget()
        lw.setLayout(left)
        lw.setFixedWidth(340)

        self.model = PreviewModel(self)
        t = self.table = QTableView()
        t.setModel(self.model)
        t.setEditTriggers(QAbstractItemView.NoEditTriggers)
        t.setSelectionMode(QAbstractItemView.NoSelection)
        t.setFocusPolicy(Qt.NoFocus)
        t.setWordWrap(False)
        t.setTextElideMode(Qt.ElideMiddle)
        t.verticalHeader().setDefaultSectionSize(22)
        t.verticalHeader().hide()
        h = t.horizontalHeader()
        h.setSectionResizeMode(0, QHeaderView.Stretch)
        h.setSectionResizeMode(1, QHeaderView.Stretch)
        h.setSectionResizeMode(2, QHeaderView.Fixed)
        t.setColumnWidth(2, 200)

        mid = QHBoxLayout()
        mid.addWidget(lw)
        mid.addWidget(t, 1)

        self.status = QLabel()
        self.status.setWordWrap(True)
        self.b_run = _tip(QPushButton(), "bn.run")
        self.b_cancel = QPushButton(tr("btn.cancel"))
        self.b_cancel.setToolTip(AC.plain_tip(tr("btn.cancel"), tr("btn.close.d")))
        self.b_run.setDefault(True)
        bottom = QHBoxLayout()
        bottom.addWidget(self.status, 1)
        bottom.addWidget(self.b_cancel)
        bottom.addWidget(self.b_run)

        v = QVBoxLayout(self)
        v.addWidget(banner)
        v.addLayout(mid, 1)
        v.addLayout(bottom)

        for w in (self.base, self.find, self.repl, self.prefix, self.suffix):
            w.textChanged.connect(self.refresh)
        for w in (self.sep, self.ext):
            w.currentIndexChanged.connect(self.refresh)
        for w in (*self.num, *self.renum):
            w.valueChanged.connect(self.refresh)
        self.case.toggled.connect(self.refresh)
        self.tabs.currentChanged.connect(self.refresh)
        self.b_run.clicked.connect(self._run)
        self.b_cancel.clicked.connect(self.reject)
        self.refresh()

    def _numbers(self, start, digits):
        out = []
        for key, lo, hi, val in (("bn.start", 0, 999_999_999, start), ("bn.digits", 1, 12, digits), ("bn.step", 1, 100_000, 1)):
            s = _tip(QSpinBox(), key)
            s.setRange(lo, hi)
            s.setValue(val)
            out.append(s)
        return out

    @staticmethod
    def _num_rows(spins):
        return [(tr(k), s) for k, s in zip(("bn.start", "bn.digits", "bn.step"), spins)]

    def rule(self) -> R.Rule:
        mode = MODES[self.tabs.currentIndex()]
        start, digits, step = (s.value() for s in (self.renum if mode == R.RENUMBER else self.num))
        return R.Rule(mode, self.base.text(), self.sep.currentData(), start, digits, step, self.find.text(), self.repl.text(),
                      self.case.isChecked(), self.prefix.text(), self.suffix.text(), self.ext.currentData())

    def refresh(self, *_):
        rows = R.plan(self.files, self.rule(), self.names)
        self.model.set_rows(rows)
        bad = [n for n, r in enumerate(rows) if r.error]
        changed = sum(r.changed for r in rows)
        self.table.setColumnHidden(2, not bad)
        if bad:
            self.status.setText(tr("bn.problems", n=len(bad), reason=tr(f"bn.err.{rows[bad[0]].error}")))
            self.table.scrollTo(self.model.index(bad[0], 0))
        elif not changed:
            self.status.setText(tr("bn.nochange"))
        else:
            self.status.setText(tr("bn.summary", n=changed, total=len(rows)))
        self.status.setStyleSheet(f"color: {RED};" if bad else "")
        self.b_run.setText(tr("bn.run_n", n=changed))
        self.b_run.setEnabled(not bad and changed > 0)

    def _run(self):
        self.names = R.listing(self.files)     # 창을 열어 둔 사이 바뀐 것까지 다시 검사
        self.refresh()
        if not self.b_run.isEnabled():
            return
        pairs = [(r.src, r.dst) for r in self.model.rows if r.changed]
        self.accept()
        self.run.emit(pairs)


# ================= 창 연결 =================
def targets(win) -> tuple[list[Path], str, int]:
    """(대상 파일들, 범위 설명, 제외한 수). 뷰어에서는 열려 있는 것, 그 밖에는 썸네일 선택(없으면 보이는 파일 전부)."""
    paths: list[Path] = []
    p = win.canvas.player(win.canvas.active_slot) if win.mode == "viewer" else None
    src = p.source if p is not None else None
    if isinstance(src, Sequence):
        paths = [src.path_for(n) for n in src.numbers]
        key, folder = "bn.scope.open", src.folder
    elif src is not None:
        paths = [Path(src)]
        key, folder = "bn.scope.open", Path(src).parent
    else:
        b = win.browser
        folder = b.folder
        sel = b.selected_items()
        key = "bn.scope.sel" if sel else "bn.scope.all"
        for it in sel or b.model.items:
            if it.kind == "folder":
                continue
            paths += [it.seq.path_for(n) for n in it.seq.numbers] if it.seq is not None else [it.path]
    ok = [x for x in dict.fromkeys(paths) if R.is_target(x)]
    text = tr(key, n=len(ok), folder=disp(folder)) if folder is not None else ""
    skipped = len(paths) - len(ok)
    if skipped:
        text += "  " + tr("bn.skipped", n=skipped)
    return ok, text, skipped


def open_dialog(win):
    if win.mode != "viewer" and win.browser._loading:
        win.say(tr("bn.loading"))
        return None
    files, scope, _skipped = targets(win)
    if not files:
        win.say(tr("bn.none"))
        return None
    win.sync.pause()
    dlg = win._rename_dlg = RenameDialog(win, files, scope)
    dlg.run.connect(lambda pairs: apply(win, pairs))
    dlg.open()
    return dlg


def _listing_text(rows) -> str:
    lines = [f"{disp(a)}  →  {disp(b)}" for a, b in rows[:MAX_LINES]]
    if len(rows) > MAX_LINES:
        lines.append(f"… (+{len(rows) - MAX_LINES})")
    return "\n".join(lines)


def apply(win, pairs, undo: bool = False) -> bool:
    """검사 → 열려 있는 대상 닫기 → 2단계 실행 → 저장 값·목록 따라가기 → 알림."""
    bad = [r for r in R.check_pairs(pairs) if r.error]
    if bad:
        fileops.warn(win, tr("bn.blocked", n=len(bad), name=disp(bad[0].src.name), reason=tr(f"bn.err.{bad[0].error}")))
        return False
    olds = {a for a, _b in pairs}
    before = R.listing(olds)
    _close_open(win, olds)
    res = R.execute(pairs)
    if not res.ok:
        text = tr("bn.fail", name=disp(res.failed.name))
        if res.stuck:
            win._rename_undo = None
            text += "\n\n" + tr("bn.stuck", n=len(res.stuck)) + "\n" + _listing_text([(w.name, a.name) for w, a in res.stuck])
        _refresh(win, olds)
        fileops.warn(win, text)
        return False
    _follow(win.cfg, before, res.done)
    win._rename_undo = None if undo else [(b, a) for a, b in res.done]
    sync_undo(win)
    _refresh(win, {b for _a, b in res.done})
    n = len(res.done)
    win.say(tr("bn.undone" if undo else "bn.done", n=n))
    if not undo:
        _notify(win, n)
    return True


def undo(win) -> bool:
    pairs = getattr(win, "_rename_undo", None)
    if not pairs:
        win.say(tr("bn.nothing_undo"))
        return False
    return apply(win, pairs, undo=True)


def _notify(win, n: int):
    old = getattr(win, "_rename_box", None)
    if old is not None:
        old.close()
    box = win._rename_box = QMessageBox(QMessageBox.Information, tr("bn.title"), tr("bn.done", n=n), QMessageBox.NoButton, win)
    b_undo = box.addButton(tr("act.rename_undo"), QMessageBox.ActionRole)
    b_undo.setToolTip(AC.tip("rename_undo"))
    b_close = box.addButton(tr("btn.close"), QMessageBox.RejectRole)
    b_close.setToolTip(AC.plain_tip(tr("btn.close"), tr("btn.close.d")))
    box.setDefaultButton(b_close)
    box.setModal(False)
    b_undo.clicked.connect(lambda _c=False: undo(win))
    box.show()


def _close_open(win, paths: set[Path]):
    """대상 파일을 열어 둔 칸은 닫는다(윈도우는 열린 파일의 이름을 못 바꾼다)"""
    for i in range(MAX_SLOTS):
        p = win.canvas.player(i)
        src = p.source if p is not None else None
        if src is None:
            continue
        hit = any(src.path_for(n) in paths for n in src.numbers) if isinstance(src, Sequence) else Path(src) in paths
        if hit:
            win.clear_slot(i)


def _follow(cfg, before: dict, done: list[tuple[Path, Path]]):
    """이름을 따라가야 하는 저장 값: 최근 파일, 시퀀스별 fps 기억, 폴더별 「낱장으로 펼침」"""
    moved = {a: b for a, b in done}
    recent = _as_list(cfg.value("recent"))
    by_text = {str(a): str(b) for a, b in done}
    if any(x in by_text for x in recent):
        cfg.setValue("recent", [by_text.get(x, x) for x in recent])
    memory, prefs = SeqFpsMemory(cfg), FolderPrefs(cfg)
    carry = []   # 번호를 서로 바꿔도 안 섞이게 먼저 모두 읽는다
    for folder, names in before.items():
        new_names = [moved.get(folder / n, folder / n).name for n in names]
        new_seqs = group_sequences(folder, new_names)[0]
        of = {m: s for s, members in new_seqs for m in members}
        expanded = prefs.expand(folder)
        for seq, members in group_sequences(folder, names)[0]:
            first = folder / members[0]
            new = of.get(moved[first].name) if first in moved else None
            if new is not None and seq_id(new) != seq_id(seq):
                carry.append((folder, new, memory.get(seq), seq_id(seq) in expanded))
    for folder, new, fps, was_open in carry:
        if fps:
            memory.put(new, fps)
        if was_open:
            prefs.set_expanded(folder, seq_id(new), True)


def _refresh(win, keep: set[Path]):
    """목록을 다시 읽고 keep(새 이름)을 선택해 둔다"""
    folders = {p.parent for p in keep}
    if win.panel.folder is not None and win.panel.folder in folders:
        win.panel.br.reload()
    b = win.browser
    if win.mode == "viewer":
        p = win.canvas.player(win.canvas.active_slot)
        if p is None or p.source is None:      # 보던 것을 닫았으면 썸네일로
            first = min(keep)
            seq = detect_sequence(first)
            win.show_browser(first.parent, seq or first)
    if b.folder is None or b.folder not in folders:
        return
    b._start(b.folder, None)
    gen = b._gen

    def select():
        if b._gen != gen:
            return
        if b._loading:
            QTimer.singleShot(30, select)
            return
        sm = b.view.selectionModel()
        sm.clearSelection()
        rows = [n for n, it in enumerate(b.model.items) if it.kind != "folder" and (
            any(it.seq.path_for(k) in keep for k in it.seq.numbers) if it.seq is not None else it.path in keep)]
        for k, n in enumerate(rows):
            ix = b.model.index(n)
            if not k:
                sm.setCurrentIndex(ix, QItemSelectionModel.NoUpdate)
                b.view.scrollTo(ix)
            sm.select(ix, QItemSelectionModel.Select)
        b.view.select_mode = len(rows) > 1
        b.view.viewport().update()

    QTimer.singleShot(0, select)


def sync_undo(win):
    a = getattr(win, "qact", {}).get("rename_undo")
    if a is not None:
        a.setEnabled(bool(getattr(win, "_rename_undo", None)))
