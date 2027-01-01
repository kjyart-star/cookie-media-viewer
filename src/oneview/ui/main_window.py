"""메인 창: 캔버스 + 파일 목록 + 하단 조작 막대 + 메뉴·단축키·설정."""
from __future__ import annotations

import html
import sys
import time
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt, QTimer, QUrl
from PySide6.QtCore import QMimeData
from PySide6.QtGui import QAction, QActionGroup, QColor, QCursor, QDesktopServices, QDrag, QGuiApplication, QImage, QPalette, QPixmap
from PySide6.QtWidgets import (
    QButtonGroup, QToolButton, QApplication, QFileDialog, QInputDialog, QToolTip, QHBoxLayout, QLabel, QMainWindow, QMenu, QMessageBox,
    QPushButton, QSplitter, QStackedWidget, QVBoxLayout, QWidget,
    QAbstractSpinBox, QComboBox, QLineEdit, QPlainTextEdit, QTextEdit,
)

from .. import app_version, media
from ..canvas import CHANNEL_NAMES, LAYOUTS, MAX_SLOTS, Canvas
from ..media import Sequence, classify, detect_sequence, disp
from ..sync import SyncController
from . import theme
from . import actions as AC
from .actions import KM, Action, Sep, Sub
from .compact import CompactView
from .controls import LOOP_ALL, LOOP_MODES, LOOP_NONE, LOOP_ONE, LOOP_ORDER, LOOP_PINGPONG, SPEEDS, ControlBar
from .dialogs import ShortcutsDialog
from . import batchrename, i18n, macfs, places, session, timefmt, windows
from .i18n import tr
from .board import Board
from .boardtabs import BoardTabs
from .browser import ITEMS_MIME, Browser, entries_from_mime, reveal, kind_ok
from .entries import Entry, folder_prefs, list_entries, seq_id, seq_label, next_playable
from . import seqfps, shellmenu, submenu, thumbs, winfs
from .. import player as player_mod, subtitles
from .filepanel import MIME, FilePanel
from .framegrab import FrameGrab
from .movectl import MoveController
from .overlay import SlotOverlay
from .seqcachectl import SeqCacheController
from .sidebar import R_PATH
from .statuslayout import StatusLabel, StatusLayout
from .update_ui import UpdateController
from .settings import as_bool, as_float, as_int, make_settings

SLOT_MIME = "application/x-oneview-slot"
ASPECT_IDS = {"source": "aspect_src", "16:9": "aspect_169", "4:3": "aspect_43", "1:1": "aspect_11",
              "21:9": "aspect_219", "9:16": "aspect_916"}
CROP_IDS = {"none": "crop_none", "16:9": "crop_169", "4:3": "crop_43", "1:1": "crop_11",
            "2.35:1": "crop_235", "9:16": "crop_916"}
RECENT_MAX = 10
POLICIES = ("always", "ask", "never")
SUB_EXT = "*.srt *.ass *.ssa *.vtt *.sub *.smi *.idx"
ALT_ARROW_NAV = sys.platform == "win32"   # Alt+←/→ = 뒤로·앞으로(맥의 ⌥←/→ 는 프레임 이동 등이라 그대로)


def app_command_nav(event_type, address: int) -> bool | None:
    """윈도우 메시지가 WM_APPCOMMAND 「브라우저 뒤로/앞으로」면 뒤로=True·앞으로=False, 아니면 None.
    Qt 는 이 명령 중 「마우스」·「키」 표시가 붙은 것을 버리고 Key_Back 도 만들지 않는다(qwindowskeymapper.cpp) — 원본 메시지를 읽는다."""
    if bytes(event_type) != b"windows_generic_MSG":
        return None
    from ctypes import wintypes

    msg = wintypes.MSG.from_address(address)
    if msg.message != 0x0319:                   # WM_APPCOMMAND
        return None
    return {1: True, 2: False}.get((msg.lParam >> 16) & 0x0FFF)   # APPCOMMAND_BROWSER_BACKWARD / FORWARD


def device_changed(event_type, address: int) -> bool:
    """윈도우 메시지가 WM_DEVICECHANGE(드라이브 꽂기·빼기, 네트워크 드라이브 연결)인가"""
    if bytes(event_type) != b"windows_generic_MSG":
        return False
    from ctypes import wintypes

    return wintypes.MSG.from_address(address).message == 0x0219


def _media_filter() -> str:
    exts = sorted(media.VIDEO_EXT | media.IMAGE_EXT | media.AUDIO_EXT | media.MODEL_EXT)
    return f"{tr('filter.media')} (" + " ".join(f"*.{e}" for e in exts) + f");;{tr('filter.all')} (*)"


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(tr("app.name"))
        self.setAcceptDrops(True)
        self.setStyleSheet(theme.QSS)
        self.cfg = make_settings()
        self.seq_mem = seqfps.SeqFpsMemory(self.cfg)        # 시퀀스별 fps 기억
        self.seq_fps_default = seqfps.DEFAULT_FPS           # 기억이 없는 시퀀스를 처음 열 때(설정 창에서 바꿈)
        self.prefs = folder_prefs(self.cfg)   # 폴더별 시퀀스 설정(묶지 않는 폴더·펼친 시퀀스) — 브라우저·패널과 같은 settings
        i18n.set_language(str(self.cfg.value("lang", "auto")))
        self.resize(1280, 800)
        self.setMinimumSize(760, 480)

        self.canvas = Canvas()
        self.sync = SyncController(self.canvas, self)
        self.overlay = SlotOverlay(self.canvas, self.sync, self.canvas)
        self.seqcache = SeqCacheController(self.canvas, self.sync, self.cfg, self)   # 시퀀스 프레임 캐시(설정은 cfg 에서)
        self.overlay.cache_badge = self.seqcache.badge
        self.overlay.osd_anchor = self._osd_anchor
        self.canvas.wave_hit = self.overlay.wave_hit
        self.canvas.wave_seek = self._seek_wave
        self.panel = FilePanel()
        self.browser = Browser(external_sidebar=True)   # 폴더 사이드바는 아래 가로 스플리터 맨 왼쪽에 놓는다
        self.boards = BoardTabs(self.cfg)
        others = windows.all_windows()
        self.updater = others[0].updater if others else UpdateController(self, QApplication.instance())
        self._closed = False
        self.session_viewer: dict | None = None     # 되살리는 중(ui/session): 뷰어에 열 파일 확인 대기
        self.session_boards: dict | None = None     # 〃 보드 파일 확인 대기
        self.session_pos: dict = {}                 # 〃 아직 그 위치로 가는 중인 칸
        self.opened = 0                              # 새로 열거나 비운 횟수(파일 옮기기 뒤 다시 열 때 확인)
        self.stack = QStackedWidget()
        self.stack.addWidget(self.canvas)
        self.stack.addWidget(self.browser)
        self.stack.addWidget(self.boards)
        self.mode = "viewer"            # viewer | browser | board
        self.seq_mode = False
        self._from_board = False        # 뷰어를 보드에서 열었으면 Esc 로 보드에 돌아간다
        self.model_view = None          # 3D 화면(ui/model_view.ModelView): 처음 필요할 때 만든다
        self.model_path: Path | None = None   # 뷰어가 3D 를 보는 중이면 그 파일(이때 캔버스 슬롯은 비어 있다)
        self.panel_want = False         # 옛 파일 패널(뷰어 왼쪽 작은 목록)은 기본 숨김 — Finder 사이드바·썸네일이 그 역할
        self._panel_w = 230
        self._opened_at = 0.0           # 방금 열었는지(더블클릭의 둘째 클릭이 뷰어를 바로 닫지 않게)
        self.folder_open = "thumbs"     # 폴더를 열면: thumbs(썸네일부터) | first(첫 파일부터)
        self._auto_src = None           # 이어 재생이 마지막으로 연 것
        self._auto_bad: set = set()     # 이어 재생 중 열리지 않은 파일(연달아 다시 열지 않게)
        self.deinterlace = False
        self._chapters: list[tuple[float, str]] = []
        self._chap_key = None
        self.controls = ControlBar(self.sync, self.canvas)
        self.framegrab = FrameGrab(self)
        self.compact = CompactView(self)     # 「간략히 보기」
        self._pix = None
        self._pending: list[tuple] = []  # (슬롯, 함수, 마감 시각) — 불러온 뒤 실행
        self._missing: list[int] = []
        self._ovl_key = None
        self._fs_hidden: list[QWidget] = []
        self.mac_native_fs = False      # macOS: 네이티브 전체 화면(Space 애니메이션) 사용. 기본 끔 = 즉시 전체 화면(설정)
        self._fs_manual = False         # 맥 즉시 전체 화면 중(테두리 없는 창을 화면 전체에 맞춘 상태)
        self._fs_saved = None           # 즉시 전체 화면 직전의 창 상태(복원용)
        self._fs_max = False            # Qt 전체 화면 직전에 최대화였는가
        self._fs_qt_state = None        # Qt 전체 화면 직전의 saveGeometry(전체 화면 중에 끄면 이것을 저장)
        self._fs_place_win = None       # 윈도우: 최대화에서 들어갈 때의 (창 자리, 창 배치)
        self._fs_hold = None            # 윈도우: 나오는 동안 창을 이 자리에 붙들어 둔다
        self._fs_on = False             # 전체 화면 UI 상태(영상·이미지만, 조작 막대는 겹쳐서 잠깐)
        self._fs_cursor = False         # 커서를 숨겨 둔 상태인가(override cursor 균형용)
        self._nav_win = None            # 마우스 뒤로·앞으로를 받는 창(QWindow)
        self._nav_fwd = None            # 「뒤로」로 떠난 화면 (모드, 폴더): 「앞으로」가 되돌아갈 곳
        self._nav_swipe_at = 0.0
        self._nav_last = ("", None, 0.0)   # 마지막으로 받아들인 뒤로·앞으로 신호 (종류, 뒤로?, 시각)
        self._fs_gpos = None            # 마지막으로 마우스가 있던 전역 좌표
        self._fs_timer = QTimer(self)
        self._fs_timer.setSingleShot(True)
        self._fs_timer.timeout.connect(self._fs_idle)
        self._seq_policy = "always"
        self.open_autoplay = True      # 영상·시퀀스를 열면 바로 재생
        self._build_status()

        self.splitter = QSplitter(Qt.Horizontal)
        self.splitter.setHandleWidth(5)
        self.splitter.setChildrenCollapsible(False)
        self.splitter.addWidget(self.browser.sidebar)   # 0: 폴더 사이드바(썸네일·뷰어 화면에서 보임)
        self.splitter.addWidget(self.panel)             # 1: 옛 파일 패널(기본 숨김)
        self.splitter.addWidget(self.stack)             # 2: 썸네일 / 뷰어 / 보드
        self.splitter.setStretchFactor(0, 0)
        self.splitter.setStretchFactor(1, 0)
        self.splitter.setStretchFactor(2, 1)
        self.splitter.setCollapsible(0, True)           # 끝까지 끌면 접힘(_split_moved 가 접힘으로 기록)
        self.splitter.splitterMoved.connect(self._split_moved)
        root = QVBoxLayout()
        self._root = root
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        self._build_modebar()
        root.addWidget(self.modebar)
        root.addWidget(self.splitter, 1)
        root.addWidget(self.controls)
        root.addWidget(self.statusbar)
        box = QWidget()
        box.setLayout(root)
        self.setCentralWidget(box)
        self._size_status()      # 창에 넣은 뒤에 재야 상태줄 글꼴(창 QSS)로 잰다
        self.canvas.installEventFilter(self)
        self.canvas.wheel_volume = self._wheel_volume
        self._key_repeat = False   # 지금 처리 중인 키가 꾹 누름 반복인가
        self._step_pending = None  # 꾹 누르는 동안 아직 열지 않은 목적지 (슬롯, 목록, 위치)
        self._step_timer = QTimer(self)
        self._step_timer.setSingleShot(True)
        self._step_timer.timeout.connect(self._step_flush)
        self._wheel_acc = 0
        self.canvas.setFocus()
        self.controls.spin_fps.setFocusPolicy(Qt.ClickFocus)

        KM.load(self.cfg)
        KM.changed.connect(self._keys_changed)
        submenu.setup(self)
        self._build_menus()
        self._wire()
        self.mover = MoveController(self)      # 썸네일 화면의 파일 옮기기(끌어 놓기·되돌리기)
        self._load_settings()
        self._sync_menu_state()
        self._layout_changed(self.canvas.layout)
        self._tick()
        windows.add(self)

    @property
    def board(self) -> Board:
        """지금 보이는 보드 탭"""
        return self.boards.current

    def new_window(self):
        return windows.open_new(self)

    def quit_app(self):
        windows.quit_all()

    # ================= 구성 =================
    def _build_status(self):
        self.statusbar = QWidget()
        self.statusbar.setObjectName("statusbar")
        self.statusbar.setFixedHeight(22)
        h = StatusLayout(self.statusbar)
        h.setContentsMargins(10, 0, 10, 0)
        h.setSpacing(16)
        # 좁을 때 줄이는 순서(steps): 픽셀 값 → 시퀀스 → 캐시 → 알림(줄임표) → 번역 → 축소 안내 → fps → 알림
        self.st_msg = StatusLabel(40, ((4, 160, False), (8, 0, False)))
        self.st_msg.setObjectName(StatusLayout.STRETCH)
        self.st_zoom = StatusLabel()
        self.st_res = StatusLabel()
        self.st_fps = StatusLabel(steps=((7, None, True),))
        self.st_note = StatusLabel(steps=((6, 90, True),))     # 축소 렌더·GL 한계 안내(해상도 칸에 붙이면 뒤의 프레임 번호가 밀린다)
        self.st_seq = StatusLabel(230, ((2, 90, True),))
        self.st_cache = StatusLabel(steps=((3, None, True),))
        self.st_frame = StatusLabel()
        self.st_pix = StatusLabel(250, ((1, None, True),))
        self.st_pix.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        h.addWidget(self.st_zoom)
        h.addWidget(self.st_res)
        h.addWidget(self.st_frame)    # 앞 두 칸은 폭이 고정이라 어느 파일에서나 같은 자리
        h.addWidget(self.st_fps)
        h.addWidget(self.st_note)
        h.addWidget(self.st_seq)
        h.addWidget(self.st_cache)
        h.addWidget(self.st_msg)
        h.addWidget(self.st_pix)

    def _size_status(self):
        """앞 칸 폭 = 그 글꼴로 잰 가장 긴 흔한 글: 글꼴이 넓어도(윈도우·큰 글자) 파일 종류에 따라 자리가 안 움직인다"""
        def width(label, least, *texts):
            label.ensurePolished()
            fm = label.fontMetrics()
            return max(least, *(fm.horizontalAdvance(t) + 4 for t in texts))
        self.st_zoom.setMinimumWidth(width(self.st_zoom, 52, "10000%"))
        self.st_res.setMinimumWidth(width(self.st_res, 86, "16384×16384"))
        self._frame_w = width(self.st_frame, 96, "00000 / 00000")
        self._fps_w = width(self.st_fps, 150, tr("st.fps_live", t="23.976", m="119.9"), tr("st.fps_target", t="23.976"))
        self.st_frame.setMinimumWidth(self._frame_w)
        self.st_fps.reserve = self._fps_w

    def _build_modebar(self):
        """위쪽 전환 줄: 「뷰어」(탐색·뷰어 화면) / 「보드」 두 버튼. 뷰어↔썸네일 전환은 화면 안에서(클릭 열기·더블클릭/Esc 복귀)"""
        self.modebar = QWidget()
        self.modebar.setObjectName("modebar")
        self.modebar.setFixedHeight(36)
        h = QHBoxLayout(self.modebar)
        h.setContentsMargins(8, 3, 8, 3)
        h.setSpacing(2)
        self.mode_btns: dict[str, QToolButton] = {}
        # (키, 문구 키, 전환 함수): 버튼을 더하려면 한 줄(+ _modebar_active 에 선택 조건)
        self.MODEBAR = (("viewer", "mode.viewer", self.leave_board), ("board", "mode.board", self.show_board),
                        ("seq", "mode.seq", self.show_seq))
        for key, _txt, fn in self.MODEBAR:
            b = QToolButton()
            b.setObjectName("modebtn")
            b.setCheckable(True)
            b.setAutoExclusive(True)   # 한 번에 하나만 선택: 있는 화면 쪽이 눌린 표시
            b.setFocusPolicy(Qt.NoFocus)
            b.setFixedHeight(26)
            b.setMinimumWidth(72)
            b.clicked.connect(lambda _c=False, fn=fn: fn())
            h.addWidget(b)
            self.mode_btns[key] = b
        # 도구 단추(모드가 아니라 눌린 상태가 없다)
        self.btn_rename = QToolButton()
        self.btn_rename.setObjectName("modebtn")
        self.btn_rename.setFocusPolicy(Qt.NoFocus)
        self.btn_rename.setFixedHeight(26)
        self.btn_rename.clicked.connect(lambda _c=False: self.batch_rename())
        h.addSpacing(18)
        h.addWidget(self.btn_rename)
        h.addStretch(1)
        self._retranslate_modebar()
        self._sync_modebar()        # 파일을 바로 열며 시작하면 화면 전환이 없어 여기서 표시를 맞춘다

    def _modebar_active(self) -> str:
        """지금 화면에 해당하는 전환 단추 키(현재 모드 self.mode 하나에서 읽는다)"""
        if self.mode == "board":
            return "board"
        return "seq" if self.seq_mode else "viewer"

    def _sync_modebar(self):
        cur = self._modebar_active()
        for k, b in self.mode_btns.items():
            b.setChecked(k == cur)

    def _retranslate_modebar(self):
        for key, txt, _fn in self.MODEBAR:
            self.mode_btns[key].setText(tr(txt))
        self.mode_btns["viewer"].setToolTip(AC._html(tr("mode.viewer"), tr("mode.viewer.d"), ""))
        self.mode_btns["board"].setToolTip(AC.tip("mode_board"))
        self.mode_btns["seq"].setToolTip(AC.tip("mode_seq"))
        self.btn_rename.setText(tr("mode.rename"))
        self.btn_rename.setToolTip(AC.tip("batch_rename"))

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
        self.menus = menus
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
                if it.check == "loop":   # 메뉴는 고른 것으로 바꾼다(이미 고른 것을 다시 눌러도 그대로)
                    qa.triggered.connect(lambda _c=False, a=it: self.set_loop_mode(LOOP_MODES.index(a.id)))
                else:
                    qa.triggered.connect(lambda _c=False, a=it: self._run_action(a))
                m.addAction(qa)
                self.qact[it.id] = qa
                mark(it.menu)
        self._refresh_actions()
        self._bind_menu_refs()
        menus["view/model"].aboutToShow.connect(self._sync_model_menu)
        self._sync_model_menu()
        self.controls.b_loop.setMenu(menus["play/loop"])   # 조작 막대 단추와 재생 메뉴가 같은 항목을 쓴다

    def _run_action(self, a: Action):
        if a.ctx == AC.BOARD and self.mode != "board":
            self.show_board()           # 보드 메뉴는 어느 화면에서 눌러도 보드로 건너가서 실행
        a.cb(self)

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
        self.loop_acts = [q[k] for k in LOOP_MODES]
        self.ch_acts = {k: q[f"ch_{k}"] for k in CHANNEL_NAMES}
        self.layout_acts = {k: q[f"layout_{k}"] for k in LAYOUTS}
        self.act_mute, self.act_labels, self.act_panel = q["mute"], q["labels"], q["panel_toggle"]
        self.act_full, self.act_top, self.act_sync = q["fullscreen"], q["ontop"], q["sync_view"]
        self.fmt_acts = {k: q[f"fmt_{k}"] for k in timefmt.FORMATS}
        self.act_remaining, self.act_slot_frame, self.act_osd = q["remaining"], q["slot_frame"], q["osd"]
        self.act_deint = q["deinterlace"]
        self.act_frame_all = q["frame_all"]
        self.act_seq_cache, self.act_cache_orig = q["seq_cache"], q["seq_cache_orig"]
        self.act_panel_thumbs = q["panel_thumbs"]
        self.act_sidebar = q["sidebar_toggle"]
        self.pv_acts = {m: q[f"panel_view_{m}"] for m in ("list", "small", "large")}
        self.act_link = q["link_play"]
        self.aspect_acts = {k: q[v] for k, v in ASPECT_IDS.items()}
        self.crop_acts = {k: q[v] for k, v in CROP_IDS.items()}
        self.bg_acts = {k: q[f"board_bg_{k}"] for k in ("dark", "black", "gray")}
        batchrename.sync_undo(self)

    def _sync_menu_state(self):
        c = self.canvas
        self.policy_acts[self._seq_policy].setChecked(True)
        self.loop_acts[self.controls.loop_mode].setChecked(True)
        self.ch_acts[c.channel].setChecked(True)
        self.layout_acts[c.layout].setChecked(True)
        self.act_mute.setChecked(self.sync.muted)
        self.act_labels.setChecked(self.overlay.show_labels)
        self.act_panel.setChecked(self.panel_want)
        self.fmt_acts[self.controls.time_fmt].setChecked(True)
        self.act_remaining.setChecked(self.controls.remaining)
        self.act_slot_frame.setChecked(self.overlay.show_frames)
        self.act_osd.setChecked(self.overlay.osd)
        self.act_full.setChecked(self.isFullScreen())
        self.act_top.setChecked(self.always_on_top)
        self.act_sync.setChecked(c.sync_view)
        self.act_deint.setChecked(self.deinterlace)
        self.act_frame_all.setChecked(self.all_frames_now())
        self._sync_cache_menu()
        self.act_panel_thumbs.setChecked(self.panel.thumbs_on)
        self.act_sidebar.setChecked(self.browser.sidebar_on)
        self.pv_acts[self.panel.br.mode].setChecked(True)
        self.act_link.setChecked(self.sync.linked)
        self.aspect_acts[c.aspect_name()].setChecked(True)
        self.crop_acts[c.crop_name()].setChecked(True)
        self.bg_acts[self.board.bg].setChecked(True)
        self._sync_kind_menu()
        self._chap_key = None  # 메뉴를 새로 만들었으면 챕터 동작의 켜짐·흐림을 다시 정한다

    # ---- 동적 하위 메뉴 ----
    def _fill_recent(self, m):
        self.menu_recent = m
        m.aboutToShow.connect(self._fill_recent_items)

    def _fill_board_recent(self, m):
        self.menu_board_recent = m
        m.aboutToShow.connect(self._fill_board_recent_items)

    def _fill_board_recent_items(self):
        m = self.menu_board_recent
        m.clear()
        rec = [p for p in self.board.recent() if Path(p).exists()]
        for p in rec:
            self._act(m, disp(Path(p).name), lambda p=p: self.open_board_file(p), tip=disp(p))
        if rec:
            m.addSeparator()
            self._act(m, tr("recent.clear"), self.board.clear_recent, tip=tr("recent.clear.d"))
        else:
            self._act(m, tr("recent.none"), lambda: None, tip=tr("recent.none")).setEnabled(False)

    def open_board_file(self, p):
        self.show_board()
        self.boards.open_file(p)

    def _fill_language(self, m):
        """도움말 > 언어 / Language: 각 언어는 항상 자기 글자로, 현재 설정에 체크. 설정 창의 콤보와 같은 상태."""
        self.menu_lang = m
        g = QActionGroup(m)
        self.lang_acts = {}
        for code in ("auto", "ko", "en", "ja", "zh"):
            a = self._act(m, i18n.lang_name(code), lambda c=code: self._pick_language(c), checkable=True,
                          checked=(code == i18n.setting()), group=g, tip=tr("sub.language.d"))
            self.lang_acts[code] = a

    def _pick_language(self, code: str):
        if code != i18n.setting():
            self.set_language(code)

    def _fill_speed(self, m):
        self.menu_speed = m
        hdr = QAction(self)
        hdr.setEnabled(False)
        m.addAction(hdr)
        m.addSeparator()
        m.aboutToShow.connect(lambda: hdr.setText(tr("speed.now", v=f"{self.sync.speed:g}")))
        hdr.setText(tr("speed.now", v=f"{self.sync.speed:g}"))
        for v in SPEEDS:
            self._act(m, f"{v:g}x", lambda v=v: self.set_speed(v), tip=tr("sub.speed.d"))

    def _fill_audio(self, m):
        self.menu_audio = m
        m.aboutToShow.connect(lambda: self._fill_tracks(m, "audio"))

    def _fill_video(self, m):
        self.menu_video = m
        m.aboutToShow.connect(lambda: self._fill_tracks(m, "video"))

    def _fill_chapter_list(self, m):
        self.menu_chapter_list = m
        m.aboutToShow.connect(lambda: self._fill_chapters_now(m))

    def _fill_sub(self, m):
        self.menu_sub = m
        m.aboutToShow.connect(lambda: self._fill_tracks(m, "sub"))

    def _wire(self):
        c, s, ct = self.canvas, self.sync, self.controls
        c.layoutChanged.connect(self._layout_changed)
        c.doubleClicked.connect(self._canvas_double)
        c.pixelHovered.connect(self._pixel)
        c.slotsChanged.connect(self._slots_changed)
        c.activeSlotChanged.connect(self._active_changed)
        c.slotPressed.connect(c.set_active_slot)
        c.customContextMenuRequested.connect(self._slot_menu)
        c.colorChanged.connect(self._color_changed)
        s.changed.connect(self._tick)
        s.ended.connect(self._on_ended)
        ct.layoutRequested.connect(c.set_layout)
        ct.timeFormatChanged.connect(self.set_time_format)
        ct.timeline.describe = self._hover_text
        ct.fpsChanged.connect(self.set_seq_fps)
        ct.frameInputRequested.connect(self.goto_frame)
        ct.fullscreenRequested.connect(self.toggle_fullscreen)
        ct.compactRequested.connect(self.compact.toggle)
        ct.b_cache.clicked.connect(lambda _c=False: self.toggle_seq_cache())
        ct.leftPanesRequested.connect(self.toggle_left_panes)
        ct.b_panel.customContextMenuRequested.connect(lambda _p: self._left_menu(ct.b_panel))
        ct.browserRequested.connect(self.toggle_browser)
        ct.swapRequested.connect(lambda: self.swap_slots(0, 1))
        ct.linkToggled.connect(self.set_link_play)
        ct.b_capture.clicked.connect(lambda _c=False: self.framegrab.capture())
        ct.b_copy.clicked.connect(lambda _c=False: self.framegrab.copy())
        ct.speedChanged.connect(self.set_speed)
        ct.b_play.clicked.disconnect()
        ct.b_play.clicked.connect(self.toggle_play)    # 재생 단추도 키와 같이 화면 표시(OSD)를 낸다
        ct.volumeChanged.connect(self._volume)
        ct.muteToggled.connect(self.set_muted)
        self.panel.openRequested.connect(self._open_entry)
        self.panel.compareRequested.connect(lambda es: self.send_compare(es, sync_panel=False))
        self.panel.boardRequested.connect(self.send_to_board)
        self.panel.slotOpenRequested.connect(lambda slot, es: (self.load_into_slot(slot, es), self.canvas.set_active_slot(slot)))
        self.panel.br.viewModeChanged.connect(self._panel_mode_changed)
        b = self.browser
        b.openRequested.connect(self.open_from_browser)
        b.sidebarToggled.connect(self._sidebar_toggled)
        b.folderPicked.connect(self.show_browser)       # 사이드바 폴더 → 썸네일 화면(뷰어 중이면 돌아간다)
        b.compareRequested.connect(self.send_compare)
        b.notice.connect(self.say)
        b.batchRenameRequested.connect(self.batch_rename)
        b.pathsGone.connect(self._paths_gone)
        self.panel.br.pathsGone.connect(self._paths_gone)
        self.panel.br.notice.connect(self.say)
        b.viewerRequested.connect(self.show_viewer)
        b.slotDropped.connect(self.load_into_slot)
        b.folderChanged.connect(lambda _f: self._update_title())
        b.folderChanged.connect(self._nav_folder_changed)
        b.folderChanged.connect(self._browser_rescanned)            # 썸네일 화면의 파일 목록은 격자를 따른다
        b.loaded.connect(self._browser_loaded)                      # 격자를 다 보여 준 뒤에(함께 읽으면 격자가 늦다)
        b.sortChanged.connect(self._sync_panel_folder)
        b.search.textChanged.connect(lambda _t: self._sync_panel_folder())
        b.leftPanesRequested.connect(self.toggle_left_panes)
        b.b_sidebar.customContextMenuRequested.connect(lambda _p: self._left_menu(b.b_sidebar, below=True))
        self.panel.userMoved.connect(self._panel_moved)
        self._vol_views = (self.panel.br.view, b.sidebar.tree)      # 여기 포커스가 있어도 영상·소리의 ↑↓ 는 음량
        for v in self._vol_views:
            v.installEventFilter(self)
        b.boardRequested.connect(self.send_to_board)
        b.seqPrefsChanged.connect(self.panel.br.refresh_seq_prefs)   # 시퀀스 묶기·펼치기: 브라우저 <-> 패널이 같은 폴더를 같이 다시 나열
        self.panel.br.seqPrefsChanged.connect(b.refresh_seq_prefs)
        b.kindFilterChanged.connect(self.panel.br.set_kind_filter)   # 뷰어의 이전/다음도 거른 목록만 따라간다
        b.kindFilterChanged.connect(self._sync_kind_menu)
        b.hiddenChanged.connect(self._hidden_changed)               # 「숨김 보기」: 격자·패널·다른 창이 한 상태
        self.panel.br.hiddenChanged.connect(self._hidden_changed)
        b.modelsFound.connect(self._warm_models)
        self.panel.br.modelsFound.connect(self._warm_models)
        bd = self.boards
        bd.openRequested.connect(self.board_open_entry)
        bd.compareRequested.connect(self.board_compare)
        bd.message.connect(self.say)
        bd.changed.connect(self._board_changed)
        bd.topToggled.connect(self.set_always_on_top)

    # ================= 설정 =================
    def _load_settings(self):
        q = self.cfg
        g = q.value("geometry")
        if g:
            self.restore_geometry_state(g)
        self.sync.set_volume(as_int(q.value("volume"), 100))
        self.sync.set_muted(as_bool(q.value("muted")))
        self.controls.set_volume(self.sync.volume)
        self.controls.set_muted(self.sync.muted)
        self.act_mute.setChecked(self.sync.muted)
        pol = str(q.value("seq_policy_v2", "") or q.value("seq_policy", "always"))   # 옛 기본값 ask 는 새 기본값 always 로 옮긴다
        self.set_policy("always" if pol == "ask" and not q.contains("seq_policy_v2") else pol)
        self.open_autoplay = as_bool(q.value("open_autoplay"), True)
        self.mac_native_fs = as_bool(q.value("mac_native_fs"), False)
        self.set_time_format(str(q.value("time_fmt", timefmt.FORMATS[0])))
        self.set_remaining(as_bool(q.value("time_remaining")))
        self.set_slot_frame(as_bool(q.value("label_frame"), True))
        self.set_osd(as_bool(q.value("osd_on"), True))
        player_mod.FRAME_ALL["seq"] = as_bool(q.value("frame_all_seq"), True)
        player_mod.FRAME_ALL["video"] = as_bool(q.value("frame_all_video"), False)
        self.act_frame_all.setChecked(self.all_frames_now())
        m = max(LOOP_NONE, min(LOOP_PINGPONG, as_int(q.value("loop_mode"), 0)))
        if m == LOOP_NONE and as_bool(q.value("autonext")):
            m = LOOP_ORDER
        self.set_loop_mode(m, osd=False)
        self.seq_fps_default = seqfps.clamp(as_float(q.value("seq_fps_default"), seqfps.DEFAULT_FPS))
        self.controls.set_fps(self.seq_fps_default)
        self.toggle_labels(as_bool(q.value("labels"), True))
        self._panel_w = max(160, as_int(q.value("panel_width"), 230))
        self.set_panel(as_bool(q.value("panel_on"), False))
        self._want_top = as_bool(q.value("always_on_top"))
        self.folder_open = "first" if str(q.value("folder_open", "thumbs")) == "first" else "thumbs"
        self.panel.load(q)
        self._panel_mode_changed(self.panel.br.mode)
        self.browser.load(q)
        self.board.set_bg(str(q.value("board_bg", "dark")))

    def focusNextPrevChild(self, _next):
        return False    # Tab 은 포커스 이동이 아니라 창 단축키(사이드바 접기/펴기)로 쓴다

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.panel.setMaximumWidth(max(160, int(self.width() * 0.7)))   # 패널은 창의 70% 까지
        if self._floating and self.controls.isVisible():
            self._fs_place()

    @property
    def _floating(self) -> bool:
        """조작 막대가 영상 위에 떠 있는 화면인가(전체 화면·간략히 보기)"""
        return self._fs_on or self.compact.on

    # ---- 가로 스플리터: [사이드바] [옛 패널] [화면] ----
    def _layout_split(self, fullscreen: bool | None = None):
        """화면 전환·접기·전체화면 뒤에 사이드바 보임 여부(보드·전체화면에서는 숨김)와 폭을 다시 정한다.
        fullscreen 은 전체 화면을 방금 나왔을 때(창 상태가 아직 갱신 전) False 로 넘긴다."""
        b = self.browser
        fs = self.isFullScreen() if fullscreen is None else fullscreen
        fs = fs or self.compact.on
        sb_vis = b.sidebar_on and self.mode != "board" and not fs
        b.sidebar.setVisible(sb_vis)
        sw = b.sidebar_w if sb_vis else 0
        pw = self._panel_w if not self.panel.isHidden() else 0
        total = max(self.splitter.width(), 600)
        self.splitter.setSizes([sw, pw, max(100, total - sw - pw - self.splitter.handleWidth() * (bool(sw) + bool(pw)))])
        self._sync_left_button()

    # ---- 왼쪽 창 모두 접기/펴기(조작 막대의 b_panel) ----
    def left_collapsed(self) -> bool:
        """지금 화면에서 보일 왼쪽 창이 하나도 없는가(보드에는 파일 목록이 없다)"""
        return not (self.sidebar_want or (self.mode != "board" and self.panel_want))

    def toggle_left_panes(self):
        """펼 때는 접기 전에 무엇이 켜져 있었든 폴더·파일 목록을 둘 다 편다(하나씩은 오른쪽 클릭·보기 메뉴).
        보드·전체 화면·간략히 보기에서는 아무 일도 하지 않는다"""
        if self.mode != "board" and not self._floating and not self.isFullScreen():
            on = self.left_collapsed()
            self.set_panel(on)
            self.set_sidebar(on)
        self._sync_left_button()    # 눌러서 뒤집힌 단추의 켜짐 표시를 되돌린다

    def _sync_left_button(self):
        """켜짐 = 왼쪽 창이 하나라도 있음"""
        on = not self.left_collapsed()
        self.controls.b_panel.setChecked(on)
        self.browser.b_sidebar.setChecked(on)
        if self.model_view is not None:
            self.model_view.tools["left"].setChecked(on)

    def _left_menu(self, button: QToolButton, below: bool = False):
        """왼쪽 창 단추 오른쪽 클릭: 하나씩 접고 편다(보기 메뉴와 같은 동작)"""
        m = QMenu(self)
        m.setToolTipsVisible(True)
        m.addAction(self.act_sidebar)
        m.addAction(self.act_panel)
        m.setAttribute(Qt.WA_DeleteOnClose)
        self._left_popup = m
        y = button.height() if below else -m.sizeHint().height()     # 조작 막대 단추는 화면 아래라서 위로
        m.popup(button.mapToGlobal(QPoint(0, y)))

    def _split_moved(self, _pos, _idx):
        """손잡이를 끌어 폭을 바꾼다. 사이드바를 끝까지 끌면 접힌 것으로 본다(단추·Tab·F7 로 다시 편다)."""
        sz = self.splitter.sizes()
        b = self.browser
        if not b.sidebar.isHidden() and b.sidebar_on:
            if sz[0] < 90:
                b.set_sidebar(False)
                return
            if sz[0] != b.sidebar_w:
                b.sidebar_w = sz[0]
                self.cfg.setValue("sb_width", sz[0])
        if not self.panel.isHidden() and sz[1] >= 160:
            self._panel_w = sz[1]

    def _sidebar_toggled(self, on: bool):
        self.act_sidebar.setChecked(on)
        self._layout_split()
        if self.mode == "viewer":
            self._focus_viewer()   # 사이드바를 접고 펴도 방향키가 목록이 아니라 뷰어에 간다

    def _panel_mode_changed(self, mode: str):
        if hasattr(self, "pv_acts"):
            self.pv_acts[mode].setChecked(True)
            self.act_panel_thumbs.setChecked(mode != "list")

    def _hook_nav_window(self):
        """뒤로·앞으로 신호는 창(QWindow) 단위로 받아 어느 위젯 위에서 눌러도 같게(앱 전체 필터보다 이벤트가 적다).
        Qt 가 창 핸들을 새로 만들면(WinIdChange) 다시 붙인다."""
        h = self.windowHandle()
        if h is not None and hasattr(self, "_nav_win"):
            self._nav_win = h
            h.installEventFilter(self)     # 이미 붙어 있으면 Qt 가 한 번만 둔다

    def event(self, e):
        if e.type() == QEvent.WinIdChange:
            self._hook_nav_window()
        return super().event(e)

    if sys.platform == "win32":
        def nativeEvent(self, event_type, message):
            if self._fs_hold is not None:
                winfs.hold(event_type, int(message), self._fs_hold)
            if device_changed(event_type, int(message)):
                places.recheck()
            back = app_command_nav(event_type, int(message))
            if back is None:
                return super().nativeEvent(event_type, message)
            QTimer.singleShot(0, lambda: self._nav_press(back, "appcommand"))   # 창 메시지 처리 안에서는 화면을 바꾸지 않는다
            return True, 1

    def showEvent(self, e):
        super().showEvent(e)
        self._hook_nav_window()
        if getattr(self, "_want_top", False):
            self._want_top = False
            self.set_always_on_top(True)

    def geometry_state(self):
        """저장할 창 크기·위치. 간략히 보기·전체 화면이면 켜기 직전 것"""
        if self.compact.on:     # 다음에 켜면 보통 화면: 켜기 직전 창 크기
            return self.compact.saved["state_full"]
        if self._fs_manual:
            return self._fs_saved["state"]
        if self._fs_qt_state is not None and self.isFullScreen():
            return self._fs_qt_state
        return self.saveGeometry()

    def restore_geometry_state(self, g):
        self.restoreGeometry(g)
        if self.windowState() & Qt.WindowFullScreen:     # 전체 화면은 되살리지 않는다
            self.setWindowState(self.windowState() & ~Qt.WindowFullScreen)

    def _save_settings(self):
        q = self.cfg
        q.setValue("geometry", self.geometry_state())
        q.setValue("volume", self.sync.volume)
        q.setValue("muted", self.sync.muted)
        q.setValue("seq_policy_v2", self._seq_policy)
        q.setValue("open_autoplay", self.open_autoplay)
        q.setValue("mac_native_fs", self.mac_native_fs)
        q.setValue("time_fmt", self.controls.time_fmt)
        q.setValue("time_remaining", self.controls.remaining)
        q.setValue("label_frame", self.overlay.show_frames)
        q.setValue("osd_on", self.overlay.osd)
        q.setValue("loop_mode", LOOP_NONE if self.autonext else self.controls.loop_mode)
        q.setValue("frame_all_seq", player_mod.FRAME_ALL["seq"])
        q.setValue("frame_all_video", player_mod.FRAME_ALL["video"])
        q.setValue("seq_fps_default", self.seq_fps_default)
        q.setValue("labels", self.overlay.show_labels)
        q.setValue("panel_on", self.panel_want)
        q.setValue("panel_width", self._panel_w)
        q.setValue("always_on_top", self.always_on_top)
        q.setValue("folder_open", self.folder_open)
        q.setValue("autonext", self.autonext)
        self.seqcache.save(q)
        if self.model_view is not None:
            q.setValue("m3d_info", self.model_view.info_on)
            q.setValue("m3d_bg", self.model_view.gl.bg)
            q.setValue("m3d_light", self.model_view.light.value())
        self.panel.save(q)
        self.browser.save(q)
        q.sync()

    def closeEvent(self, e):
        if self._closed:
            super().closeEvent(e)
            return
        if not self.mover.may_close("close"):      # 파일을 옮기는 중: 끝날 때까지 기다릴지 묻는다
            e.ignore()
            return
        if not windows.confirmed and not self.boards.confirm_all():
            e.ignore()
            return
        self._save_settings()
        if windows.all_windows() in ([], [self]):
            session.save_now(force=True)    # 마지막 창: 이 창이 되살아난다
            session.settle(self.cfg)
        self._closed = True
        last = windows.remove(self)     # 남은 창이 있으면 공유 자원(썸네일·보드 읽기)은 끄지 않는다
        if not last:
            session.save_now()          # 창 하나만 닫았다: 남은 창들만
        if not last and self._fs_on:
            self._fs_leave()
        KM.changed.disconnect(self._keys_changed)
        self.overlay.waves.shutdown()
        if self.model_view is not None:
            self.model_view.shutdown()      # 읽기 프로세스·Blender 가 남지 않게
        self.browser.shutdown()
        self.panel.br.shutdown()
        if last:
            self.board.shutdown()
            thumbs.shutdown_shared()
        self.canvas.shutdown()
        self.seqcache.shutdown()   # mpv 가 닫힌 뒤 캐시 폴더를 지운다
        super().closeEvent(e)
        if not last:
            self.boards.release()
            self.deleteLater()

    def set_policy(self, key):
        self._seq_policy = key if key in POLICIES else "always"
        self.policy_acts[self._seq_policy].setChecked(True)

    def set_open_autoplay(self, on: bool):
        self.open_autoplay = bool(on)

    def set_mac_native_fs(self, on: bool):
        """macOS 기본 전체 화면(Space 애니메이션) 사용 여부. 다음 전체 화면부터 적용."""
        self.mac_native_fs = bool(on)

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

    def open_sequence_dialog(self):
        """파일 메뉴 「시퀀스 열기…」: 시퀀스의 파일 하나를 고르면 그 묶음 전체를 시퀀스로 열고 재생한다."""
        exts = " ".join(f"*.{e}" for e in sorted(media.IMAGE_EXT))
        f, _ = QFileDialog.getOpenFileName(self, tr("dlg.open_seq"), self._start_dir(), f"{tr('filter.image')} ({exts});;{tr('filter.all')} (*)")
        if f:
            self.open_sequence(Path(f))

    def follow_restored(self, src):
        """되살린 뷰어의 이전/다음 순서: 탭의 정렬을 따르는 파일 패널을 그 폴더로(나열은 작업 스레드)"""
        parent = src.folder if isinstance(src, Sequence) else Path(src).parent
        b = self.browser
        self.panel.br.set_sort(b.sort_key, b.sort_desc)
        self.panel.set_folder(parent)

    def open_sequence(self, p: Path) -> bool:
        seq = detect_sequence(p) if Path(p).exists() else None
        if seq is None:
            self.say(tr("say.not_seq_file", name=disp(Path(p).name)))
            return False
        e = Entry(seq.path_for(seq.first), "seq", seq, 0)
        self.cfg.setValue("last_dir", str(seq.folder))
        self.panel.set_folder(seq.folder)
        self.show_viewer()
        self._load_entries([e], self.canvas.active_slot)
        if not self.open_autoplay:
            self.sync.start()          # 「열고 재생」: 열기 자동 재생이 꺼져 있어도 이 메뉴는 재생한다
        self._add_recent(e.path)
        return True

    # ---- 일괄 이름 바꾸기 ----
    def batch_rename(self):
        batchrename.open_dialog(self)

    def undo_batch_rename(self):
        batchrename.undo(self)

    def undo_file_move(self):
        self.mover.undo()

    # ---- 썸네일 화면의 파일 작업(이름 바꾸기·휴지통) ----
    def browser_rename(self):
        if self.mode == "browser":
            self.browser.rename_selected()

    def browser_trash(self):
        side = self.browser.sidebar
        if self.mode in ("browser", "viewer") and side.tree.hasFocus():     # 왼쪽 폴더에서 누르면 격자의 파일이 아니라 그 폴더
            it = side._item(side.tree.currentIndex())
            path = it.data(R_PATH) if it is not None else None
            # 보고 있는 폴더가 트리에 없으면(숨김 폴더 등) 윗 폴더가 강조된다: 고르지 않은 윗 폴더는 지우지 않는다
            if not path or Path(path) != side._current or not places.is_dir(path) or side.is_protected(path):
                self.say(tr("say.trash_nothing"))
            else:
                side.trash_folder(path)
        elif self.mode == "browser":    # 파일 목록을 눌러 거기 포커스가 있으면 그 목록의 선택(격자의 것을 잘못 지우지 않게)
            (self.panel.br if self.panel.br.view.hasFocus() else self.browser).trash_selected()
        elif self.mode == "viewer" and not self._floating and not self.isFullScreen():
            if self.panel.isHidden() or not self.panel.br.selected_items():
                self.say(tr("say.trash_nothing"))
            else:
                self.panel.br.trash_selected()

    def browser_call(self, name: str):
        """썸네일 화면의 탐색 동작(새로 고침·숨김 보기·경로 입력·탭)을 이름으로 부른다"""
        if self.mode == "browser" or (name == "toggle_hidden" and self.mode == "viewer"):   # 뷰어 파일 패널도 따라간다
            getattr(self.browser, name)()

    def _hidden_changed(self, on: bool):
        for w in dict.fromkeys([self, *windows.all_windows()]):
            w.browser.set_show_hidden(on)        # 이미 같은 상태면 아무것도 하지 않는다
            w.panel.br.set_show_hidden(on)

    def _open_under(self, gone: list) -> tuple[bool, list]:
        """gone(파일·폴더) 아래의 것을 열어 둔 곳: (3D 화면인가, [칸 번호])"""
        model = self.model_path is not None and any(self.model_path == g or g in self.model_path.parents for g in gone)

        def hit(src) -> bool:
            if isinstance(src, Sequence):
                fs = [src.folder] + [src.path_for(n) for n in src.numbers[:1] + src.numbers[-1:]]
                return any(q == g or g in q.parents for q in fs for g in gone)
            q = Path(src)
            return any(q == g or g in q.parents for g in gone)

        players = [self.canvas.player(i) for i in range(MAX_SLOTS)]
        return model, [i for i, p in enumerate(players) if p is not None and p.source is not None and hit(p.source)]

    def _close_open(self, model: bool, slots: list):
        if model:
            self._leave_model()
            self._slots_changed()
        for i in slots:
            self.clear_slot(i)

    def release_under(self, folders: list) -> bool:
        """휴지통으로 옮기기 직전(윈도우): folders 안의 파일을 열어 두었으면 닫는다. 닫았으면 True"""
        model, slots = self._open_under(folders)
        self._close_open(model, slots)
        return model or bool(slots)

    def _paths_gone(self, paths: list):
        """이름이 바뀌었거나 휴지통으로 간 경로들: 그 파일(시퀀스는 그 프레임·폴더 안의 것)을 열어 둔 슬롯은 비워 안전하게 닫는다."""
        gone = [Path(x) for x in paths]
        self._close_open(*self._open_under(gone))
        if self.panel.folder is not None and any(self.panel.folder == g or g in self.panel.folder.parents for g in gone):
            self.panel.clear_list()
        for w in dict.fromkeys([self, *windows.all_windows()]):
            for br in (w.browser, w.panel.br):
                br.drop_paths(gone)      # 다시 읽지 않고 빼서 각 목록의 스크롤을 지킨다(새 이름은 뒤에서 맞춘다)

    def _list_kwargs(self, folder) -> dict:
        """list_entries 인자: 「시퀀스」 화면은 항상 묶고, 「뷰어」 화면은 폴더 설정(기본 낱장)을 따른다"""
        kw = {} if self.seq_mode else self.prefs.kwargs(folder)
        return {**kw, "hidden": self.browser.show_hidden}

    def _resolve_file(self, p: Path) -> Entry | None:
        """파일 하나 -> 항목. 「시퀀스」 화면이거나 묶기를 켠 폴더면 시퀀스의 일부인 낱장은 시퀀스로."""
        grouped = classify(p) == "image" and (self.seq_mode or self.prefs.group(p.parent))
        seq = detect_sequence(p) if grouped else None    # 낱장으로 열 때는 폴더를 훑지 않는다
        if seq and not self.seq_mode and seq_id(seq) in self.prefs.expand(p.parent):
            seq = None   # 이 시퀀스는 낱장으로 펼침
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
        if len(paths) == 1 and Path(paths[0]).is_dir() and self.folder_open == "thumbs":
            self.cfg.setValue("last_dir", str(paths[0]))
            self.show_browser(Path(paths[0]))
            return
        entries: list[Entry] = []
        folder: Path | None = None
        for raw in paths:
            p = Path(raw)
            if p.is_dir():
                es = list_entries(p, **self._list_kwargs(p))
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
        if first_slot is not None and self.canvas.layout != "single" and all(e.kind == "model" for e in entries):
            self.say(tr("br.m3d_only"))   # 비교 중인 칸에는 3D 를 넣지 않는다
            return
        if len(paths) == 1 and Path(paths[0]).is_dir():
            entries = entries[:1]  # 폴더 하나: 목록에는 전부 올리고 화면에는 첫 항목만 연다
        if first_slot is None:
            first_slot = self.canvas.active_slot if len(entries) == 1 else 0
        if folder and not (len(paths) == 1 and Path(paths[0]).is_dir()):
            self.panel.set_folder(folder)
        self.cfg.setValue("last_dir", str(folder or Path(paths[0]).parent))
        self.show_viewer()
        self._load_entries(entries, first_slot)
        for e in entries[:1]:
            self._add_recent(e.path)

    def _open_entry(self, e: Entry):
        self.show_viewer()
        self._load_entries([e], self.canvas.active_slot)
        self._add_recent(e.path)

    # ================= 썸네일 브라우저 ↔ 뷰어 =================
    def set_folder_open(self, mode: str):
        self.folder_open = "first" if mode == "first" else "thumbs"

    def _mode_changed(self):
        """화면 전환 뒤 공통 정리: 전환 줄 표시·메뉴 확인 표시·제목"""
        self._nav_fwd = None
        for lbl in (self.st_zoom, self.st_res, self.st_frame, self.st_fps, self.st_note, self.st_seq, self.st_cache, self.st_pix):
            lbl.setVisible(self.mode != "browser")   # 썸네일 화면에서는 늘 빈 칸: 접어서 알림 글(옮김·되돌리기 안내)이 잘리지 않게
        self._sync_modebar()
        self._layout_split()
        self._update_title()
        self._status()

    def show_start(self):
        """앱을 켰을 때 첫 화면: 마지막 폴더의 썸네일(Finder)"""
        self.show_browser(Path(self._start_dir()))

    def show_viewer(self):
        if self.mode == "viewer":
            return
        self.mode = "viewer"
        self.stack.setCurrentWidget(self.canvas if self.model_path is None else self.model_view)
        self.panel.setVisible(self._panel_shown())
        self.controls.setVisible(not self._floating and self.model_path is None)
        self._focus_viewer()
        self._mode_changed()

    def _focus_viewer(self):
        (self.canvas if self.model_path is None else self.model_view.gl).setFocus()

    # ================= 3D =================
    def current_source(self):
        """지금 보는 파일: 3D 면 그 경로, 아니면 선택 슬롯의 것(시퀀스는 Sequence). 없으면 None"""
        if self.model_path is not None:
            return self.model_path
        p = self.canvas.player(self.canvas.active_slot)
        return p.source if p is not None else None

    def _in_3d(self) -> bool:
        return self.mode == "viewer" and self.model_path is not None

    def _ensure_model_view(self):
        if self.model_view is None:
            from .model_view import ModelView

            v = ModelView()
            q = self.cfg
            v.set_info(as_bool(q.value("m3d_info"), True), user=False)
            bg = str(q.value("m3d_bg", "dark"))
            v.set_background(bg if bg in ("dark", "mid", "light") else "dark")
            v.light.setValue(as_int(q.value("m3d_light"), 100))
            v.menu_extra = self._model_menu
            v.gl.doubleClicked.connect(self._canvas_double)
            v.fullscreenRequested.connect(self.toggle_fullscreen)
            v.shown.connect(self._model_shown)
            left = v.tools["left"]      # 조작 막대가 없는 화면이라 3D 단추 줄에도 같은 단추
            left.clicked.connect(lambda _c=False: self.toggle_left_panes())
            left.customContextMenuRequested.connect(lambda _p: self._left_menu(left))
            self.stack.addWidget(v)
            self.model_view = v
            self._sync_left_button()
        return self.model_view

    def _warm_models(self):
        if not self._closed:
            self._ensure_model_view().warm()

    def _show_model(self, path):
        """뷰어 화면을 3D 로. 재생 중이던 영상·소리는 닫는다."""
        self.compact.leave()
        v = self._ensure_model_view()
        self.sync.pause()
        for i in range(MAX_SLOTS):
            if self.canvas.player(i) is not None:
                self.canvas.clear(i)
            self.sync.offsets[i] = 0
        self._pending = []
        if self.canvas.layout != "single":
            self.canvas.set_layout("single")
        self.canvas.set_active_slot(0)
        self.model_path = Path(path)
        v.set_immersive(self._fs_on)
        if self.mode == "viewer":
            self.stack.setCurrentWidget(v)
            self.controls.hide()
            v.gl.setFocus()
        v.open(self.model_path)
        self._sync_model_menu()
        self._slots_changed()
        self._status()

    def _leave_model(self):
        if self.model_path is None:
            return
        self.model_path = None
        self.model_view.close_model()
        if self.mode == "viewer":
            self.stack.setCurrentWidget(self.canvas)
            self.controls.setVisible(not self._fs_on)
            self.canvas.setFocus()
        self._sync_model_menu()

    def _model_shown(self):
        if self.model_path is not None and self.model_path.suffix.lower() == ".blend":
            self.browser.mgr.retry(self.model_path)      # 미리보기가 없던 파일도 변환 결과로 썸네일을 만들 수 있다

    def _model_menu(self, m: QMenu):
        """3D 화면 오른쪽 클릭 메뉴에 본 앱 항목을 더한다"""
        m.setToolTipsVisible(True)
        for aid in ("file_prev", "file_next", "screenshot", "fullscreen"):
            m.addAction(self.qact[aid])
        self._act(m, tr("br.menu.reveal_mac" if sys.platform == "darwin" else "br.menu.reveal_win"),
                  lambda: reveal(self.model_path), tip=AC.tip("browser_reveal"))
        shellmenu.add_viewer(m, self, self.model_path)

    def model_call(self, what: str):
        """동작 표의 3D 동작"""
        if not self._in_3d():
            return
        v = self.model_view
        if what == "spin":
            v.set_spin(not v.gl.spin)
        elif what == "grid":
            v.set_grid(not v.gl.grid)
        elif what == "info":
            v.set_info(not v.info_shown)      # 좁아서 접힌 상태에서 누르면 켠다
        elif what == "shade":
            v.cycle_mode()
        elif what == "home":
            v.gl.home()
        elif what == "fit":
            v.gl.fit()
        self._sync_model_menu()

    def _sync_model_menu(self):
        v, on = self.model_view, self._in_3d()
        for aid in ("m3d_spin", "m3d_home", "m3d_fit", "m3d_grid", "m3d_shade", "m3d_info"):
            self.qact[aid].setEnabled(on)
        self.qact["m3d_spin"].setChecked(v is not None and v.gl.spin)
        self.qact["m3d_grid"].setChecked(v is None or v.gl.grid)
        self.qact["m3d_info"].setChecked(v.info_shown if v is not None else as_bool(self.cfg.value("m3d_info"), True))

    def zoom_view(self, factor: float):
        if self._in_3d():
            self.model_view.gl.zoom_by(factor)
        else:
            self.canvas.zoom_by(factor)

    def fit_view(self):
        if self._in_3d():
            self.model_view.gl.fit()
        else:
            self.canvas.fit()

    def show_board(self):
        """같은 창에서 레퍼런스 보드 화면으로(재생은 멈춘다)"""
        if self.mode == "board":
            return
        self.session_viewer = None
        self.compact.leave()
        self.sync.pause()
        self.mode = "board"
        self._from_board = False
        self.stack.setCurrentWidget(self.boards)
        self.panel.setVisible(False)
        self.controls.setVisible(False)
        self.board.view.setFocus()
        self._mode_changed()

    def board_open_entry(self, e: Entry):
        """보드 항목을 뷰어로 연다(Esc 로 보드에 돌아오면 보기 상태가 그대로)"""
        if e.seq is None:
            self.set_seq_mode(False)
        self.show_viewer()
        self._from_board = True
        self.canvas.set_layout("single")
        self._load_entries([e], 0)
        self._add_recent(e.path)

    def board_compare(self, entries: list):
        self.show_viewer()
        self._from_board = True
        self.send_compare(entries, sync_panel=False)
        self._from_board = True

    def send_to_board(self, entries: list):
        """썸네일 브라우저에서 고른 항목을 보드에 올린다"""
        if entries and all(e.kind == "model" for e in entries):
            self.say(tr("br.m3d_only"))
            return
        self.show_board()
        self.board.add_entries(entries)

    def snapshot_to_board(self):
        """뷰어에 보이는 현재 화면(프레임)을 이미지 한 장으로 보드에"""
        if self._in_3d():
            self.say(tr("say.m3d_no_board"))
            return
        if self.mode != "viewer" or self._ref() is None:
            self.say(tr("say.board_nothing"))
            return
        img = self.canvas.grabFramebuffer()
        if img.isNull():
            self.say(tr("say.board_nothing"))
            return
        self.show_board()
        self.board.add_image(img, tr("board.snapshot"))

    def _board_changed(self):
        self.bg_acts[self.board.bg].setChecked(True)
        self.qact["board_gray"].setChecked(self.board.gray)
        self.qact["board_draw"].setChecked(self.board.drawing)
        if self.mode == "board":
            self._update_title()

    def show_browser(self, folder=None, select=None):
        """같은 창에서 썸네일 격자를 펼친다. folder 가 없으면 지금 보던 파일의 폴더, select 는 선택·스크롤할 파일."""
        if folder is None:
            src = self.current_source()
            if src is not None:
                folder = src.folder if isinstance(src, Sequence) else Path(src).parent
                select = src if select is None else select
            else:
                folder = self.browser.folder or Path(self._start_dir())
        self.compact.leave()
        folder = Path(folder)
        if not folder.is_dir():
            folder = Path.home()
        if isinstance(select, Sequence) and not (self.seq_mode or self.prefs.group(folder)):
            select = select.path_for(select.first)     # 낱장 목록에는 묶음이 없다: 첫 장을 고른다
        self.show_browser_screen(folder, select)

    def show_browser_screen(self, folder=None, select=None):
        """썸네일 화면으로 바꾼다. folder 가 없으면 지금 탭 그대로(디스크를 확인하지 않는다)"""
        self.session_viewer = None
        self.sync.pause()
        self.mode = "browser"
        self._from_board = False
        self.stack.setCurrentWidget(self.browser)
        self.panel.setVisible(self._panel_shown())
        self.controls.setVisible(False)
        if folder is not None:
            self.browser.show_folder(folder, select)
        self._sync_panel_folder()
        self.browser.view.setFocus()
        self._mode_changed()

    def set_seq_mode(self, on: bool):
        """「시퀀스」 모드: 화면은 탐색·뷰어 그대로, 목록(브라우저·패널)만 폴더와 시퀀스 묶음으로 거른다"""
        if on != self.seq_mode:
            self.seq_mode = on
            self.browser.set_seq_only(on)
            self.panel.br.set_seq_only(on)
            self.controls.set_seq_mode(on)
            self._sync_kind_menu()
        self._sync_modebar()

    def set_kind_filter(self, kind: str):
        """보기 > 종류 골라 보기(단추와 같은 상태). 「시퀀스」 모드에서는 거르지 않는다."""
        if not self.seq_mode:
            self.browser.set_kind_filter(kind)

    def _sync_kind_menu(self, _kind=None):
        for k in ("all", "image", "video", "model"):
            qa = self.qact[f"kind_{k}"]
            qa.setChecked(k == self.browser.kind_filter)
            qa.setEnabled(not self.seq_mode)

    def show_seq(self):
        """전환 줄 「시퀀스」: 시퀀스를 보는 중이면 그 화면 그대로, 아니면 목록(썸네일)으로"""
        self.set_seq_mode(True)
        p = self.canvas.player(self.canvas.active_slot)
        if self.mode == "board":
            self.show_browser(self.browser.folder)
        elif self.mode == "viewer" and not isinstance(p.source if p is not None else None, Sequence):
            self.show_browser()

    def leave_board(self):
        """전환 줄 「뷰어」 단추: 시퀀스 필터를 풀고, 보드에 있으면 Finder(썸네일)로"""
        self.set_seq_mode(False)
        if self.mode == "board":
            self.show_browser(self.browser.folder)
        else:
            self._sync_modebar()

    def toggle_board(self):
        """위쪽 「보드」 단추: 보드로 갔다가, 보드에서 다시 누르면 Finder(썸네일)로 돌아온다"""
        if self.mode == "board":
            self.show_browser(self.browser.folder)
        else:
            self.show_board()

    def _canvas_double(self):
        """뷰어를 더블클릭하면 썸네일로 돌아간다(전체 화면은 Enter·단추). 더블클릭으로 열었을 때의 둘째 클릭은 무시한다."""
        if time.monotonic() - self._opened_at < QApplication.doubleClickInterval() / 1000.0 + 0.15:
            return
        if self.compact.on:      # 간략히 보기의 더블클릭은 끝내기(썸네일로 나가지 않는다). 그 위의 전체 화면이면 전체 화면부터
            self.toggle_fullscreen() if self.isFullScreen() else self.compact.leave()
            return
        if self.isFullScreen():
            self.toggle_fullscreen()
        self.back_to_browser()

    def back_to_browser(self):
        """뷰어 → 썸네일(보드에서 연 뷰어면 보드로)"""
        if self.mode != "viewer":
            return
        if self._from_board:
            self.show_board()
        else:
            self.show_browser()

    def _nav_event(self, ev) -> bool:
        """뒤로·앞으로 신호: 마우스 옆 버튼, 「뒤로」·「앞으로」 키(마우스 프로그램이 버튼 대신 보낸다), 윈도우의 Alt+←/→.
        맥에서는 마우스 프로그램이 버튼 대신 쓸기 동작으로 보내기도 한다(왼쪽 180 = 뒤로, 오른쪽 0 = 앞으로)."""
        t = ev.type()
        if t in (QEvent.MouseButtonPress, QEvent.MouseButtonRelease, QEvent.MouseButtonDblClick) \
                and ev.button() in (Qt.BackButton, Qt.ForwardButton):
            back = ev.button() == Qt.BackButton
            if t == QEvent.MouseButtonPress:
                self._nav_press(back, "button")
            elif t == QEvent.MouseButtonRelease and self._nav_last[:2] == ("button", back):
                self._nav_last = ("button", back, time.monotonic())   # 길게 눌렀다 뗄 때 따라오는 다른 신호도 거른다
            return True
        if t in (QEvent.KeyPress, QEvent.KeyRelease):
            k = ev.key()
            if t == QEvent.KeyPress and self._copy_key(ev):
                return True
            if k in (Qt.Key_Back, Qt.Key_Forward):
                if t == QEvent.KeyPress and not ev.isAutoRepeat():
                    self._nav_press(k == Qt.Key_Back, "key")
                return True
            return t == QEvent.KeyPress and k in (Qt.Key_Left, Qt.Key_Right) and self._alt_arrow(ev)
        if t == QEvent.NativeGesture and ev.gestureType() == Qt.SwipeNativeGesture and ev.value() in (0.0, 180.0):
            if time.monotonic() - self._nav_swipe_at > 0.05:     # 한 번 누름을 시작·끝 두 신호로 보내는 프로그램이 있다
                self._nav_press(ev.value() == 180.0, "swipe")
            self._nav_swipe_at = time.monotonic()   # nav 가 오래 걸려도 밀려 있던 둘째 신호를 거르게 끝난 뒤에 잰다
            return True
        return False

    def _nav_press(self, back: bool, kind: str):
        """한 번 누름이 두 가지 신호(버튼+키 등)로 올 수 있다: 종류가 다른 같은 방향 신호가 0.3초 안이면 한 번만.
        같은 종류를 빠르게 두 번 누른 것은 두 번."""
        last_kind, last_back, at = self._nav_last
        if kind != last_kind and back == last_back and time.monotonic() - at < 0.3:
            return
        self._nav_last = (kind, back, time.monotonic())
        self.nav(back)
        self._nav_last = (kind, back, time.monotonic())

    def _alt_arrow(self, ev) -> bool:
        """윈도우 Alt+←/→. 지금 화면에서 그 키를 쓰는 동작(다른 프리셋·사용자 지정)이 있으면 그 동작, 없으면 뒤로·앞으로.
        글자를 입력하는 칸에서는 건드리지 않는다."""
        if not ALT_ARROW_NAV or ev.modifiers() & ~Qt.KeypadModifier != Qt.AltModifier or self._typing():
            return False
        if self._key_action(ev) is not None:
            self.keyPressEvent(ev)     # 목록 위젯이 Alt+← 를 먼저 먹지 않게 여기서 실행한다
        elif not ev.isAutoRepeat():
            self._nav_press(ev.key() == Qt.Key_Left, "alt")
        return True

    def _copy_key(self, ev) -> bool:
        """뷰어의 「프레임 복사」 키는 파일 목록이 먼저 먹지 않게(파일 이름을 복사해 버림) 여기서 실행한다. 글자 입력칸은 그대로."""
        if self.mode != "viewer" or self._typing():
            return False
        a = self._key_action(ev)
        if a is None or a.id != "frame_copy":
            return False
        self.keyPressEvent(ev)
        return True

    def _typing(self) -> bool:
        f = self.focusWidget()
        return isinstance(f, (QLineEdit, QTextEdit, QPlainTextEdit, QAbstractSpinBox)) or (isinstance(f, QComboBox) and f.isEditable())

    def _nav_folder_changed(self, folder):
        if self._nav_fwd is not None and self._nav_fwd[1] != folder:
            self._nav_fwd = None        # 다른 폴더로 갔으면 「앞으로」는 폴더 기록만 따른다

    def nav(self, back: bool):
        """뒤로: 전체 화면 해제 → 뷰어·보드에서 썸네일로 → 앞서 보던 폴더. 앞으로: 그 반대."""
        if QApplication.activeModalWidget() is not None or QApplication.activePopupWidget() is not None:
            return
        if self.isFullScreen():
            if back:
                self.toggle_fullscreen()
        elif self.mode == "browser":
            to, self._nav_fwd = self._nav_fwd, None
            if back:
                self.browser.go_back()
            elif to is not None and to[1] == self.browser.folder:
                self.show_viewer() if to[0] == "viewer" else self.show_board()
            else:
                self.browser.go_forward()
        elif back:
            if self.mode == "board" and self.board.popup is not None:
                self.board.close_popup()
                return
            was = self.mode
            if was == "viewer":
                self.back_to_browser()
            else:
                self.show_browser(self.browser.folder)
            if self.mode == "browser":
                self._nav_fwd = (was, self.browser.folder)

    def toggle_browser(self):
        if self.mode == "viewer":
            self.show_browser()
        elif self.mode == "board":
            self.show_browser(self.browser.folder)
        else:
            self.show_viewer()

    def escape(self):
        """Esc: 전체 화면이면 나가고, 간략히 보기면 끝내고, 보드에서 연 뷰어면 보드로, 뷰어면 이 폴더의 브라우저를, 보드면 선택을 푼다."""
        if submenu.close_settings(self):     # 자막 설정 패널이 열려 있으면 그것부터 닫는다
            return
        if self.isFullScreen():
            self.toggle_fullscreen()
        elif self.compact.on:
            self.compact.leave()
        elif self.mode == "viewer":
            self.back_to_browser()
        elif self.mode == "browser":
            self.browser.clear_selection()
        elif self.mode == "board":
            if not self.board.end_draw():       # 그리기 중이면 그것부터 끝낸다(선택은 그대로)
                self.board.clear_selection()

    def _panel_follow_browser(self):
        """브라우저에서 파일을 열면 왼쪽 패널도 그 폴더·같은 정렬로(이전/다음 파일 순서가 브라우저와 같아진다)"""
        b = self.browser
        self.panel.br.set_sort(b.sort_key, b.sort_desc)
        self.panel.set_folder(b.folder)
        self.panel.br.search.setText(b.search.text())   # 폴더를 옮기면 검색이 비워지므로 그 뒤에

    def _sync_panel_folder(self):
        """썸네일 화면: 파일 목록을 격자의 폴더·정렬·검색에 맞춘다. 목록이 안 보이면 폴더를 읽지 않는다"""
        b, p = self.browser, self.panel.br
        if self.mode != "browser" or self.panel.isHidden() or b.folder is None or b._loading:
            return      # 읽는 중이면 다 읽은 뒤에(_browser_loaded)
        if p.folder != b.folder:
            self._panel_follow_browser()
            return
        if (p.sort_key, p.sort_desc) != (b.sort_key, b.sort_desc):
            p.set_sort(b.sort_key, b.sort_desc)
        p.search.setText(b.search.text())

    def _browser_rescanned(self, folder):
        """격자가 같은 폴더를 다시 읽으면(새로 고침 등) 목록도 다시 읽는다"""
        again = self.browser._loading and self.panel.folder == folder and self.panel.ready
        self._panel_reload = folder if again else None
        self._sync_panel_folder()

    def _browser_loaded(self):
        again, self._panel_reload = self._panel_reload, None
        if again == self.browser.folder and self.mode == "browser" and not self.panel.isHidden():
            self.panel.br.reload()
        self._sync_panel_folder()

    _panel_reload = None

    def _panel_moved(self, folder):
        """썸네일 화면에서 파일 목록의 폴더를 옮기면 격자도 간다(같은 폴더면 아무것도 안 해 되먹임이 끊긴다)"""
        if self.mode == "browser" and not self.panel.isHidden() and folder != self.browser.folder:
            self.browser.navigate(folder)
            self.browser.view.setFocus()

    def open_from_browser(self, e: Entry):
        """썸네일을 열면 뷰어로. 뷰어의 이전/다음 파일은 브라우저의 현재 정렬·검색 순서를 따른다."""
        if self.browser.folder is not None:
            self._panel_follow_browser()
        self._opened_at = time.monotonic()
        self.show_viewer()
        for i in range(1, MAX_SLOTS):       # 앞서 비교하던 칸은 비우고 이 파일 하나만 한 장 보기로
            if self.canvas.player(i) is not None:
                self.canvas.clear(i)
                self.sync.offsets[i] = 0
        if self.canvas.layout != "single":
            self.canvas.set_layout("single")
        self._load_entries([e], 0)
        self._add_recent(e.path)
        self.cfg.setValue("last_dir", str(self.browser.folder or e.path.parent))

    def send_compare(self, entries: list[Entry], sync_panel: bool = True):
        es = list(entries)[:MAX_SLOTS]
        n = len(es)
        if n < 2:
            return
        for i in range(n, MAX_SLOTS):
            if self.canvas.player(i) is not None:
                self.canvas.clear(i)
                self.sync.offsets[i] = 0
        if sync_panel and self.browser.folder is not None:
            self._panel_follow_browser()
        self.show_viewer()
        self._load_entries(es, 0)
        self.canvas.set_layout("side" if n == 2 else "quad")
        self.canvas.fit()
        self._add_recent(es[0].path)

    def load_into_slot(self, slot: int, entries: list[Entry]):
        """브라우저 받침에서 슬롯으로 끌어 넣기(브라우저에 머문다)"""
        es = [e for e in entries if e.kind != "model"]
        if len(es) < len(entries):
            self.say(tr("br.m3d_skip", n=len(entries) - len(es)) if es else tr("br.m3d_only"))
        if es:
            self._load_entries(es[:MAX_SLOTS - slot], slot)

    def _refresh_tray(self):
        names = []
        for i in range(MAX_SLOTS):
            p = self.canvas.player(i)
            names.append(seq_label(p.source) if p is not None and isinstance(p.source, Sequence)
                         else (p.title if p is not None and p.source else ""))
        self.browser.set_slot_text(names)

    def _load_entries(self, entries: list[Entry], first_slot: int):
        self.session_viewer = None     # 새로 여는 것이 되살리기보다 먼저
        self.opened += 1
        rest =[e for e in entries if e.kind != "model"]     # 3D 는 캔버스(mpv)에 넣지 않는다
        if entries and not rest:
            self._show_model(entries[0].path)
            return
        if len(rest) < len(entries):
            self.say(tr("br.m3d_skip", n=len(entries) - len(rest)))
            entries = rest
        self._leave_model()
        c, s = self.canvas, self.sync
        slots = list(range(first_slot, min(MAX_SLOTS, first_slot + len(entries))))
        empty_before = [c.player(i) is None for i in range(MAX_SLOTS)]
        live = [i for i, p in enumerate(c.players()) if p is not None and p.source is not None]
        keep_t = s.time if live and min(live) not in slots else None  # 기준 슬롯이 남으면 같은 시각에 맞춘다
        new_seqs = [e.seq for e in entries if e.seq is not None]
        kept = [c.player(i) for i in live if i not in slots and isinstance(c.player(i).source, Sequence)]
        fps = seqfps.initial_fps(new_seqs, self.seq_mem, self.seq_fps_default, kept[0].fps if kept else None)  # 기억 -> 기본값, 비교 중이면 남은 칸과 같은 fps
        if new_seqs:
            self.controls.set_fps(fps)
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
        c.set_active_slot(slots[0])
        c.fit()
        if self.open_autoplay and any(e.kind != "image" for e in entries):
            s.start()   # 영상·시퀀스·오디오는 열자마자 재생(여러 슬롯이면 함께)
        else:
            s.pause()
        self._slots_changed()

    def _later(self, slot: int, fn, wait: float = 5.0):
        """슬롯의 영상 정보가 준비된 뒤 한 번 실행(최대 wait 초 대기)"""
        self._pending.append((slot, fn, time.time() + wait,time.time() + 0.05))  # 이전 파일 정보는 Player.load 가 비우므로 거의 바로 실행(옛 0.3초 보호 구간 불필요)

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

    def _neighbors(self, src) -> tuple[list[Entry], int]:
        """src 가 든 폴더의 항목 목록과 그 위치. 패널이 그 폴더를 보여 주는 중이면 패널의 정렬·검색 순서를, 아니면 폴더를 바로 나열한다(패널 이동은 건드리지 않는다)."""
        parent = src.folder if isinstance(src, Sequence) else Path(src).parent
        if self.panel.folder == parent and self.panel.ready:
            es = self.panel.entries
            i = self.panel.index_of(src)
            if i >= 0:
                return es, i
        # 「숨김 보기」가 꺼져 있어도 지금 보는 파일(시퀀스의 장들)은 목록에 남긴다
        keep = [src.path_for(n).name for n in src.numbers] if isinstance(src, Sequence) else [Path(src).name]
        es = list_entries(parent, keep=keep, **self._list_kwargs(parent))
        if isinstance(src, Sequence):
            if self.seq_mode:
                es = [e for e in es if e.seq is not None]
            elif not any(e.matches(src) for e in es):
                # 낱장 목록인데 시퀀스를 보는 중(「시퀀스」 화면·「시퀀스 열기」에서 연 것): 그 시퀀스만 한 항목으로
                show = self.browser.show_hidden
                others = {seq_id(e.seq) for e in list_entries(parent, hidden=show, keep=keep)
                          if e.seq is not None and not e.matches(src)}
                es = list_entries(parent, expand=others, hidden=show, keep=keep)
        if not self.seq_mode:  # 패널 목록을 못 쓸 때도 종류 거르기는 지킨다(지금 연 파일은 남긴다)
            es = [e for e in es if kind_ok(self.browser.kind_filter, e.kind) or e.matches(src)]
        return es, next((k for k, e in enumerate(es) if e.matches(src)), -1)

    def step_entry(self, delta: int):
        """선택 슬롯의 이전/다음 파일(시퀀스는 한 항목, 3D 포함)"""
        slot = self.canvas.active_slot
        src = self.current_source()
        if src is None:
            return
        pend = self._step_pending
        if self._key_repeat and pend is not None and pend[0] == slot:
            es, i = pend[1], pend[2]   # 꾹 누르는 중: 열지 않고 목적지만 앞으로 옮긴다
        else:
            es, i = self._neighbors(src)
        if i < 0 or not es:
            return
        j = (i + delta) % len(es)
        if self._key_repeat:
            self._step_pending = (slot, es, j)
            if not self._step_timer.isActive():
                self._step_timer.start(150)   # 반복 중엔 150ms 마다 그때의 목적지 하나만 연다(사이의 것은 건너뜀)
            return
        self._step_pending = None
        self._step_timer.stop()
        self._load_entries([es[j]], slot)

    def _step_flush(self):
        pend, self._step_pending = self._step_pending, None
        if pend is not None:
            self._load_entries([pend[1][pend[2]]], pend[0])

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
        pl = self.canvas.player(slot)
        is_seq = pl is not None and isinstance(pl.source, Sequence)
        a = self._act(m, AC.BY_ID["seq_open_single"].name, lambda: self.open_frame_single(slot), tip=AC.tip("seq_open_single"))
        a.setEnabled(is_seq)
        a = self._act(m, AC.BY_ID["seq_reveal"].name, lambda: self.reveal_frame(slot), tip=AC.tip("seq_reveal"))
        a.setEnabled(is_seq)
        a = self._act(m, tr("slot.clear", n=slot + 1), lambda: self.clear_slot(slot), tip=AC.tip("clear_slot"))
        a.setEnabled(has)
        a = self._act(m, AC.BY_ID["offset_reset"].name, lambda: self.sync.set_offset(slot, 0), tip=AC.tip("offset_reset"))
        a.setEnabled(has and self.sync.offsets[slot] != 0)
        shellmenu.add_viewer(m, self, pl.source if pl else None)
        if self.compact.on:      # 메뉴 막대가 없으므로 여기서 모든 메뉴를 쓴다
            m.addSeparator()
            m.addAction(self.qact["compact_view"])
            for top in self.menuBar().actions():
                m.addAction(top)
        m.exec(self.canvas.mapToGlobal(pos))

    def _frame_file(self, slot: int | None = None) -> Path | None:
        """슬롯(기본 선택 슬롯)에 열린 시퀀스의 지금 프레임 파일. 시퀀스가 아니면 None"""
        slot = self.canvas.active_slot if slot is None else slot
        pl = self.canvas.player(slot)
        if pl is None or not isinstance(pl.source, Sequence):
            return None
        files = pl.source.frame_files()
        return files[max(0, min(len(files) - 1, int(pl.frame)))]

    def open_frame_single(self, slot: int | None = None):
        """재생 중에도: 슬롯의 시퀀스 지금 프레임 파일 하나를 새 낱장으로 연다(정책·폴더 설정과 무관)"""
        slot = self.canvas.active_slot if slot is None else slot
        f = self._frame_file(slot)
        if f is None:
            self.say(tr("say.not_seq"))
            return
        self._load_entries([Entry(f, "image")], slot)

    def reveal_frame(self, slot: int | None = None):
        """Finder/탐색기에서 지금 프레임 파일을 선택해 보여 준다"""
        f = self._frame_file(slot)
        if f is None:
            self.say(tr("say.not_seq"))
            return
        reveal(f)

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
        if e.mimeData().hasUrls() or e.mimeData().hasFormat(MIME) or e.mimeData().hasFormat(ITEMS_MIME) or e.mimeData().hasFormat(SLOT_MIME):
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
        if md.hasFormat(SLOT_MIME):
            src = int(bytes(md.data(SLOT_MIME)).decode())
            if slot is not None:
                self.swap_slots(src, slot)
            e.acceptProposedAction()
            return
        if md.hasFormat(ITEMS_MIME):
            if self.mode == "viewer":
                es = entries_from_mime(md)
                if es:
                    self.show_viewer()
                    self._load_entries(es, (slot if slot is not None else self.canvas.active_slot) if len(es) == 1 else 0)
                    self._add_recent(es[0].path)
                    e.acceptProposedAction()
            return
        if md.hasFormat(MIME):
            import json
            es = [self.panel.entries[i] for i in json.loads(bytes(md.data(MIME)).decode())]
            if es:
                self._load_entries(es, (slot if slot is not None else self.canvas.active_slot) if len(es) == 1 else 0)
                self._add_recent(es[0].path)
            e.acceptProposedAction()
            return
        paths = [str(Path(u.toLocalFile())) for u in md.urls() if u.isLocalFile()]     # 윈도우: 「\」 표기로
        if not paths:
            return
        subs = [p for p in paths if subtitles.is_subtitle(p)]
        paths = [p for p in paths if p not in subs]
        single_file = len(paths) == 1 and not Path(paths[0]).is_dir()
        if paths:
            self.open_paths(paths, slot if (single_file and slot is not None) else None if single_file else 0)
        if subs:      # 영상과 함께 놓았으면 방금 연 영상에, 자막만 놓았으면 놓은 칸(없으면 선택 칸)의 영상에
            submenu.attach(self, subs, None if paths and not single_file else slot)
        e.acceptProposedAction()

    # ================= 표시 갱신 =================
    def eventFilter(self, obj, ev):
        if self._floating and self._fs_event(obj, ev):
            return True
        if ev.type() == QEvent.KeyPress and obj in self._vol_views and self._left_volume_key(obj, ev):
            return True
        if obj is self._nav_win:
            return self._nav_event(ev)
        if obj is self.canvas and ev.type() == QEvent.MouseButtonPress and ev.button() == Qt.LeftButton and self._pill_press(ev):
            return True
        if obj is self.canvas and ev.type() == QEvent.MouseMove and self._pill_move(ev):
            return True
        if obj is self.canvas and ev.type() == QEvent.MouseButtonRelease:
            self._pill = None
        if obj is self.canvas and ev.type() == QEvent.Resize:
            self.overlay.setGeometry(self.canvas.rect())
            self.overlay.raise_()
            if self._floating:
                QTimer.singleShot(0, self._lift_subs)    # 막대가 새 자리를 잡은 뒤에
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
        # self 를 걸어 두면 창이 먼저 없어져도 부르지 않는다(닫힌 「새 창」)
        QTimer.singleShot(4000, self, lambda m=msg: self.st_msg.setText("") if self.st_msg.text() == m else None)

    def _layout_changed(self, name):
        self.controls.set_layout_checked(name)
        self.layout_acts[name].setChecked(True)
        self.overlay.update()

    def _active_changed(self, slot):
        self.sync.set_audio_slot(slot)
        self.act_frame_all.setChecked(self.all_frames_now())
        self.aspect_acts[self.canvas.aspect_name()].setChecked(True)
        self.crop_acts[self.canvas.crop_name()].setChecked(True)
        self._update_title()
        self.overlay.update()
        self.framegrab.update_buttons()

    def _slots_changed(self):
        for i, p in enumerate(self.canvas.players()):
            if p is not None:
                self.sync.apply_new_player(i)
        ref = self._ref()
        self._missing = []
        if ref is not None and isinstance(ref.source, Sequence):
            self._missing = [n - ref.source.first for n in ref.source.missing]
        self.act_frame_all.setChecked(self.all_frames_now())
        self.panel.mark_current([p.source for p in self.canvas.players() if p is not None and p.source]
                                + ([self.model_path] if self.model_path is not None else []))
        self.sync.set_audio_slot(self.canvas.active_slot)
        if self.deinterlace:
            self._apply_deinterlace()
        self._refresh_tray()
        self._update_title()
        self.overlay.update()

    def _update_title(self):
        if self.mode == "board":
            self.setWindowTitle(f"{self.board.title()} — {tr('app.name')}")
            return
        if self.mode == "browser" and self.browser.folder is not None:
            f = self.browser.folder
            self.setWindowTitle(f"{disp(f.name or str(f))} — {tr('app.name')}")
            return
        p = self.canvas.player(self.canvas.active_slot)
        name = (seq_label(p.source) if isinstance(p.source, Sequence) else p.title) if p and p.source else ""
        if self.model_path is not None:
            name = disp(self.model_path.name)
        self.setWindowTitle(f"{name} — {tr('app.name')}" if name else tr("app.name"))

    def _ref(self):
        """시간·프레임 표시의 기준 플레이어(불러온 첫 슬롯)"""
        return next((p for p in self.canvas.players() if p is not None and p.source is not None), None)

    def _seek_wave(self, slot: int, frac: float):
        """파형의 frac(0~1) 지점으로 — 타임라인과 같은 공통 시계 탐색"""
        p = self.canvas.player(slot)
        if p is not None and p.duration > 0:
            self.sync.seek_time(frac * p.duration - self.sync.offsets[slot] / p.fps)
            self.overlay.update()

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
        self.framegrab.update_buttons()
        ct.set_playing(s.playing)
        ct.set_speed(s.speed)
        submenu.sync(self)
        rf = self._ref()
        if rf is not None and isinstance(rf.source, Sequence):
            ct.set_fps(rf.fps)   # 칸은 기준 슬롯 시퀀스의 fps 를 따라간다
        n = s.frame_count
        fr = min(s.frame, max(0, n - 1))
        fps = s.fps
        ab = tuple(None if t is None else round(t * fps) for t in s.ab)
        ct.timeline.set_state(0 if still else n, fr, ab, self._missing)
        ct.timeline.set_cached([] if still else self.seqcache.timeline_runs(self._ref()))
        self._sync_cache_menu()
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
        self._update_chapters(ref, fps)
        self._frame_text = f"{base + fr} / {base + n - 1}" if ps and not still else ""
        self._status()
        self.compact.sync()
        self._lift_subs()       # 자막이 늦게 붙거나 파일·배치가 바뀐 경우(값이 같으면 아무것도 안 함)
        key =(self.canvas.layout, self.canvas.active_slot, self.canvas.wipe_pos, self.canvas.size().toTuple(),
               tuple(self.overlay.slot_text(i) for i in range(MAX_SLOTS)), tuple(self.seqcache.badge(i) for i in range(MAX_SLOTS)),
               self.overlay.show_labels,
               self.overlay.show_frames, self.overlay.wave_positions(), self.canvas.wipe_vertical)
        if key != self._ovl_key:
            self._ovl_key = key
            self.overlay.update()

    def _status(self):
        if self.mode == "board":
            self.st_zoom.setText(f"{round(self.board.view.zoom * 100)}%")
            for w in (self.st_res, self.st_fps, self.st_note, self.st_seq, self.st_cache, self.st_frame, self.st_pix):
                w.setText("")
            self.st_res.setToolTip(AC.plain_tip(tr("st.res"), tr("st.res.d")))
            return
        if self.mode == "browser" or self.model_path is not None:   # 썸네일·3D 화면: 직전 영상 정보를 남기지 않는다
            for w in (self.st_zoom, self.st_res, self.st_fps, self.st_note, self.st_seq, self.st_cache, self.st_frame, self.st_pix):
                w.setText("")
            return
        c = self.canvas
        self.st_zoom.setText(f"{c.zoom_percent:.0f}%")
        p = c.player(c.active_slot) or self._ref()
        slot = next((i for i, q in enumerate(c.players()) if q is p and p is not None), c.active_slot)
        w, h = c.source_size(slot)
        if not w and p:
            w, h = p.size
        txt, tip = (f"{w}×{h}" if w else ""), AC.plain_tip(tr("st.res"), tr("st.res.d"))
        note = ""
        if w and c.is_limited(slot):
            dw, dh = c.display_size(slot)
            note = tr("st.limited", w=dw, h=dh)
        elif w and c.is_reduced(slot):
            dw, dh = c.display_size(slot)
            note = tr("st.reduced", w=dw, h=dh)
        self.st_res.setText(txt)
        self.st_res.setToolTip(tip)
        self.st_note.setText(note)
        self.st_note.setToolTip(tip if note else "")
        still = bool(p) and p.has_media and p.frame_count <= 1
        self._status_fps(p, still)
        self.st_fps.reserve = self._fps_w if self.st_fps.text() else 0   # 이미지: 빈 fps 칸이 축소 안내를 멀리 밀지 않게
        ftext = getattr(self, "_frame_text", "")
        last = ftext.rsplit(" ", 1)[-1]   # 가장 긴 번호(끝/끝) 폭을 잡아 두어 번호가 커져도 옆 글이 밀리지 않게
        fm = self.st_frame.fontMetrics()
        self.st_frame.setMinimumWidth(max(self._frame_w, fm.horizontalAdvance(f"{'0' * len(last)} / {'0' * len(last)}") + 8))
        self.st_frame.setText(ftext)
        if self.seq_mode:
            self.controls.b_cache.setEnabled(p is not None and isinstance(p.source, Sequence))
            self.controls.b_cache.setChecked(bool(p is not None and self.seqcache.is_on(p)))
        ctxt, ctip = self.seqcache.status(p)
        self.st_cache.setText(ctxt)
        self.st_cache.setToolTip(ctip)
        if self._pix:
            r, g, b, a = (round(v * 255) for v in self._pix["rgba"])
            self.st_pix.setText(f"{self._pix['slot'] + 1}  ({self._pix['x']}, {self._pix['y']})   "
                                f"RGBA {r} {g} {b} {a}")
        else:
            self.st_pix.setText("")

    def _status_fps(self, p, still: bool):
        """fps 칸·시퀀스 요약. 시퀀스: 「목표 24 / 실제 23.9fps」(재생 중), 정지는 목표만. 영상은 「24 fps」."""
        src = p.source if p is not None else None
        if p is None or src is None or still or not isinstance(src, Sequence):
            self.st_fps.setText(f"{p.fps:g} fps" if p is not None and src is not None and not still else "")
            self.st_seq.setText("")
            self.st_fps.setToolTip("")     # 시퀀스일 때만 설명을 붙인다(언어를 바꿔도 옛 언어 풍선이 남지 않게)
            self.st_seq.setToolTip("")
            return
        s = self.sync
        playing = s.playing and p is not None and not p.paused
        speed = s.speed if s.direction > 0 else 1.0
        kind, t, m = timefmt.fps_text(p.fps * speed, s.measured_fps if s.direction > 0 else None, playing)
        self.st_fps.setText(tr("st.fps_live", t=t, m=m) if kind == "live" else tr("st.fps_target", t=t))
        self.st_fps.setToolTip(AC.plain_tip(tr("st.fps"), tr("st.fps.d")))
        a, b, n, f = timefmt.seq_summary(src.first, src.last, src.count, p.fps, src.padding)
        self.st_seq.setText(tr("st.seq", a=a, b=b, n=n, fps=f))
        self.st_seq.setToolTip(AC.plain_tip(tr("st.seq.name"), tr("st.seq.d")))

    # ================= 재생 조작 =================
    SEQ_FRAMES = {5.0: 1, 60.0: 10, 30.0: 30}   # 시퀀스에서 5초/1분/30초 건너뛰기 동작이 가는 프레임 수(←→ 1, Shift 10, Ctrl 30)

    def seek_by(self, sec: float):
        """상대 탐색(±초) + 화면 표시(OSD: 아이콘·위치 막대·±초). 시퀀스는 같은 동작이 ±프레임(1·10·30)으로 바뀐다(재생 중이면 계속 재생)."""
        s = self.sync
        ref = self._ref()
        n = self.SEQ_FRAMES.get(abs(sec))
        if n and ref is not None and isinstance(ref.source, Sequence):
            d = n if sec > 0 else -n
            tot = max(1, s.frame_count)
            if s.playing:
                fr = max(0, min(tot - 1, s.frame + d))
                s.seek_frame(fr)
            else:                       # 정지 중: ◀▶ 와 같은 길(연타해도 누른 만큼)
                s.step(d)
                fr = s.target_frame
            first = self._first_number() or 1
            self.overlay.show_osd("seek_f" if d > 0 else "seek_b", tr("osd.frames", v=f"{d:+d}"), fr / max(1, tot - 1),
                                  f"{first + fr} / {first + tot - 1}")
            return
        dur = s.duration
        s.seek_relative(sec)
        if dur > 0:
            t = max(0.0, min(dur, s.time + sec))
            self.overlay.show_osd("seek_f" if sec >= 0 else "seek_b", tr("osd.sec", v=f"{sec:+g}"), t / dur,
                                  f"{timefmt.fmt_time(t)[:-4]} / {timefmt.fmt_time(dur)[:-4]}")

    def toggle_play(self):
        """재생/정지 + 화면 표시(OSD). 3D 화면에서는 동작 재생/멈춤."""
        if self._in_3d():
            g = self.model_view.gl
            g.set_playing(not g.playing)
            return
        self.sync.toggle()
        self.overlay.show_osd("pause" if not self.sync.playing else "play", "")

    def seek_end(self):
        self.sync.seek_time(max(0.0, self.sync.duration - 1.0 / self.sync.fps))

    def set_speed(self, v: float):
        self.sync.set_speed(v)
        self.controls.set_speed(v)
        self.say(tr("say.speed", v=f"{self.sync.speed:g}"))
        self.overlay.show_osd("speed", f"{self.sync.speed:g}x")

    def speed_mul(self, f: float):
        self.set_speed(self.sync.speed * f)

    def show_speed(self):
        self.say(tr("speed.now", v=f"{self.sync.speed:g}"))

    def stop_and_clear(self):
        """재생을 멈추고 슬롯·파일 목록을 모두 비운다"""
        self.session_viewer = None
        self.opened += 1
        self._leave_model()
        self.sync.pause()
        for i in range(MAX_SLOTS):
            if self.canvas.player(i) is not None:
                self.canvas.clear(i)
            self.sync.offsets[i] = 0
        self.panel.clear_list()
        self._pending = []
        self._slots_changed()
        self.say(tr("say.cleared"))

    def goto_position(self, text: str | None = None):
        """시간·프레임·타임코드를 입력받아 그 위치로(text 를 주면 입력창 없이)"""
        if self._ref() is None:
            self.say(tr("say.empty_slot"))
            return
        if text is None:
            text, ok = QInputDialog.getText(self, tr("dlg.goto.title"), tr("dlg.goto.label"))
            if not ok:
                return
        r = timefmt.parse_position(text, self.sync.fps, self._first_number())
        if r is None:
            self.say(tr("say.goto_bad", t=text.strip()))
            return
        if r[0] == "time":
            self.sync.seek_time(r[1])
        else:
            self.sync.seek_frame(r[1])
        self.say(tr("say.goto", t=text.strip()))

    def goto_frame(self, text: str | None = None):
        """프레임 번호(시퀀스는 파일 번호, 영상은 1부터)를 입력받아 그 프레임으로(text 를 주면 입력창 없이)"""
        ref = self._ref()
        if ref is None:
            self.say(tr("say.empty_slot"))
            return
        n, first = self.sync.frame_count, self._first_number()
        if text is None:
            cur = str((first if first is not None else 1) + min(self.sync.frame, max(0, n - 1)))
            text, ok = QInputDialog.getText(self, tr("dlg.gotoframe.title"), tr("dlg.gotoframe.label", a=first if first is not None else 1,
                                            b=(first if first is not None else 1) + n - 1), text=cur)
            if not ok:
                return
        fr = timefmt.parse_frame(text, n, first)
        if fr is None:
            self.say(tr("say.goto_bad", t=text.strip()))
            return
        self.sync.seek_frame(fr)
        self.say(tr("say.goto", t=text.strip()))

    def open_screenshot_dir(self):
        d = self.screenshot_dir()
        d.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(d)))
        self.say(tr("say.shotdir_open", path=d))

    # ---- 챕터 ----
    def _read_chapters(self, ref) -> list[tuple[float, str]]:
        try:
            lst = ref.m.chapter_list or []
        except Exception:
            return []
        return [(float(c.get("time", 0.0)), str(c.get("title") or "")) for c in lst]

    def _update_chapters(self, ref, fps):
        """챕터는 파일이 새로 열린 직후에 늦게 채워질 수 있어 틱마다 읽어 바뀔 때만 반영한다"""
        new = self._read_chapters(ref) if ref is not None and ref.has_media else []
        if new != self._chapters or self._chap_key is None:
            self._chap_key = True
            self._chapters = new
            has = bool(new)
            for k in ("chapter_next", "chapter_prev"):
                self.qact[k].setEnabled(has)
            self.menus["play/chapters"].menuAction().setEnabled(has)
        self.controls.timeline.set_chapters([round(t * fps) for t, _ in self._chapters] if len(self._chapters) > 1 or
                                            (self._chapters and self._chapters[0][0] > 0.01) else [])

    def chapter_step(self, d: int):
        ch = self._chapters
        if not ch:
            self.say(tr("say.chapter_none"))
            return
        t = self.sync.time
        if d > 0:
            nxt = [c for c in ch if c[0] > t + 0.05]
            target = nxt[0] if nxt else None
        else:
            cur = [c for c in ch if c[0] <= t + 0.02]
            start = cur[-1] if cur else ch[0]
            if t - start[0] > 1.0 or start is ch[0]:  # 챕터 안으로 1초 넘게 들어왔으면 그 챕터 처음, 아니면 앞 챕터
                target = start
            else:
                target = ch[ch.index(start) - 1]
        if target is not None:
            self.sync.seek_time(target[0])
            self.say(tr("say.chapter", n=ch.index(target) + 1, title=target[1] or "-"))

    def _fill_chapters_now(self, m):
        m.clear()
        if not self._chapters:
            self._act(m, tr("chapters.none"), lambda: None, tip=tr("chapters.none")).setEnabled(False)
            return
        for n, (t, title) in enumerate(self._chapters, 1):
            label = f"{n}   {timefmt.fmt_time(t)[:-4]}   {title}".rstrip()
            self._act(m, label, lambda t=t: self.sync.seek_time(t), tip=title or label)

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

    def set_loop_mode(self, m: int, osd: bool = True):
        """끝에서 할 동작(controls.LOOP_MODES): 0 멈춤 / 1 한 개 / 2 폴더 계속 반복 / 3 핑퐁(끝에서 거꾸로, 처음에서 다시 앞으로) / 4 폴더 순서대로"""
        m = max(LOOP_NONE, min(LOOP_ORDER, int(m)))
        self.controls.set_loop_mode(m)
        self.loop_acts[m].setChecked(True)
        self.sync.set_loop(m == LOOP_ONE)
        self.sync.set_pingpong(m == LOOP_PINGPONG)
        if osd:
            self.overlay.show_osd(LOOP_MODES[m], tr(f"act.{LOOP_MODES[m]}"))

    def _on_ended(self):
        """이어 재생: 영상·시퀀스는 다음 영상·시퀀스, 소리는 다음 소리(entries.next_playable)"""
        mode = self.controls.loop_mode
        if mode not in (LOOP_ALL, LOOP_ORDER):
            return
        slot = self.canvas.active_slot
        p = self.canvas.player(slot)
        if p is not None and getattr(p, "is_still", False):   # 선택 칸이 정지 이미지면 끝난 쪽은 움직이는 칸(영상)
            mv = [i for i, q in enumerate(self.canvas.players()) if q is not None and q.source is not None and not q.is_still]
            if mv:
                slot = mv[0]
                p = self.canvas.player(slot)
        if p is None or p.source is None:
            return
        src = p.source
        if not p.failed:
            self._auto_bad.clear()
        elif src != self._auto_src:
            return              # 사용자가 직접 연 깨진 파일에서는 넘어가지 않는다
        es, i = self._neighbors(src)
        if i < 0:
            return
        if p.failed:
            self._auto_bad.add(es[i].path)
        j = next_playable(es, i, mode == LOOP_ALL, self._auto_bad)
        if j is None:
            return
        if j != i:              # 같은 종류가 자기뿐인 반복은 다시 열지 않고 처음부터
            self._auto_src = es[j].source
            self._load_entries([es[j]], slot)
        self.sync.play()

    @property
    def autonext(self) -> bool:
        return self.controls.loop_mode == LOOP_ORDER

    def set_autonext(self, on: bool):
        if on:
            self.set_loop_mode(LOOP_ORDER)
        elif self.autonext:
            self.set_loop_mode(LOOP_NONE)

    def set_playlist_repeat(self, on: bool):
        self.set_loop_mode(LOOP_ALL if on else LOOP_NONE)

    def toggle_mute(self):
        self.set_muted(not self.sync.muted)

    def set_muted(self, on: bool):
        self.sync.set_muted(on)
        self.controls.set_muted(on)
        self.act_mute.setChecked(on)
        self._osd_volume()

    def _osd_volume(self):
        v = self.sync.volume
        if self.sync.muted:
            self.overlay.show_osd("mute", tr("osd.muted"), 0.0)
        else:
            self.overlay.show_osd("volume", f"{v}%", v / 100.0, level=v / 100.0)

    def _volume(self, v: int):
        self.sync.set_volume(v)
        if v > 0 and self.sync.muted:
            self.set_muted(False)
        else:
            self._osd_volume()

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
        """화면 표시(OSD) 켜기/끄기(기본 켜짐)"""
        self.overlay.osd = bool(on)
        if not on:
            self.overlay.hide_osd()
        self.act_osd.setChecked(bool(on))

    def _first_number(self):
        """기준 슬롯이 시퀀스면 첫 파일 번호(예: 1001), 아니면 None"""
        ref = self._ref()
        return ref.source.first if ref is not None and isinstance(ref.source, Sequence) else None

    def _hover_text(self, fr: int) -> str:
        t, tc, f = timefmt.hover(fr, self.sync.frame_count, self.sync.fps, self._first_number())
        return tr("hover.text", time=t, tc=tc, n=f)

    def _frame_kind(self) -> str:
        """선택 슬롯(없으면 기준 슬롯)이 시퀀스면 seq, 영상 등이면 video. 아무것도 없으면 seq"""
        p = self.canvas.player(self.canvas.active_slot) or self._ref()
        return p.kind if p is not None and p.source is not None else "seq"

    def all_frames_now(self) -> bool:
        return bool(player_mod.FRAME_ALL[self._frame_kind()])

    def set_all_frames(self, on: bool):
        """모든 프레임(느려도 안 건너뜀) <-> 실시간(느리면 건너뜀). 지금 보는 종류(영상/시퀀스)의 열린 슬롯에 바로 적용하고 기억한다."""
        kind = self._frame_kind()
        player_mod.FRAME_ALL[kind] = bool(on)
        for p in self.canvas.players():
            if p is not None and p.source is not None and p.kind == kind:
                p.set_all_frames(bool(on))
        self.act_frame_all.setChecked(bool(on))
        self.say(tr("say.frame_all" if on else "say.frame_rt"))

    # ---- 시퀀스 프레임 캐시 ----
    def _sync_cache_menu(self):
        """「캐시로 재생」·「캐시 대신 원본 보기」 체크 표시를 지금 상태에 맞춘다"""
        p = self.canvas.player(self.canvas.active_slot) or self._ref()
        self.act_seq_cache.setChecked(bool(p is not None and self.seqcache.is_on(p)))
        self.act_cache_orig.setChecked(self.seqcache.view_original)

    def toggle_seq_cache(self):
        """선택 슬롯(없으면 기준 슬롯)의 시퀀스 캐시를 켜거나 끈다"""
        p = self.canvas.player(self.canvas.active_slot) or self._ref()
        if p is None or not isinstance(p.source, Sequence):
            self.say(tr("say.empty_slot"))
            self._sync_cache_menu()
            return
        was = self.seqcache.is_on(p)
        self.seqcache.toggle(p)
        self.say(tr("say.cache_off" if was else "say.cache_on"))
        self._sync_cache_menu()

    def toggle_cache_original(self):
        self.seqcache.toggle_original()
        self.say(tr("say.cache_orig_on" if self.seqcache.view_original else "say.cache_orig_off"))
        self._sync_cache_menu()

    def set_seq_fps(self, v: float):
        """시퀀스 슬롯들의 fps 를 바꾼다. 같은 프레임을 유지하고 재생 중이면 멈추지 않는다(Player.reload_fps). 시퀀스별로 기억."""
        v = seqfps.clamp(v)
        seqs = [(i, p) for i, p in enumerate(self.canvas.players()) if p is not None and isinstance(p.source, Sequence)]
        if not seqs or all(seqfps.same(p.fps, v) for _, p in seqs):
            self.controls.set_fps(v)
            return
        s = self.sync
        old = s.fps
        ref = self._ref()
        if ref is not None and isinstance(ref.source, Sequence) and old:   # 구간(A-B)은 초 단위라 같은 프레임을 가리키게 환산
            s.set_ab(*(None if t is None else t * old / v for t in s.ab))
        for _i, p in seqs:
            p.reload_fps(v)
            self.seq_mem.put(p.source, v)
        s.fps_changed()
        self.controls.set_fps(v)
        self.say(tr("say.seqfps", v=f"{v:g}"))

    def seq_fps_step(self, d: int):
        """fps 를 목록(12·15·23.976·…·60)에서 한 칸 위/아래로"""
        p = self.canvas.player(self.canvas.active_slot)
        if p is None or not isinstance(p.source, Sequence):
            p = next((q for q in self.canvas.players() if q is not None and isinstance(q.source, Sequence)), None)
        if p is None:
            self.say(tr("say.not_seq"))
            return
        v = seqfps.step(p.fps, d)
        if not seqfps.same(v, p.fps):
            self.set_seq_fps(v)
        self.overlay.show_osd("speed", f"{v:g} fps")

    # ---- 보기 ----
    def set_size_percent(self, pct: float):
        self.canvas.set_zoom_percent(pct)

    def fit_window(self):
        """단일 보기에서 창을 영상 크기에 맞춘다(화면보다 크면 비율 유지로 줄여서)"""
        c = self.canvas
        if c.layout != "single":
            self.say(tr("say.fit_window_single"))
            return
        p = c.player(c.active_slot)
        if p is None or not p.has_media or self.isFullScreen() or self.isMaximized():
            return
        w, h = p.native_size
        if c.rotation in (90, 270):
            w, h = h, w
        dpr = self.devicePixelRatioF()
        lw, lh = w / dpr, h / dpr
        avail = (self.screen() or QApplication.primaryScreen()).availableGeometry()
        ex, ey = self.width() - c.width(), self.height() - c.height()
        k = min(1.0, (avail.width() - ex - 24) / lw, (avail.height() - ey - 48) / lh)
        sw = self.browser.sidebar.width() if self.browser.sidebar.isVisible() else 0
        pw = self.panel.width() if self.panel.isVisible() else 0
        self.resize(max(self.minimumWidth(), round(lw * k) + ex), max(self.minimumHeight(), round(lh * k) + ey))

        def settle():   # 창이 줄어들 때 스플리터가 패널을 먼저 줄이지 않게 패널 폭을 그대로 두고 남는 폭을 화면에
            if pw or sw:
                self.splitter.setSizes([sw, pw, max(1, self.splitter.width() - sw - pw - self.splitter.handleWidth() * (bool(sw) + bool(pw)))])
            c.fit()
        settle()
        QTimer.singleShot(60, settle)

    def _apply_deinterlace(self):
        for p in self.canvas.players():
            if p is not None:
                try:
                    p.m["deinterlace"] = "yes" if self.deinterlace else "no"
                except Exception:
                    pass

    def set_deinterlace(self, on: bool):
        self.deinterlace = bool(on)
        self.act_deint.setChecked(self.deinterlace)
        self._apply_deinterlace()
        self.say(tr("say.deint", s=tr("say.on" if self.deinterlace else "say.off")))

    def transform_reset(self):
        c = self.canvas
        c.set_rotation(0)
        fh, fv = c.flips
        if fh:
            c.flip_horizontal()
        if fv:
            c.flip_vertical()

    # ---- 칸 맞바꾸기·재생 묶기·화면비·자르기 ----
    def swap_slots(self, i: int, j: int):
        """슬롯 i↔j 맞바꾸기. mpv 를 다시 불러오지 않고 매핑만 바꾸므로 위치·오프셋이 그대로이고,
        선택과 소리 슬롯은 내용을 따라간다."""
        c = self.canvas
        if i == j or (c.player(i) is None and c.player(j) is None):
            return
        a = c.active_slot
        c.swap_slots(i, j)
        self.sync.swap_slots(i, j)
        c.set_active_slot(j if a == i else i if a == j else a)
        self._slots_changed()
        self._sync_menu_state()
        self.say(tr("say.swapped", a=i + 1, b=j + 1))

    def set_link_play(self, on: bool):
        self.sync.set_linked(bool(on))
        self.act_link.setChecked(self.sync.linked)
        self.controls.b_link.blockSignals(True)
        self.controls.b_link.setChecked(self.sync.linked)
        self.controls.b_link.blockSignals(False)
        self.say(tr("say.link_on" if self.sync.linked else "say.link_off"))
        self._tick()

    def _aspect_label(self, name: str) -> str:
        return tr("aspect.src") if name == "source" else name

    def set_aspect(self, name: str):
        c = self.canvas
        c.set_aspect(name)
        self.aspect_acts[c.aspect_name()].setChecked(True)
        self.say(tr("say.aspect", n=c.active_slot + 1, v=self._aspect_label(c.aspect_name())))

    def set_crop(self, name: str):
        c = self.canvas
        c.set_crop(name)
        self.crop_acts[c.crop_name()].setChecked(True)
        self.say(tr("say.crop", n=c.active_slot + 1, v=tr("crop.none") if c.crop_name() == "none" else c.crop_name()))

    def _pill_press(self, ev) -> bool:
        """슬롯 라벨을 눌렀으면 끌기 준비(라벨을 다른 칸에 끌어 놓으면 맞바꿈)"""
        slot = self.overlay.pill_at(QPointF(ev.position()))
        if slot is None or self.canvas.layout in ("single", "overlay") or self.canvas.player(slot) is None:
            self._pill = None
            return False
        self._pill = (slot, ev.position())
        self.canvas.set_active_slot(slot)
        return True

    def _pill_move(self, ev) -> bool:
        pill = getattr(self, "_pill", None)
        if not pill or not (ev.buttons() & Qt.LeftButton):
            return False
        if (ev.position() - pill[1]).manhattanLength() < 8:
            return True
        self._pill = None
        slot = pill[0]
        md = QMimeData()
        md.setData(SLOT_MIME, str(slot).encode())
        d = QDrag(self.canvas)
        d.setMimeData(md)
        pm = QPixmap(150, 26)
        pm.fill(Qt.transparent)
        from PySide6.QtGui import QPainter, QColor
        pp = QPainter(pm)
        pp.setRenderHint(QPainter.Antialiasing)
        pp.setBrush(QColor(0, 0, 0, 200))
        pp.setPen(QColor(theme.ACCENT))
        pp.drawRoundedRect(0, 0, 149, 25, 4, 4)
        pp.drawText(pm.rect(), Qt.AlignCenter, f"{slot + 1}  {self.overlay.slot_text(slot).split('  ', 1)[-1][:20]}")
        pp.end()
        d.setPixmap(pm)
        d.exec(Qt.MoveAction)
        self.overlay.set_drop_slot(None)
        return True

    def set_panel_thumbs(self, on: bool):
        self.panel.set_thumbs(bool(on))
        self.act_panel_thumbs.setChecked(self.panel.thumbs_on)

    def set_channel(self, key: str):
        if key == self.canvas.channel:
            key = "rgb"   # 같은 채널 키를 다시 누르면 원래대로
        self.canvas.set_channel(key)
        self.say(tr("say.channel", name=AC.BY_ID[f"ch_{key}"].name))

    def reset_color(self):
        self.canvas.reset_color()

    def _color_changed(self):
        """채널·노출·감마가 어디서 바뀌든(키·메뉴·색 팝업) 표시를 맞춘다"""
        self.ch_acts[self.canvas.channel].setChecked(True)
        self.controls.color_popup.sync_from_canvas()
        self.controls.sync_color_button()
        self.overlay.update()

    def toggle_labels(self, on=None):
        on = (not self.overlay.show_labels) if on is None else bool(on)
        self.overlay.show_labels = bool(on)
        self.act_labels.setChecked(bool(on))
        self.overlay.update()

    def _panel_shown(self) -> bool:
        """파일 목록은 뷰어·썸네일 화면에 보인다(보드·전체 화면·간략히 보기에서는 숨김)"""
        return self.panel_want and self.mode != "board" and not self._floating

    def set_panel(self, on: bool):
        """파일 목록 패널. 보드 화면에서는 가리고, 뷰어·썸네일로 돌아오면 원래대로"""
        self.panel_want = bool(on)
        self.panel.setVisible(self._panel_shown())
        self._sync_panel_folder()
        self._layout_split()
        self.act_panel.setChecked(bool(on))

    @property
    def sidebar_want(self) -> bool:
        return self.browser.sidebar_on

    def set_sidebar(self, on: bool):
        """썸네일 화면 왼쪽 폴더 사이드바 보이기/숨기기(화면 전환과 무관하게 기억)"""
        self.browser.set_sidebar(bool(on))
        self.act_sidebar.setChecked(self.browser.sidebar_on)

    # ---- 전체 화면: 영상·이미지만. 조작 막대는 마우스를 움직일 때만 영상 위에 겹쳐 나온다 ----
    FS_IDLE_MS = 2500

    def toggle_fullscreen(self):
        if self._fs_on or self.isFullScreen():
            self._fs_leave()
        else:
            self._fs_enter()
        self.act_full.setChecked(self.isFullScreen())

    def _fs_enter(self):
        if self._fs_on:
            return
        if self.compact.on:
            self.compact.suspend()
        self._fs_on = True
        # 숨길 것(보이던 것만 기억해 두었다가 나올 때 그대로 복원): 메뉴·전환 줄·사이드바·패널·상태 줄
        self._fs_hidden = [w for w in (self.menuBar(), self.modebar, self.browser.sidebar, self.panel, self.statusbar)
                           if w.isVisible()]
        for w in self._fs_hidden:
            w.hide()
        self._fs_ctl_was = self.controls.isVisible() or self._in_3d()
        if self.model_view is not None:
            self.model_view.set_immersive(True)     # 3D 도 그림만: 단추·정보는 마우스를 움직일 때만
        self._root.removeWidget(self.controls)      # 레이아웃에서 빼 영상 크기를 바꾸지 않고 겹친다
        self.controls.hide()
        self.controls.set_fullscreen(True)
        self.overlay.fullscreen = True              # 슬롯 라벨·테두리 숨김(OSD 만 남음)
        self.overlay.update()
        self.canvas.set_letterbox_black(True)       # 영상 바깥은 완전한 검정
        # 노치 화면: Qt 가 창 위쪽에 안전 영역(약 38px) 여백을 두어 창 배경색이 비친다 -> 창 배경도 검정
        self.setStyleSheet(theme.QSS + "QMainWindow { background: #000; }")
        box = self.centralWidget()
        box.setAutoFillBackground(True)
        pal = box.palette()
        pal.setColor(QPalette.Window, QColor(0, 0, 0))
        box.setPalette(pal)
        QApplication.instance().installEventFilter(self)   # 어느 위젯 위에서 움직여도 마우스·Esc 를 본다
        self._fs_gpos = QCursor.pos()
        if not self.isFullScreen():
            self._fs_window(True)
        self._fs_hide_cursor()                      # 처음에는 커서도 숨김(마우스를 움직이면 나타남)
        self._fs_place()

    def _fs_leave(self):
        self._fs_on = False
        self._fs_timer.stop()
        QApplication.instance().removeEventFilter(self)
        self._fs_show_cursor()
        self._fs_window(False)
        for w in self._fs_hidden:
            w.show()
        self._fs_hidden = []
        self.controls.set_fullscreen(False)
        self.overlay.fullscreen = False
        self.canvas.set_letterbox_black(False)
        self.setStyleSheet(theme.QSS)
        box = self.centralWidget()
        box.setAutoFillBackground(False)
        box.setPalette(QPalette())
        if self.compact.on:      # 간략히 보기 위의 전체 화면이었다: 막대는 떠 있는 채로
            self.overlay.update()
            self.compact.resume()
            return
        self._root.insertWidget(2, self.controls)   # 원래 자리(화면 아래)로
        self.controls.setVisible(self._fs_ctl_was and self.mode == "viewer" and self.model_path is None)
        if self.model_view is not None:
            self.model_view.set_immersive(False)
        self.overlay.update()
        self.panel.setVisible(self._panel_shown())   # 전체 화면 중에 화면(보드·썸네일·뷰어)이 바뀌었을 수 있다
        self._sync_panel_folder()
        self._layout_split(fullscreen=False)
        self._lift_subs()
        self._focus_viewer()

    def isFullScreen(self) -> bool:  # noqa: N802
        """맥 즉시 전체 화면(테두리 없는 창)도 전체 화면으로 본다(Qt 창 상태는 그대로 Normal 이라서)"""
        return self._fs_manual or super().isFullScreen()

    def _fs_window(self, enter: bool):
        """창 자체를 전체 화면으로/되돌린다. 맥은 기본이 즉시 방식(Qt showFullScreen 은 항상 Space 전환 애니메이션이라 0.3~0.6초 걸리고 GUI 가 막힌다),
        설정에서 mac_native_fs 를 켜면 네이티브. 그 밖의 OS 는 Qt 전체 화면. 창이 있던 화면에서 전체 화면이 된다."""
        if (sys.platform != "darwin" or self.mac_native_fs) if enter else not self._fs_manual:
            if enter:
                self._fs_qt_state = self.saveGeometry()
                self._remember_place()
                self.showFullScreen()
            elif sys.platform == "darwin" and not self.mac_native_fs:    # 맥 초록 단추로 들어간 네이티브 전체 화면
                self.showNormal()
            else:       # showNormal 을 거치지 않고 바로 최대화로(작은 창이 한 번 보이지 않게)
                state = self.windowState() & ~(Qt.WindowFullScreen | Qt.WindowMaximized)
                self.setWindowState(state | Qt.WindowMaximized if self._fs_max else state)
                self._fs_qt_state = None
            return
        h = self.windowHandle()
        if enter:
            scr = self.screen() or QApplication.primaryScreen()
            was_max = self.isMaximized()
            state = self.saveGeometry()     # 최대화를 풀기 전: 전체 화면 중에 끄면 최대화까지 저장
            if was_max:
                self.showNormal()      # 최대화 복원 크기를 geometry 로 기억하려고
            self._fs_saved = {"state": state, "geo": self.geometry(), "max": was_max,
                              "flags": h.flags(), "level": macfs.window_level(self)}
            self.setUpdatesEnabled(False)
            h.setFlags(h.flags() | Qt.FramelessWindowHint)
            self._fs_manual = True
            self.setGeometry(scr.geometry())
            macfs.set_window_level(self, macfs.NS_MAIN_MENU_LEVEL + 1)
            self.setUpdatesEnabled(True)
            self.raise_()
            self.activateWindow()
            QGuiApplication.instance().applicationStateChanged.connect(self._fs_app_state)
        else:
            sv, self._fs_saved = self._fs_saved, None
            self._fs_manual = False
            try:
                QGuiApplication.instance().applicationStateChanged.disconnect(self._fs_app_state)
            except (RuntimeError, TypeError):
                pass
            if sv is None:
                return
            self.setUpdatesEnabled(False)
            macfs.set_window_level(self, sv["level"] or 0)
            h.setFlags(sv["flags"])
            self.setGeometry(sv["geo"])
            if sv["max"]:
                self.showMaximized()
            self.setUpdatesEnabled(True)
            self.activateWindow()      # 창 틀을 되돌리면 맥이 키 입력 대상을 떼어 낸다 -> 다시 붙여야 Enter 등 단축키가 이어진다

    def _remember_place(self):
        """윈도우: 최대화해 있는 동안의 창 자리를 적어 둔다(전체 화면에서 곧장 그 자리로 돌아오려고)"""
        if sys.platform != "win32" or self.isFullScreen() or self.isMinimized() or not self.isVisible():
            return
        self._fs_place_win = winfs.capture(int(self.winId())) if self.isMaximized() else None

    if sys.platform == "win32":
        def setWindowState(self, state):  # noqa: N802
            """전체 화면 → 최대화: Qt 는 보통 크기로 한 번 옮긴 뒤 최대화한다. 그 이동을 최대화 자리로 바꾸고,
            끝나면 「최대화를 풀면 갈 자리」를 되돌려 놓는다(작은 창이 한 번 보이지 않게)."""
            place = getattr(self, "_fs_place_win", None)
            if not (place and self.isFullScreen() and self._fs_max and not state & (Qt.WindowFullScreen | Qt.WindowMinimized)):
                return super().setWindowState(state)
            state |= Qt.WindowMaximized     # 전체 화면 중에는 최대화 표시가 빠질 수 있어 들어가기 전 값을 쓴다
            self._fs_hold, placement = place
            self.setUpdatesEnabled(False)
            try:
                super().setWindowState(state)
            finally:
                self._fs_hold = None
                winfs.restore_placement(int(self.winId()), placement)
                self.setUpdatesEnabled(True)

    def _fs_app_state(self, state):
        """즉시 전체 화면 중 다른 앱으로 전환(⌘Tab)하면 창 레벨을 내려 그 앱이 보이게, 돌아오면 다시 올린다"""
        if self._fs_manual:
            macfs.set_window_level(self, macfs.NS_MAIN_MENU_LEVEL + 1 if state == Qt.ApplicationActive else 0)

    def _fs_place(self):
        """조작 막대 위치: 화면 아래에 겹침(영상 영역은 그대로)"""
        box = self.centralWidget()
        h = max(self.controls.sizeHint().height(), 60)
        self.controls.setGeometry(0, box.height() - h, box.width(), h)

    def _lift_subs(self):
        """떠 있는 조작 막대가 보이는 동안만 아래쪽 자막을 막대 위로. 사용자가 정한 자막 위치 값은 바꾸지 않는다."""
        c, bar_top = self.canvas, None
        if self._floating and self.controls.isVisible() and c.rotation == 0 and not c._flip_v:
            bar_top = self.controls.y() - c.mapTo(self.centralWidget(), QPoint(0, 0)).y()
        rects, d = c.source_rects(), c.devicePixelRatioF()
        for i, p in enumerate(c.players()):
            if p is None:
                continue
            lift = 0.0
            if bar_top is not None and i in rects and p.sub_shown:
                _x, y, _w, h = rects[i]
                pos = subtitles.view_props(p.sub_second)["sub-pos"]
                # 글자 아랫줄은 자막 위치보다 조금(화면 높이의 2% 이상) 위에 있다. 막대 윗변과 4px 띄운다.
                over = (y + h * (pos - 2) / 100) / d - (bar_top - 4)
                lift = max(0.0, over / (h / d) * 100) if over > 0 else 0.0
            p.set_sub_lift(lift)

    def _osd_anchor(self):
        """OSD 자리: (가운데 x, 아래 한계 y). 보통은 재생 단추의 x(한계 없음), 전체 화면에서 조작 막대가 떠 있으면 그 윗변."""
        c = self.controls
        if not c.isVisible():
            return None, None
        if self._floating:
            return None, self.overlay.mapFromGlobal(c.mapToGlobal(QPoint(0, 0))).y()
        return self.overlay.mapFromGlobal(c.b_play.mapToGlobal(c.b_play.rect().center())).x(), None

    def _fs_show_controls(self):
        if self._in_3d():
            self.model_view.set_chrome(True)
            return
        if not self.controls.isVisible():
            self._fs_place()
            self.controls.show()
            self.overlay.update()       # 떠 있는 OSD 를 막대 위로
        self.controls.raise_()
        self._lift_subs()
        if self.compact.on and not self._fs_on:
            self.compact.traffic(True)

    def _fs_hide_cursor(self):
        if not self._fs_cursor:
            self._fs_cursor = True
            QApplication.setOverrideCursor(Qt.BlankCursor)

    def _fs_show_cursor(self):
        if self._fs_cursor:
            self._fs_cursor = False
            QApplication.restoreOverrideCursor()

    def _fs_pointer_over_controls(self) -> bool:
        if self._in_3d():
            return self.model_view.pointer_over_chrome()
        c = self.controls
        return c.isVisible() and c.rect().contains(c.mapFromGlobal(QCursor.pos()))

    def _fs_busy(self) -> bool:
        """컨트롤을 조작 중인가: 마우스 버튼 누름(슬라이더·타임라인 끌기)·팝업(색 도구·배속 목록)·컨트롤 위 마우스"""
        return bool(QApplication.mouseButtons() != Qt.NoButton or QApplication.activePopupWidget() is not None
                    or self.controls.color_popup.isVisible() or self._fs_pointer_over_controls()
                    or (getattr(self, "_sub_panel", None) is not None and self._sub_panel.isVisible() and self._sub_panel.underMouse()))

    def _fs_activity(self):
        """마우스가 움직였다: 컨트롤과 커서를 보이고 2.5초 타이머를 다시 건다"""
        self._fs_show_cursor()
        self._fs_show_controls()
        self._fs_timer.start(self.FS_IDLE_MS)

    def _fs_idle(self):
        if not self._floating:
            return
        if self._fs_busy():
            self._fs_timer.start(self.FS_IDLE_MS)     # 컨트롤 위에 있거나 조작 중이면 유지
            return
        self._float_hide()

    def _float_hide(self):
        self.controls.hide()
        self._lift_subs()
        self.overlay.update()
        if self._in_3d():
            self.model_view.set_chrome(False)
        if self._fs_on:
            self._fs_hide_cursor()     # 창 모드(간략히 보기)에서는 커서를 숨기지 않는다
        else:
            self.compact.traffic(False)

    def _fs_event(self, obj, ev) -> bool:
        """전체 화면·간략히 보기 중 앱 전체 이벤트: 마우스 움직임 → 컨트롤 표시, Esc → 해제(포커스가 어디 있든).
        간략히 보기는 마우스가 창에 들어오면 보이고 나가면 바로 숨긴다."""
        t = ev.type()
        if not self._fs_on:
            if self.compact.resize_event(obj, ev):
                return True
            if obj is self and t == QEvent.Enter:
                self._fs_activity()
            elif obj is self and t == QEvent.Leave and QApplication.mouseButtons() == Qt.NoButton \
                    and QApplication.activePopupWidget() is None and not self.controls.color_popup.isVisible():
                self._fs_timer.stop()
                self._float_hide()
        if t == QEvent.MouseMove and isinstance(obj, QWidget) and (obj is self or self.isAncestorOf(obj)):
            g = ev.globalPosition().toPoint()
            if self._fs_gpos is None or (g - self._fs_gpos).manhattanLength() >= 2:
                self._fs_gpos = g
                self._fs_activity()
        elif t == QEvent.KeyPress and ev.key() == Qt.Key_Escape and QApplication.activePopupWidget() is None \
                and isinstance(obj, QWidget) and obj.window() is self:
            if submenu.close_settings(self):
                return True
            if self._fs_on:
                self._fs_leave()
                self.act_full.setChecked(False)
            else:
                self.compact.leave()
            return True
        return False

    def changeEvent(self, e):
        super().changeEvent(e)
        if e.type() == QEvent.ActivationChange and self.isActiveWindow():
            windows.touch(self)
            places.recheck()     # 다른 앱에서 폴더·드라이브를 바꿨을 수 있다(확인은 작업 스레드)
            self.browser.on_activated()
            self.panel.br.on_activated()
        # 시스템이 직접 전체 화면을 끝낸 경우(맥 ⌃⌘F·초록 단추 등)에도 UI 를 되돌린다
        if e.type() != QEvent.WindowStateChange:
            return
        if self.windowState() & Qt.WindowFullScreen and not e.oldState() & Qt.WindowFullScreen:    # 앱이든 시스템이든 들어갈 때
            self._fs_max = bool(e.oldState() & Qt.WindowMaximized)
        if sys.platform == "win32":
            QTimer.singleShot(0, self._remember_place)
        if self._fs_on and not self.isFullScreen() and not self.isMinimized():
            QTimer.singleShot(0, lambda: self._fs_leave() if self._fs_on and not self.isFullScreen() else None)
        elif not self._fs_on and self.isFullScreen():
            QTimer.singleShot(0, lambda: self._fs_enter() if self.isFullScreen() else None)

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
        self.boards.set_top(self.always_on_top)
        self.compact.apply_chrome()

    def show_shortcuts(self):
        ShortcutsDialog(self).exec()

    # ---- 스크린샷 ----
    def screenshot_dir(self) -> Path:
        d = self.cfg.value("screenshot_dir") or str(Path.home() / "Pictures" / "CookieMediaViewer")
        return Path(d)

    def choose_screenshot_dir(self):
        d = QFileDialog.getExistingDirectory(self, tr("dlg.shotdir"), str(self.screenshot_dir().parent))
        if d:
            self.cfg.setValue("screenshot_dir", d)
            self.say(tr("say.shotdir", path=d))

    def save_screenshot(self, path=None) -> Path | None:
        """현재 합성 화면(라벨 제외, 3D 는 그림만)을 PNG 로 저장. path 가 없으면 스크린샷 폴더에 시각 이름으로."""
        img: QImage = self.canvas.grabFramebuffer() if self.model_path is None else self.model_view.grab_image()
        if path is None:
            d = self.screenshot_dir()
            d.mkdir(parents=True, exist_ok=True)
            path = d / f"cmv_{datetime.now():%Y%m%d_%H%M%S}.png"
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
        raw = {}
        if kind == "video":
            try:
                raw = {t.get("id"): t for t in (p.m.track_list or []) if t.get("type") == "video"}
            except Exception:
                raw = {}
        a = self._act(menu, tr("track.off"), lambda: self._select_track(p, kind, None), checkable=True,
                      checked=not any(t["selected"] for t in tracks), group=grp, tip=tr(f"sub.{kind}.d"))
        for t in tracks:
            extra = ""
            if kind == "video":
                r = raw.get(t["id"], {})
                w, h = r.get("demux-w"), r.get("demux-h")
                extra = "  ".join(x for x in (f"{w}×{h}" if w and h else "", str(r.get("codec") or "")) if x)
            label = f"{t['id']}  " + "  ".join(x for x in (t["lang"], t["title"], extra) if x)
            self._act(menu, label.strip(), lambda tid=t["id"]: self._select_track(p, kind, tid), checkable=True,
                      checked=t["selected"], group=grp)

    def _select_track(self, p, kind: str, tid):
        if kind == "video":
            p.m["vid"] = tid if tid is not None else "no"
        else:
            p.select_track(kind, tid)
            if kind == "sub" and tid is not None:
                submenu.set_on(self, True)

    def load_subtitle(self):
        p = self.canvas.player(self.canvas.active_slot)
        if p is None:
            self.say(tr("say.empty_slot"))
            return
        f, _ = QFileDialog.getOpenFileName(self, tr("dlg.sub"), self._start_dir(), f"{tr('filter.sub')} ({SUB_EXT});;{tr('filter.all')} (*)")
        if f:
            submenu.attach(self, [f])

    # ================= 단축키 =================
    def _keys_changed(self):
        if hasattr(self, "qact"):
            self._refresh_actions()
            self.controls.retranslate()
            self.panel.retranslate()
            self.browser.retranslate()
            self.boards.retranslate()
            if self.model_view is not None:
                self.model_view.retranslate()
            self._retranslate_modebar()
            KM.save(self.cfg)

    def _is_still(self) -> bool:
        ps = [p for p in self.canvas.players() if p is not None and p.source is not None]
        return bool(ps) and all(p.has_media and p.frame_count <= 1 for p in ps)

    def _active_has_sound(self) -> bool:
        """활성 칸이 영상·오디오(소리 나는 것)인가. 이미지·시퀀스는 아니다. 휠 음량도 같은 기준."""
        p = self.canvas.player(self.canvas.active_slot)
        src = p.source if p is not None else None
        return self.mode == "viewer" and src is not None and not isinstance(src, Sequence) and classify(src) in ("video", "audio")

    def _key_action(self, e) -> Action | None:
        """지금 화면에서 이 키 입력이 실행할 동작"""
        k = AC.event_key(e)
        a = KM.lookup(AC.event_strings(k, e.modifiers()), self._is_still(), self.mode == "board", self.mode == "browser",
                      self._active_has_sound(), model=self._in_3d())
        if a is None and self.mode == "viewer" and self.panel.isVisible():   # 파일 패널이 떠 있으면 「숨김 보기」 키도 듣는다
            b = KM.lookup(AC.event_strings(k, e.modifiers()), False, browser=True)
            if b is not None and b.id == "browser_hidden":
                return b
        if a is None and self.mode == "viewer" and not self._floating and not self.isFullScreen():   # 왼쪽 목록의 선택을 휴지통으로(3D 도)
            b = KM.lookup(AC.event_strings(k, e.modifiers()), False, browser=True)
            if b is not None and b.id == "browser_trash":
                return b
        if a is None or a.cb is None or (a.id == "frame_copy" and self.mode != "viewer") or \
                (self.mode == "browser" and not self._browser_key_ok(a)) or \
                (self.mode == "board" and not self._board_key_ok(a)) or (self._in_3d() and not self._model_key_ok(a)):
            return None
        return a

    _vol_views = ()     # __init__ 에서 목록·트리를 넣기 전에도 eventFilter 가 불린다

    def _left_volume_key(self, view, e) -> bool:
        """뷰어에서 영상·소리를 볼 때 왼쪽 목록·폴더 트리의 수식키 없는 ↑↓ 가 음량 키면 목록 대신 창이 받는다.
        이름 칸에 쓰는 중(포커스가 편집기)이면 건드리지 않는다"""
        if (self.mode != "viewer" or self.focusWidget() is not view or e.modifiers() & ~Qt.KeypadModifier
                or e.key() not in (Qt.Key_Up, Qt.Key_Down)):
            return False
        a = self._key_action(e)
        if a is None or a.id not in ("vol_up", "vol_down"):     # 이미지이거나 사용자가 다른 동작에 준 키
            return False
        self.keyPressEvent(e)
        return True

    def keyPressEvent(self, e):
        a = self._key_action(e)
        if a is None:
            return super().keyPressEvent(e)
        self._key_repeat = e.isAutoRepeat()
        try:
            a.cb(self)
        finally:
            self._key_repeat = False
        e.accept()
        self._status()

    BROWSER_KEYS = {"browser_toggle", "exit_fullscreen", "panel_toggle", "panel_thumbs", "sidebar_toggle", "ontop",
                    "left_panes_toggle", "mode_viewer", "mode_browser", "mode_board", "mode_seq", "kind_all", "kind_image", "kind_video", "kind_model"}
    BOARD_KEYS = {"browser_toggle", "exit_fullscreen", "ontop", "mode_viewer", "mode_browser", "mode_board", "mode_seq"}
    MODEL_KEYS = {"play_pause", "file_prev", "file_next", "img_prev", "img_next", "zoom_in", "zoom_out", "fit", "fullscreen",
                  "exit_fullscreen", "browser_toggle", "panel_toggle", "sidebar_toggle", "ontop", "stop_clear",
                  "left_panes_toggle", "mode_viewer", "mode_browser", "mode_board", "mode_seq"}

    def _model_key_ok(self, a: Action) -> bool:
        """3D 화면에서 듣는 키: 3D 동작·파일·도움말·넘기기·확대·화면 전환(재생·비교·영상 색 키는 막는다)"""
        return a.ctx == AC.MODEL or a.group in ("file", "help") or a.id in self.MODEL_KEYS

    def _board_key_ok(self, a: Action) -> bool:
        """보드 화면에서 쓰는 키: 보드 동작·파일·도움말·화면 전환(재생·비교 키는 막는다)"""
        return a.ctx == AC.BOARD or a.group in ("file", "help", "board") or a.id in self.BOARD_KEYS

    def _browser_key_ok(self, a: Action) -> bool:
        """썸네일 브라우저에서 창 단축키로 허용하는 동작(재생·비교 키는 막는다)"""
        return a.group in ("file", "help") or a.ctx == AC.BROWSER or a.id in self.BROWSER_KEYS

    def next_channel(self) -> str:
        keys = list(CHANNEL_NAMES)
        return keys[(keys.index(self.canvas.channel) + 1) % len(keys)]

    def _wheel_volume(self, dy: int) -> bool:
        """휠 = 음량(영상·오디오를 볼 때). 이미지·시퀀스는 휠이 확대라서 False. Ctrl+휠은 캔버스가 확대로 처리한다."""
        if not self._active_has_sound():
            return False
        self._wheel_acc += dy
        n = int(self._wheel_acc / 120)
        if n:
            self._wheel_acc -= n * 120
            self.vol_step(5 * n)
        return True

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
        for w in dict.fromkeys([self, *windows.all_windows()]):
            w._retranslate_all()

    def _retranslate_all(self):
        self._build_menus()
        self._sync_menu_state()
        self.controls.retranslate()
        self.panel.retranslate()
        self.browser.retranslate()
        self.boards.retranslate()
        if self.model_view is not None:
            self.model_view.retranslate()
        self._retranslate_modebar()
        self._size_status()
        self._update_title()
        self.overlay.update()
        self._tick()

    def show_key_settings(self):
        from .keysettings import KeySettingsDialog

        self._ks = KeySettingsDialog(self, save=lambda: KM.save(self.cfg))
        self._ks.exec()

    def show_default_app(self):
        from .defaultapp import DefaultAppDialog

        self._defapp = DefaultAppDialog(self)
        self._defapp.exec()

    def show_about(self):
        QMessageBox.about(self, tr("app.name"), tr("about.text", ver=app_version()))
