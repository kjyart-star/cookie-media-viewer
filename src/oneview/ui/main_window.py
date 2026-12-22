"""메인 창: 캔버스 + 파일 목록 + 하단 조작 막대 + 메뉴·단축키·설정."""
from __future__ import annotations

import time
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QEvent, QPointF, Qt, QTimer
from PySide6.QtGui import QAction, QActionGroup, QImage
from PySide6.QtWidgets import (
    QApplication, QFileDialog, QHBoxLayout, QLabel, QMainWindow, QMenu, QMessageBox, QPushButton,
    QSplitter, QVBoxLayout, QWidget,
)

from .. import media
from ..canvas import CHANNEL_NAMES, LAYOUTS, MAX_SLOTS, Canvas
from ..media import Sequence, classify, detect_sequence, disp
from ..sync import SyncController
from . import theme
from .controls import SPEEDS, ControlBar
from .dialogs import ShortcutsDialog
from .entries import Entry, list_entries, seq_label
from .filepanel import MIME, FilePanel
from .overlay import SlotOverlay
from .settings import as_bool, as_int, make_settings

SEEK_SMALL = 5.0
SEEK_BIG = 60.0
RECENT_MAX = 10
POLICIES = {"always": "항상", "ask": "묻기", "never": "안 함"}
SUB_EXT = "*.srt *.ass *.ssa *.vtt *.sub"


def _media_filter() -> str:
    exts = sorted(media.VIDEO_EXT | media.IMAGE_EXT | media.AUDIO_EXT)
    return "미디어 (" + " ".join(f"*.{e}" for e in exts) + ");;모든 파일 (*)"


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("OneView")
        self.setAcceptDrops(True)
        self.setStyleSheet(theme.QSS)
        self.cfg = make_settings()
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

        self._build_menus()
        self._build_keys()
        self._wire()
        self._load_settings()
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

    def _act(self, menu: QMenu, text: str, fn, keys: str = "", checkable=False, checked=False, group=None):
        a = QAction(text + (f"\t{keys}" if keys else ""), self)
        a.setCheckable(checkable)
        if checkable:
            a.setChecked(checked)
        if group:
            group.addAction(a)
        a.triggered.connect(lambda _c=False: fn())
        menu.addAction(a)
        return a

    def _build_menus(self):
        mb = self.menuBar()
        mb.setNativeMenuBar(False)  # 맥·윈도우에서 같은 모습
        c, s = self.canvas, self.sync

        m = mb.addMenu("파일")
        self._act(m, "열기…", self.open_dialog, "Ctrl+O")
        self._act(m, "폴더 열기…", self.open_folder_dialog)
        self.menu_recent = m.addMenu("최근 파일")
        self.menu_recent.aboutToShow.connect(self._fill_recent)
        m.addSeparator()
        mp = m.addMenu("낱장 열 때 시퀀스로")
        self.policy_group = QActionGroup(self)
        self.policy_acts = {}
        for key, name in POLICIES.items():
            self.policy_acts[key] = self._act(mp, name, lambda k=key: self.set_policy(k), checkable=True,
                                              group=self.policy_group)
        m.addSeparator()
        self._act(m, "스크린샷 저장", self.save_screenshot, "Ctrl+S")
        self._act(m, "스크린샷 폴더 지정…", self.choose_screenshot_dir)
        m.addSeparator()
        self._act(m, "종료", self.close, "Ctrl+Q")

        m = mb.addMenu("재생")
        self._act(m, "재생 / 정지", s.toggle, "Space")
        self._act(m, "역재생", lambda: s.jkl(-1), "J")
        self._act(m, "재생 (반복 누르면 배속)", lambda: s.jkl(1), "L")
        self._act(m, "정지", s.pause, "K")
        m.addSeparator()
        self._act(m, "한 프레임 앞", lambda: s.step(1), "→")
        self._act(m, "한 프레임 뒤", lambda: s.step(-1), "←")
        self._act(m, "5초 앞", lambda: s.seek_relative(SEEK_SMALL), "Shift+→")
        self._act(m, "5초 뒤", lambda: s.seek_relative(-SEEK_SMALL), "Shift+←")
        self._act(m, "처음", lambda: s.seek_time(0.0), "Home")
        self._act(m, "끝", self._seek_end, "End")
        m.addSeparator()
        ms = m.addMenu("배속")
        for v in SPEEDS:
            self._act(ms, f"{v:g}x", lambda v=v: self.set_speed(v))
        self._act(m, "배속 올림", lambda: self._speed_step(1), "]")
        self._act(m, "배속 내림", lambda: self._speed_step(-1), "[")
        self._act(m, "배속 1x", lambda: self.set_speed(1.0), "Backspace")
        ml = m.addMenu("반복")
        self.loop_group = QActionGroup(self)
        self.loop_acts = []
        for i, name in enumerate(("없음", "한 개", "전체")):
            self.loop_acts.append(self._act(ml, name, lambda i=i: self.set_loop_mode(i), checkable=True,
                                            group=self.loop_group))
        m.addSeparator()
        self._act(m, "A-B 시작", lambda: self.mark_ab("a"), "I")
        self._act(m, "A-B 끝", lambda: self.mark_ab("b"), "O")
        self._act(m, "A-B 해제", s.clear_ab, "P")
        m.addSeparator()
        self.act_mute = self._act(m, "음소거", self.toggle_mute, "M", checkable=True)
        self.menu_audio = m.addMenu("오디오 트랙")
        self.menu_audio.aboutToShow.connect(lambda: self._fill_tracks(self.menu_audio, "audio"))
        self.menu_sub = m.addMenu("자막 트랙")
        self.menu_sub.aboutToShow.connect(lambda: self._fill_tracks(self.menu_sub, "sub"))
        self._act(m, "외부 자막 불러오기…", self.load_subtitle)
        m.addSeparator()
        self._act(m, "이전 파일", lambda: self.step_entry(-1), "PageUp")
        self._act(m, "다음 파일", lambda: self.step_entry(1), "PageDown")

        m = mb.addMenu("보기")
        self._act(m, "화면 맞춤", c.fit, "F")
        self._act(m, "100%", c.actual_size, "1")
        self._act(m, "확대", lambda: c.zoom_by(1.25), "+")
        self._act(m, "축소", lambda: c.zoom_by(1 / 1.25), "-")
        m.addSeparator()
        self._act(m, "시계 방향 회전", lambda: c.rotate(1), "R")
        self._act(m, "반시계 방향 회전", lambda: c.rotate(-1), "Shift+R")
        self._act(m, "좌우 뒤집기", c.flip_horizontal, "H")
        self._act(m, "상하 뒤집기", c.flip_vertical, "V")
        mc = m.addMenu("채널")
        self.ch_group = QActionGroup(self)
        self.ch_acts = {}
        for key, name in CHANNEL_NAMES.items():
            self.ch_acts[key] = self._act(mc, name, lambda k=key: self.set_channel(k), "C" if key == "rgb" else "",
                                          checkable=True, group=self.ch_group)
        self._act(m, "노출·감마 초기화", self._reset_color)
        m.addSeparator()
        self.act_labels = self._act(m, "슬롯 라벨 표시", self.toggle_labels, checkable=True, checked=True)
        self.act_panel = self._act(m, "파일 목록", lambda: self.set_panel(not self.panel.isVisible()), "Ctrl+B",
                                   checkable=True)
        self.act_frames = self._act(m, "프레임 번호로 표시", lambda: self.set_frame_mode(not self.controls.frame_mode),
                                    checkable=True)
        m.addSeparator()
        self.act_full = self._act(m, "전체 화면", self.toggle_fullscreen, "Enter", checkable=True)
        self.act_top = self._act(m, "항상 위", lambda: self.set_always_on_top(not self.always_on_top), checkable=True)

        m = mb.addMenu("비교")
        self.layout_group = QActionGroup(self)
        self.layout_acts = {}
        hint = {"side": "S", "quad": "G", "wipe": "W", "diff": "D", "overlay": "Tab"}
        for key, name in LAYOUTS.items():
            self.layout_acts[key] = self._act(m, name, lambda k=key: c.set_layout(k), hint.get(key, ""),
                                              checkable=True, group=self.layout_group)
        m.addSeparator()
        self._act(m, "와이프 가로 / 세로", c.toggle_wipe_orientation)
        self.act_sync = self._act(m, "확대·이동 동기", lambda: c.set_sync_view(not c.sync_view), checkable=True,
                                  checked=True)
        m.addSeparator()
        for i in range(MAX_SLOTS):
            self._act(m, f"슬롯 {i + 1} 선택", lambda i=i: c.set_active_slot(i), f"Ctrl+{i + 1}")
        self._act(m, "선택 슬롯 오프셋 -1프레임", lambda: self.nudge(-1), ",")
        self._act(m, "선택 슬롯 오프셋 +1프레임", lambda: self.nudge(1), ".")
        self._act(m, "선택 슬롯 오프셋 초기화", lambda: self.sync.set_offset(c.active_slot, 0))
        m.addSeparator()
        self._act(m, "선택 슬롯 바꾸기…", lambda: self.replace_slot(c.active_slot))
        self._act(m, "선택 슬롯 비우기", lambda: self.clear_slot(c.active_slot))

        m = mb.addMenu("도움말")
        self._act(m, "단축키 목록", self.show_shortcuts)
        self._act(m, "OneView 정보", lambda: QMessageBox.about(
            self, "OneView", "OneView 0.1\n영상·이미지·시퀀스 통합 비교 뷰어"))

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
        ct.timeModeChanged.connect(self.set_frame_mode)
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
        self.set_frame_mode(as_bool(q.value("frame_mode")))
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
        q.setValue("frame_mode", self.controls.frame_mode)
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
        files, _ = QFileDialog.getOpenFileNames(self, "파일 열기", self._start_dir(), _media_filter())
        if files:
            self.open_paths(files)

    def open_folder_dialog(self):
        d = QFileDialog.getExistingDirectory(self, "폴더 열기", self._start_dir())
        if d:
            self.open_paths([d])

    def _resolve_file(self, p: Path) -> Entry | None:
        """파일 하나 -> 항목. 낱장이 시퀀스의 일부면 설정에 따라 시퀀스로."""
        seq = detect_sequence(p) if classify(p) == "image" else None
        if seq and self._seq_policy != "never":
            use = True
            if self._seq_policy == "ask":
                box = QMessageBox(self)
                box.setWindowTitle("시퀀스")
                box.setText(f"{seq_label(seq)}  ({seq.count}장)\n같은 폴더의 시퀀스로 열까요?")
                yes = box.addButton("시퀀스로 열기", QMessageBox.AcceptRole)
                box.addButton("낱장으로 열기", QMessageBox.RejectRole)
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
                self.say(f"열 수 없음: {disp(p.name)}")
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
        f, _ = QFileDialog.getOpenFileName(self, f"슬롯 {slot + 1} 바꾸기", self._start_dir(), _media_filter())
        if f:
            self.open_paths([f], slot)

    def nudge(self, d: int):
        slot = self.canvas.active_slot
        if self.canvas.player(slot) is None:
            return
        self.sync.nudge_offset(slot, d)
        self.say(f"슬롯 {slot + 1} 오프셋 {self.sync.offsets[slot]:+d}프레임")
        self.overlay.update()

    def _slot_menu(self, pos):
        slot = self.canvas.slot_at(QPointF(pos))
        if slot is None:
            return
        self.canvas.set_active_slot(slot)
        m = QMenu(self)
        has = self.canvas.player(slot) is not None
        self._act(m, f"슬롯 {slot + 1} 바꾸기…", lambda: self.replace_slot(slot))
        a = self._act(m, f"슬롯 {slot + 1} 비우기", lambda: self.clear_slot(slot))
        a.setEnabled(has)
        a = self._act(m, "오프셋 초기화", lambda: self.sync.set_offset(slot, 0))
        a.setEnabled(has and self.sync.offsets[slot] != 0)
        m.exec(self.canvas.mapToGlobal(pos))

    # ---- 최근 파일 ----
    def _recent(self) -> list[str]:
        v = self.cfg.value("recent", [])
        return [v] if isinstance(v, str) else list(v or [])

    def _add_recent(self, path):
        r = [p for p in self._recent() if p != str(path)]
        self.cfg.setValue("recent", ([str(path)] + r)[:RECENT_MAX])

    def _fill_recent(self):
        m = self.menu_recent
        m.clear()
        rec = [p for p in self._recent() if Path(p).exists()]
        for p in rec:
            self._act(m, disp(Path(p).name), lambda p=p: self.open_paths([p]))
        if rec:
            m.addSeparator()
            self._act(m, "목록 지우기", lambda: self.cfg.setValue("recent", []))
        else:
            m.addAction("(없음)").setEnabled(False)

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
        still = bool(ps) and all(p.has_media and p.frame_count <= 1 for p in ps)
        ct.set_mode(still, any(isinstance(p.source, Sequence) for p in ps))
        ct.set_playing(s.playing)
        ct.set_speed(s.speed)
        n = s.frame_count
        fr = min(s.frame, max(0, n - 1))
        fps = s.fps
        ab = tuple(None if t is None else round(t * fps) for t in s.ab)
        ct.timeline.set_state(0 if still else n, fr, ab, self._missing)
        ref = self._ref()
        base = ref.source.first if ref is not None and isinstance(ref.source, Sequence) else 1
        if still or not ps:
            cur = tot = "—"
        elif ct.frame_mode:
            cur, tot = str(base + fr), str(base + n - 1)
        else:
            cur, tot = theme.fmt_tc(fr, fps), theme.fmt_tc(n, fps)
        ct.lbl_cur.setText(cur)
        ct.lbl_tot.setText(tot)
        self._frame_text = f"{base + fr} / {base + n - 1}" if ps and not still else ""
        self._status()
        key = (self.canvas.layout, self.canvas.active_slot, self.canvas.wipe_pos, self.canvas.size().toTuple(),
               tuple(self.overlay.slot_text(i) for i in range(MAX_SLOTS)), self.overlay.show_labels)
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
    def _seek_end(self):
        self.sync.seek_time(max(0.0, self.sync.duration - 1.0 / self.sync.fps))

    def set_speed(self, v: float):
        self.sync.set_speed(v)
        self.controls.set_speed(v)
        self.say(f"배속 {self.sync.speed:g}x")

    def _speed_step(self, d: int):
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
        self.say("A-B 구간 " + ("시작" if which == "a" else "끝") + f" {theme.fmt_tc(round(t * s.fps), s.fps)}")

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

    def set_frame_mode(self, on: bool):
        self.controls.set_frame_mode(on)
        self.act_frames.setChecked(on)
        self._tick()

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
        self.say(f"시퀀스 {v:g} fps")

    # ---- 보기 ----
    def set_channel(self, key: str):
        self.canvas.set_channel(key)
        self.ch_acts[key].setChecked(True)
        self.controls.color_popup.sync_from_canvas()
        self.say(f"채널 {CHANNEL_NAMES[key]}")

    def _reset_color(self):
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
        d = QFileDialog.getExistingDirectory(self, "스크린샷 폴더", str(self.screenshot_dir().parent))
        if d:
            self.cfg.setValue("screenshot_dir", d)
            self.say(f"스크린샷 폴더: {d}")

    def save_screenshot(self, path=None) -> Path | None:
        """현재 합성 화면(라벨 제외)을 PNG 로 저장. path 가 없으면 스크린샷 폴더에 시각 이름으로."""
        img: QImage = self.canvas.grabFramebuffer()
        if path is None:
            d = self.screenshot_dir()
            d.mkdir(parents=True, exist_ok=True)
            path = d / f"oneview_{datetime.now():%Y%m%d_%H%M%S}.png"
        path = Path(path)
        if img.isNull() or not img.save(str(path), "PNG"):
            self.say("스크린샷 저장 실패")
            return None
        self.say(f"저장: {path}")
        return path

    # ---- 트랙·자막 ----
    def _fill_tracks(self, menu: QMenu, kind: str):
        menu.clear()
        p = self.canvas.player(self.canvas.active_slot)
        tracks = p.tracks(kind) if p else []
        if not tracks:
            menu.addAction("(없음)").setEnabled(False)
            return
        grp = QActionGroup(menu)
        a = self._act(menu, "끔", lambda: p.select_track(kind, None), checkable=True,
                      checked=not any(t["selected"] for t in tracks), group=grp)
        for t in tracks:
            label = f"{t['id']}  " + "  ".join(x for x in (t["lang"], t["title"]) if x)
            self._act(menu, label.strip(), lambda tid=t["id"]: p.select_track(kind, tid), checkable=True,
                      checked=t["selected"], group=grp)

    def load_subtitle(self):
        p = self.canvas.player(self.canvas.active_slot)
        if p is None:
            self.say("선택한 슬롯이 비어 있음")
            return
        f, _ = QFileDialog.getOpenFileName(self, "자막 불러오기", self._start_dir(), f"자막 ({SUB_EXT});;모든 파일 (*)")
        if f:
            p.add_subtitle(f)
            self.say(f"자막: {disp(Path(f).name)}")

    # ================= 단축키 =================
    def _build_keys(self):
        c, s = self.canvas, self.sync
        K = Qt
        # (키, ctrl, shift 또는 None=무관) -> 함수
        self._keys = {}

        def bind(key, fn, ctrl=False, shift=None):
            self._keys[(key, ctrl, shift)] = fn

        bind(K.Key_Space, s.toggle)
        bind(K.Key_Left, lambda: s.step(-1), shift=False)
        bind(K.Key_Right, lambda: s.step(1), shift=False)
        bind(K.Key_Left, lambda: s.seek_relative(-SEEK_SMALL), shift=True)
        bind(K.Key_Right, lambda: s.seek_relative(SEEK_SMALL), shift=True)
        bind(K.Key_Up, lambda: s.seek_relative(SEEK_BIG))
        bind(K.Key_Down, lambda: s.seek_relative(-SEEK_BIG))
        bind(K.Key_Home, lambda: s.seek_time(0.0))
        bind(K.Key_End, self._seek_end)
        bind(K.Key_J, lambda: s.jkl(-1))
        bind(K.Key_K, s.pause)
        bind(K.Key_L, lambda: s.jkl(1))
        bind(K.Key_BracketLeft, lambda: self._speed_step(-1))
        bind(K.Key_BracketRight, lambda: self._speed_step(1))
        bind(K.Key_Backspace, lambda: self.set_speed(1.0))
        bind(K.Key_I, lambda: self.mark_ab("a"))
        bind(K.Key_O, lambda: self.mark_ab("b"))
        bind(K.Key_P, s.clear_ab)
        bind(K.Key_M, self.toggle_mute)
        bind(K.Key_F, c.fit)
        bind(K.Key_1, c.actual_size)
        bind(K.Key_Plus, lambda: c.zoom_by(1.25))
        bind(K.Key_Equal, lambda: c.zoom_by(1.25))
        bind(K.Key_Minus, lambda: c.zoom_by(1 / 1.25))
        bind(K.Key_Return, self.toggle_fullscreen)
        bind(K.Key_Enter, self.toggle_fullscreen)
        bind(K.Key_Escape, lambda: self.toggle_fullscreen() if self.isFullScreen() else None)
        bind(K.Key_PageUp, lambda: self.step_entry(-1))
        bind(K.Key_PageDown, lambda: self.step_entry(1))
        bind(K.Key_Tab, c.toggle_ab)
        bind(K.Key_W, lambda: c.toggle_wipe_orientation() if c.layout == "wipe" else c.set_layout("wipe"))
        bind(K.Key_D, lambda: c.set_layout("diff"))
        bind(K.Key_G, lambda: c.set_layout("quad"))
        bind(K.Key_S, lambda: c.set_layout("side"))
        bind(K.Key_R, lambda: c.rotate(1), shift=False)
        bind(K.Key_R, lambda: c.rotate(-1), shift=True)
        bind(K.Key_H, c.flip_horizontal)
        bind(K.Key_V, c.flip_vertical)
        bind(K.Key_C, lambda: self.set_channel(self._next_channel()))
        bind(K.Key_Comma, lambda: self.nudge(-1))
        bind(K.Key_Period, lambda: self.nudge(1))
        bind(K.Key_O, self.open_dialog, ctrl=True)
        bind(K.Key_S, self.save_screenshot, ctrl=True)
        bind(K.Key_B, lambda: self.set_panel(not self.panel.isVisible()), ctrl=True)
        bind(K.Key_Q, self.close, ctrl=True)
        for i, k in enumerate((K.Key_1, K.Key_2, K.Key_3, K.Key_4)):
            bind(k, lambda i=i: c.set_active_slot(i), ctrl=True)

    def _next_channel(self) -> str:
        keys = list(CHANNEL_NAMES)
        return keys[(keys.index(self.canvas.channel) + 1) % len(keys)]

    def keyPressEvent(self, e):
        mod = e.modifiers()
        ctrl = bool(mod & (Qt.ControlModifier | Qt.MetaModifier))
        shift = bool(mod & Qt.ShiftModifier)
        fn = self._keys.get((e.key(), ctrl, shift)) or self._keys.get((e.key(), ctrl, None))
        if fn is None:
            return super().keyPressEvent(e)
        fn()
        e.accept()
        self._status()
