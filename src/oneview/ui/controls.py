"""하단 조작 막대(2줄)와 색 도구 팝업."""
from __future__ import annotations

from PySide6.QtCore import QEvent, QPoint, QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFontDatabase, QPainter
from PySide6.QtWidgets import (
    QButtonGroup, QDoubleSpinBox, QFrame, QHBoxLayout, QLabel, QMenu, QSizePolicy, QSlider,
    QToolButton, QVBoxLayout, QWidget,
)

from ..canvas import CHANNEL_NAMES, LAYOUTS
from . import actions as AC
from .combo import Combo
from . import seqfps, theme, timefmt
from .i18n import tr
from .icons import icon
from .timeline import ClickLabel, Timeline

SPEEDS = [0.1, 0.25, 0.5, 1, 2, 4, 8]
# 번호 = 끝에서 할 동작(동작 id). 0~3 은 설정 loop_mode 그대로, 4(순서대로)는 설정에서는 loop_mode 0 + autonext
LOOP_MODES = ["loop_none", "loop_one", "loop_all", "loop_pingpong", "autonext"]
LOOP_NONE, LOOP_ONE, LOOP_ALL, LOOP_PINGPONG, LOOP_ORDER = range(5)


class MiniSlider(QSlider):
    """QSS 의 슬라이더 하위 요소가 플랫폼마다 달라서 직접 그린다."""

    def __init__(self, parent=None):
        super().__init__(Qt.Horizontal, parent)
        self.setFixedHeight(19)
        self.setCursor(Qt.PointingHandCursor)

    def _hx(self):
        span = max(1, self.maximum() - self.minimum())
        return 6 + (self.value() - self.minimum()) / span * (self.width() - 12)

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        cy = self.height() / 2
        on = self.isEnabled()
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(theme.LINE))
        p.drawRoundedRect(QRectF(6, cy - 1.5, self.width() - 12, 3), 1.5, 1.5)
        p.setBrush(QColor(theme.FG_DIM if on else theme.FG_OFF))
        p.drawRoundedRect(QRectF(6, cy - 1.5, self._hx() - 6, 3), 1.5, 1.5)
        p.setBrush(QColor(theme.FG if on else theme.FG_OFF))
        p.drawEllipse(QPointF(self._hx(), cy), 5, 5)
        p.end()

    def _set_from(self, x):
        span = self.maximum() - self.minimum()
        v = self.minimum() + round((x - 6) / max(1, self.width() - 12) * span)
        self.setValue(max(self.minimum(), min(self.maximum(), v)))

    def mousePressEvent(self, e):
        self._set_from(e.position().x())

    def mouseMoveEvent(self, e):
        if e.buttons() & Qt.LeftButton:
            self._set_from(e.position().x())


class FpsSpin(QDoubleSpinBox):
    """시퀀스 fps 칸. 글자 부분을 누르면 자주 쓰는 fps 목록 팝업(12·15·23.976·24·25·29.97·30·48·50·60) + 「직접 입력」,
    위·아래 화살표·키보드 입력은 그대로(1~120). 목록에서 고르면 presetChosen."""
    presetChosen = Signal(float)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setRange(seqfps.MIN_FPS, seqfps.MAX_FPS)
        self.setDecimals(3)
        self.setSuffix(" fps")
        self.setKeyboardTracking(False)
        self.menu: QMenu | None = None
        self.lineEdit().installEventFilter(self)

    def textFromValue(self, v: float) -> str:
        return seqfps.fps_text(round(v, 3))

    def valueFromText(self, text: str) -> float:
        v = seqfps.parse(text.replace(self.suffix(), ""))
        return self.value() if v is None else v

    def eventFilter(self, obj, ev):
        if obj is self.lineEdit() and ev.type() == QEvent.MouseButtonPress and self.isEnabled() \
                and ev.button() == Qt.LeftButton and not self.lineEdit().hasFocus():
            self.show_menu()
            return True
        return super().eventFilter(obj, ev)

    def show_menu(self, popup: bool = True) -> QMenu:
        m = QMenu(self)
        m.setToolTipsVisible(True)
        for v in seqfps.PRESETS:
            a = m.addAction(f"{seqfps.fps_text(v)} fps")
            a.setCheckable(True)
            a.setChecked(seqfps.same(v, self.value()))
            a.triggered.connect(lambda _c=False, v=v: self.presetChosen.emit(v))
        m.addSeparator()
        m.addAction(tr("fps.custom"), self.start_typing).setToolTip(tr("fps.custom.d"))
        self.menu = m
        if popup:
            m.popup(self.mapToGlobal(QPoint(0, -m.sizeHint().height())))   # 조작 막대가 화면 아래라서 위로 띄운다
        return m

    def start_typing(self):
        self.setFocus()
        self.lineEdit().selectAll()


def tool(ic: str, tip: str = "", checkable=False, size=26) -> QToolButton:
    b = QToolButton()
    b.setIcon(icon(ic))
    b.setIconSize(QSize(18, 18))
    b.setFixedSize(size, 26)
    if tip:
        b.setToolTip(tip)
    b.setCheckable(checkable)
    b.setFocusPolicy(Qt.NoFocus)
    b.setAutoRaise(True)
    return b


def left_panes_tip() -> str:
    """왼쪽 창 접기 단추(조작 막대·3D 단추 줄)의 풍선"""
    a = AC.BY_ID["left_panes_toggle"]
    return AC.plain_tip(a.name, f"{a.desc} {tr('ctl.panes.menu')}", AC.KM.first_key(a.id))


class ColorPopup(QFrame):
    """채널·노출·감마·초기화"""

    def __init__(self, canvas, parent=None):
        super().__init__(parent, Qt.Popup)
        self.setObjectName("popup")
        self.canvas = canvas
        v = QVBoxLayout(self)
        v.setContentsMargins(10, 8, 10, 10)
        v.setSpacing(6)
        row = QHBoxLayout()
        row.setSpacing(2)
        self.group = QButtonGroup(self)
        self.ch_btn = {}
        for key, name in CHANNEL_NAMES.items():
            b = QToolButton()
            b.setObjectName("textbtn")
            b.setCheckable(True)
            b.setFixedHeight(24)
            b.setStyleSheet(f"QToolButton:checked{{color:{theme.ACCENT};}}")
            b.clicked.connect(lambda _c=False, k=key: canvas.set_channel(k))
            self.group.addButton(b)
            self.ch_btn[key] = b
            row.addWidget(b)
        v.addLayout(row)
        self.exp = MiniSlider()
        self.exp.setRange(-50, 50)
        self.gam = MiniSlider()
        self.gam.setRange(20, 300)
        self.gam.setValue(100)
        self.lbl_exp, self.lbl_gam = QLabel(), QLabel()
        self.name_lbl = {}
        for name, sl, lbl in (("exposure", self.exp, self.lbl_exp), ("gamma", self.gam, self.lbl_gam)):
            r = QHBoxLayout()
            n = QLabel()
            self.name_lbl[name] = n
            n.setMinimumWidth(48)
            lbl.setFixedWidth(64)
            lbl.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            sl.setFixedWidth(150)
            r.addWidget(n)
            r.addWidget(sl)
            r.addWidget(lbl)
            v.addLayout(r)
        self.btn_reset = QToolButton()
        self.btn_reset.setObjectName("textbtn")
        self.btn_reset.setFixedHeight(24)
        v.addWidget(self.btn_reset, 0, Qt.AlignRight)
        self.exp.valueChanged.connect(lambda x: canvas.set_exposure(x / 10.0))
        self.gam.valueChanged.connect(lambda x: canvas.set_gamma(x / 100.0))
        self.exp.valueChanged.connect(self._labels)
        self.gam.valueChanged.connect(self._labels)
        self.btn_reset.clicked.connect(self._reset)
        self.sync_from_canvas()
        self.retranslate()

    def retranslate(self):
        for key, b in self.ch_btn.items():
            b.setText(AC.BY_ID[f"ch_{key}"].name)
            b.setToolTip(AC.tip(f"ch_{key}", also=("ch_cycle",) if key == "rgb" else ()))
        for k, n in self.name_lbl.items():
            n.setText(AC.BY_ID[k].name)
            n.setToolTip(AC.tip(k))
        self.exp.setToolTip(AC.tip("exposure"))
        self.gam.setToolTip(AC.tip("gamma"))
        self.lbl_exp.setToolTip(AC.tip("exposure"))
        self.lbl_gam.setToolTip(AC.tip("gamma"))
        self.btn_reset.setText(tr("btn.reset"))
        self.btn_reset.setToolTip(AC.tip("color_reset"))
        self.sync_from_canvas()

    def _reset(self):
        self.canvas.reset_color()
        self.sync_from_canvas()

    def sync_from_canvas(self):
        c = self.canvas
        self.ch_btn[c.channel].setChecked(True)
        for sl, val in ((self.exp, round(c.exposure * 10)), (self.gam, round(c.gamma * 100))):
            sl.blockSignals(True)
            sl.setValue(val)
            sl.blockSignals(False)
        self.lbl_exp.setText(tr("unit.stops", v=f"{c.exposure:+.1f}"))
        self.lbl_gam.setText(f"{c.gamma:.2f}")

    def _labels(self):
        self.lbl_exp.setText(tr("unit.stops", v=f"{self.exp.value() / 10:+.1f}"))
        self.lbl_gam.setText(f"{self.gam.value() / 100:.2f}")


class ControlBar(QWidget):
    layoutRequested = Signal(str)
    timeFormatChanged = Signal(str)  # timefmt.FORMATS 중 하나
    fpsChanged = Signal(float)
    frameInputRequested = Signal()   # 현재 위치 글의 프레임 숫자를 눌렀다
    fullscreenRequested = Signal()
    compactRequested = Signal()      # 「간략히 보기」 켜기/끝내기 단추
    leftPanesRequested = Signal()    # 왼쪽 창 모두 접기/펴기 단추
    speedChanged = Signal(float)
    volumeChanged = Signal(int)
    muteToggled = Signal(bool)
    browserRequested = Signal()
    swapRequested = Signal()
    linkToggled = Signal(bool)

    def __init__(self, sync, canvas, parent=None):
        super().__init__(parent)
        self.setObjectName("controlbar")
        self.setAttribute(Qt.WA_StyledBackground, True)     # 테마의 바탕색을 실제로 칠한다(없으면 전체 화면에서 영상이 비친다)
        self.sync, self.canvas = sync, canvas
        self.time_fmt = timefmt.FORMATS[0]
        self.remaining = False
        self.has_seq = False
        self.loop_mode = 0
        mono = QFontDatabase.systemFont(QFontDatabase.FixedFont)
        mono.setPixelSize(12)

        # ---- 1줄: 타임코드 / 타임라인 / 길이 ----
        self.lbl_cur = ClickLabel("00:00:00:00")
        self.lbl_tot = ClickLabel("00:00:00:00")
        for l, al in ((self.lbl_cur, Qt.AlignRight), (self.lbl_tot, Qt.AlignLeft)):
            l.setFont(mono)
            l.setAlignment(al | Qt.AlignVCenter)
            l.setCursor(Qt.PointingHandCursor)
        self.lbl_tot.clicked.connect(self.cycle_time_format)
        self.lbl_cur.clickedAt.connect(self._cur_pressed)   # 프레임 숫자를 누르면 번호 입력, 그 밖은 표시 형식 전환
        self.timeline = Timeline()
        top = QHBoxLayout()
        top.setContentsMargins(10, 4, 10, 0)
        top.setSpacing(8)
        top.addWidget(self.lbl_cur)
        top.addWidget(self.timeline, 1)
        top.addWidget(self.lbl_tot)

        # ---- 2줄: 버튼 ----
        self.b_panel = tool("panel", checkable=True)   # 왼쪽 창 모두 접기/펴기, 오른쪽 클릭은 하나씩(연결은 main_window)
        self.b_panel.setContextMenuPolicy(Qt.CustomContextMenu)
        self.b_browser = tool("browser")
        self.b_first = tool("first")
        self.b_back = tool("step_back")
        self.b_play = tool("play", size=32)
        self.b_fwd = tool("step_fwd")
        self.b_last = tool("last")
        self.combo_speed = Combo()
        for v in SPEEDS:
            self.combo_speed.addItem(f"{v:g}x", v)
        self.combo_speed.setCurrentIndex(SPEEDS.index(1))
        self.combo_speed.fit_to_text()   # 가장 긴 「0.25x」가 잘리지 않게(펼침 표시 자리 포함)
        self.combo_speed.setFocusPolicy(Qt.NoFocus)
        self.b_loop = tool("loop_none", size=40)   # 누르면 메뉴(main_window 가 붙인다). checkable 로 두면 메뉴를 여는 것만으로 체크가 뒤집힌다
        self.b_loop.setPopupMode(QToolButton.InstantPopup)
        self.b_capture = tool("camera")
        self.b_copy = tool("copy")
        self.b_mute = tool("volume", checkable=True)
        self.vol = MiniSlider()
        self.vol.setRange(0, 100)
        self.vol.setValue(100)
        self.vol.setFixedWidth(64)
        self.vol.setFocusPolicy(Qt.NoFocus)
        self.b_cc = tool("cc", checkable=True)        # 자막 켜기/끄기 + 옆 화살표(메뉴). 연결은 ui/submenu.py
        self.b_cc_menu = QToolButton()
        self.b_cc_menu.setArrowType(Qt.UpArrow)
        self.b_cc_menu.setFixedSize(14, 26)
        self.b_cc_menu.setIconSize(QSize(8, 8))
        self.b_cc_menu.setFocusPolicy(Qt.NoFocus)
        self.b_cc_menu.setAutoRaise(True)
        self.b_cc_menu.setStyleSheet("QToolButton{padding:0;}")
        self.b_cc.setEnabled(False)
        self.b_cc_menu.setEnabled(False)
        self.spin_fps = FpsSpin()
        self.spin_fps.setValue(24)
        self.spin_fps.setFixedWidth(88)
        self.spin_fps.setEnabled(False)
        self.layout_btns: dict[str, QToolButton] = {}
        self.layout_group = QButtonGroup(self)
        self.layout_group.setExclusive(True)
        self.b_swap = tool("swap")
        self.b_link = tool("link", checkable=True)
        self.b_link.setChecked(True)
        self.b_color = tool("color", checkable=True)   # 켜짐 = 색 설정이 원본과 다름(강조)
        self.b_full = tool("fullscreen")
        self.b_compact = tool("compact")
        self.compact = False           # 「간략히 보기」의 떠 있는 막대: 꼭 필요한 것만
        self.fullscreen = False        # 전체 화면의 떠 있는 막대: 왼쪽 창 단추는 할 일이 없어 숨긴다
        self._cache_on = False
        self.b_cache = QToolButton()          # 「시퀀스」 모드에서만 보이는 캐시 재생 켜기/끄기
        self.b_cache.setObjectName("modebtn")
        self.b_cache.setCheckable(True)
        self.b_cache.setFocusPolicy(Qt.NoFocus)
        self.b_cache.setVisible(False)

        row = QHBoxLayout()
        row.setContentsMargins(8, 2, 8, 4)
        row.setSpacing(2)
        left, right = QHBoxLayout(), QHBoxLayout()   # 양쪽 칸의 폭을 같게 늘려 재생 단추가 막대 한가운데에 온다(좁으면 가운데에서 밀린다)
        for side in (left, right):
            side.setSpacing(2)
        for w in (self.combo_speed, self.spin_fps, self.b_cache, self.vol):
            w.setAttribute(Qt.WA_LayoutUsesWidgetRect)   # 맥 스타일의 바깥 여백이 안쪽 줄에 더해져 막대가 높아지지 않게
        self.combo_speed.setMaximumHeight(26)
        left.addWidget(self.b_panel)
        left.addWidget(self.b_browser)
        left.addSpacing(8)
        left.addWidget(self.b_mute)
        left.addWidget(self.vol)
        left.addWidget(self.b_cc)
        left.addWidget(self.b_cc_menu)
        left.addSpacing(8)
        left.addWidget(self.spin_fps)
        left.addWidget(self.b_cache)
        left.addStretch(1)
        left.addWidget(self.combo_speed)
        left.addSpacing(8)
        right.addSpacing(8)
        right.addWidget(self.b_loop)
        right.addWidget(self.b_capture)
        right.addWidget(self.b_copy)
        right.addStretch(1)
        for key in LAYOUTS:
            b = tool(key, checkable=True)
            b.clicked.connect(lambda _c=False, k=key: self.layoutRequested.emit(k))
            self.layout_group.addButton(b)
            self.layout_btns[key] = b
            right.addWidget(b)
        right.addSpacing(8)
        right.addWidget(self.b_swap)
        right.addWidget(self.b_link)
        right.addSpacing(8)
        right.addWidget(self.b_color)
        right.addWidget(self.b_compact)
        right.addWidget(self.b_full)
        row.addLayout(left, 1)
        for w in (self.b_first, self.b_back, self.b_play, self.b_fwd, self.b_last):
            row.addWidget(w)
        row.addLayout(right, 1)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        root.addLayout(top)
        root.addLayout(row)

        # 좁아지면 앞에 있는 것부터 숨긴다. 재생 단추가 가운데에 남게 양쪽이 각자 절반 폭 안에 들어간다.
        # 숨은 기능은 메뉴·단축키로 그대로 쓴다. 음소거·간략히 보기·전체 화면은 끝까지 남는다.
        lay = self.layout_btns
        self._sides = (
            (left, [self.spin_fps, self.vol, self.b_cache, self.combo_speed, self.b_cc_menu, self.b_panel, self.b_browser, self.b_cc]),
            (right, [*(lay[k] for k in ("overlay", "diff", "wipe", "stack", "quad")), self.b_color, self.b_swap, self.b_link,
                     self.b_copy, self.b_capture, lay["side"], lay["single"], self.b_loop]),
        )
        self._spacers = [[s.itemAt(i).spacerItem() for i in range(s.count())
                          if s.itemAt(i).spacerItem() and s.itemAt(i).spacerItem().sizeHint().width() > 0] for s in (left, right)]
        self._row = row
        self._compact_hidden = {self.b_panel, self.b_browser, self.spin_fps, self.b_cache, self.combo_speed, self.b_loop,
                                self.b_capture, self.b_copy, *lay.values(), self.b_swap, self.b_link, self.b_color}

        self.color_popup = ColorPopup(canvas, self)
        self._scrubbing = False
        self.timeline.scrubStarted.connect(self._scrub_start)
        self.timeline.frameRequested.connect(self._scrub_frame)
        self.timeline.scrubFinished.connect(self._scrub_end)
        self.b_swap.clicked.connect(self.swapRequested)
        self.b_link.clicked.connect(self.linkToggled)
        self.b_play.clicked.connect(sync.toggle)
        self.b_first.clicked.connect(lambda: sync.seek_time(0.0))
        self.b_last.clicked.connect(lambda: sync.seek_time(max(0.0, sync.duration - 1.0 / sync.fps)))
        self.b_back.clicked.connect(lambda: sync.step(-1))
        self.b_fwd.clicked.connect(lambda: sync.step(1))
        self.combo_speed.activated.connect(lambda i: self.speedChanged.emit(SPEEDS[i]))
        self.b_mute.toggled.connect(self.muteToggled)
        self.vol.valueChanged.connect(self.volumeChanged)
        self.spin_fps.editingFinished.connect(self._fps_edited)
        self.spin_fps.presetChosen.connect(self._fps_chosen)
        self.b_full.clicked.connect(self.fullscreenRequested)
        self.b_compact.clicked.connect(lambda _c=False: self.compactRequested.emit())
        self.b_panel.clicked.connect(lambda _c=False: self.leftPanesRequested.emit())
        self.b_browser.clicked.connect(self.browserRequested)
        self.b_color.clicked.connect(self.show_color)
        self._size_labels()
        self.retranslate()

    def retranslate(self):
        """풍선·글을 현재 언어와 단축키로 다시 쓴다(동작 표 기준)."""
        T = AC.tip
        self.b_panel.setToolTip(left_panes_tip())
        self.b_browser.setToolTip(T("browser_toggle"))
        self.b_first.setToolTip(T("seek_start"))
        self.b_back.setToolTip(T("step_back"))
        self.b_play.setToolTip(T("play_pause"))
        self.b_fwd.setToolTip(T("step_fwd"))
        self.b_last.setToolTip(T("seek_end"))
        self.combo_speed.setToolTip(T("speed_set", also=("speed_slow", "speed_fast", "speed_reset")))
        self.b_capture.setToolTip(T("frame_capture", also=("frame_copy",)))
        self.b_copy.setToolTip(T("frame_copy"))
        self.b_mute.setToolTip(T("mute"))
        self.b_cc.setToolTip(T("sub_toggle", also=("sub_next",)))
        self.b_cc_menu.setToolTip(AC.plain_tip(tr("sub.subview"), tr("sub.subview.d")))
        self.vol.setToolTip(T("volume", also=("vol_up", "vol_down")))
        self.spin_fps.setToolTip(T("seq_fps"))
        self.b_cache.setText(tr("ctl.cache"))
        self.b_cache.setToolTip(T("seq_cache"))
        self.timeline.setToolTip(T("timeline", also=("seek_b5", "seek_f5")))
        for l in (self.lbl_cur, self.lbl_tot):
            l.setToolTip(T("time_display"))
        self.b_color.setToolTip(T("color_tools", also=("ch_cycle",)))
        self.b_full.setToolTip(T("fullscreen"))
        self._compact_button()
        self.b_swap.setToolTip(T("swap_12"))
        self.b_link.setToolTip(T("link_play"))
        for key, b in self.layout_btns.items():
            b.setToolTip(T(f"layout_{key}"))
        self.color_popup.retranslate()
        self.set_loop_mode(self.loop_mode)
        self.fit_width()

    def _compact_button(self):
        self.b_compact.setIcon(icon("compact_exit" if self.compact else "compact"))
        self.b_compact.setToolTip(AC.plain_tip(tr("compact.exit"), tr("compact.exit.d"), AC.KM.first_key("exit_fullscreen"))
                                  if self.compact else AC.tip("compact_view"))

    def set_compact(self, on: bool):
        self.compact = bool(on)
        self.setProperty("floating", self.compact)
        self.style().unpolish(self)
        self.style().polish(self)
        self._compact_button()
        self.fit_width()

    def set_fullscreen(self, on: bool):
        self.fullscreen = bool(on)
        self.fit_width()

    # ---- 좁은 폭: 덜 쓰는 것부터 숨긴다 ----
    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return QSize(240, super().minimumSizeHint().height())    # 폭은 숨기기로 맞추므로 창을 붙잡지 않는다

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.fit_width()

    def showEvent(self, e):
        super().showEvent(e)
        self.fit_width()

    def fit_width(self):
        if not hasattr(self, "_sides"):
            return
        w = self.width()
        # 1줄: 타임라인이 80px 도 안 남으면 전체 길이, 그다음 현재 위치 글을 숨긴다
        need = 20 + self.timeline.minimumWidth()
        cur = self.lbl_cur.minimumWidth() + 8
        show_cur = w >= need + cur
        self.lbl_cur.setVisible(show_cur)
        self.lbl_tot.setVisible(show_cur and w >= need + 2 * cur)
        # 2줄
        for side, order in self._sides:
            for x in order:
                x.setVisible(not (self.compact and x in self._compact_hidden) and not (self.fullscreen and x is self.b_panel)
                             and (x is not self.b_cache or self._cache_on))
        m = self._row.contentsMargins()
        mid = sum(b.minimumWidth() for b in (self.b_first, self.b_back, self.b_play, self.b_fwd, self.b_last))
        room = (w - m.left() - m.right() - mid - 6 * self._row.spacing()) // 2
        for (side, order), spacers in zip(self._sides, self._spacers):
            for s in spacers:
                s.changeSize(8, 0, QSizePolicy.Fixed, QSizePolicy.Minimum)
            side.invalidate()
            for x in order:
                if side.minimumSize().width() <= room:
                    break
                x.hide()
                side.invalidate()
            if side.minimumSize().width() > room:    # 다 숨겨도 모자라면 묶음 사이 여백도 없앤다
                for s in spacers:
                    s.changeSize(0, 0, QSizePolicy.Fixed, QSizePolicy.Minimum)
                side.invalidate()
        self._row.invalidate()
        # 지금 바로 자리를 잡는다: 다음 이벤트로 미루면 창 가장자리를 끄는 동안 옛 자리가 그려져 깜박인다(윈도우)
        self.layout().invalidate()
        self.layout().activate()

    # ---- 스크럽: 끄는 동안 가리킨 프레임으로, 놓으면 한 번 더 맞춘다 ----
    def _t(self, n: int) -> float:
        return max(0.0, n - 0.25) / self.sync.fps

    def _scrub_start(self):
        self._scrubbing = True
        self.sync.scrub_begin()

    def _scrub_frame(self, n: int):
        if self._scrubbing:
            self.sync.scrub_to(self._t(n))
        else:
            self.sync.seek_frame(n)

    def _scrub_end(self, n: int):
        self._scrubbing = False
        self.sync.scrub_end(self._t(n))

    # ---- 동작 ----
    def cycle_time_format(self):
        i = timefmt.FORMATS.index(self.time_fmt)
        self.set_time_format(timefmt.FORMATS[(i + 1) % len(timefmt.FORMATS)])
        self.timeFormatChanged.emit(self.time_fmt)

    def set_time_format(self, fmt: str):
        self.time_fmt = fmt if fmt in timefmt.FORMATS else timefmt.FORMATS[0]
        self._size_labels()

    def set_remaining(self, on: bool):
        self.remaining = bool(on)

    def _size_labels(self):
        """이 형식의 가장 긴 글이 잘리지 않는 고정 폭(숫자가 흔들리지 않게)"""
        fm = self.lbl_cur.fontMetrics()
        w = fm.horizontalAdvance(timefmt.sample(self.time_fmt, self.has_seq)) + 8
        for l in (self.lbl_cur, self.lbl_tot):
            l.setFixedWidth(w)
        self.fit_width()

    def frame_zone_x(self) -> float | None:
        """현재 위치 글(오른쪽 맞춤)에서 프레임 숫자가 시작하는 x. 프레임이 안 보이는 형식(시간만)이면 None"""
        text = self.lbl_cur.text()
        if self.time_fmt == "time" or not text or text == timefmt.DASH:
            return None
        i = 0 if self.time_fmt == "frame" else text.find("  ") + 2
        if i < 0 or (self.time_fmt != "frame" and text.find("  ") < 0):
            return None
        fm = self.lbl_cur.fontMetrics()
        return self.lbl_cur.width() - fm.horizontalAdvance(text) + fm.horizontalAdvance(text[:i])

    def _cur_pressed(self, x: float):
        zx = self.frame_zone_x()
        if zx is not None and x >= zx - 2:
            self.frameInputRequested.emit()
        else:
            self.cycle_time_format()

    def _fps_edited(self):
        self.fpsChanged.emit(self.spin_fps.value())

    def _fps_chosen(self, v: float):
        self.set_fps(v)
        self.fpsChanged.emit(v)

    def set_fps(self, v: float):
        """신호 없이 칸의 값만 바꾼다(시퀀스가 열리거나 바뀔 때 표시를 맞춘다). 직접 입력 중이면 건드리지 않는다."""
        if self.spin_fps.lineEdit().hasFocus() or seqfps.same(self.spin_fps.value(), v):
            return
        self.spin_fps.blockSignals(True)
        self.spin_fps.setValue(v)
        self.spin_fps.blockSignals(False)

    def set_loop_mode(self, m: int):
        self.loop_mode = m
        name = LOOP_MODES[m]
        self.b_loop.setIcon(icon(name, accent=m != LOOP_NONE))
        self.b_loop.setToolTip(AC.plain_tip(AC.BY_ID[name].name, AC.BY_ID["loop_cycle"].desc))
        self.b_loop.setStyleSheet(f"QToolButton{{background:{theme.BG2};}}" if m else "")

    def sync_color_button(self):
        self.b_color.setChecked(self.color_popup.canvas.color_modified)

    def show_color(self):
        self.sync_color_button()   # 누르면서 뒤집힌 체크 상태를 되돌린다
        self.color_popup.sync_from_canvas()
        self.color_popup.adjustSize()
        at = self.b_color if self.b_color.isVisible() else self.b_full     # 좁아 숨었으면 맨 오른쪽 단추 위(메뉴·단축키로 열 때)
        g = at.mapToGlobal(at.rect().topRight())
        self.color_popup.move(g.x() - self.color_popup.sizeHint().width() + 4,
                              g.y() - self.color_popup.sizeHint().height() - 6)
        self.color_popup.show()

    def set_layout_checked(self, name: str):
        b = self.layout_btns.get(name)
        if b:
            b.setChecked(True)

    def set_playing(self, playing: bool):
        self.b_play.setIcon(icon("pause" if playing else "play"))

    def set_speed(self, v: float):
        i = min(range(len(SPEEDS)), key=lambda j: abs(SPEEDS[j] - v))
        if self.combo_speed.currentIndex() != i:
            self.combo_speed.setCurrentIndex(i)

    def set_muted(self, on: bool):
        self.b_mute.blockSignals(True)
        self.b_mute.setChecked(on)
        self.b_mute.blockSignals(False)
        self.b_mute.setIcon(icon("mute" if on else "volume"))

    def set_volume(self, v: int):
        self.vol.blockSignals(True)
        self.vol.setValue(v)
        self.vol.blockSignals(False)

    def set_seq_mode(self, on: bool):
        self._cache_on = bool(on)
        self.fit_width()

    def set_mode(self, still: bool, has_seq: bool):
        """이미지(정지 화상)면 재생 조작을 흐리게."""
        for w in (self.b_first, self.b_back, self.b_play, self.b_fwd, self.b_last, self.combo_speed,
                  self.b_loop, self.timeline, self.lbl_cur, self.lbl_tot):
            w.setEnabled(not still)
        self.spin_fps.setEnabled(has_seq)
        if has_seq != self.has_seq:
            self.has_seq = has_seq
            self._size_labels()
