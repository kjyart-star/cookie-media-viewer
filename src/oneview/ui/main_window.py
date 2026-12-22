"""메인 창: 캔버스 + 파일 목록 + 하단 조작 막대 + 메뉴·단축키·설정."""
from __future__ import annotations

import html
import time
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QEvent, QPointF, Qt, QTimer
from PySide6.QtGui import QAction, QActionGroup, QImage
from PySide6.QtWidgets import (
    QApplication, QFileDialog, QToolTip, QHBoxLayout, QLabel, QMainWindow, QMenu, QMessageBox, QPushButton,
    QSplitter, QVBoxLayout, QWidget,
)

from .. import media
from ..canvas import CHANNEL_NAMES, LAYOUTS, MAX_SLOTS, Canvas
from ..media import Sequence, classify, detect_sequence, disp
from ..sync import SyncController
from . import theme
from . import actions as AC
from .actions import KM, Action, Sep, Sub
from .controls import SPEEDS, ControlBar
from .dialogs import ShortcutsDialog
from . import i18n, timefmt
from .i18n import tr
from .entries import Entry, list_entries, seq_label
from .filepanel import MIME, FilePanel
from .overlay import SlotOverlay
from .settings import as_bool, as_int, make_settings

RECENT_MAX = 10
POLICIES = ("always", "ask", "never")
SUB_EXT = "*.srt *.ass *.ssa *.vtt *.sub"


def _media_filter() -> str:
    exts = sorted(media.VIDEO_EXT | media.IMAGE_EXT | media.AUDIO_EXT)
    return f"{tr('filter.media')} (" + " ".join(f"*.{e}" for e in exts) + f");;{tr('filter.all')} (*)"


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("OneView")
        self.setAcceptDrops(True)
        self.setStyleSheet(theme.QSS)
        self.cfg = make_settings()
        i18n.set_language(str(self.cfg.value("lang", "auto")))
        self.resize(1280, 800)
        self.setMinimumSize(760, 480)

        self.canvas = Canvas()
        self.sync = SyncController(self.canvas, self)
        self.overlay = SlotOverlay(self.canvas, self.sync, self.canvas)
        self.panel = FilePanel()
        self.controls = ControlBar(self.sync, self.canvas)
        self._pix = None
        self._pending: list[tuple] = []  # (슬롯, 함수, 마감 시각) — 불러온 뒤 실행
        self._missing: list[int] = []
        self._ovl_key = None
        self._fs_hidden: list[QWidget] = []
        self._seq_policy = "ask"
        self._build_status()

        self.splitter = QSplitter(Qt.Horizontal)
        self.splitter.setHandleWidth(1)
        self.splitter.setChildrenCollapsible(False)
        self.splitter.addWidget(self.panel)
        self.splitter.addWidget(self.canvas)
        self.splitter.setStretchFactor(0, 0)
        self.splitter.setStretchFactor(1, 1)
        root = QVBoxLayout()
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        root.addWidget(self.splitter, 1)
        root.addWidget(self.controls)
        root.addWidget(self.statusbar)
        box = QWidget()
        box.setLayout(root)
        self.setCentralWidget(box)
        self.canvas.installEventFilter(self)
        self.canvas.setFocus()
        self.controls.spin_fps.setFocusPolicy(Qt.ClickFocus)

        KM.load(self.cfg)
        KM.changed.connect(self._keys_changed)
        self._build_menus()
        self._wire()
        self._load_settings()
        self._sync_menu_state()
        self._layout_changed(self.canvas.layout)
        self._tick()

    # ================= 구성 =================
    def _build_status(self):
        self.statusbar = QWidget()
        self.statusbar.setObjectName("statusbar")
        self.statusbar.setFixedHeight(22)
        h = QHBoxLayout(self.statusbar)
        h.setContentsMargins(10, 0, 10, 0)
        h.setSpacing(16)
        self.st_msg = QLabel("")
        self.st_zoom = QLabel("")
        self.st_res = QLabel("")
        self.st_fps = QLabel("")
        self.st_frame = QLabel("")
        self.st_pix = QLabel("")
        self.st_pix.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.st_msg.setMinimumWidth(40)
        for w, wd in ((self.st_zoom, 52), (self.st_res, 86), (self.st_fps, 64), (self.st_frame, 96)):
            w.setMinimumWidth(wd)
        self.st_pix.setMinimumWidth(250)
        h.addWidget(self.st_zoom)
        h.addWidget(self.st_res)
        h.addWidget(self.st_fps)
        h.addWidget(self.st_frame)
        h.addWidget(self.st_msg, 1)
        h.addWidget(self.st_pix)

    def _act(self, menu: QMenu, text: str, fn, keys: str = "", checkable=False, checked=False, group=None, tip=""):
        """동적 메뉴 항목(최근 파일·트랙 등). 표에 있는 동작은 _build_menus 가 만든다."""
        a = QAction(text + (f"\t{keys}" if keys else ""), self)
        a.setCheckable(checkable)
        if checkable:
            a.setChecked(checked)
        if group:
            group.addAction(a)
        a.setToolTip(tip or text)
        a.triggered.connect(lambda _c=False: fn())
        menu.addAction(a)
        return a

    def _build_menus(self):
        """메뉴는 전부 동작 표(actions.ACTIONS)에서 만든다."""
        mb = self.menuBar()
        for a in mb.actions():
            m = a.menu()
            mb.removeAction(a)
            if m:
                m.deleteLater()
        mb.setNativeMenuBar(False)  # 맥·윈도우에서 같은 모습
        self.qact: dict[str, QAction] = {}
        menus: dict[str, QMenu] = {}
        groups: dict[str, QActionGroup] = {}
        last: dict[str, bool] = {}  # 메뉴별: 마지막이 구분선인지

        def mark(path: str):  # 이 메뉴와 윗 메뉴들의 마지막은 이제 구분선이 아니다
            parts = path.split("/")
            for i in range(1, len(parts) + 1):
                last["/".join(parts[:i])] = False

        def menu_for(path: str) -> QMenu:
            if path in menus:
                return menus[path]
            if "/" in path:
                top, leaf = path.rsplit("/", 1)
                m = menu_for(top).addMenu(tr(f"sub.{leaf}"))
                m.menuAction().setToolTip(tr(f"sub.{leaf}.d"))
            else:
                m = mb.addMenu(tr(f"menu.{path}"))
                m.menuAction().setToolTip(tr(f"menu.{path}.d"))
            m.setToolTipsVisible(True)
            menus[path] = m
            return m

        for it in AC.ACTIONS:
            if isinstance(it, Sep):
                m = menu_for(it.menu)
                if m.actions() and not last.get(it.menu):
                    m.addSeparator()
                    last[it.menu] = True
            elif isinstance(it, Sub):
                m = menu_for(it.path)
                getattr(self, it.filler)(m)
                mark(it.path)
            elif it.menu:
                m = menu_for(it.menu)
                qa = QAction(self)
                qa.setCheckable(bool(it.check))
                if it.check and it.check != "toggle":
                    g = groups.setdefault(it.check, QActionGroup(self))
                    g.addAction(qa)
                qa.triggered.connect(lambda _c=False, a=it: a.cb(self))
                m.addAction(qa)
                self.qact[it.id] = qa
                mark(it.menu)
        self._refresh_actions()
        self._bind_menu_refs()

    def _refresh_actions(self):
        """이름·단축키·풍선을 현재 언어와 키 설정으로 다시 쓴다."""
        for aid, qa in self.qact.items():
            a = AC.BY_ID[aid]
            k = KM.key_text(aid)
            qa.setText(a.name + (f"\t{k}" if k else ""))
            qa.setToolTip(AC.tip(aid))

    def _bind_menu_refs(self):
        q = self.qact
        self.policy_acts = {k: q[f"policy_{k}"] for k in POLICIES}
        self.loop_acts = [q[f"loop_{k}"] for k in ("none", "one", "all")]
        self.ch_acts = {k: q[f"ch_{k}"] for k in CHANNEL_NAMES}
        self.layout_acts = {k: q[f"layout_{k}"] for k in LAYOUTS}
        self.act_mute, self.act_labels, self.act_panel = q["mute"], q["labels"], q["panel_toggle"]
        self.act_full, self.act_top, self.act_sync = q["fullscreen"], q["ontop"], q["sync_view"]
        self.fmt_acts = {k: q[f"fmt_{k}"] for k in timefmt.FORMATS}
        self.act_remaining, self.act_slot_frame, self.act_osd = q["remaining"], q["slot_frame"], q["osd"]

    def _sync_menu_state(self):
        c = self.canvas
        self.policy_acts[self._seq_policy].setChecked(True)
        self.loop_acts[self.controls.loop_mode].setChecked(True)
        self.ch_acts[c.channel].setChecked(True)
        self.layout_acts[c.layout].setChecked(True)
        self.act_mute.setChecked(self.sync.muted)
        self.act_labels.setChecked(self.overlay.show_labels)
        self.act_panel.setChecked(self.panel.isVisible())
        self.fmt_acts[self.controls.time_fmt].setChecked(True)
        self.act_remaining.setChecked(self.controls.remaining)
        self.act_slot_frame.setChecked(self.overlay.show_frames)
        self.act_osd.setChecked(self.overlay.osd)
        self.act_full.setChecked(self.isFullScreen())
        self.act_top.setChecked(self.always_on_top)
        self.act_sync.setChecked(c.sync_view)

    # ---- 동적 하위 메뉴 ----
    def _fill_recent(self, m):
        self.menu_recent = m
        m.aboutToShow.connect(self._fill_recent_items)

    def _fill_speed(self, m):
        self.menu_speed = m
        for v in SPEEDS:
            self._act(m, f"{v:g}x", lambda v=v: self.set_speed(v), tip=tr("sub.speed.d"))

    def _fill_audio(self, m):
        self.menu_audio = m
        m.aboutToShow.connect(lambda: self._fill_tracks(m, "audio"))

    def _fill_sub(self, m):
        self.menu_sub = m
        m.aboutToShow.connect(lambda: self._fill_tracks(m, "sub"))

    def _wire(self):
        c, s, ct = self.canvas, self.sync, self.controls
        c.layoutChanged.connect(self._layout_changed)
        c.doubleClicked.connect(self.toggle_fullscreen)
        c.pixelHovered.connect(self._pixel)
        c.slotsChanged.connect(self._slots_changed)
        c.activeSlotChanged.connect(self._active_changed)
        c.slotPressed.connect(c.set_active_slot)
        c.customContextMenuRequested.connect(self._slot_menu)
        s.changed.connect(self._tick)
        s.ended.connect(self._on_ended)
        ct.layoutRequested.connect(c.set_layout)
        ct.loopModeChanged.connect(self.set_loop_mode)
        ct.timeFormatChanged.connect(self.set_time_format)
        ct.timeline.describe = self._hover_text
        ct.fpsChanged.connect(self.set_seq_fps)
        ct.fullscreenRequested.connect(self.toggle_fullscreen)
        ct.panelToggled.connect(self.set_panel)
        ct.speedChanged.connect(self.set_speed)
        ct.volumeChanged.connect(self._volume)
        ct.muteToggled.connect(self.set_muted)
        self.panel.openRequested.connect(self._open_entry)

    # ================= 설정 =================
    def _load_settings(self):
        q = self.cfg
        g = q.value("geometry")
        if g:
            self.restoreGeometry(g)
        self.sync.set_volume(as_int(q.value("volume"), 100))
        self.sync.set_muted(as_bool(q.value("muted")))
        self.controls.set_volume(self.sync.volume)
        self.controls.set_muted(self.sync.muted)
        self.act_mute.setChecked(self.sync.muted)
        self.set_policy(q.value("seq_policy", "ask"))
        self.set_time_format(str(q.value("time_fmt", timefmt.FORMATS[0])))
        self.set_remaining(as_bool(q.value("time_remaining")))
        self.set_slot_frame(as_bool(q.value("label_frame"), True))
        self.set_osd(as_bool(q.value("osd")))
        self.set_loop_mode(as_int(q.value("loop_mode"), 0))
        self.controls.spin_fps.setValue(float(q.value("seq_fps", 24) or 24))
        self.toggle_labels(as_bool(q.value("labels"), True))
        self.splitter.setSizes([as_int(q.value("panel_width"), 230), 1000])
        self.set_panel(as_bool(q.value("panel"), True))
        self._want_top = as_bool(q.value("always_on_top"))

    def showEvent(self, e):
        super().showEvent(e)
        if getattr(self, "_want_top", False):
            self._want_top = False
            self.set_always_on_top(True)

    def closeEvent(self, e):
        q = self.cfg
        q.setValue("geometry", self.saveGeometry())
        q.setValue("volume", self.sync.volume)
        q.setValue("muted", self.sync.muted)
        q.setValue("seq_policy", self._seq_policy)
        q.setValue("time_fmt", self.controls.time_fmt)
        q.setValue("time_remaining", self.controls.remaining)
        q.setValue("label_frame", self.overlay.show_frames)
        q.setValue("osd", self.overlay.osd)
        q.setValue("loop_mode", self.controls.loop_mode)
        q.setValue("seq_fps", self.controls.spin_fps.value())
        q.setValue("labels", self.overlay.show_labels)
        q.setValue("panel", self.panel.isVisible())
        if self.panel.isVisible():
            q.setValue("panel_width", self.splitter.sizes()[0])
        q.setValue("always_on_top", self.always_on_top)
        q.sync()
        self.canvas.shutdown()
        super().closeEvent(e)

    def set_policy(self, key):
        self._seq_policy = key if key in POLICIES else "ask"
        self.policy_acts[self._seq_policy].setChecked(True)

    # ================= 열기 =================
    def _start_dir(self) -> str:
        return str(self.cfg.value("last_dir", str(Path.home())))

    def open_dialog(self):
        files, _ = QFileDialog.getOpenFileNames(self, tr("dlg.open_file"), self._start_dir(), _media_filter())
        if files:
            self.open_paths(files)

    def open_folder_dialog(self):
        d = QFileDialog.getExistingDirectory(self, tr("dlg.open_folder"), self._start_dir())
        if d:
            self.open_paths([d])

    def _resolve_file(self, p: Path) -> Entry | None:
        """파일 하나 -> 항목. 낱장이 시퀀스의 일부면 설정에 따라 시퀀스로."""
        seq = detect_sequence(p) if classify(p) == "image" else None
        if seq and self._seq_policy != "never":
            use = True
            if self._seq_policy == "ask":
                box = QMessageBox(self)
                box.setWindowTitle(tr("dlg.seq.title"))
                box.setText(tr("dlg.seq.text", label=seq_label(seq), n=seq.count))
                yes = box.addButton(tr("dlg.seq.yes"), QMessageBox.AcceptRole)
                box.addButton(tr("dlg.seq.no"), QMessageBox.RejectRole)
                box.setDefaultButton(yes)
                box.exec()
                use = box.clickedButton() is yes
            if use:
                return Entry(seq.path_for(seq.first), "seq", seq, seq.start_index_of(p))
        return Entry(p, classify(p) if classify(p) != "unknown" else "video")

    def open_paths(self, paths, first_slot: int | None = None):
        """파일·폴더 경로들을 슬롯에 연다. 폴더는 안의 시퀀스·파일을 목록으로."""
        entries: list[Entry] = []
        folder: Path | None = None
        for raw in paths:
            p = Path(raw)
            if p.is_dir():
                es = list_entries(p)
                entries += es
                folder = folder or p
                if len(paths) == 1:
                    self.panel.set_folder(p, es)
            elif p.exists():
                e = self._resolve_file(p)
                if e:
                    entries.append(e)
                    folder = folder or p.parent
            else:
                self.say(tr("say.cannot_open", name=disp(p.name)))
        if not entries:
            return
        if len(paths) == 1 and Path(paths[0]).is_dir():
            entries = entries[:1]  # 폴더 하나: 목록에는 전부 올리고 화면에는 첫 항목만 연다
        if first_slot is None:
            first_slot = self.canvas.active_slot if len(entries) == 1 else 0
        if folder and not (len(paths) == 1 and Path(paths[0]).is_dir()):
            self.panel.set_folder(folder)
        self.cfg.setValue("last_dir", str(folder or Path(paths[0]).parent))
        self._load_entries(entries, first_slot)
        for e in entries[:1]:
            self._add_recent(e.path)

    def _open_entry(self, e: Entry):
        self._load_entries([e], self.canvas.active_slot)
        self._add_recent(e.path)

    def _load_entries(self, entries: list[Entry], first_slot: int):
        c, s = self.canvas, self.sync
        slots = list(range(first_slot, min(MAX_SLOTS, first_slot + len(entries))))
        empty_before = [c.player(i) is None for i in range(MAX_SLOTS)]
        live = [i for i, p in enumerate(c.players()) if p is not None and p.source is not None]
        keep_t = s.time if live and min(live) not in slots else None  # 기준 슬롯이 남으면 같은 시각에 맞춘다
        fps = self.controls.spin_fps.value()
        for slot, e in zip(slots, entries):
            c.load(slot, e.source, fps)
            s.offsets[slot] = 0
        first = entries[0]
        if len(entries) == 1 and first.seq and first.start and keep_t is None:
            self._later(slots[0], lambda n=first.start: s.seek_frame(n))
        elif keep_t is not None:
            self._later(slots[0], lambda t=keep_t: s.seek_time(t))
        n = c.slot_count
        if c.layout == "single" and any(empty_before[i] and i >= 1 for i in slots):
            c.set_layout("side" if n == 2 else "quad")
        s.pause()
        c.set_active_slot(slots[0])
        c.fit()
        self._slots_changed()

    def _later(self, slot: int, fn):
        """슬롯의 영상 정보가 준비된 뒤 한 번 실행(최대 5초 대기)"""
        self._pending.append((slot, fn, time.time() + 5.0, time.time() + 0.3))  # 0.3초는 이전 파일 정보가 남아 있는 구간

    def _run_pending(self):
        keep, due = [], []
        now = time.time()
        for slot, fn, dl, nb in self._pending:
            p = self.canvas.player(slot)
            if p is not None and p.has_media and now >= nb:
                due.append(fn)
            elif p is not None and now < dl:
                keep.append((slot, fn, dl, nb))
        self._pending = keep  # 실행 전에 비운다(실행 중 changed -> _tick 재진입 방지)
        for fn in due:
            fn()

    def step_entry(self, delta: int):
        """선택 슬롯의 이전/다음 파일(시퀀스는 한 항목)"""
        slot = self.canvas.active_slot
        p = self.canvas.player(slot)
        if p is None or p.source is None:
            return
        src = p.source
        parent = src.folder if isinstance(src, Sequence) else Path(src).parent
        if self.panel.folder != parent or self.panel.index_of(src) < 0:
            self.panel.set_folder(parent, list_entries(parent))
        i = self.panel.index_of(src)
        if i < 0 or not self.panel.entries:
            return
        e = self.panel.entries[(i + delta) % len(self.panel.entries)]
        self._load_entries([e], slot)

    # ---- 슬롯 ----
    def clear_slot(self, slot: int):
        self.canvas.clear(slot)
        self.sync.offsets[slot] = 0
        if not any(p is not None for p in self.canvas.players()):
            self.sync.pause()
        self._slots_changed()

    def replace_slot(self, slot: int):
        f, _ = QFileDialog.getOpenFileName(self, tr("dlg.replace", n=slot + 1), self._start_dir(), _media_filter())
        if f:
            self.open_paths([f], slot)

    def nudge(self, d: int):
        slot = self.canvas.active_slot
        if self.canvas.player(slot) is None:
            return
        self.sync.nudge_offset(slot, d)
        self.say(tr("say.nudge", n=slot + 1, off=f"{self.sync.offsets[slot]:+d}"))
        self.overlay.update()

    def _slot_menu(self, pos):
        slot = self.canvas.slot_at(QPointF(pos))
        if slot is None:
            return
        self.canvas.set_active_slot(slot)
        m = QMenu(self)
        m.setToolTipsVisible(True)
        has = self.canvas.player(slot) is not None
        self._act(m, tr("slot.replace", n=slot + 1), lambda: self.replace_slot(slot), tip=AC.tip("replace_slot"))
        a = self._act(m, tr("slot.clear", n=slot + 1), lambda: self.clear_slot(slot), tip=AC.tip("clear_slot"))
        a.setEnabled(has)
        a = self._act(m, AC.BY_ID["offset_reset"].name, lambda: self.sync.set_offset(slot, 0), tip=AC.tip("offset_reset"))
        a.setEnabled(has and self.sync.offsets[slot] != 0)
        m.exec(self.canvas.mapToGlobal(pos))

    # ---- 최근 파일 ----
    def _recent(self) -> list[str]:
        v = self.cfg.value("recent", [])
        return [v] if isinstance(v, str) else list(v or [])

    def _add_recent(self, path):
        r = [p for p in self._recent() if p != str(path)]
        self.cfg.setValue("recent", ([str(path)] + r)[:RECENT_MAX])

    def _fill_recent_items(self):
        m = self.menu_recent
        m.clear()
        rec = [p for p in self._recent() if Path(p).exists()]
        for p in rec:
            self._act(m, disp(Path(p).name), lambda p=p: self.open_paths([p]), tip=disp(p))
        if rec:
            m.addSeparator()
            self._act(m, tr("recent.clear"), lambda: self.cfg.setValue("recent", []), tip=tr("recent.clear.d"))
        else:
            self._act(m, tr("recent.none"), lambda: None, tip=tr("recent.none")).setEnabled(False)

    # ================= 끌어다 놓기 =================
    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls() or e.mimeData().hasFormat(MIME):
            e.acceptProposedAction()

    def _slot_under(self, pos) -> int | None:
        pt = self.canvas.mapFrom(self, pos.toPoint())
        if not self.canvas.rect().contains(pt):
            return None
        return self.canvas.slot_at(QPointF(pt))

    def dragMoveEvent(self, e):
        n = len(e.mimeData().urls()) if e.mimeData().hasUrls() else 0
        self.overlay.set_drop_slot(self._slot_under(e.position()) if n <= 1 else None)
        e.acceptProposedAction()

    def dragLeaveEvent(self, e):
        self.overlay.set_drop_slot(None)

    def dropEvent(self, e):
        self.overlay.set_drop_slot(None)
        slot = self._slot_under(e.position())
        md = e.mimeData()
        if md.hasFormat(MIME):
            import json
            es = [self.panel.entries[i] for i in json.loads(bytes(md.data(MIME)).decode())]
            if es:
                self._load_entries(es, (slot if slot is not None else self.canvas.active_slot) if len(es) == 1 else 0)
                self._add_recent(es[0].path)
            e.acceptProposedAction()
            return
        paths = [u.toLocalFile() for u in md.urls() if u.isLocalFile()]
        if not paths:
            return
        single_file = len(paths) == 1 and not Path(paths[0]).is_dir()
        self.open_paths(paths, slot if (single_file and slot is not None) else None if single_file else 0)
        e.acceptProposedAction()

    # ================= 표시 갱신 =================
    def eventFilter(self, obj, ev):
        if obj is self.canvas and ev.type() == QEvent.Resize:
            self.overlay.setGeometry(self.canvas.rect())
            self.overlay.raise_()
        elif obj is self.canvas and ev.type() == QEvent.ToolTip:
            slot = self.overlay.pill_at(QPointF(ev.pos()))
            if slot is None:
                QToolTip.hideText()
            else:
                QToolTip.showText(ev.globalPos(), AC.tip("slot_label") + f"<div>{html.escape(self.overlay.slot_text(slot))}</div>", self.canvas)
            return True
        return super().eventFilter(obj, ev)

    def say(self, msg: str):
        self.st_msg.setText(msg)
        QTimer.singleShot(4000, lambda m=msg: self.st_msg.setText("") if self.st_msg.text() == m else None)

    def _layout_changed(self, name):
        self.controls.set_layout_checked(name)
        self.layout_acts[name].setChecked(True)
        self.overlay.update()

    def _active_changed(self, slot):
        self.sync.set_audio_slot(slot)
        self._update_title()
        self.overlay.update()

    def _slots_changed(self):
        for i, p in enumerate(self.canvas.players()):
            if p is not None:
                self.sync.apply_new_player(i)
        ref = self._ref()
        self._missing = []
        if ref is not None and isinstance(ref.source, Sequence):
            self._missing = [n - ref.source.first for n in ref.source.missing]
        self.panel.mark_current([p.source for p in self.canvas.players() if p is not None and p.source])
        self.sync.set_audio_slot(self.canvas.active_slot)
        self._update_title()
        self.overlay.update()

    def _update_title(self):
        p = self.canvas.player(self.canvas.active_slot)
        name = (seq_label(p.source) if isinstance(p.source, Sequence) else p.title) if p and p.source else ""
        self.setWindowTitle(f"{name} — OneView" if name else "OneView")

    def _ref(self):
        """시간·프레임 표시의 기준 플레이어(불러온 첫 슬롯)"""
        return next((p for p in self.canvas.players() if p is not None and p.source is not None), None)

    def _pixel(self, info):
        self._pix = info
        self._status()

    def _tick(self):
        if not hasattr(self, "_missing"):
            return
        self._run_pending()
        s, ct = self.sync, self.controls
        ps = [p for p in self.canvas.players() if p is not None and p.source is not None]
        still = self._is_still()
        ct.set_mode(still, any(isinstance(p.source, Sequence) for p in ps))
        ct.set_playing(s.playing)
        ct.set_speed(s.speed)
        n = s.frame_count
        fr = min(s.frame, max(0, n - 1))
        fps = s.fps
        ab = tuple(None if t is None else round(t * fps) for t in s.ab)
        ct.timeline.set_state(0 if still else n, fr, ab, self._missing)
        ref = self._ref()
        first = self._first_number()
        base = first if first is not None else 1
        if still or not ps:
            cur = tot = timefmt.DASH
        else:
            cur, tot = timefmt.position(fr, n, fps, first, ct.time_fmt, ct.remaining)
        ct.lbl_cur.setText(cur)
        ct.lbl_tot.setText(tot)
        ct.timeline.set_scale(fps, first)
        self._frame_text = f"{base + fr} / {base + n - 1}" if ps and not still else ""
        self.overlay.osd_text = self._osd_text(fr, n, fps, first) if (self.overlay.osd and ps and not still) else ""
        self._status()
        key = (self.canvas.layout, self.canvas.active_slot, self.canvas.wipe_pos, self.canvas.size().toTuple(),
               tuple(self.overlay.slot_text(i) for i in range(MAX_SLOTS)), self.overlay.show_labels,
               self.overlay.osd_text, self.overlay.show_frames)
        if key != self._ovl_key:
            self._ovl_key = key
            self.overlay.update()

    def _status(self):
        c = self.canvas
        self.st_zoom.setText(f"{c.zoom_percent:.0f}%")
        p = c.player(c.active_slot) or self._ref()
        w, h = p.size if p else (0, 0)
        self.st_res.setText(f"{w}×{h}" if w else "")
        still = bool(p) and p.has_media and p.frame_count <= 1
        self.st_fps.setText(f"{p.fps:g} fps" if p and p.source is not None and not still else "")
        self.st_frame.setText(getattr(self, "_frame_text", ""))
        if self._pix:
            r, g, b, a = (round(v * 255) for v in self._pix["rgba"])
            self.st_pix.setText(f"{self._pix['slot'] + 1}  ({self._pix['x']}, {self._pix['y']})   "
                                f"RGBA {r} {g} {b} {a}")
        else:
            self.st_pix.setText("")

    # ================= 재생 조작 =================
    def seek_end(self):
        self.sync.seek_time(max(0.0, self.sync.duration - 1.0 / self.sync.fps))

    def set_speed(self, v: float):
        self.sync.set_speed(v)
        self.controls.set_speed(v)
        self.say(tr("say.speed", v=f"{self.sync.speed:g}"))

    def speed_step(self, d: int):
        i = min(range(len(SPEEDS)), key=lambda j: abs(SPEEDS[j] - self.sync.speed))
        self.set_speed(SPEEDS[max(0, min(len(SPEEDS) - 1, i + d))])

    def mark_ab(self, which: str):
        s = self.sync
        a, b = s.ab
        t = s.time
        if which == "a":
            s.set_ab(t, b if (b is not None and b > t) else None)
        else:
            s.set_ab(a if (a is not None and a < t) else None, t)
        self.say(tr("say.ab_a" if which == "a" else "say.ab_b", tc=theme.fmt_tc(round(t * s.fps), s.fps)))

    def set_loop_mode(self, m: int):
        """0 없음 / 1 한 개 / 2 전체(폴더 다음 파일로)"""
        m = max(0, min(2, int(m)))
        self.controls.set_loop_mode(m)
        self.loop_acts[m].setChecked(True)
        self.sync.set_loop(m == 1)

    def _on_ended(self):
        if self.controls.loop_mode == 2:
            self.step_entry(1)
            self.sync.play()

    def toggle_mute(self):
        self.set_muted(not self.sync.muted)

    def set_muted(self, on: bool):
        self.sync.set_muted(on)
        self.controls.set_muted(on)
        self.act_mute.setChecked(on)

    def _volume(self, v: int):
        self.sync.set_volume(v)
        if v > 0 and self.sync.muted:
            self.set_muted(False)

    def set_time_format(self, fmt: str):
        self.controls.set_time_format(fmt)
        self.fmt_acts[self.controls.time_fmt].setChecked(True)
        self._tick()

    def set_remaining(self, on: bool):
        self.controls.set_remaining(on)
        self.act_remaining.setChecked(bool(on))
        self._tick()

    def set_slot_frame(self, on: bool):
        self.overlay.show_frames = bool(on)
        self.act_slot_frame.setChecked(bool(on))
        self._ovl_key = None
        self._tick()

    def set_osd(self, on: bool):
        self.overlay.osd = bool(on)
        self.act_osd.setChecked(bool(on))
        self._ovl_key = None
        self._tick()

    def _first_number(self):
        """기준 슬롯이 시퀀스면 첫 파일 번호(예: 1001), 아니면 None"""
        ref = self._ref()
        return ref.source.first if ref is not None and isinstance(ref.source, Sequence) else None

    def _hover_text(self, fr: int) -> str:
        t, tc, f = timefmt.hover(fr, self.sync.frame_count, self.sync.fps, self._first_number())
        return tr("hover.text", time=t, tc=tc, n=f)

    def _osd_text(self, fr, n, fps, first) -> str:
        t, _tc, f = timefmt.hover(fr, n, fps, first)
        return f"{t}\n{tr('osd.frame', n=f)}"

    def set_seq_fps(self, v: float):
        """시퀀스 슬롯을 새 fps 로 다시 불러오되 현재 프레임을 유지"""
        v = max(1.0, min(120.0, float(v)))
        seqs = [(i, p.source) for i, p in enumerate(self.canvas.players()) if p is not None and isinstance(p.source, Sequence)]
        if not seqs:
            return
        fr = self.sync.frame
        was = self.sync.playing
        for i, src in seqs:
            self.canvas.load(i, src, v)
        self.sync.pause()
        ref_slot = min(i for i, p in enumerate(self.canvas.players()) if p is not None and p.source is not None)

        def restore():
            self.sync.seek_frame(fr)
            if was:
                self.sync.play()

        self._later(ref_slot, restore)
        self.say(tr("say.seqfps", v=f"{v:g}"))

    # ---- 보기 ----
    def set_channel(self, key: str):
        self.canvas.set_channel(key)
        self.ch_acts[key].setChecked(True)
        self.controls.color_popup.sync_from_canvas()
        self.say(tr("say.channel", name=AC.BY_ID[f"ch_{key}"].name))

    def reset_color(self):
        self.canvas.reset_color()
        self.controls.color_popup.sync_from_canvas()
        self.ch_acts[self.canvas.channel].setChecked(True)

    def toggle_labels(self, on=None):
        on = (not self.overlay.show_labels) if on is None else bool(on)
        self.overlay.show_labels = bool(on)
        self.act_labels.setChecked(bool(on))
        self.overlay.update()

    def set_panel(self, on: bool):
        self.panel.setVisible(bool(on))
        self.act_panel.setChecked(bool(on))
        self.controls.b_panel.blockSignals(True)
        self.controls.b_panel.setChecked(bool(on))
        self.controls.b_panel.blockSignals(False)

    def toggle_fullscreen(self):
        if self.isFullScreen():
            self.showNormal()
            for w in self._fs_hidden:
                w.show()
            self._fs_hidden = []
        else:
            self._fs_hidden = [w for w in (self.menuBar(), self.panel, self.statusbar) if w.isVisible()]
            for w in self._fs_hidden:
                w.hide()
            self.showFullScreen()
        self.act_full.setChecked(self.isFullScreen())

    @property
    def always_on_top(self) -> bool:
        h = self.windowHandle()
        return bool(h and (h.flags() & Qt.WindowStaysOnTopHint))

    def set_always_on_top(self, on: bool):
        # QWidget.setWindowFlags 는 창을 다시 만들어 GL 컨텍스트를 잃는다 -> QWindow 쪽에서 바꾼다
        h = self.windowHandle()
        if h:
            h.setFlag(Qt.WindowStaysOnTopHint, bool(on))
        self.act_top.setChecked(self.always_on_top)

    def show_shortcuts(self):
        ShortcutsDialog(self).exec()

    # ---- 스크린샷 ----
    def screenshot_dir(self) -> Path:
        d = self.cfg.value("screenshot_dir") or str(Path.home() / "Pictures" / "OneView")
        return Path(d)

    def choose_screenshot_dir(self):
        d = QFileDialog.getExistingDirectory(self, tr("dlg.shotdir"), str(self.screenshot_dir().parent))
        if d:
            self.cfg.setValue("screenshot_dir", d)
            self.say(tr("say.shotdir", path=d))

    def save_screenshot(self, path=None) -> Path | None:
        """현재 합성 화면(라벨 제외)을 PNG 로 저장. path 가 없으면 스크린샷 폴더에 시각 이름으로."""
        img: QImage = self.canvas.grabFramebuffer()
        if path is None:
            d = self.screenshot_dir()
            d.mkdir(parents=True, exist_ok=True)
            path = d / f"oneview_{datetime.now():%Y%m%d_%H%M%S}.png"
        path = Path(path)
        if img.isNull() or not img.save(str(path), "PNG"):
            self.say(tr("say.shot_fail"))
            return None
        self.say(tr("say.saved", path=path))
        return path

    # ---- 트랙·자막 ----
    def _fill_tracks(self, menu: QMenu, kind: str):
        menu.clear()
        p = self.canvas.player(self.canvas.active_slot)
        tracks = p.tracks(kind) if p else []
        if not tracks:
            self._act(menu, tr("recent.none"), lambda: None, tip=tr("recent.none")).setEnabled(False)
            return
        grp = QActionGroup(menu)
        a = self._act(menu, tr("track.off"), lambda: p.select_track(kind, None), checkable=True,
                      checked=not any(t["selected"] for t in tracks), group=grp)
        for t in tracks:
            label = f"{t['id']}  " + "  ".join(x for x in (t["lang"], t["title"]) if x)
            self._act(menu, label.strip(), lambda tid=t["id"]: p.select_track(kind, tid), checkable=True,
                      checked=t["selected"], group=grp)

    def load_subtitle(self):
        p = self.canvas.player(self.canvas.active_slot)
        if p is None:
            self.say(tr("say.empty_slot"))
            return
        f, _ = QFileDialog.getOpenFileName(self, tr("dlg.sub"), self._start_dir(), f"{tr('filter.sub')} ({SUB_EXT});;{tr('filter.all')} (*)")
        if f:
            p.add_subtitle(f)
            self.say(tr("say.sub", name=disp(Path(f).name)))

    # ================= 단축키 =================
    def _keys_changed(self):
        if hasattr(self, "qact"):
            self._refresh_actions()
            self.controls.retranslate()
            self.panel.retranslate()
            KM.save(self.cfg)

    def _is_still(self) -> bool:
        ps = [p for p in self.canvas.players() if p is not None and p.source is not None]
        return bool(ps) and all(p.has_media and p.frame_count <= 1 for p in ps)

    def keyPressEvent(self, e):
        k = AC.event_key(e)
        a = KM.lookup(AC.event_strings(k, e.modifiers()), self._is_still())
        if a is None or a.cb is None:
            return super().keyPressEvent(e)
        a.cb(self)
        e.accept()
        self._status()

    def next_channel(self) -> str:
        keys = list(CHANNEL_NAMES)
        return keys[(keys.index(self.canvas.channel) + 1) % len(keys)]

    def vol_step(self, d: int):
        v = max(0, min(100, self.sync.volume + d))
        self.controls.set_volume(v)
        self._volume(v)
        self.say(tr("say.volume", v=v))

    def show_settings(self):
        from .prefs import SettingsDialog

        self._prefs = SettingsDialog(self)
        self._prefs.exec()

    def set_language(self, setting: str):
        """언어를 바꾸고 화면 문구를 즉시 다시 만든다(메뉴·버튼·풍선·목록 머리·라벨)."""
        self.cfg.setValue("lang", setting)
        i18n.set_language(setting)
        self._build_menus()
        self._sync_menu_state()
        self.controls.retranslate()
        self.panel.retranslate()
        self._update_title()
        self.overlay.update()
        self._tick()

    def show_key_settings(self):
        from .keysettings import KeySettingsDialog

        self._ks = KeySettingsDialog(self, save=lambda: KM.save(self.cfg))
        self._ks.exec()

    def show_about(self):
        QMessageBox.about(self, "OneView", tr("about.text"))
