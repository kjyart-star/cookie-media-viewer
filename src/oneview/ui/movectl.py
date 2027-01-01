"""썸네일 화면의 파일 옮기기: 끌어 놓을 곳(격자·목록의 폴더, 폴더 탭, 왼쪽 폴더 트리)과 실행·진행·되돌리기.

규칙·실행 자체는 filemove.py. 창마다 MoveController 하나(win.mover).
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QEvent, QObject, QPoint, QPointF, QRect, QTimer, Qt
from PySide6.QtGui import QColor, QDragMoveEvent, QDropEvent, QPainter, QPen
from PySide6.QtWidgets import QCheckBox, QFileDialog, QLabel, QMessageBox, QProgressDialog, QWidget

from .. import decoders, filemove as FM
from ..canvas import MAX_SLOTS
from ..media import Sequence, classify, detect_sequence, disp
from . import actions as AC
from . import batchrename, fileops, places, theme, thumbs, windows
from .browser import ITEMS_MIME, _human
from .entries import _as_list
from .i18n import tr
from .sidebar import R_KIND, R_PATH, R_SEC

EDGE = 5             # 즐겨찾기 줄 위아래 이만큼은 「사이」(폴더를 놓으면 즐겨찾기 추가)
MAX_LINES = 10       # 실패 알림에 적는 줄 수
HISTORY = 20
REKEY_MAX = 3000     # 옮긴 폴더 안에서 썸네일을 이어 쓰는 파일 수
PROGRESS_AFTER = 0.5


# ---------------- 묻는 창(시험에서 바꿔 끼운다) ----------------
def ask_conflict(parent, unit: FM.Unit, rest: int) -> tuple[str, bool]:
    box = QMessageBox(QMessageBox.Question, tr("mv.conflict.title"),
                      tr("mv.conflict", name=disp(unit.name), folder=disp(unit.dest.name or str(unit.dest))),
                      QMessageBox.NoButton, parent)
    box.setTextFormat(Qt.PlainText)
    keep = box.addButton(tr("mv.keep"), QMessageBox.AcceptRole)
    skip = box.addButton(tr("mv.skip"), QMessageBox.ActionRole)
    cancel = box.addButton(tr("btn.cancel"), QMessageBox.RejectRole)
    every = QCheckBox(tr("mv.apply_all", n=rest)) if rest else None
    if every is not None:
        box.setCheckBox(every)
    box.setDefaultButton(keep)
    box.setEscapeButton(cancel)
    box.exec()
    got = box.clickedButton()
    choice = FM.KEEP if got is keep else FM.SKIP if got is skip else FM.CANCEL
    return choice, every is not None and every.isChecked()


def ask_quit(parent) -> str:
    """옮기는 중에 끄려 할 때: wait(끝난 뒤 종료) | stop(취소하고 종료) | stay"""
    box = QMessageBox(QMessageBox.Warning, tr("mv.quit.title"), tr("mv.quit"), QMessageBox.NoButton, parent)
    wait = box.addButton(tr("mv.quit.wait"), QMessageBox.AcceptRole)
    stop = box.addButton(tr("mv.quit.stop"), QMessageBox.DestructiveRole)
    stay = box.addButton(tr("btn.cancel"), QMessageBox.RejectRole)
    box.setDefaultButton(wait)
    box.setEscapeButton(stay)
    box.exec()
    got = box.clickedButton()
    return "wait" if got is wait else "stop" if got is stop else "stay"


def pick_folder(parent, start: Path) -> Path | None:
    d = QFileDialog.getExistingDirectory(parent, tr("mv.pick"), str(start))
    return Path(d) if d else None


# ---------------- 끌어 온 것 ----------------
@dataclass
class Payload:
    files: list[tuple[str, bool]]     # (경로, 시퀀스 묶음인가)
    dirs: list[str]
    external: bool                    # 파인더·탐색기 같은 다른 앱에서 왔다

    @property
    def paths(self) -> list[str]:
        return [p for p, _s in self.files] + self.dirs


def payload(md) -> Payload | None:
    try:
        if md.hasFormat(ITEMS_MIME) or md.hasFormat(places.FOLDERS_MIME):
            files, dirs = [], []
            if md.hasFormat(ITEMS_MIME):
                files = [(str(d["path"]), bool(d.get("seq"))) for d in json.loads(bytes(md.data(ITEMS_MIME)).decode())]
            if md.hasFormat(places.FOLDERS_MIME):
                dirs = [str(x) for x in json.loads(bytes(md.data(places.FOLDERS_MIME)).decode())]
            return Payload(files, dirs, False) if files or dirs else None
        if md.hasUrls():
            got = [str(Path(u.toLocalFile())) for u in md.urls() if u.isLocalFile()]     # 윈도우: 「\」 표기로
            dirs = [p for p in got if os.path.isdir(p)]
            files = [(p, False) for p in got if p not in dirs]
            return Payload(files, dirs, True) if got else None
    except (ValueError, KeyError, TypeError):
        pass
    return None


def drop_mode(mods, possible, external: bool, mac: bool = sys.platform == "darwin") -> str:
    """맥 ⌥ = 복사, ⌘ = 이동 / 윈도우 Ctrl = 복사, Shift = 이동. 옮기기를 허락하지 않는 앱에서 온 것은 복사만."""
    if mods & (Qt.AltModifier if mac else Qt.ControlModifier):
        return FM.COPY
    move = bool(mods & (Qt.ControlModifier if mac else Qt.ShiftModifier))    # 맥의 Control 값 = ⌘
    # 맥은 보낸 앱(파인더)이 ⌘ 에 맞춰 허락 목록 자체를 바꾸므로 ⌘ 를 누른 것은 그대로 이동으로 본다
    if external and not possible & Qt.MoveAction and not (mac and move):
        return FM.COPY
    return FM.MOVE if move else FM.AUTO


class _Frame(QWidget):
    """놓일 폴더를 두르는 주황 테두리"""

    def __init__(self, parent):
        super().__init__(parent)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        c = QColor(theme.ACCENT)
        p.setPen(QPen(c, 2))
        c.setAlpha(40)
        p.setBrush(c)
        p.drawRoundedRect(self.rect().adjusted(1, 1, -1, -1), 6, 6)


# ---------------- 저장 값·썸네일이 새 경로를 따라가기 ----------------
def remapper(moved: list[tuple[Path, Path]]):
    """옮긴 (옛, 새) 목록 -> 경로를 받아 새 경로(상관없으면 None). 폴더 안의 것도 따라간다"""
    exact = {str(Path(a)): Path(b) for a, b in moved}

    def remap(path) -> Path | None:
        p = Path(path)
        if str(p) in exact:
            return exact[str(p)]
        for a in p.parents:                  # 파일이 수천이어도 깊이만큼만 찾는다
            if str(a) in exact:
                return exact[str(a)] / p.relative_to(a)
        return None

    return remap


def _thumb_base(path: Path) -> Path | None:
    try:
        suffix = thumbs.M3D_VER if classify(path) == "model" else thumbs.CACHE_VER
        return thumbs.thumb_dir() / decoders.cache_key(path, suffix)
    except OSError:
        return None


def thumb_keys(units, cancel: threading.Event | None = None) -> list[tuple[Path, Path]]:
    """옮기기 전에: (원본 파일, 지금 썸네일 캐시 이름)"""
    out: list[tuple[Path, Path]] = []

    def add(p: Path):
        if len(out) < REKEY_MAX and classify(p) != "unknown" and (base := _thumb_base(p)) is not None:
            out.append((p, base))

    stop = cancel.is_set if cancel is not None else lambda: False
    for u in units:
        for f in u.files:
            if stop():
                return out
            if os.path.isdir(f):
                for root, _dirs, names in os.walk(f):
                    for n in names:
                        if stop():
                            return out
                        add(Path(root) / n)
                    if len(out) >= REKEY_MAX:
                        break
            else:
                add(f)
    return out


def rekey_thumbs(keys, report: FM.Report):
    """만들어 둔 썸네일을 새 경로 이름으로 이어 쓴다(실패해도 다시 만들면 된다)"""
    for done in report.done:
        remap = remapper(done.pairs)
        for src, old in keys:
            new = remap(src)
            base = None if new is None else _thumb_base(new)
            if base is None:
                continue
            for ext in (".jpg", ".png", ".dur"):
                a, b = old.with_suffix(ext), base.with_suffix(ext)
                try:
                    if a.is_file():
                        shutil.copyfile(a, b) if done.copy else os.replace(a, b)
                except OSError:
                    pass


class _Job:
    def __init__(self, units, undo: bool, bad):
        self.units, self.undo, self.bad = units, undo, bad
        self.trashed = 0                 # 되돌리면서 이미 휴지통으로 보낸 사본 수
        self.restore = False             # 휴지통에서 되돌리는 중: 목록은 비우지 않고 제자리 갱신
        self.prog = FM.Progress()
        self.report = FM.Report()
        self.reopen: list = []
        self.dialog: QProgressDialog | None = None
        self.ticks = 0
        self.thread = threading.Thread(target=self._run, name="oneview-move")   # daemon 아님: 도중에 프로세스가 끝나지 않게

    def _run(self):
        try:
            keys = thumb_keys(self.units, self.prog.cancel)
            self.report = FM.run(self.units, self.prog)
            rekey_thumbs(keys, self.report)
        except Exception:  # noqa: BLE001
            self.report.failed.append((self.units[0].name, "fail"))


@dataclass
class _Record:
    done: list          # [FM.Done]
    rename: object      # 그때의 win._rename_undo: 그 뒤에 일괄 이름 바꾸기를 했는지 안다
    trash: bool = False # 휴지통 이동(done 의 새 경로 = 휴지통 안). done 이 비면 앱에서 되돌릴 수 없다


class MoveController(QObject):
    def __init__(self, win):
        super().__init__(win)
        self.win = win
        self.job: _Job | None = None
        self.history: list[_Record] = []
        self._pending = None            # 끝난 뒤 할 일: "close" | "quit" | 함수
        self._frame: _Frame | None = None
        self._drag: dict = {}            # 지금 끌기에서 알아낸 것(eventFilter)
        self.badge = QLabel(win)
        self.badge.setObjectName("movebadge")
        self.badge.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.badge.setStyleSheet(f"QLabel#movebadge {{ background: {theme.BG2}; color: {theme.FG}; border: 1px solid {theme.ACCENT};"
                                 " border-radius: 4px; padding: 2px 8px; }")
        self.badge.hide()
        self._timer = QTimer(self)
        self._timer.setInterval(30)
        self._timer.timeout.connect(self._poll)
        b = win.browser
        for w in (b.view.viewport(), b.tabbar, b.sidebar.tree.viewport()):
            w.setAcceptDrops(True)
            w.installEventFilter(self)
        b.moveRequested.connect(self.move_selected_to)

    # ================= 끄기 =================
    def may_close(self, why) -> bool:
        """창 닫기·종료 전에. 옮기는 중이면 묻는다. why = close | quit | 끝난 뒤 이어서 부를 함수(업데이트)."""
        job = self.job
        if job is None:
            return True
        choice = ask_quit(self.win)
        if choice not in ("wait", "stop"):
            self._pending = None            # 먼저 「끝난 뒤 닫기」를 골랐어도 취소가 이긴다
            return False
        if self.job is not job:             # 묻는 동안 다 옮겼다: 기다릴 것이 없다
            return True
        if choice == "wait":
            self._pending = why
            return False
        job.prog.cancel.set()
        job.thread.join(30)              # 하던 묶음을 원래대로 돌리고 멈춘다
        self._finish()
        return self.job is None

    # ================= 놓을 곳 =================
    def target(self, w, pos: QPoint, pl: Payload) -> tuple[Path, QRect] | None:
        """위젯 w 의 pos 에 있는 폴더와 테두리를 두를 자리"""
        b = self.win.browser
        if w is b.view.viewport():
            ix = b.view.indexAt(pos)
            if ix.isValid() and b.model.items[ix.row()].kind == "folder":
                return b.model.items[ix.row()].path, b.view.visualRect(ix)
        elif w is b.tabbar:
            i = b.tabbar.tabAt(pos)
            if i >= 0:
                folder = b.folder if i == b.tab_i else b.tabs[i].folder
                if folder is not None:
                    return folder, b.tabbar.tabRect(i)
        else:
            tree = b.sidebar.tree
            ix = tree.indexAt(pos)
            if not ix.isValid() or ix.data(R_KIND) in ("header", "more", "none", "loading") or not ix.flags() & Qt.ItemIsEnabled:
                return None
            r = tree.visualRect(ix)
            # 폴더만 끌 때 즐겨찾기 줄의 위아래 가장자리는 「사이」: 기존처럼 즐겨찾기에 추가
            if not pl.files and ix.data(R_SEC) == "fav" and (pos.y() < r.top() + EDGE or pos.y() > r.bottom() - EDGE):
                return None
            path = Path(ix.data(R_PATH))
            if path == Path.home() / ".Trash":
                return None
            return path, QRect(4, r.y(), tree.viewport().width() - 8, r.height())
        return None

    def eventFilter(self, w, e):
        t = e.type()
        if t == QEvent.DragLeave:
            self._drag = {}
            self._unmark()
            self.win.dragLeaveEvent(e)      # 창이 표시하던 칸 강조도 지운다
            return False
        if t not in (QEvent.DragEnter, QEvent.DragMove, QEvent.Drop):
            return False
        # 끄는 동안 움직일 때마다 디스크를 읽지 않는다(네트워크 드라이브): 끌어 온 것은 한 번, 놓을 폴더마다 한 번
        if t == QEvent.DragEnter or "pl" not in self._drag:
            self._drag = {"pl": payload(e.mimeData())}
        pl = self._drag["pl"]
        if t == QEvent.Drop:
            memo, self._drag = self._drag, {}
        else:
            memo = self._drag
        if pl is None:
            return False
        if t == QEvent.DragEnter:
            # 들어올 때는 어디서든 받는다: 여기서 넘기면 Qt 가 받은 창을 끌기 대상으로 삼아, 그 뒤의 움직임이 폴더 위에 와도 오지 않는다
            e.accept()
            return True
        side = self.win.browser.sidebar
        in_tree = w is side.tree.viewport()
        pos = e.position().toPoint()
        hit = self.target(w, pos, pl)
        if hit is None:               # 폴더가 아닌 곳: 원래 하던 대로(사이드바 즐겨찾기 추가·창에 놓아 열기)
            self._unmark()
            if in_tree:
                side._hot(t != QEvent.Drop and bool(pl.dirs))
            self._pass_on(w, e, side if in_tree and pl.dirs else None)
            return True
        if in_tree:
            side._hot(False)
        dest, rect = hit
        key = (str(dest), drop_mode(e.modifiers(), e.possibleActions(), pl.external))
        if key not in memo:
            memo[key] = FM.build([[Path(p)] for p in pl.paths], dest, key[1])
        units = memo[key]
        if not units or str(dest) in pl.dirs:     # 이미 있는 폴더·자기 자신·하위 폴더: 조용히 아무것도 안 한다
            self._unmark()
            e.setDropAction(Qt.IgnoreAction)
            e.accept()
            return True
        copy = all(u.copy for u in units)
        if t == QEvent.Drop:
            self._unmark()
            mode = drop_mode(e.modifiers(), e.possibleActions(), pl.external)
            # 보낸 쪽에는 언제나 「복사」로 답한다: 「이동」이라고 답하면 탐색기 등이 원본을 스스로 지울 수 있다
            e.setDropAction(Qt.CopyAction if e.possibleActions() & Qt.CopyAction else Qt.IgnoreAction)
            e.accept()
            QTimer.singleShot(0, lambda: self.drop(pl, dest, mode))
            return True
        self._mark(w, rect, pos, tr("mv.badge.copy" if copy else "mv.badge.move", folder=disp(dest.name or str(dest))))
        want = Qt.CopyAction if copy else Qt.MoveAction
        e.setDropAction(want if e.possibleActions() & want else Qt.CopyAction)
        e.accept()
        return True

    def _pass_on(self, w, e, side):
        """Qt 는 움직임·놓기 이벤트를 위 위젯으로 넘겨 주지 않으므로 원래 받던 곳에 직접 건넨다"""
        if side is not None:
            if e.type() == QEvent.Drop:
                side.dropEvent(e)
            else:
                e.acceptProposedAction()
            return
        at = w.mapTo(self.win, e.position().toPoint())
        args = (e.possibleActions(), e.mimeData(), e.buttons(), e.modifiers())
        if e.type() == QEvent.Drop:
            ev = QDropEvent(QPointF(at), *args)
            ev.ignore()
            self.win.dropEvent(ev)
        else:
            ev = QDragMoveEvent(at, *args)
            ev.ignore()
            self.win.dragMoveEvent(ev)
        e.setDropAction(ev.dropAction())
        e.setAccepted(ev.isAccepted())

    def _mark(self, w, rect: QRect, pos: QPoint, text: str):
        if self._frame is None or self._frame.parentWidget() is not w:
            self._unmark()
            self._frame = _Frame(w)
        self._frame.setGeometry(rect)
        self._frame.show()
        self._frame.raise_()
        self.badge.setText(text)
        self.badge.adjustSize()
        at = self.win.mapFromGlobal(w.mapToGlobal(pos)) + QPoint(16, 20)
        at.setX(max(0, min(at.x(), self.win.width() - self.badge.width() - 4)))
        at.setY(max(0, min(at.y(), self.win.height() - self.badge.height() - 4)))
        self.badge.move(at)
        self.badge.show()
        self.badge.raise_()

    def _unmark(self):
        if self._frame is not None:
            self._frame.hide()
            self._frame.setParent(None)
            self._frame.deleteLater()
            self._frame = None
        self.badge.hide()

    @property
    def marked(self) -> QRect | None:
        return None if self._frame is None else self._frame.geometry()

    # ================= 실행 =================
    def busy(self) -> bool:
        return any(w.mover.job is not None for w in {self.win, *windows.all_windows()})

    def _groups(self, pl: Payload) -> list[list[Path]]:
        """시퀀스 묶음은 그 장 전부로 편다(끌어 온 목록에서 찾고, 없으면 다시 인식)"""
        known = {}
        for w in dict.fromkeys([self.win, *windows.all_windows()]):
            for br in (w.browser, w.panel.br):
                known.update({str(i.path): i.seq for i in br.model.items if i.seq is not None})
        out = []
        for p, is_seq in pl.files:
            seq = (known.get(p) or detect_sequence(p)) if is_seq else None
            out.append([seq.path_for(n) for n in seq.numbers] if seq else [Path(p)])
        return [[Path(d)] for d in pl.dirs] + out

    def drop(self, pl: Payload, dest: Path, mode: str = FM.AUTO) -> bool:
        return self.start(self._groups(pl), dest, mode)

    def move_selected_to(self):
        """우클릭 「다른 폴더로 옮기기…」"""
        b = self.win.browser
        sel = b.selected_items()
        if not sel or b.folder is None:
            return
        groups = [[i.seq.path_for(n) for n in i.seq.numbers] if i.seq else [i.path] for i in sel]
        dest = pick_folder(self.win, b.folder)
        if dest is not None:
            self.start(groups, dest, FM.MOVE)

    def start(self, groups, dest: Path, mode: str = FM.AUTO) -> bool:
        if self.busy():
            self.win.say(tr("mv.busy"))
            return False
        units = FM.build(groups, dest, mode)
        if not units:
            return False
        try:
            units = FM.resolve(units, lambda u, rest: ask_conflict(self.win, u, rest))
        except OSError as e:
            fileops.warn(self.win, tr("mv.failed") + "\n" + tr(f"mv.err.{FM.reason(e)}"))
            return False
        if not units or self.busy():
            return False
        self._run(units)
        return True

    def undo(self) -> bool:
        """방금 옮긴 것을 되돌린다. 그보다 뒤에 일괄 이름 바꾸기를 했으면 그것부터."""
        if self.busy():
            self.win.say(tr("mv.busy"))
            return False
        renamed = getattr(self.win, "_rename_undo", None)
        top = self.history[-1] if self.history else None
        if renamed and (top is None or renamed is not top.rename):
            return batchrename.undo(self.win)
        if top is None:
            self.win.say(tr("mv.nothing_undo"))
            return False
        self.history.pop()
        if top.trash and not top.done:      # 윈도우 등: 더 옛 옮기기를 대신 되돌리지 않고 알린다
            self.win.say(tr("fo.trash.restore_os"))
            return False
        units, bad = FM.undo_units(top.done)
        trashed, gone = 0, []
        for d in [d for d in top.done if d.copy]:       # 복사였으면 만든 사본을 휴지통으로(영구 삭제 없음)
            ok = bool(d.pairs)
            for (_src, new), ident in zip(d.pairs, d.ids):
                try:
                    st = os.lstat(new)
                except OSError as e:
                    bad.append((new.name, FM.reason(e)))
                    ok = False
                    continue
                if (st.st_dev, st.st_ino) != ident:
                    bad.append((new.name, "changed"))
                    ok = False
                elif fileops.trash(new):
                    gone.append(new)
                else:
                    bad.append((new.name, "trash"))
                    ok = False
            trashed += ok
        if gone:
            self._gone(gone)
        if units:
            self._run(units, undo=True, bad=bad, trashed=trashed)
            self.job.restore = top.trash
        else:
            self._tell(trashed, bad, [], False, "mv.undone")
        return True

    def note_trash(self, groups):
        """휴지통으로 간 항목들을 되돌리기 기록에. groups = 항목별 [(원래 경로, 휴지통 안 경로 | True)]"""
        done = []
        for g in groups if fileops.CAN_RESTORE else []:
            if all(isinstance(at, str) for _p, at in g):
                pairs = [(p, Path(at)) for p, at in g]
                done.append(FM.Done(False, pairs, FM._ids(pairs)))
        self.history = (self.history + [_Record(done, getattr(self.win, "_rename_undo", None), True)])[-HISTORY:]

    def _restored(self, back: list[Path]):
        for w in dict.fromkeys([self.win, *windows.all_windows()]):
            for br in (w.browser, w.panel.br):
                br.restored(back)
            for f in {p.parent for p in back}:
                w.browser.sidebar.rescan(f)

    def _gone(self, paths: list[Path]):
        """휴지통으로 보낸 사본: 열어 둔 칸을 닫고 목록을 다시 읽는다"""
        for w in dict.fromkeys([self.win, *windows.all_windows()]):
            w._paths_gone([str(p) for p in paths])
        self._refresh({p.parent for p in paths}, lambda _p: None)

    def _run(self, units, undo: bool = False, bad=(), trashed: int = 0):
        job = self.job = _Job(units, undo, list(bad))
        job.trashed = trashed
        job.reopen = self._release([f for u in units if not u.copy for f in u.files])
        job.thread.start()
        self._timer.start()

    def _poll(self):
        job = self.job
        if job is None:
            self._timer.stop()
            return
        if job.thread.is_alive():
            job.ticks += 1
            if job.ticks * self._timer.interval() >= PROGRESS_AFTER * 1000:
                self._progress(job)
            return
        self._finish()

    def _progress(self, job: _Job):
        p = job.prog
        if job.dialog is None:
            d = job.dialog = QProgressDialog("", tr("btn.cancel"), 0, 1000, self.win)
            d.setWindowTitle(tr("mv.title"))
            d.setAutoClose(False)
            d.setAutoReset(False)
            d.setMinimumDuration(0)
            d.setMinimumWidth(360)
            d.canceled.connect(p.cancel.set)
            d.show()
        size = f"\n{_human(p.bytes_done)} / {_human(p.bytes)}" if p.bytes else ""
        job.dialog.setLabelText(tr("mv.progress", done=p.units_done, total=p.units) + size)
        job.dialog.setValue(int(1000 * (p.bytes_done / p.bytes if p.bytes else p.units_done / max(1, p.units))))

    def _finish(self):
        job = self.job
        if job is None or job.thread.is_alive():
            return
        self.job = None
        self._timer.stop()
        if job.dialog is not None:
            job.dialog.canceled.disconnect()
            job.dialog.close()
            job.dialog.deleteLater()
        rep = job.report
        moved = [pair for d in rep.done if not d.copy for pair in d.pairs]
        remap = remapper(moved)
        if job.restore:
            self._restored([new for _old, new in moved])
        else:
            self._follow(moved, remap)
            folders = {p for u in job.units for p in (u.files[0].parent, u.dest)}
            self._refresh(folders, remap)
        self._reopen(job.reopen, remap)
        if rep.done and not job.undo:
            self.history = (self.history + [_Record(rep.done, getattr(self.win, "_rename_undo", None))])[-HISTORY:]
        dest = job.units[0].dest
        n = len(rep.done) + job.trashed
        key = "mv.undone" if job.undo else "mv.copied" if all(d.copy for d in rep.done) else "mv.moved"
        pending, self._pending = self._pending, None
        self._tell(n, job.bad + rep.failed, rep.kept, rep.cancelled, key, dest)     # 끄기 전에 결과부터 알린다
        if callable(pending):
            QTimer.singleShot(0, pending)
        elif pending == "quit":
            QTimer.singleShot(0, windows.quit_all)
        elif pending == "close":
            QTimer.singleShot(0, self.win.close)

    def _tell(self, n: int, failed, kept, cancelled: bool, key: str, dest: Path | None = None):
        text = tr(key, n=n, folder=disp(dest.name or str(dest)) if dest is not None else "")
        if key != "mv.undone" and (k := AC.KM.key_text("file_undo")):
            text += " · " + tr("mv.undo_hint", key=k)
        if cancelled:
            text = tr("mv.cancelled", n=n)
        if n or cancelled:
            self.win.say(text)
        lines = [f"{disp(name)}: {tr(f'mv.err.{why}')}" for name, why in failed]
        # 원본이 일부 지워졌으면(leftover) 사본이 온전한 것: 「원본이 남아 있다」고 말하지 않는다
        lines += [f"{disp(name)}: {tr('mv.err.leftover' if why == 'leftover' else 'mv.kept')}" for name, why in kept]
        if lines:
            more = [f"… (+{len(lines) - MAX_LINES})"] if len(lines) > MAX_LINES else []
            fileops.warn(self.win, tr("mv.failed") + "\n" + "\n".join(lines[:MAX_LINES] + more))

    # ================= 옮긴 뒤 =================
    def _release(self, srcs: list[Path]) -> list:
        """옮길 파일을 연 칸은 잠깐 닫는다(윈도우는 열린 파일을 못 옮긴다). 다시 열 정보를 돌려준다."""
        out = []
        if not srcs:
            return out
        under = remapper([(s, s) for s in srcs])
        for w in dict.fromkeys([self.win, *windows.all_windows()]):
            playing = w.sync.playing
            for i in range(MAX_SLOTS):
                p = w.canvas.player(i)
                src = p.source if p is not None else None
                if src is None:
                    continue
                files = [src.path_for(n) for n in src.numbers] if isinstance(src, Sequence) else [Path(src)]
                if any(under(f) for f in files):
                    out.append((w, i, src, p.frame, p.time_pos, p.fps, w.sync.offsets[i], playing, w.opened))
                    w.clear_slot(i)
        return out

    def _reopen(self, rows: list, remap):
        for w, i, src, frame, t, fps, offset, playing, opened in rows:
            # 옮기는 동안 닫은 창, 새로 연 것(다른 칸이 비었어도)은 건드리지 않는다
            if w._closed or w.opened != opened or w.canvas.player(i) is not None or w.model_path is not None:
                continue
            if isinstance(src, Sequence):
                first = src.path_for(src.first)
                new = detect_sequence(remap(first) or first)
            else:
                new = remap(src) or Path(src)
                if not new.exists():
                    new = None
            if new is None:
                continue
            w.canvas.load(i, new, fps)
            w.sync.offsets[i] = offset
            saved = {"f": frame, "t": t}
            w.session_pos[i] = [new, saved, None]     # 그 위치로 가기 전에 꺼도 위치가 남게(ui/session)

            def seek(w=w, i=i, t=t, new=new, saved=saved):
                w.canvas.player(i).seek(t)
                w.session_pos[i] = [new, saved, time.monotonic()]

            w._later(i, seek)
            if playing:
                w.sync.start()
            w._slots_changed()

    def _follow(self, moved, remap):
        if not moved:
            return
        for old, new in moved:
            if os.path.isdir(new):
                fileops.places_follow(self.win.cfg, old, new)
        for w in dict.fromkeys([self.win, *windows.all_windows()]):
            recent = _as_list(w.cfg.value("recent"))
            if any(remap(x) for x in recent):
                w.cfg.setValue("recent", [str(remap(x) or x) for x in recent])
            last = w.cfg.value("last_dir")
            if last and remap(last):
                w.cfg.setValue("last_dir", str(remap(last)))
            if w.model_path is not None and remap(w.model_path):
                w.model_path = remap(w.model_path)
            for board in w.boards.boards():
                self._follow_board(board, remap)

    @staticmethod
    def _follow_board(board, remap):
        from .board import file_src

        changed = False
        for it in board.items():
            p = it.src.path
            new = remap(p) if p is not None else None
            if new is None:
                continue
            it.src = file_src(new, "video" if getattr(it, "kind", "image") == "video" else "image")
            it.saved_path = None
            if not it.missing:
                board.loader.request(it.src, 256)
            changed = True
        if board.path is not None and remap(board.path):
            board.path = remap(board.path)
            changed = True
        if changed:
            board.undo.resetClean()      # 저장한 보드 파일에는 옛 경로가 남아 있다
            board.changed.emit()

    def _refresh(self, folders: set[Path], remap):
        """옮기거나 받은 폴더를 보던 목록을 다시 읽는다. 보던 폴더 자체가 옮겨졌으면 따라간다."""
        folders = {Path(f) for f in folders}
        for w in dict.fromkeys([self.win, *windows.all_windows()]):
            for br in (w.browser, w.panel.br):
                for t in br.tabs:
                    t.items = None                       # 탭이 들고 있던 옛 목록은 버린다
                    t.folder = (t.folder and remap(t.folder)) or t.folder
                    t.back[:] = [remap(p) or p for p in t.back]
                    t.fwd[:] = [remap(p) or p for p in t.fwd]
                    t.sel = [remap(p) or p for p in t.sel]     # 안 보는 탭의 선택도 새 경로로
                    t.cur = (t.cur and remap(t.cur)) or t.cur
                if br.tabbar is not None:
                    for i, t in enumerate(br.tabs):
                        if t.folder is not None:
                            br.tabbar.setTabText(i, br._tab_title(t.folder))
                            br.tabbar.setTabToolTip(i, disp(t.folder))
                here = br.folder
                if here is None:
                    continue
                new = remap(here)
                if new is not None or here in folders:
                    scroll = br.view.verticalScrollBar().value()
                    br._start(new or here, None)
                    br._tab_restore = ([], None, scroll, False)
            for f in folders:
                w.browser.sidebar.rescan(f)
            w.browser.sidebar.follow(remap)
